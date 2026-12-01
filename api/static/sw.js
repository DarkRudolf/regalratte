// Minimaler Service Worker: nur die Huelle cachen (network-first).
const CACHE = 'fs-v58';
const SHELL = ['/', '/suche.js', '/manifest.webmanifest'];
const DIREKT = ['/api', '/fotos', '/wer', '/gesund', '/cert.crt'];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', e => {
  e.waitUntil(
    caches.keys()
      .then(k => Promise.all(k.filter(x => x !== CACHE).map(x => caches.delete(x))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', e => {
  const u = new URL(e.request.url);
  if (e.request.method !== 'GET') return;
  if (DIREKT.some(p => u.pathname === p || u.pathname.startsWith(p + '/'))) return;
  e.respondWith(
    fetch(e.request)
      .then(r => { const copy = r.clone();
        caches.open(CACHE).then(c => c.put(e.request, copy)).catch(() => {});
        return r; })
      .catch(() => caches.match(e.request).then(r =>
        r || (e.request.mode === 'navigate' ? caches.match('/') : Response.error())))
  );
});
