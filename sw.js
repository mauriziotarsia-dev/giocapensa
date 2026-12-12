/* Offline cache for the games. VERSION is filled in by src/build.py from the content of the pages. */
const VERSION = 'giochi-8a0ec96cec';
const SHELL = ['./', 'index.html', 'via-libera.html', 'palline.html', 'labirinti.html', 'acqua.html', 'incastri.html', 'adesivi.html', 'cucu.html', 'privacy.html', 'info.html', 'manifest.json', 'icon-180.png', 'icon-192.png', 'icon-512.png'];
self.addEventListener('install', (e) => { e.waitUntil(caches.open(VERSION).then((c) => Promise.all(SHELL.map((u) => c.add(new Request(u, { cache: 'reload' })).catch(() => null)))).then(() => self.skipWaiting())); });   // reload: never the browser's older copy
self.addEventListener('activate', (e) => { e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== VERSION).map((k) => caches.delete(k)))).then(() => self.clients.claim())); });
self.addEventListener('fetch', (e) => {
  const req = e.request; if (req.method !== 'GET') return; const url = new URL(req.url);
  if (url.origin === self.location.origin) {
    if (req.mode === 'navigate') {
      // pages: the saved copy at once, so a tap on a game never waits for the network; a fresh copy is fetched meanwhile for the next opening.
      // A new version also arrives as a whole: a changed sw.js installs and saves every page again.
      const fresh = fetch(req, { cache: 'no-cache' }).then((res) => { if (res.ok) { const copy = res.clone(); return caches.open(VERSION).then((c) => c.put(req, copy)).then(() => res); } return res; });
      e.respondWith(caches.match(req, { ignoreSearch: true }).then((hit) => hit || fresh.catch(() => caches.match('index.html'))));
      e.waitUntil(fresh.catch(() => null));
      return;
    }
    e.respondWith(caches.match(req).then((hit) => hit || fetch(req).then((res) => { if (res.ok) { const copy = res.clone(); caches.open(VERSION).then((c) => c.put(req, copy)); } return res; })));
    return;
  }
  if (/(^|\.)fonts\.(googleapis|gstatic)\.com$/.test(url.hostname)) {
    e.respondWith(caches.open(VERSION).then((c) => c.match(req).then((hit) => { const fresh = fetch(req).then((res) => { c.put(req, res.clone()); return res; }).catch(() => hit); return hit || fresh; })));
  }
});
