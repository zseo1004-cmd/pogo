const CACHE_STATIC = 'pogo-org-static-v10';
const CACHE_DB = 'pogo-org-db-v10';
const STATIC_ASSETS = [
  './',
  './index.html',
  './manifest.json',
  './icon-192.png',
  './icon-512.png'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_STATIC).then((cache) => cache.addAll(STATIC_ASSETS)).then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys
          .filter((k) => k !== CACHE_STATIC && k !== CACHE_DB)
          .map((k) => caches.delete(k))
      )
    ).then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;

  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // pokemon_db.json: Stale-While-Revalidate + version-change notification
  if (url.pathname.endsWith('/pokemon_db.json') || url.pathname.endsWith('pokemon_db.json')) {
    event.respondWith(
      caches.open(CACHE_DB).then(async (cache) => {
        const cached = await cache.match(req);
        const networkPromise = fetch(req, { cache: 'no-cache' })
          .then(async (res) => {
            if (res && res.ok) {
              const cloneForCompare = res.clone();
              const prevText = cached ? await cached.clone().text() : null;
              const nextText = await cloneForCompare.text();
              await cache.put(req, res);
              if (prevText && prevText !== nextText) {
                const clients = await self.clients.matchAll({ type: 'window' });
                clients.forEach((client) => client.postMessage({ type: 'POKEMON_DB_UPDATED' }));
              }
            }
            return res;
          })
          .catch(() => null);

        if (cached) {
          event.waitUntil(networkPromise);
          return cached;
        }
        const fresh = await networkPromise;
        return fresh || new Response(JSON.stringify({ tiers: [], preEvoMap: {} }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' }
        });
      })
    );
    return;
  }

  // HTML / manifest / app shell: Network-first with offline cache fallback
  event.respondWith(
    fetch(req)
      .then((res) => {
        if (res && res.ok) {
          const copy = res.clone();
          caches.open(CACHE_STATIC).then((cache) => cache.put(req, copy));
        }
        return res;
      })
      .catch(() => caches.match(req).then((r) => r || caches.match('./index.html')))
  );
});
