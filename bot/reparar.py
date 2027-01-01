"""Comprueba actualizados.m3u y cambia los enlaces caídos por otros de respaldos/."""
import glob, re, unicodedata, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

def leer(ruta):
    canales, info, extra = [], None, []
    for linea in open(ruta, encoding="utf-8", errors="replace"):
        l = linea.strip().lstrip("\ufeff")
        if l.startswith("#EXTINF"):
            info, extra = l, []
        elif l.startswith("#") and not l.startswith("#EXTM3U"):
            extra.append(l)
        elif re.match(r"https?://", l, re.I) and info:
            m = re.match(r'#EXTINF:(?:[^,"]|"[^"]*")*,(.*)$', info)
            canales.append({"info": info, "extra": extra, "url": l, "nombre": m.group(1).strip() if m else ""})
            info, extra = None, []
        elif l and info:
            canales.append({"info": info, "extra": extra, "url": l, "nombre": ""})
            info, extra = None, []
    return canales

def clave(nombre):
    s = unicodedata.normalize("NFD", nombre).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\[[^\]]*\]", " ", s)
    s = re.sub(r"\(\s*\d{3,4}[pi]\s*\)", " ", s)
    s = re.sub(r"^\s*\d{3,}\s+", "", s)
    s = re.sub(r"\b(fhd|uhd|hd|sd|4k)\b", " ", s)
    return "".join(re.findall(r"[a-z0-9+]+", s))  # "A3 Series" = "A3SERIES"

def probar(url):
    """'ok', 'caido' o 'duda' (bloqueo: no se cambia)."""
    if not re.match(r"https?://", url, re.I):
        return "duda"
    for _ in range(2):
        try:
            pedido = urllib.request.Request(url, headers={"User-Agent": "VLC/3.0.20 LibVLC/3.0.20"})
            with urllib.request.urlopen(pedido, timeout=10) as r:
                inicio = r.read(512).strip().lower()
            if inicio and not inicio.startswith((b"<!doctype", b"<html")):
                return "ok"
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 429, 451):
                return "duda"
        except Exception:
            pass
    return "caido"

def historial(estados, cambiados, sin_reemplazo):
    """Agrega esta ejecución arriba de HISTORIAL.md (guarda las últimas 120)."""
    ahora = datetime.now(timezone(timedelta(hours=-4)))  # República Dominicana
    entrada = (f"## {ahora:%d/%m/%Y %I:%M %p}\n\n"
               f"Funcionando: {estados.count('ok')} · Sin confirmar: {estados.count('duda')} · "
               f"Cambiados: {len(cambiados)} · Caídos sin reemplazo: {len(sin_reemplazo)}\n\n")
    if cambiados:
        entrada += "".join(f"- {n}\n" for n in cambiados) + "\n"
    try:
        previo = open("HISTORIAL.md", encoding="utf-8").read()
    except FileNotFoundError:
        previo = ""
    entradas = [entrada] + ["## " + e for e in previo.split("\n## ")[1:]]
    with open("HISTORIAL.md", "w", encoding="utf-8") as f:
        f.write("# Historial\n\n" + "\n".join(e.rstrip() + "\n" for e in entradas[:120]))

def main():
    principal = leer("actualizados.m3u")
    if not principal:
        print("actualizados.m3u está vacía.")
        return
    originales = [c["url"] for c in principal]
    reserva = {}
    for ruta in sorted(glob.glob("respaldos/*")):
        if ruta.lower().endswith((".m3u", ".m3u8", ".txt")):
            for c in leer(ruta):
                reserva.setdefault(clave(c["nombre"]), []).append(c)
    with ThreadPoolExecutor(20) as hilos:
        estados = list(hilos.map(lambda c: probar(c["url"]), principal))
    malos = {c["url"] for c, e in zip(principal, estados) if e == "caido"}
    cambiados, sin_reemplazo = [], []
    for c, e in zip(principal, estados):
        if e != "caido":
            continue
        k = clave(c["nombre"])
        opciones = list({o["url"]: o for o in reserva.get(k, []) if k and o["url"] not in malos}.values())[:25]
        for o in opciones:
            if probar(o["url"]) == "ok":
                c["url"] = o["url"]
                cambiados.append(c["nombre"])
                break
        else:
            sin_reemplazo.append(c["nombre"])
    if cambiados:
        # solo se cambian las líneas de enlace; el resto del archivo queda igual
        lineas = open("actualizados.m3u", "rb").read().split(b"\n")
        i = 0
        for c, original in zip(principal, originales):
            while lineas[i].strip().decode("utf-8", "replace").lstrip("\ufeff") != original:
                i += 1
            fin = b"\r" if lineas[i].endswith(b"\r") else b""
            if c["url"] != original:
                lineas[i] = c["url"].encode() + fin
            i += 1
        open("actualizados.m3u", "wb").write(b"\n".join(lineas))
    with open("REPORTE.md", "w", encoding="utf-8") as f:
        f.write(f"# Reporte\n\n{datetime.now(timezone.utc):%d/%m/%Y %H:%M} UTC\n\n")
        f.write(f"- Canales: {len(principal)}\n- Funcionando: {estados.count('ok')}\n")
        f.write(f"- Sin confirmar: {estados.count('duda')}\n- Cambiados: {len(cambiados)}\n- Caídos sin reemplazo: {len(sin_reemplazo)}\n")
        for titulo, nombres in (("Cambiados", cambiados), ("Sin reemplazo", sin_reemplazo)):
            if nombres:
                f.write(f"\n## {titulo}\n\n" + "".join(f"- {n}\n" for n in nombres))
    historial(estados, cambiados, sin_reemplazo)

if __name__ == "__main__":
    main()
