// Écran d'accueil (première ouverture) : présentation, initiales, notifications
import { useState } from 'react'
import { prefs, plateforme } from '../lib/prefs.js'
import { Bouton, Champ, classeSaisie } from './ui.jsx'
import { AideIphone } from './Notifications.jsx'

export default function Accueil({ onTerminer, onActiverNotifs, notifsActives }) {
  const [initiales, setInitiales] = useState(prefs.get('initiales', ''))
  const [chargement, setChargement] = useState(false)
  const [msg, setMsg] = useState(null)
  const p = plateforme()

  async function activer() {
    setChargement(true); setMsg(null)
    try { await onActiverNotifs(); setMsg({ ok: true, t: 'Notifications activées ✔' }) }
    catch (e) { setMsg({ ok: false, t: e.message }) }
    finally { setChargement(false) }
  }
  function terminer() {
    if (initiales.trim()) prefs.set('initiales', initiales.trim().toUpperCase())
    prefs.set('accueilVu', true)
    onTerminer()
  }

  return (
    <div className="fixed inset-0 z-[70] bg-gls text-white overflow-y-auto pt-safe pb-safe">
      <div className="max-w-md mx-auto px-5 py-8 flex flex-col min-h-full">
        <img src="/logo-gls-small.jpg" alt="Logo GLS" className="h-24 w-auto self-center rounded-xl shadow-lg" />
        <h1 className="mt-6 text-4xl font-black text-center">GLS Mise en Place</h1>
        <p className="text-center mt-2 text-white/85">Mise en place des semi-remorques et caisses mobiles sur les quais, en temps réel.</p>
        <p className="text-center mt-3"><span className="inline-block rounded-full bg-white/15 px-4 py-1.5 font-semibold">Créé par <span className="text-gls-jaune">Mehrez</span></span></p>

        <div className="mt-8 rounded-3xl bg-white text-ardoise p-5 space-y-4">
          <Champ libelle="Votre nom ou vos initiales" aide="Affiché sur les quais que vous modifiez.">
            <input className={`${classeSaisie} uppercase`} value={initiales} maxLength={30} placeholder="JD"
              onChange={(e) => setInitiales(e.target.value.toUpperCase())} />
          </Champ>
          <div>
            <div className="font-bold mb-2">Notifications</div>
            {p.ios && !p.standalone ? <AideIphone /> : notifsActives ? (
              <p className="rounded-xl bg-emerald-100 text-emerald-800 font-semibold p-3">Notifications activées ✔</p>
            ) : (
              <Bouton grand variante="jaune" onClick={activer} disabled={chargement}>🔔 {chargement ? 'Activation…' : 'Activer les notifications'}</Bouton>
            )}
            {msg && <p className={`mt-2 text-sm font-semibold ${msg.ok ? 'text-emerald-700' : 'text-red-700'}`}>{msg.t}</p>}
            <p className="text-sm text-slate-500 mt-2">Facultatif : sans notifications, l'écran se met quand même à jour en temps réel.</p>
          </div>
        </div>
        <Bouton grand variante="contour" className="mt-6 !border-white" onClick={terminer}>Commencer</Bouton>
        <p className="text-center text-sm text-white/70 mt-auto pt-8">GLS Mise en Place — Créé par Mehrez</p>
      </div>
    </div>
  )
}
