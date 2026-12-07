// npm run seed — initialise Firestore (20 quais vides + transporteurs) depuis votre poste.
// Nécessite FIREBASE_SERVICE_ACCOUNT_BASE64 dans l'environnement (ou dans .env.local).
import fs from 'node:fs'
if (fs.existsSync('.env.local')) {
  for (const l of fs.readFileSync('.env.local', 'utf8').split('\n')) {
    const m = l.match(/^([A-Z0-9_]+)=(.*)$/); if (m && !process.env[m[1]]) process.env[m[1]] = m[2]
  }
}
const { db, FieldValue } = await import('../api/_lib/firebase-admin.js')
const { initialiser } = await import('../api/_lib/seed.js')
console.log(await initialiser(db, FieldValue))
process.exit(0)
