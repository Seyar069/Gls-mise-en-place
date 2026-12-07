// GLS Mise en Place — Créé par Mehrez
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.jsx'

if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch(() => {}))
}

createRoot(document.getElementById('root')).render(<StrictMode><App /></StrictMode>)
