// Bannière d'activation des notifications + instructions iPhone + messages éphémères
import { plateforme } from '../lib/prefs.js'
import { Bouton } from './ui.jsx'

export function AideIphone() {
  return (
    <div className="rounded-xl bg-white/90 text-ardoise p-3 text-sm leading-relaxed">
      <b>Sur iPhone / iPad :</b> les notifications ne fonctionnent que si l'application est installée.
      <ol className="list-decimal ml-5 mt-1">
        <li>Ouvrez ce lien dans <b>Safari</b>.</li>
        <li>Touchez <b>Partager</b> (carré avec flèche ↑).</li>
        <li>Choisissez <b>« Sur l'écran d'accueil »</b>, puis <b>Ajouter</b>.</li>
        <li>Ouvrez « GLS Mise en Place » depuis l'icône et touchez « Activer les notifications ».</li>
      </ol>
      <span className="block mt-1 text-slate-500">iOS 16.4 ou plus récent requis.</span>
    </div>
  )
}

export function BanniereNotifications({ actives, onActiver, chargement }) {
  if (actives) return null
  const p = plateforme()
  const refusees = 'Notification' in window && Notification.permission === 'denied'
  return (
    <div className="rounded-2xl bg-gls-fonce text-white p-4 shadow-md space-y-3">
      <div className="font-extrabold text-lg leading-snug">🔔 Soyez prévenu de chaque mise en place</div>
      {refusees ? (
        <p className="text-sm text-white/85">Notifications bloquées : autorisez-les dans les réglages du navigateur pour ce site. L'écran reste à jour en temps réel.</p>
      ) : p.ios && !p.standalone ? <AideIphone /> : null}
      {!(p.ios && !p.standalone) && (
        <Bouton grand variante="jaune" onClick={onActiver} disabled={chargement}>{chargement ? 'Activation…' : 'Activer les notifications'}</Bouton>
      )}
    </div>
  )
}

export function Toasts({ toasts, onFermer }) {
  return (
    <div className="fixed z-[60] left-0 right-0 bottom-24 flex flex-col items-center gap-2 px-3 pointer-events-none">
      {toasts.map((t) => (
        <button key={t.id} type="button" onClick={() => onFermer(t)}
          className={`monte pointer-events-auto max-w-md w-full text-left rounded-2xl px-4 py-3 shadow-xl font-semibold text-white
            ${t.genre === 'erreur' ? 'bg-red-600' : t.genre === 'succes' ? 'bg-emerald-600' : 'bg-ardoise'}`}>
          {t.texte}{t.quaiId && <span className="block text-sm font-normal text-white/80">Toucher pour ouvrir le quai</span>}
        </button>
      ))}
    </div>
  )
}
