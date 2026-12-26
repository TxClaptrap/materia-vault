/* FF-MTG · service worker del shell (PWA).
 *
 * - Navegacion: network-first; si no hay red, se sirve el ultimo "/" cacheado.
 * - Estaticos propios (CSS, JS, manifest, iconos): network-first con fallback
 *   a cache (la app es local y se actualiza a menudo).
 * - /api/*: SIEMPRE red, NUNCA se cachea (los datos son dinamicos).
 * - Al activar una version nueva se borran las caches antiguas.
 *
 * OJO: los navegadores solo registran service workers en contextos seguros
 * (https o localhost). En LAN por http://192.168.x.x no se registrara; la app
 * sigue funcionando igual, solo sin cache offline.
 */

const CACHE_NAME = "ffmtg-shell-v3";

//: Shell minimo que se precachea al instalar.
const SHELL = [
  "/",
  "/static/styles.css",
  "/static/app.js",
  "/manifest.webmanifest",
  "/icons/icon-192.png",
  "/icons/icon-512.png",
  "/icons/icon-512-maskable.png",
  "/icons/apple-touch-icon.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE_NAME)
      .then((cache) => cache.addAll(SHELL))
      .then(() => self.skipWaiting())
      .catch(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(keys.filter((key) => key !== CACHE_NAME).map((key) => caches.delete(key)))
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  // La API nunca se cachea: va directa a la red.
  if (url.pathname.startsWith("/api/")) {
    return;
  }

  // Navegacion: network-first con fallback a la cache (shell de "/").
  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request)
        .then((response) => {
          const copy = response.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put("/", copy)).catch(() => {});
          return response;
        })
        .catch(() =>
          caches.match(request).then((cached) => cached || caches.match("/"))
        )
    );
    return;
  }

  // Estaticos: network-first con fallback a cache. La app es local y se
  // actualiza a menudo: asi los cambios de CSS/JS se ven al primer refresco.
  event.respondWith(
    fetch(request)
      .then((response) => {
        if (response && response.ok) {
          const copy = response.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(request, copy)).catch(() => {});
        }
        return response;
      })
      .catch(() => caches.match(request))
  );
});
