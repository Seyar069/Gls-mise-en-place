// POST /api/init — crée les quais par défaut si la base est vide (premier lancement)
import { db, FieldValue, json } from './_lib/firebase-admin.js'
import { initialiser } from './_lib/seed.js'

export default async function handler(req, res) {
  if (req.method !== 'POST') return json(res, 405, { erreur: 'Méthode non autorisée' })
  try { return json(res, 200, await initialiser(db, FieldValue)) }
  catch (e) { return json(res, 500, { erreur: e.message }) }
}
