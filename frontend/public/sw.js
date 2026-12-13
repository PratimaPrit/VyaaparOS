// Bump CACHE whenever caching rules change; activate deletes every other cache.
const CACHE = "vyapaar-shell-v2";

self.addEventListener("install", (e) => {
  self.skipWaiting();
  e.waitUntil(caches.open(CACHE).then((c) => c.add("/mark.svg")));
});
self.addEventListener("activate", (e) =>
  e.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))),
      )
      .then(() => self.clients.claim()),
  ),
);
self.addEventListener("fetch", (e) => {
  const u = new URL(e.request.url);
  if (
    e.request.method === "GET" &&
    u.origin === self.location.origin &&
    (u.pathname.startsWith("/assets/") || u.pathname === "/mark.svg")
  ) {
    e.respondWith(
      caches.open(CACHE).then(
        async (c) =>
          (await c.match(e.request)) ||
          fetch(e.request).then((r) => {
            if (r.ok) c.put(e.request, r.clone());
            return r;
          }),
      ),
    );
  }
});
