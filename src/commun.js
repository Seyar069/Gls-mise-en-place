// Logique partagée entre le mode Firebase et le mode démonstration — Créé par Mehrez
import { CHAMPS_LIBELLES, TYPES } from '../lib/constantes.js'

export const CHAMPS = ['type', 'transporteur', 'numeroCaisse', 'immatriculation', 'commentaire']

export function nouvelId() {
  return (crypto.randomUUID ? crypto.randomUUID() : Date.now().toString(36) + Math.random().toString(36).slice(2))
}

function valeurLisible(champ, v) {
  if (champ === 'type') return v ? TYPES[v]?.libelle || v : 'Libre'
  return v || ''
}

export function resumeQuai(q) {
  if (!q?.type) return 'Libre'
  return [TYPES[q.type]?.libelle, q.transporteur, q.numeroCaisse && `Caisse n° ${q.numeroCaisse}`,
    q.immatriculation && `Immat. ${q.immatriculation}`].filter(Boolean).join(' · ')
}

export function nettoyer(d) {
  const s = (v, n) => String(v || '').trim().slice(0, n)
  return {
    type: TYPES[d.type] ? d.type : null,
    transporteur: s(d.transporteur, 40).toUpperCase(),
    numeroCaisse: s(d.numeroCaisse, 30),
    immatriculation: s(d.immatriculation, 20).toUpperCase(),
    commentaire: s(d.commentaire, 200),
  }
}

/**
 * Prépare une écriture : mise à jour du quai + entrées d'historique.
 * mode : 'envoi' (mise en place envoyée, notifie), 'modification' (admin, sans notif), 'liberation'
 * horodatage : valeur à utiliser pour les dates (serverTimestamp() ou Date.now())
 */
export function preparer({ avant, donnees, auteur, mode, horodatage }) {
  const apres = mode === 'liberation'
    ? { type: null, transporteur: '', numeroCaisse: '', immatriculation: '', commentaire: '' }
    : nettoyer(donnees)
  const eventId = nouvelId()
  const par = String(auteur || '').trim().slice(0, 30) || '?'
  const quai = String(avant.numero)

  const maj = {
    ...apres,
    auteur: par,
    majLe: horodatage,
    derniereAction: {
      id: eventId, type: mode, par, le: horodatage, quai,
      typeUnite: apres.type, transporteur: apres.transporteur,
      numeroCaisse: apres.numeroCaisse, immatriculation: apres.immatriculation,
    },
  }

  const base = { quai, quaiNum: Number(avant.numero), auteur: par, le: horodatage, eventId }
  const historiques = []
  if (mode === 'liberation') {
    historiques.push({ ...base, action: 'Libération', champ: 'Statut', ancienneValeur: resumeQuai(avant),
      nouvelleValeur: 'Libre', transporteur: avant.transporteur || '' })
  } else {
    for (const c of CHAMPS) {
      if ((avant[c] || '') !== (apres[c] || '')) {
        historiques.push({ ...base, action: 'Modification', champ: CHAMPS_LIBELLES[c],
          ancienneValeur: valeurLisible(c, avant[c]), nouvelleValeur: valeurLisible(c, apres[c]),
          transporteur: apres.transporteur || avant.transporteur || '' })
      }
    }
    if (mode === 'envoi') {
      historiques.push({ ...base, action: 'Mise en place envoyée', champ: 'Mise en place',
        ancienneValeur: resumeQuai(avant), nouvelleValeur: resumeQuai(apres), transporteur: apres.transporteur || '' })
    }
  }
  return { maj, historiques, eventId }
}
