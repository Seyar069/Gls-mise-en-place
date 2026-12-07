// Panneau administrateur : restriction, transporteurs, quais, code PIN
import { useState } from 'react'
import store from '../data/index.js'
import { TRANSPORTEURS_PAR_DEFAUT } from '../lib/constantes.js'
import { prefs } from '../lib/prefs.js'
import { Bouton, Interrupteur, classeSaisie } from './ui.jsx'

export default function Admin({ config, quais, onMessage, onDeconnexion }) {
  const transporteurs = config?.transporteurs || TRANSPORTEURS_PAR_DEFAUT
  const [nouveauT, setNouveauT] = useState('')
  const [nouveauQ, setNouveauQ] = useState('')
  const [pin1, setPin1] = useState('')
  const [pin2, setPin2] = useState('')

  const exec = async (fn, ok) => { try { await fn(); ok && onMessage(ok, 'succes') } catch (e) { onMessage(e.message, 'erreur') } }

  function ajouterT() {
    const t = nouveauT.trim().toUpperCase()
    if (!t || transporteurs.includes(t)) return
    exec(() => store.majConfig({ transporteurs: [...transporteurs, t] }), `Transporteur ${t} ajouté.`); setNouveauT('')
  }
  function retirerT(t) {
    if (!confirm(`Retirer le transporteur ${t} de la liste ?`)) return
    exec(() => store.majConfig({ transporteurs: transporteurs.filter((x) => x !== t) }), `Transporteur ${t} retiré.`)
  }
  function ajouterQ() {
    const n = parseInt(nouveauQ, 10)
    if (!Number.isInteger(n) || n < 1 || n > 9999) return onMessage('Numéro de quai invalide.', 'erreur')
    if (quais.some((q) => q.numero === n)) return onMessage(`Le quai ${n} existe déjà.`, 'erreur')
    exec(() => store.ajouterQuai(n), `Quai ${n} ajouté.`); setNouveauQ('')
  }
  function retirerQ(q) {
    if (!confirm(`Supprimer définitivement le quai ${q.numero} ?`)) return
    exec(() => store.supprimerQuai(q.id), `Quai ${q.numero} supprimé.`)
  }
  function libererTout() {
    const occupes = quais.filter((q) => q.type)
    if (!occupes.length || !confirm(`Libérer les ${occupes.length} quais occupés ? (sans notification par quai)`)) return
    const par = prefs.get('initiales', 'ADMIN') || 'ADMIN'
    for (const q of occupes) store.enregistrerSansNotifier(q, { type: null }, par)
    onMessage('Tous les quais ont été libérés.', 'succes')
  }
  function changerPin() {
    if (pin1.length < 4) return onMessage('Le code PIN doit contenir au moins 4 caractères.', 'erreur')
    if (pin1 !== pin2) return onMessage('Les deux codes ne correspondent pas.', 'erreur')
    exec(() => store.changerPin(pin1), 'Code PIN modifié.'); setPin1(''); setPin2('')
  }

  return (
    <div className="space-y-5">
      <Interrupteur actif={!!config?.restrictionModif} libelle="Restreindre les modifications"
        aide="Activé : seuls les administrateurs peuvent modifier les quais. Les autres consultent uniquement."
        onChange={(v) => exec(() => store.majConfig({ restrictionModif: v }), v ? 'Modifications restreintes.' : 'Modifications ouvertes à tous.')} />

      <div>
        <h4 className="font-bold mb-2">Transporteurs ({transporteurs.length})</h4>
        <div className="flex flex-wrap gap-2 mb-2">
          {transporteurs.map((t) => (
            <span key={t} className="inline-flex items-center gap-1 rounded-full bg-slate-100 border border-slate-300 pl-3 font-semibold">
              {t}<button type="button" onClick={() => retirerT(t)} className="min-h-10 min-w-10 text-xl text-red-600" aria-label={`Retirer ${t}`}>×</button>
            </span>
          ))}
        </div>
        <div className="flex gap-2">
          <input className={classeSaisie} placeholder="Nouveau transporteur" value={nouveauT} onChange={(e) => setNouveauT(e.target.value.toUpperCase())}
            onKeyDown={(e) => e.key === 'Enter' && ajouterT()} maxLength={40} />
          <Bouton onClick={ajouterT} className="min-h-14 shrink-0">Ajouter</Bouton>
        </div>
      </div>

      <div>
        <h4 className="font-bold mb-2">Quais ({quais.length})</h4>
        <div className="flex flex-wrap gap-2 mb-2">
          {quais.map((q) => (
            <span key={q.id} className="inline-flex items-center gap-1 rounded-full bg-slate-100 border border-slate-300 pl-3 font-bold">
              {q.numero}<button type="button" onClick={() => retirerQ(q)} className="min-h-10 min-w-10 text-xl text-red-600" aria-label={`Supprimer le quai ${q.numero}`}>×</button>
            </span>
          ))}
        </div>
        <div className="flex gap-2">
          <input className={classeSaisie} placeholder="N° du quai" inputMode="numeric" value={nouveauQ}
            onChange={(e) => setNouveauQ(e.target.value.replace(/\D/g, ''))} onKeyDown={(e) => e.key === 'Enter' && ajouterQ()} />
          <Bouton onClick={ajouterQ} className="min-h-14 shrink-0">Ajouter</Bouton>
        </div>
        <Bouton className="mt-3 w-full" variante="contour" onClick={libererTout}>Libérer tous les quais</Bouton>
      </div>

      <div>
        <h4 className="font-bold mb-2">Changer le code PIN administrateur</h4>
        <div className="grid grid-cols-2 gap-2">
          <input className={classeSaisie} type="password" inputMode="numeric" placeholder="Nouveau" value={pin1} onChange={(e) => setPin1(e.target.value)} />
          <input className={classeSaisie} type="password" inputMode="numeric" placeholder="Confirmer" value={pin2} onChange={(e) => setPin2(e.target.value)} />
        </div>
        <Bouton className="mt-2 w-full" variante="discret" onClick={changerPin}>Enregistrer le nouveau code</Bouton>
      </div>

      <p className="text-sm text-slate-500">Modifier ou supprimer une affectation : ouvrez le quai depuis l'écran principal (bouton « Enregistrer sans notifier » ou « Libérer le quai »). L'historique complet est dans l'onglet Historique.</p>
      {store.mode === 'demo' && <Bouton className="w-full" variante="discret" onClick={() => confirm('Réinitialiser les données de démonstration ?') && store.reinitialiserDemo()}>Réinitialiser la démonstration</Bouton>}
      <Bouton grand variante="danger" onClick={onDeconnexion}>Quitter le mode administrateur</Bouton>
    </div>
  )
}
