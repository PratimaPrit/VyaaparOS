self.addEventListener("install", (e) =>
  e.waitUntil(
    caches
      .open("vyapaar-shell-v1")
      .then((c) => c.addAll(["/mark.svg", "/manifest.webmanifest"])),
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
      caches.open("vyapaar-shell-v1").then(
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
