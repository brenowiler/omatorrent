// Guarda só a casca do app. A rede vem primeiro, então uma atualização aparece na hora;
// o cache serve para o app abrir e avisar quando o servidor estiver desligado.
const CACHE = 'omatorrent-1';
const SHELL = ['/', '/static/app.js', '/static/style.css'];

self.addEventListener('install', e => {
  self.skipWaiting();
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)));
});
self.addEventListener('activate', e => e.waitUntil(
  caches.keys().then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => clients.claim())));
self.addEventListener('fetch', e => {
  const {pathname, origin} = new URL(e.request.url);
  // Dados e mídia passam direto, sem cópia no cache.
  if (origin !== location.origin || e.request.method !== 'GET' || !SHELL.includes(pathname)) return;
  e.respondWith(fetch(e.request).then(r => {
    if (r.ok) {
      const copy = r.clone();
      e.waitUntil(caches.open(CACHE).then(c => c.put(pathname, copy)));
    }
    return r;
  }).catch(() => caches.match(pathname)));
});
