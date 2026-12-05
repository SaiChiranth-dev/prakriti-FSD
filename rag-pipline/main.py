# -*- coding: utf-8 -*-
"""
PRAKRITI RAG Pipeline Server (Qwen2.5 + Ollama + Dual-Store ChromaDB/SQLite)
- rag-pipline/knowledge_base/ : Admin-only general instructions applied to every chat.
- rag-pipline/chat_documents/ : User-uploaded documents (processed files + DB only).
Run with: python main.py
"""

from __future__ import annotations

import asyncio
import hmac
import os
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_ollama import ChatOllama
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from vector import (
    CHAT_DOCS_DIR,
    EMBED_MODEL,
    KNOWLEDGE_BASE_DIR,
    OLLAMA_BASE_URL,
    delete_chat_document,
    ensure_directories,
    get_general_instructions,
    ingest_admin_knowledge_base_file,
    list_chat_documents,
    list_knowledge_base_documents,
    process_and_store_chat_document,
    retrieve_chat_documents,
    sync_knowledge_base,
)

LLM_MODEL = os.getenv("OLLAMA_LLM_MODEL", "qwen2.5:latest")
RAG_HOST = os.getenv("RAG_HOST", "127.0.0.1")
RAG_PORT = int(os.getenv("RAG_PORT", "8000"))
RAG_ADMIN_KEY = os.getenv("RAG_ADMIN_KEY", "").strip()

BASE_SYSTEM_PROMPT = """You are PRAKRITI, an industrial sustainability, environmental engineering, and pollution-reduction AI assistant.
Answer the user's question clearly, accurately, and practically.

Knowledge & Instruction Rules:
- Always follow any "General Instructions (Admin Knowledge Base)" provided below as your baseline rules and domain guidance for every chat.
- When "User Uploaded Chat Document Excerpts" are provided, use them to answer questions about the user's uploaded files and cite the source filename (e.g., [report.pdf]).
- If neither source covers a question, answer using accurate general scientific and industrial engineering knowledge without fabricating measurements, regulations, or citations.

Formatting Rules:
- Use clean Markdown (short headings, bullet points, bold key terms, and tables where helpful).
- Whenever presenting mathematical, thermodynamic, chemical, or emissions formulas/equations, ALWAYS format them in valid LaTeX:
  - Use `$...$` for inline math or chemical formulas (for example, $CO_2$, $NO_x$, $\\eta = \\frac{E_{out}}{E_{in}}$).
  - Use `$$...$$` on separate lines for standalone display equations.
"""

_llm: ChatOllama | None = None


def get_llm() -> ChatOllama:
    """Return a singleton ChatOllama instance configured for qwen2.5."""
    global _llm
    if _llm is None:
        _llm = ChatOllama(
            model=LLM_MODEL,
            base_url=OLLAMA_BASE_URL,
            temperature=0.3,
        )
    return _llm


def _format_chunks(chunks: list[dict[str, Any]], empty_msg: str) -> str:
    if not chunks:
        return empty_msg

    formatted = []
    for idx, chunk in enumerate(chunks, start=1):
        source = chunk.get("source", "unknown")
        page = chunk.get("page")
        page_label = f", page {page}" if page is not None else ""
        formatted.append(
            f"[Excerpt {idx} | Source: {source}{page_label}]\n{chunk['content']}"
        )
    return "\n\n---\n\n".join(formatted)


def _extract_user_id(request: Request, default: str = "default") -> str:
    return (
        request.headers.get("x-user-id")
        or request.query_params.get("user_id")
        or default
    )


def _dedupe_sources(chunks: list[dict[str, Any]], store_label: str) -> list[dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    for chunk in chunks:
        src = chunk["source"]
        if src not in seen:
            seen[src] = {
                "filename": src,
                "page": chunk.get("page"),
                "distance": chunk.get("distance"),
                "store": store_label,
            }
    return list(seen.values())


def generate_rag_answer(
    query: str,
    user_id: str = "default",
    factory_name: str = "",
    history: list[dict[str, str]] | None = None,
    top_k: int = 5,
) -> dict[str, Any]:
    """
    Combine admin general instructions (knowledge_base/) with the user's
    processed chat documents (chat_documents/) and generate an answer via qwen2.5.
    """
    clean_query = (query or "").strip()
    if not clean_query:
        raise ValueError("Query cannot be empty.")

    kb_chunks = get_general_instructions(clean_query, top_k=top_k)
    chat_chunks = retrieve_chat_documents(clean_query, user_id=user_id, top_k=top_k)

    kb_block = _format_chunks(
        kb_chunks,
        "No admin general instruction documents are currently configured.",
    )
    chat_block = _format_chunks(
        chat_chunks,
        "No matching excerpts were found in the user's uploaded chat documents.",
    )

    system_content = (
        f"{BASE_SYSTEM_PROMPT}\n\n"
        f"=== General Instructions (Admin Knowledge Base) ===\n{kb_block}"
    )

    messages: list[Any] = [SystemMessage(content=system_content)]

    if history:
        for item in history[-6:]:
            role = (item.get("role") or "").strip().lower()
            content = (item.get("content") or "").strip()
            if not content:
                continue
            if role == "user":
                messages.append(HumanMessage(content=content))
            elif role == "assistant":
                messages.append(AIMessage(content=content))

    factory_line = (
        f"Factory / Organization Context: {factory_name.strip()}\n\n"
        if factory_name and factory_name.strip()
        else ""
    )

    user_prompt = (
        f"{factory_line}"
        f"User Uploaded Chat Document Excerpts:\n{chat_block}\n\n"
        f"User Question:\n{clean_query}"
    )
    messages.append(HumanMessage(content=user_prompt))

    llm = get_llm()
    response = llm.invoke(messages)
    answer_text = (
        response.content
        if isinstance(response.content, str)
        else str(response.content)
    ).strip()

    kb_sources = _dedupe_sources(kb_chunks, "knowledge_base")
    chat_sources = _dedupe_sources(chat_chunks, "chat_documents")

    return {
        "answer": answer_text,
        "sources": chat_sources,
        "chat_document_sources": chat_sources,
        "knowledge_base_sources": kb_sources,
        "retrieved_chunks": len(kb_chunks) + len(chat_chunks),
        "model": LLM_MODEL,
    }


@asynccontextmanager
async def lifespan(_app: Starlette):
    ensure_directories()
    try:
        summary = await asyncio.to_thread(sync_knowledge_base)
        print(
            f"[PRAKRITI RAG] Admin knowledge_base synced ({KNOWLEDGE_BASE_DIR}): "
            f"{summary['total_files']} file(s), {len(summary['indexed'])} newly indexed."
        )
        print(f"[PRAKRITI RAG] User chat_documents folder & DB ready ({CHAT_DOCS_DIR})")
    except Exception as exc:
        print(f"[PRAKRITI RAG] Startup sync warning (ensure Ollama is running): {exc}")
    yield


async def health_endpoint(request: Request) -> JSONResponse:
    user_id = _extract_user_id(request)
    try:
        kb_docs = await asyncio.to_thread(list_knowledge_base_documents)
        chat_docs = await asyncio.to_thread(list_chat_documents, user_id)
        return JSONResponse(
            {
                "status": "ok",
                "llm_model": LLM_MODEL,
                "embed_model": EMBED_MODEL,
                "knowledge_base_dir": str(KNOWLEDGE_BASE_DIR),
                "chat_documents_dir": str(CHAT_DOCS_DIR),
                "knowledge_base_documents_count": len(kb_docs),
                "chat_documents_count": len(chat_docs),
            }
        )
    except Exception as exc:
        return JSONResponse(
            {
                "status": "degraded",
                "llm_model": LLM_MODEL,
                "embed_model": EMBED_MODEL,
                "error": str(exc),
            },
            status_code=500,
        )


async def documents_endpoint(request: Request) -> JSONResponse:
    user_id = _extract_user_id(request)
    try:
        chat_docs = await asyncio.to_thread(list_chat_documents, user_id)
        kb_docs = await asyncio.to_thread(list_knowledge_base_documents)
        return JSONResponse(
            {
                "documents": chat_docs,
                "chat_documents": chat_docs,
                "knowledge_base_documents": kb_docs,
            }
        )
    except Exception as exc:
        return JSONResponse({"message": str(exc)}, status_code=500)


async def sync_endpoint(_request: Request) -> JSONResponse:
    try:
        summary = await asyncio.to_thread(sync_knowledge_base)
        kb_docs = await asyncio.to_thread(list_knowledge_base_documents)
        return JSONResponse({"summary": summary, "knowledge_base_documents": kb_docs})
    except Exception as exc:
        return JSONResponse({"message": f"Sync failed: {exc}"}, status_code=500)


async def upload_endpoint(request: Request) -> JSONResponse:
    """
    User chat document upload endpoint.
    Processes .pdf, .txt, or .docx files and stores only successfully processed
    files inside rag-pipline/chat_documents/ and its database.
    """
    try:
        form = await request.form()
        user_id = str(form.get("user_id") or _extract_user_id(request)).strip() or "default"
        upload_items = form.getlist("files") or form.getlist("file")
        if not upload_items:
            return JSONResponse(
                {"message": "No file provided. Upload a .pdf, .txt, or .docx document."},
                status_code=400,
            )

        uploaded_results: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []

        for item in upload_items:
            filename = getattr(item, "filename", None)
            if not filename:
                continue
            raw_bytes = await item.read()
            try:
                res = await asyncio.to_thread(
                    process_and_store_chat_document,
                    filename,
                    raw_bytes,
                    user_id,
                )
                uploaded_results.append(res)
            except Exception as exc:
                errors.append({"filename": filename, "error": str(exc)})

        if not uploaded_results and errors:
            return JSONResponse(
                {
                    "message": errors[0]["error"],
                    "uploaded": [],
                    "errors": errors,
                },
                status_code=400,
            )

        chat_docs = await asyncio.to_thread(list_chat_documents, user_id)
        kb_docs = await asyncio.to_thread(list_knowledge_base_documents)
        return JSONResponse(
            {
                "message": f"Processed and stored {len(uploaded_results)} document(s) in chat_documents.",
                "uploaded": uploaded_results,
                "errors": errors,
                "documents": chat_docs,
                "chat_documents": chat_docs,
                "knowledge_base_documents": kb_docs,
            },
            status_code=201,
        )
    except Exception as exc:
        return JSONResponse({"message": f"Upload failed: {exc}"}, status_code=500)


async def admin_kb_upload_endpoint(request: Request) -> JSONResponse:
    """
    Admin-only upload endpoint for general instructions in rag-pipline/knowledge_base/.
    Requires X-Admin-Key matching RAG_ADMIN_KEY environment variable.
    """
    provided_key = (request.headers.get("x-admin-key") or "").strip()
    if not RAG_ADMIN_KEY or not hmac.compare_digest(provided_key, RAG_ADMIN_KEY):
        return JSONResponse(
            {
                "message": "Forbidden: only admins can upload documents to knowledge_base."
            },
            status_code=403,
        )

    try:
        form = await request.form()
        upload_items = form.getlist("files") or form.getlist("file")
        if not upload_items:
            return JSONResponse(
                {"message": "No file provided. Upload a .pdf, .txt, or .docx document."},
                status_code=400,
            )

        uploaded_results: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []

        for item in upload_items:
            filename = getattr(item, "filename", None)
            if not filename:
                continue
            raw_bytes = await item.read()
            try:
                res = await asyncio.to_thread(
                    ingest_admin_knowledge_base_file,
                    filename,
                    raw_bytes,
                )
                uploaded_results.append(res)
            except Exception as exc:
                errors.append({"filename": filename, "error": str(exc)})

        if not uploaded_results and errors:
            return JSONResponse(
                {"message": errors[0]["error"], "uploaded": [], "errors": errors},
                status_code=400,
            )

        kb_docs = await asyncio.to_thread(list_knowledge_base_documents)
        return JSONResponse(
            {
                "message": f"Indexed {len(uploaded_results)} admin instruction document(s) into knowledge_base.",
                "uploaded": uploaded_results,
                "errors": errors,
                "knowledge_base_documents": kb_docs,
            },
            status_code=201,
        )
    except Exception as exc:
        return JSONResponse({"message": f"Admin upload failed: {exc}"}, status_code=500)


async def delete_document_endpoint(request: Request) -> JSONResponse:
    filename = request.path_params.get("filename", "")
    user_id = _extract_user_id(request)
    try:
        removed = await asyncio.to_thread(delete_chat_document, filename, user_id)
        if not removed:
            return JSONResponse({"message": "Document not found in chat_documents."}, status_code=404)
        chat_docs = await asyncio.to_thread(list_chat_documents, user_id)
        return JSONResponse(
            {
                "message": f"Deleted '{filename}' from chat_documents.",
                "documents": chat_docs,
                "chat_documents": chat_docs,
            }
        )
    except ValueError as exc:
        return JSONResponse({"message": str(exc)}, status_code=400)
    except Exception as exc:
        return JSONResponse({"message": str(exc)}, status_code=500)


async def query_endpoint(request: Request) -> JSONResponse:
    try:
        payload = await request.json()
    except Exception:
        return JSONResponse({"message": "Invalid JSON body."}, status_code=400)

    query = str((payload or {}).get("query") or "").strip()
    if not query:
        return JSONResponse({"message": "Query cannot be empty."}, status_code=400)

    user_id = str((payload or {}).get("user_id") or _extract_user_id(request)).strip() or "default"
    factory_name = str((payload or {}).get("factory_name") or "").strip()
    history = (payload or {}).get("history")
    if not isinstance(history, list):
        history = []
    try:
        top_k = int((payload or {}).get("top_k", 5))
    except (TypeError, ValueError):
        top_k = 5

    try:
        result = await asyncio.to_thread(
            generate_rag_answer,
            query,
            user_id,
            factory_name,
            history,
            top_k,
        )
        return JSONResponse(result)
    except Exception as exc:
        return JSONResponse(
            {
                "message": f"RAG pipeline error: {exc}. Ensure Ollama is running with '{LLM_MODEL}' and '{EMBED_MODEL}'."
            },
            status_code=500,
        )


routes = [
    Route("/health", health_endpoint, methods=["GET"]),
    Route("/documents", documents_endpoint, methods=["GET"]),
    Route("/documents/{filename:path}", delete_document_endpoint, methods=["DELETE"]),
    Route("/sync", sync_endpoint, methods=["POST"]),
    Route("/upload", upload_endpoint, methods=["POST"]),
    Route("/admin/knowledge-base/upload", admin_kb_upload_endpoint, methods=["POST"]),
    Route("/query", query_endpoint, methods=["POST"]),
]

middleware = [
    Middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
]

app = Starlette(routes=routes, middleware=middleware, lifespan=lifespan)


if __name__ == "__main__":
    print(f"Starting PRAKRITI RAG pipeline server at http://{RAG_HOST}:{RAG_PORT}")
    print(f"Using Ollama LLM: {LLM_MODEL} | Embeddings: {EMBED_MODEL}")
    print(f"Admin knowledge base (general instructions): {KNOWLEDGE_BASE_DIR}")
    print(f"User chat documents & DB: {CHAT_DOCS_DIR}")
    uvicorn.run(app, host=RAG_HOST, port=RAG_PORT)
