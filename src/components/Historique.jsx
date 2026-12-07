// Historique des modifications (filtrable par quai ou transporteur)
import { useEffect, useState } from 'react'
import store from '../data/index.js'
import { dateHeureExacte } from '../lib/format.js'
import { Bouton, classeSaisie } from './ui.jsx'

const COULEUR_ACTION = {
  'Mise en place envoyée': 'bg-gls text-white',
  'Libération': 'bg-emerald-600 text-white',
  'Modification': 'bg-slate-600 text-white',
}

export default function Historique({ quais, transporteurs, admin }) {
  const [quai, setQuai] = useState('')
  const [transporteur, setTransporteur] = useState('')
  const [max, setMax] = useState(admin ? 200 : 100)
  const [lignes, setLignes] = useState([])
  const [erreur, setErreur] = useState(null)

  useEffect(() => store.ecouterHistorique({ quai, transporteur: quai ? '' : transporteur, max }, (l, e) => { setLignes(l); setErreur(e || null) }),
    [quai, transporteur, max])

  return (
    <section className="space-y-3">
      <h2 className="text-2xl font-extrabold">Historique {admin ? 'complet' : 'récent'}</h2>
      <div className="grid grid-cols-2 gap-2">
        <select className={classeSaisie} value={quai} onChange={(e) => setQuai(e.target.value)} aria-label="Filtrer par quai">
          <option value="">Tous les quais</option>
          {quais.map((q) => <option key={q.id} value={q.numero}>Quai {q.numero}</option>)}
        </select>
        <select className={classeSaisie} value={transporteur} onChange={(e) => setTransporteur(e.target.value)} disabled={!!quai} aria-label="Filtrer par transporteur">
          <option value="">Tous transporteurs</option>
          {transporteurs.map((t) => <option key={t} value={t}>{t}</option>)}
        </select>
      </div>
      {erreur && <p className="rounded-xl bg-amber-100 p-3 text-sm">{erreur}</p>}
      {lignes.length === 0 && <p className="text-center text-slate-500 py-10">Aucune modification enregistrée.</p>}
      <ul className="space-y-2">
        {lignes.map((h) => (
          <li key={h.id} className="rounded-2xl bg-white p-3 shadow-sm border border-slate-200">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="rounded-lg bg-ardoise text-white font-black px-2.5 py-0.5 text-lg">Quai {h.quai}</span>
              <span className={`rounded-full px-2.5 py-0.5 text-sm font-bold ${COULEUR_ACTION[h.action] || 'bg-slate-200'}`}>{h.action}</span>
              <span className="ml-auto text-sm text-slate-500">{dateHeureExacte(h.le)}</span>
            </div>
            <div className="mt-1.5 text-sm">
              <span className="font-semibold">{h.champ}</span> :{' '}
              <span className="text-slate-500 line-through decoration-slate-400">{h.ancienneValeur || '—'}</span>{' → '}
              <span className="font-semibold">{h.nouvelleValeur || '—'}</span>
            </div>
            <div className="text-sm text-slate-500 mt-0.5">par <b className="text-ardoise">{h.auteur}</b>{h.transporteur && ` · ${h.transporteur}`}</div>
          </li>
        ))}
      </ul>
      {lignes.length >= max && <Bouton grand variante="contour" onClick={() => setMax((m) => m + 200)}>Charger plus</Bouton>}
    </section>
  )
}
