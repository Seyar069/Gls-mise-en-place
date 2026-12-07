// Couche de données Firebase (Firestore temps réel + Auth anonyme + FCM) — Créé par Mehrez
import { initializeApp } from 'firebase/app'
import {
  initializeFirestore, persistentLocalCache, persistentMultipleTabManager,
  collection, doc, onSnapshot, query, orderBy, limit, where, writeBatch,
  serverTimestamp, setDoc, deleteDoc,
} from 'firebase/firestore'
import { getAuth, signInAnonymously, onAuthStateChanged } from 'firebase/auth'
import { getMessaging, getToken, deleteToken, isSupported } from 'firebase/messaging'
import { preparer, nouvelId } from './commun.js'
import { prefs, plateforme } from '../lib/prefs.js'
import { QUAI_VIDE } from '../lib/constantes.js'

import { firebaseConfig, vapidKey } from '../lib/firebase-config.js'
const app = initializeApp(firebaseConfig)

// Cache hors ligne persistant (IndexedDB), partagé entre onglets
const db = initializeFirestore(app, {
  localCache: persistentLocalCache({ tabManager: persistentMultipleTabManager() }),
})
const auth = getAuth(app)

export const mode = 'firebase'

// ---------- Démarrage / authentification anonyme (aucun compte à créer) ----------
let estAdmin = false
export function demarrer() {
  return new Promise((resolve, reject) => {
    const stop = onAuthStateChanged(auth, async (user) => {
      if (!user) { signInAnonymously(auth).catch(reject); return }
      stop()
      try {
        const t = await user.getIdTokenResult()
        estAdmin = t.claims.admin === true
      } catch { /* hors ligne : on garde l'état non-admin */ }
      resolve({ admin: estAdmin })
      viderFileNotifications()
    })
  })
}

async function appelApi(chemin, corps) {
  const token = await auth.currentUser?.getIdToken()
  const res = await fetch(chemin, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
    body: JSON.stringify(corps),
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw Object.assign(new Error(data.erreur || `Erreur ${res.status}`), { status: res.status, data })
  return data
}

const mesEvenements = new Set() // actions faites depuis cet appareil (pas de message « modifié par un autre »)

// ---------- Quais (écoute temps réel, un document par quai) ----------
export function ecouterQuais(cb) {
  const parId = new Map()
  let premier = true
  let initDemande = false
  const q = query(collection(db, 'quais'), orderBy('numero'))
  return onSnapshot(q, { includeMetadataChanges: true }, (snap) => {
    const changements = []
    for (const ch of snap.docChanges()) {
      if (ch.type === 'removed') { parId.delete(ch.doc.id); continue }
      const idAvant = parId.get(ch.doc.id)?.derniereAction?.id
      // On ne recrée l'objet que pour le quai modifié : les autres cartes ne sont pas re-rendues
      parId.set(ch.doc.id, { id: ch.doc.id, ...QUAI_VIDE, ...ch.doc.data({ serverTimestamps: 'estimate' }),
        _enAttente: ch.doc.metadata.hasPendingWrites })
      const q = parId.get(ch.doc.id), idAction = q.derniereAction?.id
      if (!premier && idAction && idAction !== idAvant && !mesEvenements.has(idAction) && !ch.doc.metadata.hasPendingWrites) changements.push(q)
    }
    premier = false
    // Base vide au premier lancement : création des quais par défaut (mode démonstration vide)
    if (snap.empty && !snap.metadata.fromCache && !initDemande) {
      initDemande = true
      fetch('/api/init', { method: 'POST' }).catch(() => {})
    }
    cb({
      quais: [...parId.values()].sort((a, b) => a.numero - b.numero),
      depuisCache: snap.metadata.fromCache,
      enAttente: snap.metadata.hasPendingWrites,
      changements,
    })
  }, (err) => cb({ erreur: err.message }))
}

export function ecouterConfig(cb) {
  return onSnapshot(doc(db, 'config', 'app'), (s) => cb(s.exists() ? s.data() : null), () => {})
}

// ---------- Écritures ----------
function ecrire(avant, donnees, auteur, modeAction) {
  const { maj, historiques, eventId } = preparer({ avant, donnees, auteur, mode: modeAction, horodatage: serverTimestamp() })
  mesEvenements.add(eventId)
  const batch = writeBatch(db)
  batch.update(doc(db, 'quais', avant.id), maj)
  for (const h of historiques) batch.set(doc(collection(db, 'historique')), h)
  // Pas d'attente bloquante : hors ligne, l'écriture est mise en file et envoyée au retour du réseau
  const commit = batch.commit()
  if (modeAction !== 'modification') {
    ajouterFileNotification({ quaiId: avant.id, eventId })
    commit.then(() => viderFileNotifications()).catch(() => {})
  }
  return { eventId, commit }
}

export const envoyerMiseEnPlace = (avant, d, auteur) => ecrire(avant, d, auteur, 'envoi')
export const enregistrerSansNotifier = (avant, d, auteur) => ecrire(avant, d, auteur, 'modification')
export const libererQuai = (avant, auteur) => ecrire(avant, {}, auteur, 'liberation')

// ---------- File d'envoi des notifications (survit à une coupure réseau) ----------
function ajouterFileNotification(item) {
  const file = prefs.get('fileNotif', [])
  file.push({ ...item, ajoute: Date.now() })
  prefs.set('fileNotif', file.slice(-20))
}

let vidageEnCours = false
export async function viderFileNotifications() {
  if (vidageEnCours || !navigator.onLine || !auth.currentUser) return
  vidageEnCours = true
  try {
    let file = prefs.get('fileNotif', [])
    const restant = []
    for (const item of file) {
      if (Date.now() - item.ajoute > 30 * 60 * 1000) continue // trop ancien : abandon
      try {
        const r = await appelApi('/api/notify', {
          quaiId: item.quaiId, eventId: item.eventId,
          exclureToken: prefs.get('exclureMoi', true) ? prefs.get('fcmToken', null) : null,
        })
        if (r.statut === 'pas-encore') restant.push(item)
      } catch (e) {
        if (!e.status || e.status >= 500) restant.push(item)
      }
    }
    // Conserver les éléments ajoutés pendant le vidage
    const actuel = prefs.get('fileNotif', [])
    const ids = new Set(file.map((f) => f.eventId))
    prefs.set('fileNotif', [...restant, ...actuel.filter((f) => !ids.has(f.eventId))])
  } finally { vidageEnCours = false }
}
window.addEventListener('online', () => viderFileNotifications())

// ---------- Historique ----------
export function ecouterHistorique({ quai, transporteur, max = 100 }, cb) {
  const filtres = []
  if (quai) filtres.push(where('quai', '==', String(quai)))
  else if (transporteur) filtres.push(where('transporteur', '==', transporteur))
  const q = query(collection(db, 'historique'), ...filtres, orderBy('le', 'desc'), limit(max))
  return onSnapshot(q, (s) => cb(s.docs.map((d) => ({ id: d.id, ...d.data({ serverTimestamps: 'estimate' }) }))),
    (e) => cb([], e.message))
}

// ---------- Notifications push (FCM) ----------
export async function activerNotifications() {
  const p = plateforme()
  if (!p.pushSupporte || !(await isSupported())) {
    throw new Error(p.ios && !p.standalone
      ? "Sur iPhone, ajoutez d'abord l'application à l'écran d'accueil (Partager → Sur l'écran d'accueil), puis ouvrez-la depuis l'icône."
      : 'Les notifications push ne sont pas prises en charge par ce navigateur.')
  }
  const perm = await Notification.requestPermission()
  if (perm !== 'granted') throw new Error('Notifications refusées. Vous pouvez les autoriser dans les réglages du navigateur.')
  const reg = await navigator.serviceWorker.ready
  const token = await getToken(getMessaging(app), { vapidKey, serviceWorkerRegistration: reg })
  const ancien = prefs.get('fcmToken', null)
  if (ancien && ancien !== token) deleteDoc(doc(db, 'appareils', ancien)).catch(() => {})
  await setDoc(doc(db, 'appareils', token), {
    token, actif: true, uid: auth.currentUser?.uid || null,
    plateforme: p.ios ? 'ios' : p.android ? 'android' : 'autre',
    nom: prefs.get('initiales', ''), majLe: serverTimestamp(),
  }, { merge: true })
  prefs.set('fcmToken', token)
  prefs.set('notifActives', true)
  return token
}

export async function desactiverNotifications() {
  const token = prefs.get('fcmToken', null)
  if (token) {
    await deleteDoc(doc(db, 'appareils', token)).catch(() => {})
    await deleteToken(getMessaging(app)).catch(() => {})
  }
  prefs.del('fcmToken')
  prefs.set('notifActives', false)
}

// Rafraîchit l'abonnement à chaque ouverture (le token peut changer)
export async function rafraichirAbonnement() {
  if (prefs.get('notifActives', false) && 'Notification' in window && Notification.permission === 'granted') {
    try { await activerNotifications() } catch { /* silencieux */ }
  }
}

// ---------- Administration ----------
export async function connexionAdmin(pin) {
  await appelApi('/api/admin', { action: 'login', pin })
  const t = await auth.currentUser.getIdTokenResult(true)
  estAdmin = t.claims.admin === true
  return estAdmin
}
export async function deconnexionAdmin() {
  await appelApi('/api/admin', { action: 'logout' }).catch(() => {})
  await auth.currentUser.getIdTokenResult(true)
  estAdmin = false
}
export const changerPin = (nouveau) => appelApi('/api/admin', { action: 'changePin', nouveau })
export const majConfig = (partiel) => setDoc(doc(db, 'config', 'app'), partiel, { merge: true })
export async function ajouterQuai(numero) {
  const id = String(numero)
  await setDoc(doc(db, 'quais', id), { numero: Number(numero), ...QUAI_VIDE, auteur: '', majLe: serverTimestamp() })
}
export const supprimerQuai = (id) => deleteDoc(doc(db, 'quais', id))
export { nouvelId }
