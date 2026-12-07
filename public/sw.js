/* GLS Mise en Place — Service worker — Créé par Mehrez
 * - Cache de l'application (fonctionne hors ligne)
 * - Réception des notifications push (Firebase Cloud Messaging / Web Push)
 * - Clic sur notification => ouverture de la fiche du quai
 */
const CACHE = 'gls-mep-v1'
const SHELL = ['/', '/index.html', '/manifest.webmanifest', '/logo-gls-small.jpg',
  '/icons/icon-192.png', '/icons/icon-512.png', '/icons/apple-touch-icon.png']

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()))
})

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  )
})

self.addEventListener('fetch', (e) => {
  const req = e.request
  const url = new URL(req.url)
  if (req.method !== 'GET' || url.origin !== self.location.origin || url.pathname.startsWith('/api/')) return

  // Pages : réseau d'abord, cache en secours (hors ligne)
  if (req.mode === 'navigate') {
    e.respondWith(
      fetch(req).then((res) => {
        const copy = res.clone(); caches.open(CACHE).then((c) => c.put('/index.html', copy)); return res
      }).catch(() => caches.match('/index.html'))
    )
    return
  }
  // Fichiers statiques : cache d'abord, mise à jour en arrière-plan
  e.respondWith(
    caches.match(req).then((cached) => {
      const network = fetch(req).then((res) => {
        if (res.ok) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put(req, copy)) }
        return res
      }).catch(() => cached)
      return cached || network
    })
  )
})

// ---------- Notifications push ----------
self.addEventListener('push', (e) => {
  let payload = {}
  try { payload = e.data ? e.data.json() : {} } catch { payload = { notification: { body: e.data && e.data.text() } } }
  const n = payload.notification || {}
  const d = payload.data || {}
  const title = n.title || d.title || 'GLS Mise en Place'
  const body = n.body || d.body || ''
  const quai = d.quai || ''
  e.waitUntil(self.registration.showNotification(title, {
    body,
    icon: '/icons/icon-192.png',
    badge: '/icons/favicon-64.png',
    tag: 'quai-' + quai + '-' + (d.eventId || Date.now()),
    data: { url: quai ? '/?quai=' + encodeURIComponent(quai) : '/' },
    vibrate: [200, 100, 200],
  }))
})

self.addEventListener('notificationclick', (e) => {
  e.notification.close()
  const target = (e.notification.data && e.notification.data.url) || '/'
  e.waitUntil((async () => {
    const all = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
    for (const client of all) {
      if (new URL(client.url).origin === self.location.origin) {
        client.postMessage({ type: 'OPEN_URL', url: target })
        return client.focus()
      }
    }
    return self.clients.openWindow(target)
  })())
})
