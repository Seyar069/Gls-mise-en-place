// Firebase si configuré (src/lib/firebase-config.js), sinon mode démonstration local.
// Ajoutez ?demo=1 à l'adresse pour forcer le mode démonstration.
import { firebaseConfig } from '../lib/firebase-config.js'
const demo = !firebaseConfig.apiKey || new URLSearchParams(location.search).has('demo')
const store = demo ? await import('./demo.js') : await import('./firebase.js')
export default store
