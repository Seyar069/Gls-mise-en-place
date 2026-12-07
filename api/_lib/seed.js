// Création des quais par défaut (vides) et de la configuration — idempotent
import { QUAIS_PAR_DEFAUT, TRANSPORTEURS_PAR_DEFAUT } from '../../src/lib/constantes.js'

export async function initialiser(db, FieldValue) {
  const existants = await db.collection('quais').limit(1).get()
  const config = await db.collection('config').doc('app').get()
  const batch = db.batch()
  let cree = 0
  // Les quais ne sont créés qu'au tout premier lancement (si l'admin supprime des quais, ils ne reviennent pas)
  if (existants.empty && !config.exists) {
    for (const n of QUAIS_PAR_DEFAUT) {
      batch.set(db.collection('quais').doc(String(n)), {
        numero: n, type: null, transporteur: '', numeroCaisse: '', immatriculation: '', commentaire: '',
        auteur: '', majLe: FieldValue.serverTimestamp(),
      })
      cree++
    }
  }
  if (!config.exists) batch.set(config.ref, { transporteurs: TRANSPORTEURS_PAR_DEFAUT, restrictionModif: false })
  await batch.commit()
  return { quaisCrees: cree, configCreee: !config.exists }
}
