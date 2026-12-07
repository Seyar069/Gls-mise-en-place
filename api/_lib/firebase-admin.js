// Initialisation du SDK Admin Firebase côté serveur (Vercel) — Créé par Mehrez
import { initializeApp, cert, getApps } from 'firebase-admin/app'
import { getFirestore, FieldValue } from 'firebase-admin/firestore'
import { getAuth } from 'firebase-admin/auth'
import { getMessaging } from 'firebase-admin/messaging'

// Accepte soit le contenu JSON collé tel quel (FIREBASE_SERVICE_ACCOUNT), soit encodé en base64
function credentials() {
  const brut = process.env.FIREBASE_SERVICE_ACCOUNT
  if (brut) return JSON.parse(brut)
  const b64 = process.env.FIREBASE_SERVICE_ACCOUNT_BASE64
  if (!b64) throw new Error('Variable FIREBASE_SERVICE_ACCOUNT manquante')
  return JSON.parse(Buffer.from(b64, 'base64').toString('utf8'))
}

const app = getApps()[0] || initializeApp({ credential: cert(credentials()) })
export const db = getFirestore(app)
export const auth = getAuth(app)
export const messaging = getMessaging(app)
export { FieldValue }

// Vérifie le jeton d'identité (utilisateur anonyme Firebase) envoyé par l'application
export async function utilisateur(req) {
  const h = req.headers.authorization || ''
  const token = h.startsWith('Bearer ') ? h.slice(7) : null
  if (!token) return null
  try { return await auth.verifyIdToken(token) } catch { return null }
}

export function json(res, status, corps) {
  res.status(status).setHeader('Content-Type', 'application/json; charset=utf-8')
  res.setHeader('Cache-Control', 'no-store')
  res.send(JSON.stringify(corps))
}
