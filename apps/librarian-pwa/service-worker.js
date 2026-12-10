// service-worker.js
const APP_CACHE_NAME = 'jlf-pwa-app-v4';
const API_CACHE_NAME = 'jlf-pwa-api-v4';
const API_URL = 'https://wszkv1szd4.execute-api.us-east-1.amazonaws.com';

const APP_SHELL_PATHS = [
    './',
    './index.html',
    './db.js',
    './manifest.json',
    './service-worker.js'
];

function shellUrl(path) {
    return new URL(path, self.registration.scope).href;
}

self.addEventListener('install', (event) => {
    event.waitUntil((async () => {
        const cache = await caches.open(APP_CACHE_NAME);
        const urls = APP_SHELL_PATHS.map(shellUrl);

        // Precache best-effort so one missing optional asset does not abort install.
        await Promise.all(
            urls.map(async (url) => {
                try {
                    await cache.add(new Request(url, { cache: 'reload' }));
                } catch (err) {
                    console.warn('[SW] Failed to cache', url, err);
                }
            })
        );

        // Hard requirement for offline refresh.
        const hasIndex = await cache.match(shellUrl('./index.html'));
        if (!hasIndex) {
            throw new Error('index.html was not cached during install');
        }
    })());

    self.skipWaiting();
});

self.addEventListener('activate', (event) => {
    event.waitUntil(
        caches.keys().then((keys) =>
            Promise.all(
                keys.map((k) => {
                    if (k !== APP_CACHE_NAME && k !== API_CACHE_NAME) {
                        return caches.delete(k);
                    }
                    return null;
                })
            )
        )
    );
    self.clients.claim();
});

self.addEventListener('fetch', (event) => {
    const request = event.request;

    // Keep API handling separate so POST queueing/offline behavior is preserved.
    if (request.url.startsWith(API_URL)) {
        event.respondWith(handleAPIRequest(request));
        return;
    }

    if (request.method !== 'GET') {
        return;
    }

    // Offline refresh/direct navigation support.
    if (request.mode === 'navigate') {
        event.respondWith((async () => {
            try {
                const response = await fetch(request);

                // Keep offline shell current even when only index.html changes.
                const appCache = await caches.open(APP_CACHE_NAME);
                appCache.put(shellUrl('./index.html'), response.clone());

                return response;
            } catch (_) {
                const cache = await caches.open(APP_CACHE_NAME);
                const cachedShell =
                    (await cache.match(shellUrl('./index.html'))) ||
                    (await cache.match(shellUrl('./')));

                if (cachedShell) return cachedShell;

                return new Response('Offline: app shell not cached yet', {
                    status: 503,
                    headers: { 'Content-Type': 'text/plain' }
                });
            }
        })());
        return;
    }

    // Static assets: cache-first.
    event.respondWith(
        caches.match(request).then((cached) => cached || fetch(request))
    );
});

// Handle API requests with offline fallback
async function handleAPIRequest(request) {
    // Cache GET responses when online; serve cached response when offline.
    if (request.method === 'GET') {
        const apiCache = await caches.open(API_CACHE_NAME);

        try {
            const response = await fetch(request.clone());
            if (response.ok) {
                apiCache.put(request, response.clone());
            }
            return response;
        } catch (_) {
            const cached = await apiCache.match(request);
            if (cached) return cached;

            return new Response(
                JSON.stringify({ error: 'Offline - data not available' }),
                {
                    status: 503,
                    headers: { 'Content-Type': 'application/json' }
                }
            );
        }
    }

    try {
        // Try network first for non-GET API requests.
        return await fetch(request.clone());
    } catch (error) {
        // Network failed - if it's a POST, queue it
        if (request.method === 'POST') {
            // Clone request and read body
            const body = await request.clone().json();

            // Send message to client to queue the request
            const clients = await self.clients.matchAll();
            clients.forEach((client) => {
                client.postMessage({
                    type: 'QUEUE_REQUEST',
                    url: request.url,
                    method: request.method,
                    body: body
                });
            });

            // Return a 202 Accepted response
            return new Response(
                JSON.stringify({
                    status: 'queued',
                    message: 'Request queued for sync when online'
                }),
                {
                    status: 202,
                    headers: { 'Content-Type': 'application/json' }
                }
            );
        }

        return new Response(
            JSON.stringify({ error: 'Offline - request failed' }),
            {
                status: 503,
                headers: { 'Content-Type': 'application/json' }
            }
        );
    }
}

// Background Sync - retry failed requests when back online
self.addEventListener('sync', (event) => {
    if (event.tag === 'sync-jlf-requests') {
        event.waitUntil(syncRequests());
    }
});

async function syncRequests() {
    // This would be called by the background sync API
    // In practice, we're handling sync in the main app
    // because Background Sync API has limited browser support
    console.log('Background sync triggered');

    // Notify clients to sync
    const clients = await self.clients.matchAll();
    clients.forEach((client) => {
        client.postMessage({ type: 'SYNC_NOW' });
    });
}

// Message handler for communication with main app
self.addEventListener('message', (event) => {
    if (event.data && event.data.type === 'SKIP_WAITING') {
        self.skipWaiting();
    }
});
