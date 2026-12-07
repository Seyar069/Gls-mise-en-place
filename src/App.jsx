// GLS Mise en Place — application principale — Créé par Mehrez
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import store from './data/index.js'
import { TRANSPORTEURS_PAR_DEFAUT, QUAIS_PAR_DEFAUT, TYPES } from './lib/constantes.js'
import { prefs } from './lib/prefs.js'
import { texteMiseEnPlace } from './lib/format.js'
import Entete from './components/Entete.jsx'
import PiedDePage from './components/PiedDePage.jsx'
import QuaiCarte from './components/QuaiCarte.jsx'
import QuaiFiche from './components/QuaiFiche.jsx'
import Filtres from './components/Filtres.jsx'
import Historique from './components/Historique.jsx'
import Parametres from './components/Parametres.jsx'
import Accueil from './components/Accueil.jsx'
import { BanniereNotifications, Toasts } from './components/Notifications.jsx'

const normaliser = (s) => String(s || '').toUpperCase().replace(/[\s-]/g, '')

function quaiDepuisUrl() {
  return new URLSearchParams(location.search).get('quai')
}

export default function App() {
  const [pret, setPret] = useState(false)
  const [admin, setAdmin] = useState(false)
  const [quais, setQuais] = useState([])
  const [config, setConfig] = useState(null)
  const [connexion, setConnexion] = useState({ enLigne: navigator.onLine, depuisCache: true, enAttente: false })
  const [vue, setVue] = useState('quais')
  const [quaiOuvert, setQuaiOuvert] = useState(quaiDepuisUrl())
  const [filtre, setFiltre] = useState('tous')
  const [transporteur, setTransporteur] = useState('')
  const [quaiChoisi, setQuaiChoisi] = useState('')
  const [recherche, setRecherche] = useState('')
  const [toasts, setToasts] = useState([])
  const [flashs, setFlashs] = useState({})
  const [notifsActives, setNotifsActives] = useState(() => prefs.get('notifActives', false) && 'Notification' in window && Notification.permission === 'granted')
  const [chargementNotif, setChargementNotif] = useState(false)
  const [accueil, setAccueil] = useState(() => !prefs.get('accueilVu', false))
  const premierChargement = useRef(true)
  const [erreurBase, setErreurBase] = useState(null)
  const [lent, setLent] = useState(false)
  useEffect(() => { const t = setTimeout(() => setLent(true), 12000); return () => clearTimeout(t) }, [])

  const message = useCallback((texte, genre = 'info', quaiId = null) => {
    const id = Math.random().toString(36).slice(2)
    setToasts((t) => [...t.slice(-2), { id, texte, genre, quaiId }])
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), genre === 'erreur' ? 7000 : 4000)
  }, [])

  // Démarrage + écouteurs temps réel
  useEffect(() => {
    let stopQ, stopC
    store.demarrer().then(({ admin }) => {
      setAdmin(admin); setPret(true)
      stopQ = store.ecouterQuais(({ quais, depuisCache, enAttente, changements, erreur }) => {
        if (erreur) { setErreurBase(erreur); return }
        if (!depuisCache) setErreurBase(null)
        setQuais(quais)
        setConnexion((c) => ({ ...c, depuisCache, enAttente }))
        if (!premierChargement.current && changements?.length) {
          const f = {}
          for (const q of changements) {
            f[q.id] = Date.now()
            const a = q.derniereAction
            if (a?.type === 'envoi') message(`Quai ${q.numero} : ${TYPES[q.type]?.libelle || ''} ${q.transporteur} — par ${a.par}`, 'info', q.id)
            else if (a?.type === 'liberation') message(`Quai ${q.numero} libéré par ${a.par}`, 'info', q.id)
          }
          setFlashs((x) => ({ ...x, ...f }))
          setTimeout(() => setFlashs((x) => { const y = { ...x }; for (const k in f) if (y[k] === f[k]) delete y[k]; return y }), 2600)
        }
        if (quais.length) premierChargement.current = false
      })
      stopC = store.ecouterConfig(setConfig)
      store.rafraichirAbonnement()
    }).catch((e) => { setErreurBase(`Connexion impossible : ${e.code || ''} ${e.message}`); setPret(true) })
    return () => { stopQ?.(); stopC?.() }
  }, [message])

  // État du réseau
  useEffect(() => {
    const maj = () => { setConnexion((c) => ({ ...c, enLigne: navigator.onLine })); if (navigator.onLine) store.viderFileNotifications() }
    window.addEventListener('online', maj); window.addEventListener('offline', maj)
    return () => { window.removeEventListener('online', maj); window.removeEventListener('offline', maj) }
  }, [])

  // Clic sur une notification => ouverture de la fiche du quai
  useEffect(() => {
    const f = (e) => {
      if (e.data?.type !== 'OPEN_URL') return
      const q = new URL(e.data.url, location.origin).searchParams.get('quai')
      if (q) { setVue('quais'); setQuaiOuvert(q) }
    }
    navigator.serviceWorker?.addEventListener('message', f)
    return () => navigator.serviceWorker?.removeEventListener('message', f)
  }, [])

  // Synchronise l'URL avec le quai ouvert (lien partageable vers un quai)
  useEffect(() => {
    const url = new URL(location.href)
    if (quaiOuvert) url.searchParams.set('quai', quaiOuvert); else url.searchParams.delete('quai')
    history.replaceState(null, '', url)
  }, [quaiOuvert])

  const transporteurs = config?.transporteurs || TRANSPORTEURS_PAR_DEFAUT
  const tousTransporteurs = useMemo(() => {
    const s = new Set(transporteurs)
    for (const q of quais) if (q.transporteur) s.add(q.transporteur)
    return [...s]
  }, [transporteurs, quais])

  const compteurs = useMemo(() => ({
    tous: quais.length,
    libres: quais.filter((q) => !q.type).length,
    semi: quais.filter((q) => q.type === 'semi').length,
    caisse: quais.filter((q) => q.type === 'caisse').length,
    prechargee: quais.filter((q) => q.type === 'prechargee').length,
  }), [quais])

  const quaisAffiches = useMemo(() => {
    const r = normaliser(recherche)
    return quais.filter((q) => {
      if (filtre === 'libres' && q.type) return false
      if (['semi', 'caisse', 'prechargee'].includes(filtre) && q.type !== filtre) return false
      if (quaiChoisi && String(q.numero) !== String(quaiChoisi)) return false
      if (transporteur && q.transporteur !== transporteur) return false
      if (!r) return true
      return String(q.numero) === r || String(q.numero).startsWith(r) ||
        normaliser(q.numeroCaisse).includes(r) || normaliser(q.immatriculation).includes(r) || normaliser(q.transporteur).includes(r)
    })
  }, [quais, filtre, transporteur, recherche, quaiChoisi])

  const activerNotifs = async () => {
    setChargementNotif(true)
    try { await store.activerNotifications(); setNotifsActives(true) } finally { setChargementNotif(false) }
  }
  const desactiverNotifs = async () => { await store.desactiverNotifications(); setNotifsActives(false) }

  const ouvrir = useCallback((id) => setQuaiOuvert(id), [])
  // Liste des quais du menu : toujours remplie, comme celle des transporteurs
  const listeQuais = useMemo(() => (quais.length ? quais.map((q) => q.numero) : QUAIS_PAR_DEFAUT), [quais])
  const choisirQuai = (n) => {
    setQuaiChoisi(n)
    if (n && quais.some((q) => String(q.numero) === String(n))) setQuaiOuvert(String(n))
  }
  const quaiCourant = quais.find((q) => q.id === String(quaiOuvert) || String(q.numero) === String(quaiOuvert))
  const lectureSeule = Boolean(config?.restrictionModif) && !admin

  // Partage de la liste au format SMS / WhatsApp
  async function partagerListe() {
    const texte = texteMiseEnPlace(quais)
    try {
      if (navigator.share) { await navigator.share({ title: 'Mise en place', text: texte }); return }
      await navigator.clipboard.writeText(texte); message('Liste copiée : collez-la dans votre message.', 'succes')
    } catch (e) {
      if (e?.name === 'AbortError') return
      try { await navigator.clipboard.writeText(texte); message('Liste copiée : collez-la dans votre message.', 'succes') }
      catch { message("Impossible de copier la liste sur cet appareil.", 'erreur') }
    }
  }

  return (
    <div className="min-h-dvh flex flex-col">
      <Entete connexion={connexion} admin={admin} modeDemo={store.mode === 'demo'} />

      <main className="flex-1 w-full max-w-6xl mx-auto px-4 pt-4 pb-28 space-y-4">
        {vue === 'quais' && (
          <>
            <BanniereNotifications actives={notifsActives} chargement={chargementNotif}
              onActiver={() => activerNotifs().then(() => message('Notifications activées.', 'succes')).catch((e) => message(e.message, 'erreur'))} />
            {lectureSeule && <p className="rounded-xl bg-amber-100 border border-amber-300 p-3 font-semibold">🔒 Consultation seule : l'administrateur a restreint les modifications.</p>}
            <Filtres listeQuais={listeQuais} quaiChoisi={quaiChoisi} setQuaiChoisi={choisirQuai} filtre={filtre} setFiltre={setFiltre} recherche={recherche} setRecherche={setRecherche}
              transporteur={transporteur} setTransporteur={setTransporteur} transporteurs={tousTransporteurs} compteurs={compteurs} />
            {erreurBase || (lent && quais.length === 0) ? (
              <div className="rounded-2xl bg-red-50 border-2 border-red-300 p-4 space-y-2">
                <p className="font-extrabold text-red-700 text-lg">Les quais ne peuvent pas être chargés.</p>
                {erreurBase && <p className="text-sm font-mono break-words bg-white rounded-lg p-2">{erreurBase}</p>}
                <p className="text-sm">Vérifiez dans la console Firebase :</p>
                <ul className="text-sm list-disc ml-5">
                  <li>Authentication → Mode de connexion → <b>Anonyme</b> activé</li>
                  <li>Firestore Database <b>créée</b> et <b>règles publiées</b></li>
                  <li>Authentication → Paramètres → Domaines autorisés : ce site ajouté</li>
                  <li>Vercel : variable <b>FIREBASE_SERVICE_ACCOUNT</b> renseignée</li>
                </ul>
              </div>
            ) : !pret || (quais.length === 0 && connexion.depuisCache) ? (
              <p className="text-center text-slate-500 py-16 text-lg">Chargement des quais…</p>
            ) : quaisAffiches.length === 0 ? (
              <p className="text-center text-slate-500 py-16 text-lg">Aucun quai ne correspond.</p>
            ) : (
              <>
              <button type="button" onClick={partagerListe}
                className="w-full min-h-14 rounded-2xl bg-ardoise text-white font-bold text-lg shadow-md active:opacity-90">
                📋 Partager la liste de mise en place
              </button>
              <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-3">
                {quaisAffiches.map((q) => <QuaiCarte key={q.id} quai={q} onOuvrir={ouvrir} flash={!!flashs[q.id]} />)}
              </div>
              </>
            )}
          </>
        )}
        {vue === 'historique' && <Historique quais={quais} transporteurs={tousTransporteurs} admin={admin} />}
        {vue === 'parametres' && (
          <Parametres notifsActives={notifsActives} onActiverNotifs={activerNotifs} onDesactiverNotifs={desactiverNotifs}
            admin={admin} setAdmin={setAdmin} config={config} quais={quais} onMessage={message} />
        )}
        <PiedDePage />
      </main>

      <nav className="fixed bottom-0 inset-x-0 z-40 bg-white border-t border-slate-200 shadow-[0_-4px_16px_rgba(0,0,0,.06)] pb-safe">
        <div className="max-w-6xl mx-auto grid grid-cols-3">
          {[['quais', '▦', 'Quais'], ['historique', '🕘', 'Historique'], ['parametres', '⚙', 'Paramètres']].map(([id, ico, lib]) => (
            <button key={id} type="button" onClick={() => setVue(id)}
              className={`min-h-16 flex flex-col items-center justify-center font-bold ${vue === id ? 'text-gls' : 'text-slate-500'}`}>
              <span className="text-2xl leading-none">{ico}</span><span className="text-sm">{lib}</span>
              {vue === id && <span className="mt-1 h-1 w-10 rounded-full bg-gls-jaune" />}
            </button>
          ))}
        </div>
      </nav>

      {quaiCourant && (
        <QuaiFiche key={quaiCourant.id} quai={quaiCourant} transporteurs={transporteurs} admin={admin}
          lectureSeule={lectureSeule} onFermer={() => setQuaiOuvert(null)} onMessage={message} />
      )}

      <Toasts toasts={toasts} onFermer={(t) => { setToasts((x) => x.filter((y) => y.id !== t.id)); if (t.quaiId) { setVue('quais'); setQuaiOuvert(t.quaiId) } }} />

      {accueil && <Accueil notifsActives={notifsActives} onActiverNotifs={activerNotifs} onTerminer={() => setAccueil(false)} />}
    </div>
  )
}
