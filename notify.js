// POST /api/notify — envoie la notification push d'une mise en place / libération
// Le texte est construit côté serveur à partir de Firestore (le client ne peut pas envoyer un message arbitraire).
// GLS Mise en Place — Créé par Mehrez
import { db, messaging, utilisateur, json } from './_lib/firebase-admin.js'
import { messageEnvoi, messageLiberation } from '../src/lib/format.js'

const FUSEAU = process.env.FUSEAU_HORAIRE || 'Europe/Paris'
const ERREURS_TOKEN_INVALIDE = new Set([
  'messaging/registration-token-not-registered',
  'messaging/invalid-registration-token',
  'messaging/invalid-argument',
])

export default async function handler(req, res) {
  if (req.method !== 'POST') return json(res, 405, { erreur: 'Méthode non autorisée' })
  const user = await utilisateur(req)
  if (!user) return json(res, 401, { erreur: 'Non authentifié' })

  const { quaiId, eventId, exclureToken } = req.body || {}
  if (typeof quaiId !== 'string' || typeof eventId !== 'string' || quaiId.length > 10 || eventId.length > 60) {
    return json(res, 400, { erreur: 'Requête invalide' })
  }

  const quaiSnap = await db.collection('quais').doc(quaiId).get()
  const action = quaiSnap.exists ? quaiSnap.get('derniereAction') : null
  // L'écriture n'est pas encore arrivée (client hors ligne) : le client réessaiera
  if (!action || action.id !== eventId) {
    // Arrivée puis déjà remplacée par une action plus récente ? (trace dans l'historique)
    const trace = await db.collection('historique').where('eventId', '==', eventId).limit(1).get()
    return json(res, 200, { statut: trace.empty ? 'pas-encore' : 'remplace' })
  }
  if (action.type !== 'envoi' && action.type !== 'liberation') return json(res, 200, { statut: 'ignore' })

  // Anti-doublon : un seul envoi par action (transaction)
  const journal = db.collection('envois').doc(eventId)
  const dejaEnvoye = await db.runTransaction(async (t) => {
    const j = await t.get(journal)
    if (j.exists) return true
    t.set(journal, { quai: quaiId, uid: user.uid, le: new Date() })
    return false
  })
  if (dejaEnvoye) return json(res, 200, { statut: 'deja-envoye' })

  const quand = action.le?.toDate?.() || new Date()
  const a = { ...action, type: action.typeUnite }
  const titre = action.type === 'envoi' ? 'Mise en place envoyée' : 'Quai libéré'
  const corps = action.type === 'envoi' ? messageEnvoi(a, quand, FUSEAU) : messageLiberation(a, quand, FUSEAU)

  const appareils = await db.collection('appareils').where('actif', '==', true).get()
  const tokens = appareils.docs.map((d) => d.id).filter((t) => t && t !== exclureToken)
  let envoyes = 0, echecs = 0
  for (let i = 0; i < tokens.length; i += 500) {
    const lot = tokens.slice(i, i + 500)
    const r = await messaging.sendEachForMulticast({
      tokens: lot,
      notification: { title: titre, body: corps },
      data: { title: titre, body: corps, quai: String(action.quai), eventId, type: action.type },
      webpush: {
        headers: { Urgency: 'high', TTL: '3600' },
        fcmOptions: { link: `/?quai=${encodeURIComponent(action.quai)}` },
      },
    })
    envoyes += r.successCount; echecs += r.failureCount
    // Nettoyage des abonnements expirés
    const nettoyage = db.batch()
    r.responses.forEach((rep, k) => {
      if (!rep.success && ERREURS_TOKEN_INVALIDE.has(rep.error?.code)) nettoyage.delete(db.collection('appareils').doc(lot[k]))
    })
    await nettoyage.commit()
  }
  return json(res, 200, { statut: 'envoye', envoyes, echecs, titre, corps })
}
