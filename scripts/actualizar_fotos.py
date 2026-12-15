"""Mantiene al día las fotos del homologador. Lo corre GitHub Actions cada semana
(.github/workflows/actualizar-fotos.yml) y también se puede correr a mano:

    pip install pillow
    python scripts/actualizar_fotos.py

1. catalogo.js: urrea.com le cambia el nombre a sus fotos cada tanto y los enlaces viejos
   muestran "Image not available". Se vuelve a pedir la galería de cada producto a urrea.com
   y se cambian solo los enlaces que cambiaron.
2. fotos_extra.js: las fotos tomadas de internet se descargan y se guardan en fotos_extra/
   (reducidas a 700 px), para no depender de que las tiendas las sigan publicando.
   El índice queda en fotos_extra/indice.js y la app usa la copia local primero.

No se borra nada si urrea.com no responde bien: el script se detiene sin tocar archivos.
"""
import hashlib
import io
import json
import os
import re
import sys
import time
import urllib.request
from urllib.parse import quote
from concurrent.futures import ThreadPoolExecutor

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CATALOGO = os.path.join(RAIZ, "catalogo.js")
EXTRA = os.path.join(RAIZ, "fotos_extra.js")
CARPETA = os.path.join(RAIZ, "fotos_extra")
INDICE = os.path.join(CARPETA, "indice.js")

GRAPHQL = "https://urrea.com/graphql"
MEDIA = "https://urrea.com/media/catalog/product"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
# urrea.com responde esta imagen ("Image not available") cuando el archivo ya no existe.
PLACEHOLDER = (41590, "c5b11e559d61")
LOTE = 60
LADO_MAX = 700

resumen = []


def log(msg):
    print(msg, flush=True)
    resumen.append(msg)


def pedir(url, datos=None, cabeceras=None, intentos=3, timeout=40):
    cab = {"User-Agent": UA}
    cab.update(cabeceras or {})
    for i in range(intentos):
        try:
            req = urllib.request.Request(url, data=datos, headers=cab)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            if i == intentos - 1:
                raise
            time.sleep(2 * (i + 1))


def leer_js(ruta):
    """Devuelve (antes, objeto, despues) de un archivo 'window.X = {...};'."""
    with open(ruta, encoding="utf-8", newline="") as f:
        s = f.read()
    a = s.index("{", s.index("="))
    b = s.rindex("}") + 1
    return s[:a], json.loads(s[a:b]), s[b:]


def escribir(ruta, texto):
    with open(ruta, "w", encoding="utf-8", newline="") as f:
        f.write(texto)


# ---------------------------------------------------------------- 1. urrea.com
def limpiar(u):
    return re.sub(r"/cache/[^/]+/", "/", u.split("?")[0])


def galerias(skus):
    """{SKU: (todas las fotos, foto principal)} según urrea.com."""
    q = ("query($s:[String]){products(filter:{sku:{in:$s}},pageSize:100)"
         "{items{sku image{url} media_gallery{url position disabled}}}}")
    out = {}
    for i in range(0, len(skus), LOTE):
        lote = skus[i:i + LOTE]
        cuerpo = json.dumps({"query": q, "variables": {"s": lote}}).encode()
        j = json.loads(pedir(GRAPHQL, cuerpo, {"Content-Type": "application/json",
                                               "Accept": "application/json"}))
        for it in (j.get("data") or {}).get("products", {}).get("items") or []:
            g = [m for m in it.get("media_gallery") or [] if not m.get("disabled")]
            g.sort(key=lambda m: m.get("position") or 0)
            urls = []
            for m in g:
                u = limpiar(m["url"])
                if u.startswith(MEDIA) and u not in urls:
                    urls.append(u)
            principal = limpiar((it.get("image") or {}).get("url") or "")
            out[it["sku"].upper()] = (urls, principal if principal in urls else (urls[0] if urls else None))
        time.sleep(0.3)
    return out


def es_placeholder(url):
    try:
        b = pedir(url, intentos=2)
    except Exception:  # noqa: BLE001
        return False
    return len(b) == PLACEHOLDER[0] and hashlib.sha1(b).hexdigest().startswith(PLACEHOLDER[1])


def actualizar_catalogo():
    antes, cat, despues = leer_js(CATALOGO)
    items = cat["items"]
    # Código del que sale la foto de cada producto (el propio o el de la familia).
    fuente = {}
    for k, v in items.items():
        if v.get("foto_tipo") == "catalogo":
            continue
        fuente[k] = k
        m = re.search(r"código ([^)]+)\)", v.get("foto_fuente") or "")
        if v.get("foto_tipo") == "familia" and m:
            fuente[k] = m.group(1).strip()
    pedir_skus = sorted(set(fuente) | set(fuente.values()))
    log(f"urrea.com: consultando {len(pedir_skus)} códigos")
    G = galerias(pedir_skus)
    con_foto = sum(1 for k in fuente if (G.get(k.upper()) or ([],))[0])
    if len(G) < 0.8 * len(fuente) or con_foto < 0.7 * len(fuente):
        log(f"⚠️ urrea.com respondió {len(G)} de {len(fuente)} códigos: no se cambia catalogo.js")
        return False

    cambiados, propias, vencidas = [], [], []
    for k, src in fuente.items():
        v = items[k]
        propia, principal = G.get(k.upper()) or ([], None)
        if v.get("foto_tipo") == "familia" and propia:
            v["foto"] = principal
            v["fotos"] = propia
            v.pop("foto_tipo", None)
            v.pop("foto_fuente", None)
            propias.append(k)
            continue
        g, principal = G.get(src.upper()) or ([], None)
        if g:
            cambio = False
            if v.get("foto") not in g:                       # la foto principal ya no existe
                v["foto"] = principal
                cambio = True
            if v.get("foto_tipo") != "familia" and any(u not in g for u in v.get("fotos") or []):
                v["fotos"] = g                               # alguna foto de la galería ya no existe
                cambio = True
            if cambio:
                cambiados.append(k)
        elif (v.get("foto") or "").startswith(MEDIA) and es_placeholder(v["foto"]):
            v.pop("foto", None)
            v.pop("fotos", None)
            vencidas.append(k)

    log(f"urrea.com: {len(cambiados)} fotos con enlace nuevo, {len(propias)} ahora con foto propia, "
        f"{len(vencidas)} vencidas sin reemplazo")
    if vencidas:
        log("  Sin foto en urrea.com (se pueden agregar en fotos_extra.js): " + ", ".join(vencidas))
    if cambiados or propias or vencidas:
        escribir(CATALOGO, antes + json.dumps(cat, ensure_ascii=False, separators=(",", ":")) + despues)
    return True


# ---------------------------------------------------------------- 2. fotos de internet
def nombre_archivo(cod):
    base = re.sub(r"[^A-Za-z0-9]+", "-", cod).strip("-") or "x"
    return f"{base}-{hashlib.sha1(cod.encode()).hexdigest()[:6]}.jpg"


def descargar_foto(url):
    from PIL import Image  # pip install pillow

    url = quote(url, safe=":/?&=%,+;@~#!$'()*[]")    # algunas direcciones traen espacios
    b = pedir(url, cabeceras={"Accept": "image/webp,image/jpeg,image/png,image/*;q=0.8"},
              intentos=2, timeout=15)
    im = Image.open(io.BytesIO(b))
    im.load()
    if min(im.size) < 100:
        raise ValueError(f"imagen muy pequeña {im.size}")
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        fondo = Image.new("RGB", im.size, "white")
        fondo.paste(im, mask=im.split()[-1])
        im = fondo
    else:
        im = im.convert("RGB")
    im.thumbnail((LADO_MAX, LADO_MAX))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=85, optimize=True)
    return out.getvalue()


def guardar_fotos_extra():
    _, extra, _ = leer_js(EXTRA)
    indice = {}
    if os.path.exists(INDICE):
        try:
            indice = leer_js(INDICE)[1]
        except Exception:  # noqa: BLE001
            indice = {}
    nuevo, usados = {"proto": {}, "urrea": {}}, set()
    tareas = []                                   # (lado, cod, url, rel, ruta, previo)
    for lado in ("proto", "urrea"):
        os.makedirs(os.path.join(CARPETA, lado), exist_ok=True)
        for cod, x in sorted((extra.get(lado) or {}).items()):
            url = (x or {}).get("url")
            if not url:
                continue
            rel = f"fotos_extra/{lado}/{nombre_archivo(cod)}"
            ruta = os.path.join(RAIZ, rel)
            previo = (indice.get(lado) or {}).get(cod) or {}
            if previo.get("src") == url and previo.get("f") == rel and os.path.exists(ruta):
                nuevo[lado][cod] = previo
                usados.add(rel)
            else:
                tareas.append((lado, cod, url, rel, ruta, previo))
    log(f"Fotos de internet: {len(tareas)} por descargar")

    def bajar(t):
        try:
            return t, descargar_foto(t[2]), None
        except Exception as e:  # noqa: BLE001
            return t, None, str(e)[:80]

    bajadas, fallas = 0, []
    with ThreadPoolExecutor(max_workers=8) as ex:
        for n, (t, datos, err) in enumerate(ex.map(bajar, tareas), 1):
            lado, cod, url, rel, ruta, previo = t
            if datos:
                with open(ruta, "wb") as f:
                    f.write(datos)
                nuevo[lado][cod] = {"f": rel, "src": url}
                usados.add(rel)
                bajadas += 1
            else:
                fallas.append(f"{lado} {cod}: {err}")
                if os.path.exists(ruta):          # se conserva la copia anterior
                    nuevo[lado][cod] = previo or {"f": rel, "src": url}
                    usados.add(rel)
            if n % 50 == 0:
                print(f"  {n}/{len(tareas)}", flush=True)
    # Fotos que ya no están en fotos_extra.js
    borradas = 0
    for lado in ("proto", "urrea"):
        d = os.path.join(CARPETA, lado)
        for n in os.listdir(d):
            if f"fotos_extra/{lado}/{n}" not in usados:
                os.remove(os.path.join(d, n))
                borradas += 1
    total = sum(len(v) for v in nuevo.values())
    log(f"Fotos de internet: {total} guardadas en el repositorio ({bajadas} descargadas ahora, "
        f"{borradas} borradas, {len(fallas)} no se pudieron descargar)")
    for f in fallas:
        log("  ⚠️ " + f)
    texto = ("// Generado por scripts/actualizar_fotos.py: copia local de las fotos de fotos_extra.js. "
             "No editar a mano.\nwindow.FOTOS_LOCALES = "
             + json.dumps(nuevo, ensure_ascii=False, indent=1, sort_keys=True) + ";\n")
    escribir(INDICE, texto)


def main():
    ok = True
    try:
        ok = actualizar_catalogo()
    except Exception as e:  # noqa: BLE001
        log(f"⚠️ No se pudo consultar urrea.com: {e}")
        ok = False
    guardar_fotos_extra()
    rs = os.environ.get("GITHUB_STEP_SUMMARY")
    if rs:
        with open(rs, "a", encoding="utf-8") as f:
            f.write("## Actualizar fotos\n\n" + "\n".join(f"- {m}" for m in resumen) + "\n")
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
