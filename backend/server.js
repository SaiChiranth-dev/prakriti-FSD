const path = require('path');
const express = require('express');
const cors = require('cors');
const mongoose = require('mongoose');
require('dotenv').config({ path: path.join(__dirname, '.env') });

const connectDB = require('./config/db');
const authRoutes = require('./routes/auth');
const chatRoutes = require('./routes/chat');

const app = express();
const PORT = process.env.PORT || 5000;
const FRONTEND_DIR = path.join(__dirname, '..', 'Frontend');

app.use(cors());
app.use(express.json());

// Reject API calls cleanly if MongoDB is disconnected
app.use('/api', (req, res, next) => {
  if (req.path === '/health') {
    return next();
  }
  if (mongoose.connection.readyState !== 1) {
    return res.status(503).json({
      message: 'Database is not connected. Ensure MongoDB is running and MONGODB_URI is valid.',
    });
  }
  return next();
});

app.get('/api/health', (req, res) => {
  res.json({
    status: 'ok',
    dbConnected: mongoose.connection.readyState === 1,
  });
});

app.use('/api/auth', authRoutes);
app.use('/api/chats', chatRoutes);

// Serve Frontend static pages
app.use(express.static(FRONTEND_DIR));
app.get('/', (req, res) => {
  res.sendFile(path.join(FRONTEND_DIR, 'index.html'));
});

function startServer() {
  app.listen(PORT, () => {
    console.log(`PRAKRITI backend running at http://localhost:${PORT}`);
  });

  connectDB().catch((err) => {
    console.error('MongoDB connection failed:', err.message);
    console.error('Start MongoDB or update MONGODB_URI in backend/.env');
  });
}

startServer();
