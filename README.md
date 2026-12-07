# GLS Mise en Place

Application web mobile (PWA) qui gère en temps réel la mise en place des semi-remorques et des caisses mobiles sur les quais GLS.

**Créé par Mehrez**

---

## 1. Architecture

```
 Téléphones / tablettes / PC (Android, iPhone, navigateur)
 ┌───────────────────────────────────────────────┐
 │  PWA React + Tailwind  (Vite)                 │
 │  • onSnapshot() Firestore = temps réel        │
 │  • cache hors ligne IndexedDB (Firestore)     │
 │  • service worker /sw.js : cache + push       │
 └──────────┬──────────────────────┬─────────────┘
            │ lectures/écritures   │ POST /api/notify, /api/admin, /api/init
            ▼                      ▼
 ┌────────────────────┐   ┌──────────────────────────────┐
 │ Cloud Firestore    │◄──│ Fonctions serverless Vercel  │
 │ quais / historique │   │ (firebase-admin)             │
 │ appareils / config │   │ • construit et envoie la     │
 │ (règles sécurité)  │   │   notification FCM           │
 └────────────────────┘   │ • vérifie le PIN admin       │
                          │ • crée les quais par défaut  │
 Firebase Auth anonyme    └──────────────┬───────────────┘
 (aucun compte à créer)                  ▼
                              Firebase Cloud Messaging ──► push vers tous les appareils abonnés
```

**Choix techniques**

| Besoin | Solution |
|---|---|
| Temps réel | `onSnapshot()` sur la collection `quais`. Il y a **un document par quai**. Seule la carte du quai modifié est redessinée (`React.memo` + mise à jour par `docChanges()`). |
| Hors ligne | `persistentLocalCache` de Firestore : les dernières données restent affichées et le bandeau « Hors ligne » apparaît. Les écritures sont mises en file puis resynchronisées automatiquement. |
| Notifications | Firebase Cloud Messaging (Web Push, clé VAPID). L’envoi passe par la fonction Vercel `/api/notify`, ce qui évite le forfait payant Blaze imposé par Cloud Functions. |
| Sécurité des notifications | Le client transmet seulement `quaiId` + `eventId`. Le serveur relit le quai dans Firestore et construit lui-même le texte, ce qui empêche l’envoi d’un message arbitraire. Un journal `envois` bloque les doublons. |
| Accès | Authentification anonyme Firebase, invisible pour l’utilisateur : le lien suffit. |
| Administration | Code PIN vérifié côté serveur (haché avec scrypt, 10 essais par 15 min). Le serveur pose ensuite un *custom claim* `admin`, que les règles Firestore vérifient. |
| Mode démonstration | Sans variables Firebase, l’application démarre en mode démo : 20 quais vides, données partagées entre les onglets du même navigateur et PIN `1234`. Utile pour essayer avant de configurer Firebase. |

### Arborescence

```
gls-mise-en-place/
├── index.html                  Métadonnées (author: Mehrez), liens manifest/icônes
├── package.json
├── vite.config.js
├── vercel.json                 En-têtes du service worker et du manifest
├── .env.example                Variables d'environnement à renseigner
├── firebase.json               Déploiement des règles et index (Firebase CLI)
├── firestore.rules             Règles de sécurité
├── firestore.indexes.json      Index composites de l'historique
├── public/
│   ├── manifest.webmanifest    Manifest PWA (name, author: Mehrez…)
│   ├── sw.js                   Service worker : cache, push, clic sur notification
│   ├── logo-gls.jpg / logo-gls-small.jpg
│   └── icons/                  Icônes 192/512/maskable/apple-touch/favicon
├── api/                        Fonctions serverless Vercel
│   ├── notify.js               POST : envoie la notification push
│   ├── admin.js                POST : login / logout / changePin
│   ├── init.js                 POST : crée les quais par défaut au 1er lancement
│   └── _lib/
│       ├── firebase-admin.js   Initialisation firebase-admin
│       └── seed.js             Quais et transporteurs par défaut
├── scripts/seed.js             npm run seed : initialisation depuis votre poste
└── src/
    ├── main.jsx                Point d'entrée et enregistrement du service worker
    ├── App.jsx                 Écran principal, navigation, écouteurs temps réel
    ├── index.css               Thème Tailwind (couleurs GLS)
    ├── lib/
    │   ├── constantes.js       Quais, transporteurs, types d'unité, couleurs
    │   ├── format.js           Dates et textes des notifications (partagés avec le serveur)
    │   └── prefs.js            Préférences locales de l'appareil
    ├── data/
    │   ├── index.js            Choix Firebase ou démo
    │   ├── firebase.js         Firestore + Auth + FCM
    │   ├── demo.js             Mode démonstration
    │   └── commun.js           Calcul des modifications et de l'historique
    └── components/
        ├── Entete.jsx          Logo, nom, état En ligne / Hors ligne
        ├── PiedDePage.jsx      « GLS Mise en Place — Créé par Mehrez »
        ├── Accueil.jsx         Première ouverture : initiales et notifications
        ├── Filtres.jsx         Recherche et filtres rapides
        ├── QuaiCarte.jsx       Carte d'un quai
        ├── QuaiFiche.jsx       Saisie, envoi de la mise en place, libération
        ├── Historique.jsx      Historique filtrable
        ├── Parametres.jsx      Profil, notifications, admin, à propos
        ├── Admin.jsx           Panneau administrateur
        ├── Notifications.jsx   Bannière, aide iPhone, messages
        └── ui.jsx              Boutons, modale, interrupteur, champs
```

---

## 2. Schéma de la base de données (Cloud Firestore)

### `quais/{numero}` : un document par quai (ex. `quais/27`)
| Champ | Type | Description |
|---|---|---|
| `numero` | number | Numéro du quai |
| `type` | `null` \| `"semi"` \| `"caisse"` \| `"prechargee"` | `null` = **Libre** |
| `transporteur` | string | ex. `TDS` |
| `numeroCaisse` | string | ex. `12347` |
| `immatriculation` | string | ex. `AB-123-CD` |
| `commentaire` | string | facultatif (200 caractères max.) |
| `auteur` | string | nom ou initiales de la dernière personne |
| `majLe` | timestamp | date de dernière modification (horloge serveur) |
| `derniereAction` | map | `{ id, type: envoi\|modification\|liberation, par, le, quai, typeUnite, transporteur, numeroCaisse, immatriculation }` |

Statut affiché : `null` → Libre · `semi` → Occupé par une semi-remorque · `caisse` → Occupé par une caisse mobile · `prechargee` → Occupé par une caisse mobile préchargée.

### `historique/{auto}`
| Champ | Description |
|---|---|
| `quai`, `quaiNum` | numéro du quai (texte et nombre) |
| `action` | `Modification`, `Mise en place envoyée` ou `Libération` |
| `champ` | champ modifié (Type d'unité, Transporteur, Numéro de caisse…) |
| `ancienneValeur` / `nouvelleValeur` | valeurs avant et après |
| `auteur` | nom ou initiales |
| `le` | date et heure exactes (horloge serveur) |
| `transporteur` | pour le filtre par transporteur |
| `eventId` | identifiant de l'action |

### `appareils/{tokenFCM}` : abonnements push
`token`, `actif`, `uid`, `plateforme` (ios/android/autre), `nom`, `majLe`

### `config/app`
`transporteurs: string[]`, `restrictionModif: boolean`

### Collections réservées au serveur (inaccessibles aux clients)
- `secrets/admin` : `{ hash, sel }` du code PIN
- `secrets/tentatives` : limitation des essais de PIN
- `envois/{eventId}` : anti-doublon des notifications

---

## 3. Variables d'environnement

Voir `.env.example`.

| Variable | Où la trouver | Visibilité |
|---|---|---|
| `VITE_FIREBASE_API_KEY`, `VITE_FIREBASE_AUTH_DOMAIN`, `VITE_FIREBASE_PROJECT_ID`, `VITE_FIREBASE_STORAGE_BUCKET`, `VITE_FIREBASE_MESSAGING_SENDER_ID`, `VITE_FIREBASE_APP_ID` | Firebase → ⚙ Paramètres du projet → Général → Vos applications → Application Web | publique |
| `VITE_FIREBASE_VAPID_KEY` | Paramètres du projet → Cloud Messaging → Certificats Web Push → *Générer une paire de clés* | publique |
| `FIREBASE_SERVICE_ACCOUNT_BASE64` | Paramètres du projet → Comptes de service → *Générer une nouvelle clé privée*, puis `base64 -w0 fichier.json` (macOS : `base64 -i fichier.json`) | **secrète** |
| `ADMIN_PIN` | Code PIN administrateur initial (ex. `4821`) | **secrète** |
| `FUSEAU_HORAIRE` (facultatif) | Par défaut `Europe/Paris` | serveur |

---

## 4. Installation locale

```bash
npm install
cp .env.example .env.local   # facultatif : sans Firebase, l'application démarre en mode démonstration
npm run dev                  # http://localhost:5173
```

- **Mode démonstration** (aucune variable) : 20 quais vides, PIN admin `1234`. Ouvrez deux onglets pour voir la synchronisation.
- **Avec Firebase en local** : les fonctions `/api/*` ne tournent pas avec `vite`. Utilisez `npx vercel dev` pour avoir l'interface et les API ensemble.

---

## 5. Configuration de Firebase

1. Créez un projet sur <https://console.firebase.google.com>. Le forfait gratuit **Spark** suffit.
2. **Firestore Database** → *Créer une base de données* → mode production → région `eur3 (europe-west)`.
3. **Authentication** → *Commencer* → onglet *Mode de connexion* → activez **Anonyme**.
4. **Paramètres du projet → Général** → *Ajouter une application* → **Web** (</>). Copiez la configuration dans les variables `VITE_FIREBASE_*`.
5. Déployez les règles de sécurité et les index :
   ```bash
   npm i -g firebase-tools
   firebase login
   firebase use --add            # choisir votre projet
   firebase deploy --only firestore:rules,firestore:indexes
   ```
   Vous pouvez aussi copier-coller `firestore.rules` dans *Firestore → Règles*, puis créer les 2 index de `firestore.indexes.json` dans *Firestore → Index* (collection `historique` : `quai ↑ le ↓` et `transporteur ↑ le ↓`). Si un index manque, Firestore affiche dans l'application un lien qui le crée.
6. **Comptes de service** → *Générer une nouvelle clé privée*. Encodez le fichier en base64 et placez le résultat dans `FIREBASE_SERVICE_ACCOUNT_BASE64`. Ne publiez jamais ce fichier.
7. Initialisation des quais : elle se fait **automatiquement** au premier lancement (appel à `/api/init`). Elle peut aussi se lancer depuis votre poste avec `npm run seed`. Résultat : les 20 quais vides 25 à 38 et 42 à 47, plus les 14 transporteurs.

## 6. Configuration des notifications push

1. Firebase → Paramètres du projet → **Cloud Messaging** → *Configuration Web* → **Certificats Web Push** → *Générer une paire de clés*. Copiez la clé publique dans `VITE_FIREBASE_VAPID_KEY`.
2. Vérifiez que l'**API Firebase Cloud Messaging (V1)** est activée (même page). Le SDK Admin l'utilise.
3. Fonctionnement :
   - L'utilisateur touche **« Activer les notifications »** (écran d'accueil ou Paramètres). Le jeton FCM de l'appareil est alors enregistré dans `appareils/{token}`.
   - **« Envoyer la mise en place »** ou **« Libérer le quai »** écrivent dans Firestore, puis appellent `/api/notify`. Le serveur envoie la notification à **tous les appareils abonnés**.
   - Les simples frappes au clavier ne déclenchent aucune notification. « Enregistrer sans notifier » (admin) n'en déclenche pas non plus.
   - L'option **« Ne pas me notifier de mes propres envois »** (Paramètres, activée par défaut) exclut l'appareil émetteur.
   - Hors ligne, la demande de notification est conservée sur l'appareil et partira au retour du réseau, sans doublon.
   - Un appui sur la notification ouvre directement la fiche du quai (`/?quai=27`).
   - Les jetons expirés sont supprimés automatiquement.
4. **iPhone / iPad** (iOS 16.4 ou plus récent) : le push web ne fonctionne que pour une application **ajoutée à l'écran d'accueil**. Il faut ouvrir le lien dans Safari, toucher Partager, puis « Sur l'écran d'accueil », ouvrir l'application depuis l'icône et activer les notifications. L'application affiche ces instructions automatiquement.
5. Si l'utilisateur refuse les notifications, l'application fonctionne normalement et l'écran reste à jour en temps réel.

Exemples envoyés (heure de Paris) :
- **Mise en place envoyée** — `Quai 27 — Caisse mobile préchargée TDS — Caisse n° 12347 — par JD à 14 h 35.`
- **Mise en place envoyée** — `Quai 29 — Semi-remorque DAR — Immatriculation AB-123-CD — par ML à 15 h 10.`
- **Quai libéré** — `Le quai 27 a été libéré par JD à 14 h 35.`

## 7. Déploiement sur Vercel (HTTPS)

1. Poussez le dossier sur GitHub, GitLab ou Bitbucket.
2. Sur <https://vercel.com> : *Add New → Project* → importez le dépôt. Vercel détecte **Vite** et n'a besoin d'aucun réglage.
3. *Settings → Environment Variables* : ajoutez toutes les variables de la section 3.
4. *Deploy*. L'application est servie en HTTPS, ce qui est obligatoire pour la PWA et les notifications.
5. Firebase → Authentication → *Paramètres → Domaines autorisés* : ajoutez votre domaine `xxx.vercel.app` (ou votre domaine personnalisé).

En ligne de commande, c'est aussi possible : `npx vercel` puis `npx vercel --prod`.

> Netlify : la partie front fonctionne telle quelle (`npm run build`, dossier `dist`). En revanche, les fonctions de `api/` doivent être déplacées dans `netlify/functions/` et adaptées au format Netlify. Vercel est recommandé.

## 8. Partager le lien avec les utilisateurs

- Envoyez l'URL (ex. `https://gls-mise-en-place.vercel.app`) par SMS, WhatsApp ou e-mail, ou affichez un **QR code** au quai. N'importe quel générateur de QR code convient.
- Aucun compte à créer : chacun saisit ses initiales à la première ouverture.
- **Android (Chrome)** : menu ⋮ → *Installer l'application* (ou *Ajouter à l'écran d'accueil*).
- **iPhone (Safari)** : Partager → *Sur l'écran d'accueil*.
- Un lien direct vers un quai est possible : `https://…/?quai=27`.

## 9. Administration

Paramètres → **Code PIN administrateur** (valeur initiale = `ADMIN_PIN`). L'administrateur peut :
- modifier une affectation sans notifier (« Enregistrer sans notifier »), libérer un quai, ou libérer tous les quais ;
- ajouter ou retirer des transporteurs ;
- ajouter ou supprimer des quais ;
- **restreindre les modifications** : les autres utilisateurs ne peuvent alors que consulter, et la règle est appliquée par Firestore lui-même ;
- consulter l'historique complet, avec « Charger plus » et des filtres par quai ou par transporteur ;
- changer le code PIN, qui est ensuite stocké haché dans `secrets/admin`.

## 10. Manifest PWA

`public/manifest.webmanifest` : `name` et `short_name` « GLS Mise en Place », `description` « Gestion en temps réel de la mise en place des semi-remorques et caisses mobiles sur les quais GLS », `author` « Mehrez », `display: standalone`, icônes 192/512/maskable.
Les métadonnées HTML contiennent aussi `<meta name="author" content="Mehrez">`.

## 11. Personnalisation

- Couleurs : `src/index.css` (bloc `@theme`). La couleur principale `--color-gls` reprend le bleu du logo GLS fourni (`#061AB1`). Pour un rouge, remplacez-la par exemple par `#E30613`.
- Quais et transporteurs par défaut : `src/lib/constantes.js`.

---

GLS Mise en Place — Créé par Mehrez
