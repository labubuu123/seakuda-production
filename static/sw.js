// Seakuda: keeps a copy of the app on the phone, so it still opens when the connection drops.
// Pages: the newest from the PC when it can be reached, else the saved copy. Code files (versioned): saved copy.
// Data (/api/...) is not handled here: the app itself keeps the last data and the changes waiting to be sent.
const CACHE = 'seakuda-app-v1';
self.addEventListener('install', e => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', e => {
  const req = e.request, url = new URL(req.url);
  if (req.method !== 'GET' || url.origin !== location.origin) return;
  if (req.mode === 'navigate' && (url.pathname === '/' || url.pathname === '/index.html')) {
    e.respondWith(fetch(req).then(r => {
      if (r.ok && !r.redirected) { const c = r.clone(); caches.open(CACHE).then(k => k.put('/', c)); }
      return r;
    }).catch(() => caches.match('/').then(r => r || Response.error())));
    return;
  }
  if (url.pathname.startsWith('/static/')) {
    e.respondWith(caches.match(req).then(hit => hit || fetch(req).then(r => {
      if (r.ok && url.search) {  // keep only the newest version of each file
        const c = r.clone();
        caches.open(CACHE).then(async k => {
          for (const old of await k.keys()) { const o = new URL(old.url); if (o.pathname === url.pathname && o.search !== url.search) await k.delete(old); }
          await k.put(req, c);
        });
      }
      return r;
    }).catch(() => caches.match(req, { ignoreSearch: true }).then(r => r || Response.error()))));
  }
});
