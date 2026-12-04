const express = require('express');
const ChatMessage = require('../models/ChatMessage');
const { authenticate } = require('../middleware/auth');

const router = express.Router();

/**
 * Produce an initial domain-relevant response until the Python RAG pipeline is connected.
 */
function buildAssistantReply(prompt, user) {
  const text = prompt.toLowerCase();
  const factoryContext = user.factoryName ? ` for ${user.factoryName}` : '';

  if (text.includes('air') || text.includes('emission') || text.includes('co2') || text.includes('smoke')) {
    return `To lower air emissions${factoryContext}, consider flue-gas desulphurization, low-NOx burners, leak detection and repair (LDAR) for VOCs, and transitioning auxiliary loads to solar or green grid electricity.`;
  }
  if (text.includes('water') || text.includes('effluent') || text.includes('wastewater')) {
    return `For wastewater management${factoryContext}, implement API oil-water separators, biological treatment, and closed-loop cooling water recycling to minimize effluent discharge and freshwater draw.`;
  }
  if (text.includes('waste') || text.includes('sludge') || text.includes('solid')) {
    return `To manage industrial sludge and solid waste${factoryContext}, prioritize dewatering, oil recovery from tank-bottom sludge, and co-processing or certified hazardous-waste treatment.`;
  }
  if (text.includes('renewable') || text.includes('solar') || text.includes('energy')) {
    return `Switching process heating and facility power${factoryContext} toward rooftop/captive solar, waste-heat recovery, and variable-frequency drives (VFDs) on pumps and compressors can significantly cut energy intensity.`;
  }

  return `Thank you for your query${factoryContext}. PRAKRITI logged your question ("${prompt}"). Focus areas you can explore include energy efficiency, emission controls (SOx/NOx/VOC), wastewater recycling, and renewable integration.`;
}

router.use(authenticate);

// GET /api/chats - fetch authenticated user's chat history
router.get('/', async (req, res) => {
  try {
    const messages = await ChatMessage.find({ userId: req.user._id })
      .sort({ createdAt: 1 })
      .select('role content createdAt');

    return res.json({ messages });
  } catch (err) {
    console.error('Fetch chats error:', err);
    return res.status(500).json({ message: 'Failed to load chat history.' });
  }
});

// POST /api/chats - store a user message and assistant reply in MongoDB
router.post('/', async (req, res) => {
  try {
    const content = String(req.body?.message || '').trim();
    if (!content) {
      return res.status(400).json({ message: 'Message cannot be empty.' });
    }

    const userMessage = await ChatMessage.create({
      userId: req.user._id,
      role: 'user',
      content,
    });

    const replyText = buildAssistantReply(content, req.user);
    const assistantMessage = await ChatMessage.create({
      userId: req.user._id,
      role: 'assistant',
      content: replyText,
    });

    return res.status(201).json({
      userMessage: {
        _id: userMessage._id,
        role: userMessage.role,
        content: userMessage.content,
        createdAt: userMessage.createdAt,
      },
      assistantMessage: {
        _id: assistantMessage._id,
        role: assistantMessage.role,
        content: assistantMessage.content,
        createdAt: assistantMessage.createdAt,
      },
    });
  } catch (err) {
    console.error('Save chat error:', err);
    return res.status(500).json({ message: 'Failed to save chat message.' });
  }
});

// DELETE /api/chats - clear authenticated user's chat history
router.delete('/', async (req, res) => {
  try {
    await ChatMessage.deleteMany({ userId: req.user._id });
    return res.json({ message: 'Chat history cleared.' });
  } catch (err) {
    console.error('Clear chats error:', err);
    return res.status(500).json({ message: 'Failed to clear chat history.' });
  }
});

module.exports = router;
