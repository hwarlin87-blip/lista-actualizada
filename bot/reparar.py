"""Comprueba actualizados.m3u y cambia los enlaces caídos por otros de respaldos/."""
import glob, os, re, time, unicodedata, urllib.request, urllib.error
from urllib.parse import urljoin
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
    """Nombre sin calidad, país (RD), número de lista ni la palabra "Canal"."""
    s = unicodedata.normalize("NFD", nombre).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\[[^\]]*\]", " ", s)
    s = re.sub(r"\(\s*(\d{3,4}[pi]|rd|do|republica dominicana|opc[^)]*)\s*\)", " ", s)
    s = re.sub(r"^\s*\d{3,}\s+", "", s)
    s = re.sub(r"\b(fhd|uhd|hd|sd|4k|1080p|720p|480p)\b", " ", s)
    s = re.sub(r"^\s*rd\s+|\s*[-|]\s*(rd|do)\s*$|\s+rd\s*$", " ", s.strip())
    s = re.sub(r"^\s*canal\s+(\d+)\s*\|\s*(.+)$", r"\2 \1", s.strip())  # "Canal 19 | X" = "X 19"
    sin_canal = re.sub(r"\bcanal\b", " ", s)
    if re.search(r"[a-z]", sin_canal):
        s = sin_canal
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

def abrir(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "VLC/3.0.20 LibVLC/3.0.20"}), timeout=10)

def velocidad(url):
    """Segundos de video descargados por segundo. Menos de 1 = se entrecorta. None = no se puede medir."""
    try:
        for _ in range(2):  # la segunda vuelta es para listas con varias calidades
            with abrir(url) as r:
                if r.read(7) != b"#EXTM3U":
                    return None
                lineas = r.read(300000).decode("utf-8", "replace").split("\n")
                base = r.geturl()
            enlaces = [urljoin(base, l.strip()) for l in lineas if l.strip() and not l.startswith("#")]
            if not any(l.startswith("#EXT-X-STREAM-INF") for l in lineas):
                break
            url = enlaces[0]
        duraciones = [float(l[8:].split(",")[0]) for l in lineas if l.startswith("#EXTINF:")]
        trozos = list(zip(duraciones, enlaces))[-2:]
        if not trozos:
            return 0
        inicio = time.monotonic()
        for _, trozo in trozos:
            with abrir(trozo) as r:
                recibido = 0
                while True:
                    parte = r.read(65536)
                    if not parte:
                        break
                    recibido += len(parte)
                    if time.monotonic() - inicio > 30 or recibido > 40_000_000:
                        return 0
            if not recibido:
                return 0
        return sum(d for d, _ in trozos) / max(time.monotonic() - inicio, 0.001)
    except Exception:
        return 0

def es_lento(url):
    for _ in range(2):  # dos mediciones malas seguidas
        v = velocidad(url)
        if v is None or v >= 1.1:
            return False
    return True

def leer_descartados():
    try:
        return set(open("descartados.txt", encoding="utf-8").read().split())
    except FileNotFoundError:
        return set()

def guardar(principal, originales):
    """Solo cambia las líneas de enlace; el resto del archivo queda igual."""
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

def cambiar_canal(nombre, principal, originales, reserva, descartados):
    """Cambio a pedido: toma el respaldo más rápido aunque el actual responda."""
    elegidos = [c for c in principal if clave(c["nombre"]) == clave(nombre)]
    if not elegidos:
        print(f"No encontré '{nombre}' en actualizados.m3u")
        return
    hecho = False
    for c in elegidos:
        actual = c["url"]
        opciones = [u for u in dict.fromkeys(o["url"] for o in reserva.get(clave(nombre), []))
                    if u != actual and u not in descartados][:30]
        with ThreadPoolExecutor(6) as hilos:
            vivos = [u for u, e in zip(opciones, hilos.map(probar, opciones)) if e == "ok"]
        medidos = [(velocidad(u), u) for u in vivos[:12]]
        buenos = [(v, u) for v, u in medidos if v is not None and v >= 1.2]
        nuevo = max(buenos)[1] if buenos else next((u for v, u in medidos if v is None), None)
        if nuevo:
            c["url"], hecho = nuevo, True
            descartados.add(actual)
            print(f"{c['nombre']}: cambiado")
        else:
            print(f"{c['nombre']}: no hay un respaldo mejor")
    if hecho:
        guardar(principal, originales)
        with open("descartados.txt", "w", encoding="utf-8") as f:
            f.write("\n".join(sorted(descartados)) + "\n")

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
    descartados = leer_descartados()
    pedido = os.environ.get("CANAL", "").strip()
    if pedido:
        cambiar_canal(pedido, principal, originales, reserva, descartados)
        return
    with ThreadPoolExecutor(20) as hilos:
        estados = list(hilos.map(lambda c: probar(c["url"]), principal))
    malos = {c["url"] for c, e in zip(principal, estados) if e == "caido"}
    cambiados, sin_reemplazo = [], []
    for c, e in zip(principal, estados):
        if e != "caido":
            continue
        k = clave(c["nombre"])
        opciones = list({o["url"]: o for o in reserva.get(k, []) if k and o["url"] not in malos and o["url"] not in descartados}.values())[:25]
        for o in opciones:
            if probar(o["url"]) == "ok":
                c["url"] = o["url"]
                cambiados.append(c["nombre"])
                break
        else:
            sin_reemplazo.append(c["nombre"])
    # canales que responden pero van lentos
    vivos = [c for c, e, u in zip(principal, estados, originales) if e == "ok" and c["url"] == u]
    with ThreadPoolExecutor(6) as hilos:
        lentos = [c for c, lento in zip(vivos, hilos.map(lambda c: es_lento(c["url"]), vivos)) if lento]
    for c in lentos:
        k = clave(c["nombre"])
        opciones = [u for u in dict.fromkeys(o["url"] for o in reserva.get(k, []))
                    if k and u != c["url"] and u not in malos and u not in descartados][:10]
        for u in opciones:
            if probar(u) == "ok" and (velocidad(u) or 0) >= 2:
                c["url"] = u
                cambiados.append(c["nombre"] + " (estaba lento)")
                break
    if cambiados:
        guardar(principal, originales)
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
