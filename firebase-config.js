// Configuration Web Firebase du projet GLS Mise en Place (valeurs publiques, sans risque).
// Les variables VITE_FIREBASE_* de Vercel, si elles existent, ont la priorité.
const env = import.meta.env
export const firebaseConfig = {
  apiKey: env.VITE_FIREBASE_API_KEY || 'AIzaSyAUvmX2m4UrKuP8lGV7qVqC5jdMsAmUb38',
  authDomain: env.VITE_FIREBASE_AUTH_DOMAIN || 'gls-mise-en-place-8bcfe.firebaseapp.com',
  projectId: env.VITE_FIREBASE_PROJECT_ID || 'gls-mise-en-place-8bcfe',
  storageBucket: env.VITE_FIREBASE_STORAGE_BUCKET || 'gls-mise-en-place-8bcfe.firebasestorage.app',
  messagingSenderId: env.VITE_FIREBASE_MESSAGING_SENDER_ID || '811047294053',
  appId: env.VITE_FIREBASE_APP_ID || '1:811047294053:web:fd80a71c99ed9733c1e28c',
}
// Clé publique Web Push (Firebase > Paramètres > Cloud Messaging > Certificats Web Push)
export const vapidKey = env.VITE_FIREBASE_VAPID_KEY || 'BH9RlyCtCY83Eq3sS3S12gETfn7L8oPxrXejEbiX1UvsPDNXhoKymgOXt4waQfXuN0FVY-3b8mHeQl98XQmq4dk'
