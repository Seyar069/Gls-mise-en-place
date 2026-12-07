// Composants d'interface de base — gros boutons utilisables avec des gants
import { useEffect } from 'react'

const VARIANTES = {
  principal: 'bg-gls text-white active:bg-gls-fonce shadow-md',
  succes: 'bg-emerald-600 text-white active:bg-emerald-700 shadow-md',
  danger: 'bg-red-600 text-white active:bg-red-700 shadow-md',
  jaune: 'bg-gls-jaune text-gls-fonce active:brightness-95 shadow-md',
  contour: 'bg-white text-ardoise border-2 border-slate-300 active:bg-slate-100',
  discret: 'bg-slate-200 text-ardoise active:bg-slate-300',
}

export function Bouton({ variante = 'principal', grand, className = '', children, ...props }) {
  return (
    <button
      type="button"
      className={`inline-flex items-center justify-center gap-2 rounded-2xl font-bold select-none transition
        disabled:opacity-40 disabled:pointer-events-none ${grand ? 'min-h-16 px-6 text-xl w-full' : 'min-h-12 px-4 text-base'}
        ${VARIANTES[variante]} ${className}`}
      {...props}
    >{children}</button>
  )
}

export function Modale({ ouvert, onFermer, titre, children, pied, large }) {
  useEffect(() => {
    if (!ouvert) return
    const f = (e) => e.key === 'Escape' && onFermer?.()
    document.addEventListener('keydown', f)
    document.body.style.overflow = 'hidden'
    return () => { document.removeEventListener('keydown', f); document.body.style.overflow = '' }
  }, [ouvert, onFermer])
  if (!ouvert) return null
  return (
    <div className="fixed inset-0 z-50 flex items-end sm:items-center justify-center bg-black/50" onClick={onFermer} role="dialog" aria-modal="true">
      <div className={`monte bg-white w-full ${large ? 'sm:max-w-2xl' : 'sm:max-w-lg'} max-h-[94dvh] flex flex-col rounded-t-3xl sm:rounded-3xl shadow-2xl`}
        onClick={(e) => e.stopPropagation()}>
        {titre && (
          <div className="flex items-center justify-between gap-3 px-5 pt-4 pb-3 border-b border-slate-200">
            <div className="text-xl font-extrabold">{titre}</div>
            {onFermer && <button type="button" onClick={onFermer} aria-label="Fermer"
              className="min-h-12 min-w-12 rounded-full bg-slate-100 text-2xl font-bold active:bg-slate-200">×</button>}
          </div>
        )}
        <div className="overflow-y-auto px-5 py-4 flex-1">{children}</div>
        {pied && <div className="px-5 pt-3 pb-5 pb-safe border-t border-slate-200 space-y-3">{pied}</div>}
      </div>
    </div>
  )
}

export function Interrupteur({ actif, onChange, libelle, aide }) {
  return (
    <button type="button" onClick={() => onChange(!actif)} className="w-full flex items-center justify-between gap-4 py-3 text-left min-h-14">
      <span><span className="block font-semibold text-lg">{libelle}</span>{aide && <span className="block text-sm text-slate-500">{aide}</span>}</span>
      <span className={`relative shrink-0 h-9 w-16 rounded-full transition ${actif ? 'bg-gls' : 'bg-slate-300'}`}>
        <span className={`absolute top-1 h-7 w-7 rounded-full bg-white shadow transition-all ${actif ? 'left-8' : 'left-1'}`} />
      </span>
    </button>
  )
}

export function Champ({ libelle, requis, aide, children }) {
  return (
    <label className="block mb-4">
      <span className="block text-base font-bold mb-1.5">{libelle}{requis && <span className="text-red-600"> *</span>}</span>
      {children}
      {aide && <span className="block text-sm text-slate-500 mt-1">{aide}</span>}
    </label>
  )
}

export const classeSaisie = 'w-full min-h-14 rounded-xl border-2 border-slate-300 bg-white px-4 text-lg focus:border-gls focus:outline-none focus:ring-4 focus:ring-gls/15'
