const cacheName = 'star-pointer-shell-__CONTROLLER_VERSION__';
const assets = ['/', '/index.html', '/starter.css', '/controller.css', '/controller.js',
    '/manifest.json', '/icons/app-192.png', '/icons/app-512.png',
    '/sky.mjs', '/satellite.min.js', '/visualizer/model.mjs', '/visualizer/stars.mjs', '/sky-stars.json',
    '/orbits.mjs', '/orbit-worker.mjs', '/aircraft-layer.mjs', '/mount-path.mjs', '/manual-pad.mjs',
    '/compass.mjs', '/compass.css', '/meteosat.mjs', '/reentries.mjs'];

self.addEventListener('install', event => {
    event.waitUntil(caches.open(cacheName).then(cache => cache.addAll(assets)));
});
self.addEventListener('activate', event => {
    event.waitUntil(caches.keys().then(keys => Promise.all(keys
        .filter(key => key.startsWith('star-pointer-shell-') && key !== cacheName)
        .map(key => caches.delete(key)))));
});
self.addEventListener('fetch', event => {
    const url = new URL(event.request.url);
    if (event.request.method !== 'GET' || url.origin !== self.location.origin || !assets.includes(url.pathname)) return;
    event.respondWith(fetch(event.request).catch(() => caches.match(url.pathname)));
});
