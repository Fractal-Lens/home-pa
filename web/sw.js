/*
 * Personal Assistant Service Worker — Caching Rules (Promise P20, checked by inspection)
 *
 * 1. Explicit allow-list only: caches ONLY "/", "/index.html", "/manifest.webmanifest",
 *    and the three icon PNGs under "/icons/". Uses a versioned CACHE_NAME and deletes
 *    all older caches during the "activate" event.
 * 2. App shell page ("/" and "/index.html"): network-first; serves the cached copy ONLY
 *    when the network is unavailable (offline).
 * 3. NEVER intercepts, caches, or touches:
 *    - any "/api/*" request (chat, history, auth-config),
 *    - any non-GET request (POST, PUT, DELETE, etc.),
 *    - any cross-origin request (e.g. Firebase SDK on gstatic.com or Google OAuth).
 *    All of those bypass the service worker and go straight to the network.
 */

const CACHE_NAME = "pa-shell-v1";
const PRECACHE_URLS = [
  "/",
  "/index.html",
  "/manifest.webmanifest",
  "/icons/icon-192.png",
  "/icons/icon-512.png",
  "/icons/icon-512-maskable.png",
];
const PRECACHE_SET = new Set(PRECACHE_URLS);

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE_NAME)
      .then((cache) => cache.addAll(PRECACHE_URLS))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key !== CACHE_NAME)
            .map((oldKey) => caches.delete(oldKey))
        )
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;

  // Rule 3: NEVER touch non-GET requests.
  if (req.method !== "GET") {
    return;
  }

  const url = new URL(req.url);

  // Rule 3: NEVER touch cross-origin requests (e.g. Firebase SDK).
  if (url.origin !== self.location.origin) {
    return;
  }

  // Rule 3: NEVER touch /api/* routes.
  if (url.pathname.startsWith("/api/")) {
    return;
  }

  // Rule 1: Only handle URLs in the explicit static allow-list.
  if (!PRECACHE_SET.has(url.pathname)) {
    return;
  }

  // Rule 2: Page shell ("/" and "/index.html") is network-first; cached copy only when offline.
  if (url.pathname === "/" || url.pathname === "/index.html") {
    event.respondWith(
      fetch(req)
        .then((networkResp) => {
          if (networkResp && networkResp.ok) {
            const copy = networkResp.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(req, copy));
          }
          return networkResp;
        })
        .catch(() => caches.match(req).then((hit) => hit || caches.match("/")))
    );
    return;
  }

  // Static manifest & icon assets: cache-first with network fallback.
  event.respondWith(
    caches.match(req).then((cached) => {
      if (cached) return cached;
      return fetch(req).then((networkResp) => {
        if (networkResp && networkResp.ok) {
          const copy = networkResp.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(req, copy));
        }
        return networkResp;
      });
    })
  );
});
