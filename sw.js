// Subir VERSION cada vez que se publique una base o app nueva para que los celulares se actualicen.
const VERSION = "homologador-v9";
const FOTOS = "homologador-fotos";          // caché aparte para fotos de urrea.com (con límite)
const MAX_FOTOS = 400;
const NUCLEO = ["./", "index.html", "datos.enc.json", "catalogo.js", "catalogo_proto.js", "fotos_extra.js", "fotos_extra/indice.js", "manifest.json", "icono.svg", "icono-192.png", "icono-512.png"];

self.addEventListener("install", e => {
  e.waitUntil((async () => {
    const c = await caches.open(VERSION);
    await Promise.all(NUCLEO.map(u => c.add(u).catch(() => null)));
    // Recortes y páginas del catálogo PDF (pocos y livianos): disponibles sin señal.
    try {
      const txt = await (await fetch("catalogo.js", { cache: "no-store" })).text();
      const locales = [...new Set(txt.match(/catalogo\/(?:fotos|paginas)\/[\w.-]+\.jpg/g) || [])];
      await Promise.all(locales.map(u => c.add(u).catch(() => null)));
    } catch (_) {}
  })());
  self.skipWaiting();
});

self.addEventListener("activate", e => {
  e.waitUntil(caches.keys()
    .then(ks => Promise.all(ks.filter(k => k !== VERSION && k !== FOTOS).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

async function recortarFotos() {
  const c = await caches.open(FOTOS);
  const ks = await c.keys();
  for (let i = 0; i < ks.length - MAX_FOTOS; i++) await c.delete(ks[i]);   // borra las más antiguas
}

self.addEventListener("fetch", e => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  const esImagen = req.destination === "image";
  const externa = url.origin !== location.origin;
  // Fuera de nuestro dominio solo se guardan las fotos de urrea.com y protoindustrial.com (para verlas sin señal).
  if (externa && !(esImagen && /(^|\.)(urrea\.com|protoindustrial\.com)$/.test(url.hostname))) return;

  if (esImagen) {
    const nombre = externa ? FOTOS : VERSION;
    e.respondWith(caches.match(req).then(r => r || fetch(req).then(resp => {
      if (resp.ok || resp.type === "opaque") {
        const copia = resp.clone();
        caches.open(nombre).then(c => c.put(req, copia)).then(() => externa && recortarFotos());
      }
      return resp;
    })));
    return;
  }

  // Páginas: ?p=J1216ASD y ?u=1216 comparten la misma copia de index.html.
  const clave = req.mode === "navigate" ? new Request(new URL("./", location.href)) : req;
  // App y datos: red primero para recibir actualizaciones, pero si la señal tarda
  // más de 3 s se responde con la copia guardada (la red sigue y actualiza la caché).
  const red = fetch(req).then(resp => {
    if (resp.ok) { const copia = resp.clone(); caches.open(VERSION).then(c => c.put(clave, copia)); }
    return resp;
  });
  const guardada = () => caches.match(clave, { ignoreSearch: true });
  const espera = new Promise(res => setTimeout(res, 3000)).then(guardada);
  e.respondWith(
    Promise.race([red.catch(guardada), espera.then(r => r || red)])
      .then(r => r || red)
      .catch(guardada)
  );
});
