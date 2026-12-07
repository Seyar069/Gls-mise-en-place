// Carte d'un quai — mémorisée : seul le quai modifié est redessiné
import { memo } from 'react'
import { COULEURS, TYPES } from '../lib/constantes.js'
import { dateCourte } from '../lib/format.js'

function QuaiCarte({ quai, onOuvrir, flash }) {
  const cle = quai.type || 'libre'
  const c = COULEURS[cle]
  return (
    <button type="button" onClick={() => onOuvrir(quai.id)}
      className={`${flash ? 'flash' : ''} relative text-left w-full rounded-2xl border-l-[10px] border-2 ${c.carte} p-3 shadow-sm active:scale-[.98] transition min-h-40 flex flex-col`}
      aria-label={`Quai ${quai.numero}`}>
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="text-xs font-bold uppercase tracking-wide text-slate-500">Quai</div>
          <div className="text-5xl font-black leading-none text-ardoise">{quai.numero}</div>
        </div>
        <span className={`${c.pastille} text-white text-xs font-extrabold rounded-full px-2.5 py-1 text-center`}>
          {quai.type ? 'OCCUPÉ' : 'LIBRE'}
        </span>
      </div>
      {quai.type ? (
        <div className={`mt-2 space-y-0.5 ${c.texte}`}>
          <div className="font-extrabold text-base leading-tight">{TYPES[quai.type].libelle}</div>
          {quai.transporteur && <div className="font-bold text-lg leading-tight text-ardoise">{quai.transporteur}</div>}
          {quai.numeroCaisse && <div className="text-sm text-ardoise">Caisse n° <b>{quai.numeroCaisse}</b></div>}
          {quai.immatriculation && <div className="text-sm text-ardoise">Immat. <b className="font-mono">{quai.immatriculation}</b></div>}
          {quai.commentaire && <div className="text-sm italic text-slate-600 line-clamp-2">« {quai.commentaire} »</div>}
        </div>
      ) : (
        <div className="mt-2 text-emerald-700 font-bold text-lg">Disponible</div>
      )}
      <div className="mt-auto pt-2 text-sm text-slate-500 flex justify-between gap-2 whitespace-nowrap">
        <span>{quai.majLe ? `🕘 ${dateCourte(quai.majLe)}` : ''}</span>
        <span className="font-semibold">{quai.auteur}{quai._enAttente && ' ⏳'}</span>
      </div>
    </button>
  )
}
export default memo(QuaiCarte)
