// GLS Mise en Place — Créé par Mehrez
export const APP_NAME = 'GLS Mise en Place'
export const AUTEUR = 'Mehrez'
export const SIGNATURE = 'Créé par Mehrez'
export const VERSION = '1.0.0'

// Quai 30 présent deux fois dans la demande initiale : créé une seule fois.
export const QUAIS_PAR_DEFAUT = [25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 42, 43, 44, 45, 46, 47]

export const TRANSPORTEURS_PAR_DEFAUT = [
  'DAR', 'DLS', 'TROUILLET', 'GIBERTTRANS', 'TDS', 'TDS940', 'BMV',
  'JIMENEZ', 'JARDEL', 'SAM EXPRESS', 'LAROCHE', 'TIB', 'MRTI', 'SEA',
  'INTREX', 'PERBET', 'BRV',
]

// Types d'unité (pas de catégorie « véhicule »)
export const TYPES = {
  semi: { libelle: 'Semi-remorque', statut: 'Occupé par une semi-remorque', court: 'Semi' },
  caisse: { libelle: 'Caisse mobile', statut: 'Occupé par une caisse mobile', court: 'Caisse' },
  prechargee: { libelle: 'Caisse mobile préchargée', statut: 'Occupé par une caisse mobile préchargée', court: 'Préchargée' },
}

// Code couleur : vert libre, bleu semi, orange caisse, violet préchargée
export const COULEURS = {
  libre: { carte: 'bg-emerald-50 border-emerald-500', pastille: 'bg-emerald-600', texte: 'text-emerald-800', chip: 'bg-emerald-600' },
  semi: { carte: 'bg-sky-50 border-sky-600', pastille: 'bg-sky-600', texte: 'text-sky-900', chip: 'bg-sky-600' },
  caisse: { carte: 'bg-orange-50 border-orange-500', pastille: 'bg-orange-500', texte: 'text-orange-900', chip: 'bg-orange-500' },
  prechargee: { carte: 'bg-violet-50 border-violet-600', pastille: 'bg-violet-600', texte: 'text-violet-900', chip: 'bg-violet-600' },
}

export const QUAI_VIDE = {
  type: null, transporteur: '', numeroCaisse: '', immatriculation: '', commentaire: '',
}

export const CHAMPS_LIBELLES = {
  type: "Type d'unité",
  transporteur: 'Transporteur',
  numeroCaisse: 'Numéro de caisse',
  immatriculation: 'Immatriculation',
  commentaire: 'Commentaire',
}
