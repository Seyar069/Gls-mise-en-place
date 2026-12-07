import { TYPES } from './constantes.js'

export function toDate(v) {
  if (!v) return null
  if (v instanceof Date) return v
  if (typeof v.toDate === 'function') return v.toDate()
  if (typeof v === 'number') return new Date(v)
  if (typeof v.seconds === 'number') return new Date(v.seconds * 1000)
  return null
}

// « 14 h 35 »
export function heure(v, timeZone) {
  const d = toDate(v)
  if (!d) return ''
  const p = new Intl.DateTimeFormat('fr-FR', { hour: '2-digit', minute: '2-digit', hour12: false, timeZone }).formatToParts(d)
  const h = p.find((x) => x.type === 'hour')?.value
  const m = p.find((x) => x.type === 'minute')?.value
  return `${h} h ${m}`
}

export function dateHeure(v) {
  const d = toDate(v)
  if (!d) return ''
  const today = new Date()
  const memeJour = d.toDateString() === today.toDateString()
  const jour = memeJour ? "Aujourd'hui" : d.toLocaleDateString('fr-FR', { day: '2-digit', month: '2-digit', year: '2-digit' })
  return `${jour} à ${heure(d)}`
}

export function dateHeureExacte(v) {
  const d = toDate(v)
  if (!d) return '—'
  return d.toLocaleString('fr-FR', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

export function libelleType(t) { return TYPES[t]?.libelle || '' }

export function statutQuai(q) { return q.type ? TYPES[q.type]?.statut : 'Libre' }

// Message de notification, identique côté serveur (api/_lib/messages.js)
export function messageEnvoi(a, quand, tz) {
  const parts = [`Quai ${a.quai}`, [libelleType(a.type), a.transporteur].filter(Boolean).join(' ')]
  if (a.numeroCaisse) parts.push(`Caisse n° ${a.numeroCaisse}`)
  if (a.type === 'semi' && a.immatriculation) parts.push(`Immatriculation ${a.immatriculation}`)
  parts.push(`par ${a.par} à ${heure(quand, tz)}.`)
  return parts.join(' — ')
}

export function messageLiberation(a, quand, tz) {
  return `Le quai ${a.quai} a été libéré par ${a.par} à ${heure(quand, tz)}.`
}

export function normaliserImmat(s) {
  return (s || '').toUpperCase().replace(/\s+/g, '-').replace(/[^A-Z0-9-]/g, '').slice(0, 20)
}

// Version compacte pour les cartes : « 14 h 35 » aujourd'hui, sinon « 06/12 14 h 35 »
export function dateCourte(v) {
  const d = toDate(v)
  if (!d) return ''
  if (d.toDateString() === new Date().toDateString()) return heure(d)
  return `${d.toLocaleDateString('fr-FR', { day: '2-digit', month: '2-digit' })} ${heure(d)}`
}

// Texte de la mise en place, au format du groupe de messages (« 26 INTREX », « 27 Caisse »…)
export function texteMiseEnPlace(quais) {
  const d = new Date()
  const lignes = quais.map((q) => {
    if (!q.type) return `${q.numero}  Libre`
    const unite = q.type === 'caisse' ? 'Caisse' : q.type === 'prechargee' ? 'Caisse préchargée' : ''
    const infos = [unite, q.transporteur, q.numeroCaisse, q.immatriculation, q.commentaire && `(${q.commentaire})`].filter(Boolean)
    return `${q.numero}  ${infos.join(' ') || 'Semi'}`
  })
  return [`Mise en place du ${d.toLocaleDateString('fr-FR')} à ${heure(d)}`, '', ...lignes].join('\n')
}
