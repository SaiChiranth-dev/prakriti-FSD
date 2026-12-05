# PRAKRITI RAG Pipeline

This folder contains the local RAG (Retrieval-Augmented Generation) pipeline powered by **Ollama (`qwen2.5:latest` + `nomic-embed-text:latest`)**, **ChromaDB**, and **SQLite**.

## Two-Folder Architecture
1. **`knowledge_base/` (Admin-Only General Instructions)**
   - Only admins should place `.pdf`, `.txt`, or `.docx` documents here (or upload via `POST /admin/knowledge-base/upload` with `X-Admin-Key`).
   - Indexed into `chroma_db/` and automatically injected as **General Instructions** for every chat.
2. **`chat_documents/` (User-Uploaded Chat Documents)**
   - Stores files uploaded by users through the chat interface (`.pdf`, `.txt`, `.docx`).
   - Contains its own SQLite metadata database (`chat_documents/chat_documents.db`) and ChromaDB vector store (`chat_documents/chroma_db/`).
   - Files are processed in a temporary directory first; **only successfully processed files** are stored in `chat_documents/` and recorded in its database.

## Files
- `main.py` — Starlette/Uvicorn RAG API server (`/query`, `/upload`, `/admin/knowledge-base/upload`, `/documents`, `/sync`, `/health`).
- `vector.py` — Document parser (`.pdf`, `.txt`, `.docx`), text splitter, Ollama embeddings, admin knowledge base sync, and `chat_documents` database manager.
- `requirements.txt` — Python dependencies.

## Running the RAG Server
```bash
cd rag-pipline
python main.py
```
*(If `python` points to a Windows Store stub, use `py main.py` or `C:\Users\saich\AppData\Local\Python\bin\python.exe main.py`.)*

The server runs on `http://127.0.0.1:8000`.
