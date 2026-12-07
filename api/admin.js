// POST /api/admin — connexion / déconnexion administrateur, changement du code PIN
// Le statut admin est porté par un « custom claim » Firebase vérifié par les règles de sécurité.
// GLS Mise en Place — Créé par Mehrez
import crypto from 'node:crypto'
import { db, auth, utilisateur, json } from './_lib/firebase-admin.js'

const hacher = (pin, sel) => crypto.scryptSync(String(pin), sel, 32).toString('hex')
const secret = db.collection('secrets').doc('admin')
const MAX_ECHECS = 10, FENETRE_MS = 15 * 60 * 1000

async function verifierPin(pin) {
  const s = await secret.get()
  if (s.exists && s.get('hash')) {
    const attendu = Buffer.from(s.get('hash'), 'hex')
    const recu = Buffer.from(hacher(pin, s.get('sel')), 'hex')
    return attendu.length === recu.length && crypto.timingSafeEqual(attendu, recu)
  }
  const pinEnv = process.env.ADMIN_PIN
  if (!pinEnv) return false
  const a = Buffer.from(String(pinEnv)), b = Buffer.from(String(pin))
  return a.length === b.length && crypto.timingSafeEqual(a, b)
}

export default async function handler(req, res) {
  if (req.method !== 'POST') return json(res, 405, { erreur: 'Méthode non autorisée' })
  const user = await utilisateur(req)
  if (!user) return json(res, 401, { erreur: 'Non authentifié' })
  const { action, pin, nouveau } = req.body || {}

  if (action === 'login') {
    // Limitation globale des tentatives (anti force brute)
    const tentatives = db.collection('secrets').doc('tentatives')
    const t = (await tentatives.get()).data() || { echecs: 0, depuis: 0 }
    const fenetreActive = Date.now() - (t.depuis || 0) < FENETRE_MS
    if (fenetreActive && t.echecs >= MAX_ECHECS) return json(res, 429, { erreur: 'Trop de tentatives' })
    if (!(await verifierPin(String(pin || '').slice(0, 64)))) {
      await tentatives.set(fenetreActive ? { echecs: t.echecs + 1, depuis: t.depuis } : { echecs: 1, depuis: Date.now() })
      return json(res, 403, { erreur: 'Code PIN incorrect' })
    }
    await auth.setCustomUserClaims(user.uid, { admin: true })
    return json(res, 200, { ok: true })
  }

  if (action === 'logout') {
    await auth.setCustomUserClaims(user.uid, { admin: false })
    return json(res, 200, { ok: true })
  }

  if (action === 'changePin') {
    if (user.admin !== true) return json(res, 403, { erreur: 'Réservé aux administrateurs' })
    const n = String(nouveau || '')
    if (n.length < 4 || n.length > 64) return json(res, 400, { erreur: 'Code PIN invalide (4 caractères minimum)' })
    const sel = crypto.randomBytes(16).toString('hex')
    await secret.set({ hash: hacher(n, sel), sel, majLe: new Date(), par: user.uid })
    return json(res, 200, { ok: true })
  }

  return json(res, 400, { erreur: 'Action inconnue' })
}
