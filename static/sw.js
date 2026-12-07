// SafeRide service worker: makes the site installable and shows an offline page.
// Only public static files are cached. Pages are never cached, because they hold private trip data.
var CACHE = 'saferide-static-v1';
var PRECACHE = ['/offline', '/static/css/tailwind.css', '/static/css/app.css', '/static/favicon.svg',
                '/static/icons/icon-192.png'];

self.addEventListener('install', function (event) {
    event.waitUntil(caches.open(CACHE).then(function (cache) { return cache.addAll(PRECACHE); }));
    self.skipWaiting();
});

self.addEventListener('activate', function (event) {
    event.waitUntil(caches.keys().then(function (names) {
        return Promise.all(names.filter(function (n) { return n !== CACHE; }).map(function (n) { return caches.delete(n); }));
    }).then(function () { return self.clients.claim(); }));
});

self.addEventListener('fetch', function (event) {
    var request = event.request;
    var url = new URL(request.url);
    if (request.method !== 'GET' || url.origin !== self.location.origin) return;

    if (url.pathname.indexOf('/static/') === 0) {
        // Newest copy when online, the saved copy when not.
        event.respondWith(fetch(request).then(function (response) {
            if (response.ok) {
                var copy = response.clone();
                caches.open(CACHE).then(function (cache) { cache.put(request, copy); });
            }
            return response;
        }).catch(function () { return caches.match(request); }));
    } else if (request.mode === 'navigate') {
        event.respondWith(fetch(request).catch(function () { return caches.match('/offline'); }));
    }
});
