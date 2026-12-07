// Barre de recherche + filtres rapides
import { COULEURS } from '../lib/constantes.js'
import { classeSaisie } from './ui.jsx'

export const FILTRES = [
  { id: 'tous', libelle: 'Tous', cle: null },
  { id: 'libres', libelle: 'Libres', cle: 'libre' },
  { id: 'semi', libelle: 'Semi-remorques', cle: 'semi' },
  { id: 'caisse', libelle: 'Caisses mobiles', cle: 'caisse' },
  { id: 'prechargee', libelle: 'Préchargées', cle: 'prechargee' },
]

export default function Filtres({ quais = [], onOuvrir, filtre, setFiltre, recherche, setRecherche, transporteur, setTransporteur, transporteurs, compteurs }) {
  return (
    <div className="space-y-3">
      <select value="" onChange={(e) => e.target.value && onOuvrir?.(e.target.value)} disabled={!quais.length}
        className={`${classeSaisie} font-bold text-xl bg-gls-clair border-gls`} aria-label="Choisir un quai">
        <option value="">{quais.length ? '▼ Choisir un quai…' : 'Quais en cours de chargement…'}</option>
        {quais.map((q) => (
          <option key={q.id} value={q.id}>
            Quai {q.numero} — {q.type ? `${q.type === 'semi' ? 'Semi-remorque' : q.type === 'caisse' ? 'Caisse mobile' : 'Caisse préchargée'}${q.transporteur ? ' ' + q.transporteur : ''}` : 'Libre'}
          </option>
        ))}
      </select>
      <div className="relative">
        <input type="search" value={recherche} onChange={(e) => setRecherche(e.target.value)} enterKeyHint="search"
          placeholder="Quai, caisse, immat., transporteur…"
          className={`${classeSaisie} pl-12`} aria-label="Rechercher" />
        <span className="absolute left-4 top-1/2 -translate-y-1/2 text-xl text-slate-400" aria-hidden>⌕</span>
      </div>
      <div className="flex gap-2 overflow-x-auto pb-1 -mx-4 px-4 no-scrollbar">
        {FILTRES.map((f) => {
          const actif = filtre === f.id
          return (
            <button key={f.id} type="button" onClick={() => setFiltre(f.id)}
              className={`shrink-0 min-h-12 rounded-full px-4 font-bold border-2 flex items-center gap-2 ${actif ? 'bg-ardoise text-white border-ardoise' : 'bg-white border-slate-300'}`}>
              {f.cle && <span className={`h-3 w-3 rounded-full ${COULEURS[f.cle].pastille}`} />}
              {f.libelle}<span className={`text-sm ${actif ? 'text-white/70' : 'text-slate-400'}`}>{compteurs[f.id]}</span>
            </button>
          )
        })}
      </div>
      <select value={transporteur} onChange={(e) => setTransporteur(e.target.value)} className={classeSaisie} aria-label="Filtrer par transporteur">
        <option value="">Tous les transporteurs</option>
        {transporteurs.map((t) => <option key={t} value={t}>{t}</option>)}
      </select>
    </div>
  )
}
