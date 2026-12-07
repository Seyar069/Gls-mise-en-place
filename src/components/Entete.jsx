// En-tête : emplacement du logo GLS, nom de l'application, état de la connexion
export default function Entete({ connexion, admin, modeDemo }) {
  const { enLigne, depuisCache, enAttente } = connexion
  let etat = { txt: 'En ligne', cls: 'bg-emerald-400' }
  if (!enLigne) etat = { txt: 'Hors ligne', cls: 'bg-red-500' }
  else if (enAttente) etat = { txt: 'Synchronisation…', cls: 'bg-amber-400' }
  else if (depuisCache) etat = { txt: 'Connexion…', cls: 'bg-amber-400' }
  return (
    <header className="pt-safe bg-gls text-white sticky top-0 z-30 shadow-lg">
      <div className="max-w-6xl mx-auto flex items-center gap-3 px-4 py-2.5">
        <img src="/logo-gls-small.jpg" alt="Logo GLS" className="h-9 sm:h-11 w-auto rounded-md shrink-0" />
        <div className="flex-1 min-w-0">
          <div className="text-base sm:text-xl font-extrabold leading-tight">GLS Mise en Place</div>
          <div className="text-xs text-white/75 leading-tight">Créé par Mehrez</div>
        </div>
        {admin && <span className="rounded-full bg-gls-jaune text-gls-fonce text-xs font-extrabold px-2.5 py-1">ADMIN</span>}
        <span className="flex items-center gap-1.5 rounded-full bg-white/15 px-2.5 py-1.5 text-xs sm:text-sm font-semibold whitespace-nowrap" role="status">
          <span className={`h-2.5 w-2.5 rounded-full ${etat.cls} ${enLigne && !depuisCache ? 'animate-pulse' : ''}`} />{etat.txt}
        </span>
      </div>
      {modeDemo && (
        <div className="bg-gls-jaune text-gls-fonce text-center text-xs font-bold py-1 px-3">
          Mode démonstration — données partagées uniquement entre les onglets de ce navigateur
        </div>
      )}
      {!enLigne && (
        <div className="bg-red-600 text-white text-center text-sm font-semibold py-1.5 px-3">
          Hors ligne — affichage des dernières données connues. Vos modifications seront envoyées au retour du réseau.
        </div>
      )}
    </header>
  )
}
