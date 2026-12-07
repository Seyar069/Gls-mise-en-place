// Mode démonstration (sans Firebase configuré) — Créé par Mehrez
// Les données sont partagées entre les onglets du MÊME navigateur (BroadcastChannel),
// pour essayer l'application. En production, configurez Firebase : les données sont
// alors dans le cloud et partagées entre tous les appareils.
import { preparer, nouvelId } from './commun.js'
import { QUAIS_PAR_DEFAUT, TRANSPORTEURS_PAR_DEFAUT, QUAI_VIDE } from '../lib/constantes.js'
import { messageEnvoi, messageLiberation } from '../lib/format.js'
import { prefs } from '../lib/prefs.js'

export const mode = 'demo'
const CLE = 'gls-mep-demo-v1'
const canal = 'BroadcastChannel' in window ? new BroadcastChannel('gls-mep-demo') : null
const monOnglet = nouvelId()

function initial() {
  const quais = {}
  for (const n of QUAIS_PAR_DEFAUT) quais[n] = { id: String(n), numero: n, ...QUAI_VIDE, auteur: '', majLe: Date.now() }
  return { quais, config: { transporteurs: TRANSPORTEURS_PAR_DEFAUT, restrictionModif: false }, historique: [], pin: '1234' }
}
let etat = (() => { try { return JSON.parse(localStorage.getItem(CLE)) || initial() } catch { return initial() } })()
const ecouteurs = new Set()
function sauver(evenement) {
  localStorage.setItem(CLE, JSON.stringify(etat))
  canal?.postMessage({ type: 'maj', evenement, onglet: monOnglet })
  diffuser(evenement, true)
}
function diffuser(evenement, local) { for (const f of ecouteurs) f(evenement, local) }
canal && (canal.onmessage = (e) => {
  try { etat = JSON.parse(localStorage.getItem(CLE)) || etat } catch {}
  diffuser(e.data.evenement, false)
  const ev = e.data.evenement
  if (ev?.notif && prefs.get('notifActives', false) && Notification.permission === 'granted') {
    navigator.serviceWorker?.ready.then((r) => r.showNotification(ev.notif.titre,
      { body: ev.notif.corps, icon: '/icons/icon-192.png', data: { url: '/?quai=' + ev.notif.quai } }))
  }
})

export async function demarrer() { return { admin: prefs.get('demoAdmin', false) } }

export function ecouterQuais(cb) {
  let precedents = new Map()
  const emettre = (ev, local) => {
    const quais = Object.values(etat.quais).sort((a, b) => a.numero - b.numero).map((q) => {
      const p = precedents.get(q.id)
      return p && JSON.stringify(p) === JSON.stringify(q) ? p : { ...q }
    })
    const changements = !local && ev?.quaiId ? quais.filter((q) => q.id === ev.quaiId) : []
    precedents = new Map(quais.map((q) => [q.id, q]))
    cb({ quais, depuisCache: false, enAttente: false, changements })
  }
  ecouteurs.add(emettre); emettre(null, true)
  return () => ecouteurs.delete(emettre)
}

export function ecouterConfig(cb) {
  const f = () => cb(etat.config); ecouteurs.add(f); f()
  return () => ecouteurs.delete(f)
}

function ecrire(avant, donnees, auteur, modeAction) {
  const now = Date.now()
  const { maj, historiques, eventId } = preparer({ avant, donnees, auteur, mode: modeAction, horodatage: now })
  etat.quais[avant.id] = { ...etat.quais[avant.id], ...maj }
  etat.historique = [...historiques.map((h) => ({ id: nouvelId(), ...h })).reverse(), ...etat.historique].slice(0, 2000)
  let notif = null
  const a = { ...maj.derniereAction, type: maj.derniereAction.typeUnite }
  if (modeAction === 'envoi') notif = { titre: 'Mise en place envoyée', corps: messageEnvoi(a, now), quai: a.quai }
  if (modeAction === 'liberation') notif = { titre: 'Quai libéré', corps: messageLiberation(a, now), quai: a.quai }
  sauver({ quaiId: avant.id, notif })
  // L'appareil émetteur reçoit aussi la notification si l'option « m'exclure » est désactivée
  if (notif && !prefs.get('exclureMoi', true) && prefs.get('notifActives', false) && Notification.permission === 'granted') {
    navigator.serviceWorker?.ready.then((r) => r.showNotification(notif.titre, { body: notif.corps, icon: '/icons/icon-192.png', data: { url: '/?quai=' + notif.quai } }))
  }
  return { eventId, commit: Promise.resolve() }
}
export const envoyerMiseEnPlace = (avant, d, auteur) => ecrire(avant, d, auteur, 'envoi')
export const enregistrerSansNotifier = (avant, d, auteur) => ecrire(avant, d, auteur, 'modification')
export const libererQuai = (avant, auteur) => ecrire(avant, {}, auteur, 'liberation')
export function viderFileNotifications() {}

export function ecouterHistorique({ quai, transporteur, max = 100 }, cb) {
  const f = () => cb(etat.historique.filter((h) => (!quai || h.quai === String(quai)) &&
    (!transporteur || h.transporteur === transporteur)).slice(0, max))
  ecouteurs.add(f); f()
  return () => ecouteurs.delete(f)
}

export async function activerNotifications() {
  if (!('Notification' in window)) throw new Error('Notifications non prises en charge par ce navigateur.')
  const p = await Notification.requestPermission()
  if (p !== 'granted') throw new Error('Notifications refusées.')
  prefs.set('notifActives', true)
}
export async function desactiverNotifications() { prefs.set('notifActives', false) }
export async function rafraichirAbonnement() {}

export async function connexionAdmin(pin) {
  if (String(pin) !== String(etat.pin)) throw new Error('Code PIN incorrect.')
  prefs.set('demoAdmin', true); return true
}
export async function deconnexionAdmin() { prefs.set('demoAdmin', false) }
export async function changerPin(nouveau) { etat.pin = String(nouveau); sauver(null) }
export async function majConfig(partiel) { etat.config = { ...etat.config, ...partiel }; sauver(null) }
export async function ajouterQuai(numero) {
  etat.quais[numero] = { id: String(numero), numero: Number(numero), ...QUAI_VIDE, auteur: '', majLe: Date.now() }; sauver(null)
}
export async function supprimerQuai(id) { delete etat.quais[id]; sauver(null) }
export function reinitialiserDemo() { etat = initial(); sauver(null) }
export { nouvelId }
