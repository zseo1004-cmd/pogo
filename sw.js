const STATIC_CACHE = 'pogo-clean-static-v10';
const DB_CACHE = 'pogo-clean-db-v10';
const ASSETS = ['./', './index.html', './pogo_box_organizer.html', './manifest.json', './icon-192.png', './icon-512.png'];

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(STATIC_CACHE).then((c) => c.addAll(ASSETS)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== STATIC_CACHE && k !== DB_CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (e) => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);

  if (url.pathname.endsWith('pokemon_db.json')) {
    e.respondWith(
      fetch(req, { cache: 'no-store' })
        .then((r) => {
          if (r && r.ok) caches.open(DB_CACHE).then((c) => c.put(req, r.clone()));
          return r;
        })
        .catch(() => caches.match(req))
    );
    return;
  }

  if (req.mode === 'navigate' || url.pathname.endsWith('.html') || url.pathname.endsWith('/sw.js')) {
    e.respondWith(
      fetch(req, { cache: 'no-store' })
        .then((r) => {
          if (r && r.ok) caches.open(STATIC_CACHE).then((c) => c.put(req, r.clone()));
          return r;
        })
        .catch(() => caches.match(req) || caches.match('./index.html'))
    );
    return;
  }

  e.respondWith(caches.match(req).then((hit) => hit || fetch(req)));
});
