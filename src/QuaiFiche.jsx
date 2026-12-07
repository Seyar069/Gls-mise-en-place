// Fiche d'un quai : saisie de la mise en place, envoi, libération
import { useEffect, useMemo, useRef, useState } from 'react'
import store from '../data/index.js'
import { TYPES, COULEURS } from '../lib/constantes.js'
import { dateHeure, dateHeureExacte, normaliserImmat } from '../lib/format.js'
import { prefs } from '../lib/prefs.js'
import { Bouton, Modale, Champ, classeSaisie } from './ui.jsx'

const AUTRE = '__autre__'
const COMMENTAIRES_RAPIDES = ['À décharger en priorité', 'Caisse pleine', 'Attente chauffeur']

function depuisQuai(q) {
  return { type: q?.type || null, transporteur: q?.transporteur || '', numeroCaisse: q?.numeroCaisse || '',
    immatriculation: q?.immatriculation || '', commentaire: q?.commentaire || '' }
}

export default function QuaiFiche({ quai, transporteurs, lectureSeule, admin, onFermer, onMessage }) {
  const [f, setF] = useState(() => depuisQuai(quai))
  const [autre, setAutre] = useState(() => Boolean(quai?.transporteur && !transporteurs.includes(quai.transporteur)))
  const [initiales, setInitiales] = useState(() => prefs.get('initiales', ''))
  const [erreurs, setErreurs] = useState({})
  const [confirmLiberer, setConfirmLiberer] = useState(false)
  const [historique, setHistorique] = useState([])
  const versionOuverte = useRef(quai?.derniereAction?.id)
  const [modifDistante, setModifDistante] = useState(null)

  useEffect(() => quai ? store.ecouterHistorique({ quai: quai.numero, max: 6 }, setHistorique) : undefined, [quai?.numero])

  // Quelqu'un d'autre a modifié ce quai pendant la saisie
  useEffect(() => {
    const id = quai?.derniereAction?.id
    if (id && id !== versionOuverte.current && !quai._enAttente) setModifDistante(quai)
  }, [quai?.derniereAction?.id])

  const maj = (k, v) => { setF((p) => ({ ...p, [k]: v })); setErreurs((e) => ({ ...e, [k]: null })) }
  const listeTransp = useMemo(() => transporteurs, [transporteurs])
  if (!quai) return null

  function valider() {
    const e = {}
    if (!f.type) e.type = "Choisissez le type d'unité."
    if (!f.transporteur.trim()) e.transporteur = 'Choisissez ou saisissez le transporteur.'
    if ((f.type === 'caisse' || f.type === 'prechargee') && !f.numeroCaisse.trim()) e.numeroCaisse = 'Le numéro de caisse est obligatoire pour une caisse mobile.'
    if (f.type === 'semi' && !f.immatriculation.trim()) e.immatriculation = "L'immatriculation est obligatoire pour une semi-remorque."
    if (!initiales.trim()) e.initiales = 'Indiquez votre nom ou vos initiales.'
    setErreurs(e)
    return Object.keys(e).length === 0
  }

  function envoyer(sansNotif) {
    if (!valider()) return
    prefs.set('initiales', initiales.trim())
    const fn = sansNotif ? store.enregistrerSansNotifier : store.envoyerMiseEnPlace
    const { eventId, commit } = fn(quai, f, initiales.trim())
    versionOuverte.current = eventId
    commit.catch((e) => onMessage?.(`Échec de l'enregistrement du quai ${quai.numero} : ${e.message}`, 'erreur'))
    onMessage?.(sansNotif ? `Quai ${quai.numero} enregistré.` : `Mise en place du quai ${quai.numero} envoyée.`
      + (navigator.onLine ? '' : ' (sera synchronisée au retour du réseau)'), 'succes')
    onFermer()
  }

  function liberer() {
    if (!initiales.trim()) { setErreurs({ initiales: 'Indiquez votre nom ou vos initiales.' }); setConfirmLiberer(false); return }
    prefs.set('initiales', initiales.trim())
    const { commit } = store.libererQuai(quai, initiales.trim())
    commit.catch((e) => onMessage?.(`Échec de la libération : ${e.message}`, 'erreur'))
    onMessage?.(`Quai ${quai.numero} libéré.`, 'succes')
    onFermer()
  }

  const cle = quai.type || 'libre'
  const valeurSelect = autre ? AUTRE : (f.transporteur || '')

  const pied = lectureSeule ? (
    <p className="text-center font-semibold text-slate-600">🔒 Modifications réservées à l'administrateur.</p>
  ) : confirmLiberer ? (
    <>
      <p className="text-center text-lg font-bold">Libérer le quai {quai.numero} ?</p>
      <div className="grid grid-cols-2 gap-3">
        <Bouton grand variante="contour" onClick={() => setConfirmLiberer(false)}>Annuler</Bouton>
        <Bouton grand variante="succes" onClick={liberer}>Oui, libérer</Bouton>
      </div>
    </>
  ) : (
    <>
      <Bouton grand onClick={() => envoyer(false)}>📤 Envoyer la mise en place</Bouton>
      <div className={`grid gap-3 ${admin ? 'grid-cols-2' : 'grid-cols-1'}`}>
        <Bouton grand variante="succes" onClick={() => setConfirmLiberer(true)} disabled={!quai.type}>✅ Libérer le quai</Bouton>
        {admin && <Bouton grand variante="contour" onClick={() => envoyer(true)}>Enregistrer sans notifier</Bouton>}
      </div>
    </>
  )

  return (
    <Modale ouvert onFermer={onFermer} large pied={pied} titre={
      <span className="flex items-center gap-3">
        <span className={`${COULEURS[cle].pastille} text-white rounded-xl px-3 py-1 text-3xl font-black`}>{quai.numero}</span>
        <span>Quai {quai.numero}<span className="block text-sm font-semibold text-slate-500">{quai.type ? TYPES[quai.type].statut : 'Libre'}</span></span>
      </span>
    }>
      {modifDistante && (
        <div className="mb-4 rounded-xl bg-amber-100 border-2 border-amber-400 p-3">
          <p className="font-bold">Ce quai vient d'être modifié par {modifDistante.auteur || 'un autre utilisateur'}.</p>
          <Bouton className="mt-2" variante="jaune" onClick={() => { setF(depuisQuai(modifDistante)); versionOuverte.current = modifDistante.derniereAction?.id; setModifDistante(null) }}>
            Afficher les nouvelles valeurs
          </Bouton>
        </div>
      )}

      <fieldset disabled={lectureSeule}>
        <Champ libelle="Type d'unité" requis>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
            {Object.entries(TYPES).map(([k, t]) => {
              const actif = f.type === k
              return (
                <button key={k} type="button" onClick={() => maj('type', k)} aria-pressed={actif}
                  className={`min-h-16 rounded-2xl border-[3px] px-3 font-extrabold text-lg flex items-center gap-3 ${actif ? `${COULEURS[k].pastille} text-white border-transparent shadow-md` : 'bg-white border-slate-300'}`}>
                  <span className={`h-5 w-5 shrink-0 rounded-full border-2 ${actif ? 'bg-white border-white' : `${COULEURS[k].pastille} border-transparent`}`} />
                  {t.libelle}
                </button>
              )
            })}
          </div>
          {erreurs.type && <Erreur>{erreurs.type}</Erreur>}
        </Champ>

        <Champ libelle="Transporteur" requis>
          <select className={classeSaisie} value={valeurSelect}
            onChange={(e) => { if (e.target.value === AUTRE) { setAutre(true); maj('transporteur', '') } else { setAutre(false); maj('transporteur', e.target.value) } }}>
            <option value="">— Choisir —</option>
            {listeTransp.map((t) => <option key={t} value={t}>{t}</option>)}
            <option value={AUTRE}>Autre…</option>
          </select>
          {autre && <input className={`${classeSaisie} mt-2`} placeholder="Nom du transporteur" value={f.transporteur} autoFocus
            onChange={(e) => maj('transporteur', e.target.value.toUpperCase())} maxLength={40} />}
          {erreurs.transporteur && <Erreur>{erreurs.transporteur}</Erreur>}
        </Champ>

        {(f.type === 'semi') && (
          <Champ libelle="Immatriculation du semi-remorque" requis>
            <input className={`${classeSaisie} font-mono uppercase`} placeholder="AB-123-CD" value={f.immatriculation}
              autoCapitalize="characters" autoComplete="off" onChange={(e) => maj('immatriculation', normaliserImmat(e.target.value))} />
            {erreurs.immatriculation && <Erreur>{erreurs.immatriculation}</Erreur>}
          </Champ>
        )}

        <Champ libelle="Numéro de caisse" requis={f.type === 'caisse' || f.type === 'prechargee'}
          aide={f.type === 'semi' ? 'Facultatif pour une semi-remorque.' : null}>
          <input className={classeSaisie} placeholder="12347" value={f.numeroCaisse} inputMode="text" autoComplete="off"
            onChange={(e) => maj('numeroCaisse', e.target.value.toUpperCase().slice(0, 30))} />
          {erreurs.numeroCaisse && <Erreur>{erreurs.numeroCaisse}</Erreur>}
        </Champ>

        {f.type && f.type !== 'semi' && (
          <Champ libelle="Immatriculation" aide="Facultatif pour une caisse mobile.">
            <input className={`${classeSaisie} font-mono uppercase`} placeholder="AB-123-CD" value={f.immatriculation}
              autoCapitalize="characters" autoComplete="off" onChange={(e) => maj('immatriculation', normaliserImmat(e.target.value))} />
          </Champ>
        )}

        <Champ libelle="Commentaire (facultatif)">
          <div className="flex flex-wrap gap-2 mb-2">
            {COMMENTAIRES_RAPIDES.map((c) => (
              <button key={c} type="button" onClick={() => maj('commentaire', f.commentaire === c ? '' : c)}
                className={`min-h-11 rounded-full px-3 text-sm font-semibold border-2 ${f.commentaire === c ? 'bg-ardoise text-white border-ardoise' : 'bg-white border-slate-300'}`}>{c}</button>
            ))}
          </div>
          <textarea className={`${classeSaisie} py-3 min-h-20`} rows={2} maxLength={200} value={f.commentaire}
            onChange={(e) => maj('commentaire', e.target.value)} placeholder="Ex. : attente chauffeur" />
        </Champ>

        <Champ libelle="Votre nom ou initiales" requis>
          <input className={`${classeSaisie} uppercase`} value={initiales} maxLength={30} placeholder="JD" autoComplete="off"
            onChange={(e) => { setInitiales(e.target.value.toUpperCase()); setErreurs((x) => ({ ...x, initiales: null })) }} />
          {erreurs.initiales && <Erreur>{erreurs.initiales}</Erreur>}
        </Champ>
      </fieldset>

      <div className="rounded-xl bg-slate-100 p-3 text-sm">
        <div className="font-bold mb-1">Dernière modification</div>
        <div>{quai.majLe ? `${dateHeure(quai.majLe)}${quai.auteur ? ` par ${quai.auteur}` : ''}` : '—'}</div>
        {historique.length > 0 && (
          <ul className="mt-2 space-y-1 border-t border-slate-300 pt-2">
            {historique.map((h) => (
              <li key={h.id} className="text-slate-600"><b>{h.action}</b> · {h.champ} : {h.nouvelleValeur || '—'} · {h.auteur} · {dateHeureExacte(h.le)}</li>
            ))}
          </ul>
        )}
      </div>
    </Modale>
  )
}

function Erreur({ children }) {
  return <span className="block mt-1.5 rounded-lg bg-red-50 text-red-700 font-semibold px-3 py-2">{children}</span>
}
