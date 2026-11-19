// Service worker de la PWA.
// - La app (HTML, JS, CSS, íconos) queda en caché para abrir rápido y sin conexión.
// - Las consultas al backend (puerto 4000 / /api) nunca se guardan: siempre son datos frescos.

const CACHE = 'tuniche-pwa-v1'
const APP_SHELL = ['/', '/manifest.webmanifest', '/logo-dark.png', '/logo-light.png', '/icons/icon-192.png']

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(APP_SHELL)).then(() => self.skipWaiting()))
})

self.addEventListener('activate', (event) => {
  // Borra cachés de versiones anteriores
  event.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k))))
      .then(() => self.clients.claim())
  )
})

self.addEventListener('fetch', (event) => {
  const req = event.request
  const url = new URL(req.url)
  if (req.method !== 'GET' || url.origin !== self.location.origin || url.pathname.startsWith('/api')) return

  // Páginas: primero la red (siempre la última versión); sin conexión, la copia guardada
  if (req.mode === 'navigate') {
    event.respondWith(
      fetch(req)
        .then((res) => {
          const copy = res.clone()
          caches.open(CACHE).then(cache => cache.put('/', copy))
          return res
        })
        .catch(() => caches.match('/'))
    )
    return
  }

  // Archivos de la app (/_nuxt/ llevan hash en el nombre): primero la caché
  if (url.pathname.startsWith('/_nuxt/') || url.pathname.startsWith('/icons/') || /\.(png|svg|webmanifest)$/.test(url.pathname)) {
    event.respondWith(
      caches.match(req).then(hit => hit || fetch(req).then((res) => {
        if (res.ok) {
          const copy = res.clone()
          caches.open(CACHE).then(cache => cache.put(req, copy))
        }
        return res
      }))
    )
  }
})
