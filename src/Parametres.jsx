// Paramètres de l'appareil + informations de l'application + administration
import { useState } from 'react'
import store from '../data/index.js'
import { prefs, plateforme } from '../lib/prefs.js'
import { APP_NAME, VERSION } from '../lib/constantes.js'
import { Bouton, Champ, Interrupteur, classeSaisie } from './ui.jsx'
import { AideIphone } from './Notifications.jsx'
import Admin from './Admin.jsx'

export default function Parametres({ notifsActives, onActiverNotifs, onDesactiverNotifs, admin, setAdmin, config, quais, onMessage }) {
  const [initiales, setInitiales] = useState(prefs.get('initiales', ''))
  const [exclureMoi, setExclureMoi] = useState(prefs.get('exclureMoi', true))
  const [pin, setPin] = useState('')
  const [chargement, setChargement] = useState(false)
  const p = plateforme()

  async function basculerNotifs(v) {
    setChargement(true)
    try { v ? await onActiverNotifs() : await onDesactiverNotifs(); onMessage(v ? 'Notifications activées.' : 'Notifications désactivées.', 'succes') }
    catch (e) { onMessage(e.message, 'erreur') }
    finally { setChargement(false) }
  }

  async function connexion() {
    setChargement(true)
    try { await store.connexionAdmin(pin); setAdmin(true); setPin(''); onMessage('Mode administrateur activé.', 'succes') }
    catch (e) { onMessage(e.status === 429 ? 'Trop de tentatives. Réessayez dans 15 minutes.' : 'Code PIN incorrect.', 'erreur') }
    finally { setChargement(false) }
  }

  return (
    <section className="space-y-4">
      <h2 className="text-2xl font-extrabold">Paramètres</h2>

      <Carte titre="Mon profil">
        <Champ libelle="Nom ou initiales">
          <input className={`${classeSaisie} uppercase`} value={initiales} maxLength={30}
            onChange={(e) => { const v = e.target.value.toUpperCase(); setInitiales(v); prefs.set('initiales', v.trim()) }} />
        </Champ>
      </Carte>

      <Carte titre="Notifications">
        {p.ios && !p.standalone && <div className="mb-3"><AideIphone /></div>}
        <Interrupteur actif={notifsActives} onChange={basculerNotifs} libelle={chargement ? 'Patientez…' : 'Recevoir les notifications'}
          aide="Mise en place envoyée et quai libéré, sur cet appareil." />
        <Interrupteur actif={exclureMoi} onChange={(v) => { setExclureMoi(v); prefs.set('exclureMoi', v) }}
          libelle="Ne pas me notifier de mes propres envois" aide="Cet appareil ne reçoit pas la notification des mises en place qu'il envoie." />
      </Carte>

      <Carte titre="Administration">
        {admin ? (
          <Admin config={config} quais={quais} onMessage={onMessage}
            onDeconnexion={async () => { await store.deconnexionAdmin(); setAdmin(false); onMessage('Mode administrateur désactivé.') }} />
        ) : (
          <div className="space-y-3">
            <Champ libelle="Code PIN administrateur">
              <input className={`${classeSaisie} tracking-[.5em] text-center text-2xl`} type="password" inputMode="numeric"
                autoComplete="off" value={pin} onChange={(e) => setPin(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && connexion()} />
            </Champ>
            <Bouton grand onClick={connexion} disabled={!pin || chargement}>Accéder au mode administrateur</Bouton>
            {store.mode === 'demo' && <p className="text-sm text-slate-500">Mode démonstration : code PIN 1234.</p>}
          </div>
        )}
      </Carte>

      <Carte titre="À propos">
        <div className="flex items-center gap-4">
          <img src="/icons/icon-192.png" alt="" className="h-16 w-16 rounded-2xl" />
          <div>
            <div className="font-extrabold text-lg">{APP_NAME}</div>
            <div className="text-gls font-bold">Créé par Mehrez</div>
            <div className="text-sm text-slate-500">Version {VERSION} · {store.mode === 'demo' ? 'Mode démonstration (local)' : 'Synchronisation cloud temps réel'}</div>
          </div>
        </div>
        <p className="text-sm text-slate-600 mt-3">Gestion en temps réel de la mise en place des semi-remorques et caisses mobiles sur les quais GLS.
          {!p.standalone && ' Astuce : ajoutez l\'application à l\'écran d\'accueil pour l\'ouvrir comme une application.'}</p>
        <Bouton className="mt-3" variante="discret" onClick={() => { prefs.set('accueilVu', false); location.reload() }}>Revoir l'écran d'accueil</Bouton>
      </Carte>
    </section>
  )
}

export function Carte({ titre, children }) {
  return (
    <div className="rounded-2xl bg-white p-4 shadow-sm border border-slate-200">
      <h3 className="text-lg font-extrabold mb-2">{titre}</h3>
      {children}
    </div>
  )
}
