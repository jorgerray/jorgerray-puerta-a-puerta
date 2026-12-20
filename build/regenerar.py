#!/usr/bin/env python3
"""
Regeneración de los horarios de Puerta a puerta
===============================================

Descarga los cinco GTFS públicos (Renfe AV/LD/MD, Cercanías, OUIGO, IRYO y
Transport for Ireland), los convierte con gtfs_a_modelo.py y gtfs_irlanda.py y
deja en --salida el tren.json.gz combinado que lee la web.

Es lo que ejecuta a diario el robot de GitHub Actions (robot/.github/workflows/
regenerar.yml). También se puede lanzar a mano:

    python3 build/regenerar.py                                   # datos/tren.json.gz
    python3 build/regenerar.py --hoy 20261219 --salida /tmp/tren.json.gz
    python3 build/regenerar.py --anterior datos/tren.json.gz
    python3 build/regenerar.py --anterior https://raw.githubusercontent.com/.../feed/tren.json.gz

· Si una descarga falla tras varios intentos, el script termina con error y NO
  escribe la salida: mejor quedarse con los horarios buenos publicados que
  publicar unos incompletos.
· El feed de OUIGO puede llegar vacío o caducado (su calendario va por detrás).
  En ese caso se conserva el modelo OUIGO del archivo anterior (--anterior, por
  defecto el mismo --salida si ya existe) para no perder esa cobertura; si no
  hay anterior, ese modelo se omite.
· La salida es determinista (gzip sin fecha) salvo el sello «built» del día.
"""
import argparse
import gzip
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parent

# nombre corto, etiqueta, URL del zip GTFS
FEEDS = [
    ("av", "RENFE AV/LD/MD", "https://ssl.renfe.com/gtransit/Fichero_AV_LD/google_transit.zip"),
    ("cer", "RENFE Cercanías", "https://ssl.renfe.com/ftransit/Fichero_CER_FOMENTO/fomento_transit.zip"),
    ("ouigo", "OUIGO", "https://files.mobilitydatabase.org/mdb-2785/latest.zip"),
    ("iryo", "IRYO", "https://files.mobilitydatabase.org/mdb-3645/latest.zip"),
    ("ie", "Transport for Ireland", "https://files.mobilitydatabase.org/mdb-2364/latest.zip"),
]

# Lo que leen los conversores (el resto del zip no se extrae: shapes.txt son cientos de MB).
FICHEROS = ("stops.txt", "routes.txt", "trips.txt", "stop_times.txt",
            "calendar.txt", "calendar_dates.txt")

UA = "PuertaAPuerta-robot/1.0 (+https://github.com/jorgerray/puerta-a-puerta)"


def log(txt):
    print(txt, file=sys.stderr, flush=True)


def descargar(url, destino, intentos=3, espera=5):
    """Descarga url a destino con urllib; reintenta si sale mal o no es un zip."""
    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    ultimo = None
    for i in range(1, intentos + 1):
        t0 = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=180) as resp, open(destino, "wb") as f:
                shutil.copyfileobj(resp, f, 1 << 20)
            n = destino.stat().st_size
            if not zipfile.is_zipfile(destino):
                raise ValueError("la respuesta no es un zip (%d bytes)" % n)
            log("  descargado %s: %.1f MB en %.0f s" % (destino.name, n / 1048576, time.time() - t0))
            return n
        except Exception as e:  # red, HTTP, zip roto…
            ultimo = e
            log("  fallo %d/%d %s: %s" % (i, intentos, destino.name, str(e)[:160]))
            if i < intentos:
                time.sleep(espera * i)
    raise RuntimeError("No se pudo descargar %s: %s" % (url, ultimo))


# Lo imprescindible en cualquier GTFS; rutas y calendarios son opcionales
# (Cercanías, por ejemplo, publica calendar.txt pero no calendar_dates.txt).
IMPRESCINDIBLES = ("stops.txt", "trips.txt", "stop_times.txt")


def extraer(zip_path, carpeta):
    """Extrae solo las tablas necesarias del zip GTFS a la carpeta."""
    carpeta = Path(carpeta)
    carpeta.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        nombres = {n.split("/")[-1]: n for n in z.namelist() if not n.endswith("/")}
        faltan = [f for f in IMPRESCINDIBLES if f not in nombres]
        if faltan:
            raise RuntimeError("%s no trae: %s" % (zip_path, ", ".join(faltan)))
        for f in FICHEROS:
            if f not in nombres:
                log("    (%s no viene en el zip; el conversor lo trata como opcional)" % f)
                continue
            info = z.getinfo(nombres[f])
            destino = carpeta / f
            with z.open(info) as src, open(destino, "wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
            log("    %s (%.1f MB)" % (f, destino.stat().st_size / 1048576))
    return carpeta


def correr(args):
    """Lanza un conversor y devuelve su stdout (los avisos van a stderr)."""
    t0 = time.time()
    p = subprocess.run([sys.executable] + [str(a) for a in args],
                       capture_output=False, text=True)
    if p.returncode != 0:
        raise RuntimeError("falló %s (código %d)" % (args[0], p.returncode))
    log("  %s terminado en %.0f s" % (Path(args[0]).name, time.time() - t0))


def leer_gz(ruta):
    with gzip.open(ruta, "rt", encoding="utf-8") as f:
        return json.load(f)


def leer_anterior(fuente):
    """Lee el tren.json.gz anterior: ruta local o URL. Si no está, None."""
    if not fuente:
        return None
    try:
        if str(fuente).startswith(("http://", "https://")):
            req = urllib.request.Request(fuente, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=90) as r:
                crudo = r.read()
            datos = json.loads(gzip.decompress(crudo).decode("utf-8"))
        else:
            if not os.path.exists(fuente):
                log("  sin versión anterior en %s" % fuente)
                return None
            datos = leer_gz(fuente)
        log("  versión anterior: %s (%d modelos)" % (fuente, len(datos.get("models", []))))
        return datos
    except Exception as e:
        log("  no se pudo leer la versión anterior (%s): %s" % (str(fuente)[:70], str(e)[:120]))
        return None


def combinar(es_datos, ie_datos, anterior):
    """Junta los modelos de España y de Irlanda. Conserva OUIGO si el nuevo llega vacío."""
    modelos = []
    for m in es_datos.get("models", []):
        if m.get("feed") == "ouigo" and not m.get("S"):
            previo = None
            for pm in (anterior or {}).get("models", []):
                if pm.get("feed") == "ouigo" and pm.get("S"):
                    previo = pm
                    break
            if previo:
                log("  OUIGO: el feed nuevo no trae servicios vigentes (%s..%s); "
                    "se conserva el modelo anterior (%d servicios, hasta %s)"
                    % (m.get("meta", {}).get("desde", ""), m.get("meta", {}).get("hasta", ""),
                       len(previo.get("S", [])), previo.get("meta", {}).get("hasta", "?")))
                modelos.append(previo)
            else:
                log("  OUIGO: el feed nuevo no trae servicios vigentes y no hay modelo anterior: se omite")
            continue
        modelos.append(m)
    modelos.extend(ie_datos.get("models", []))

    sello = ""
    for m in modelos:
        b = (m.get("meta") or {}).get("built") or ""
        if b > sello:
            sello = b
    return {"built": sello, "models": modelos}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1].strip())
    ap.add_argument("--salida", default=str(BASE.parent / "datos" / "tren.json.gz"),
                    help="tren.json.gz combinado a escribir (por defecto datos/tren.json.gz)")
    ap.add_argument("--hoy", default=None, help="AAAAMMDD; por defecto, la fecha de hoy")
    ap.add_argument("--anterior", default=None,
                    help="tren.json.gz anterior (ruta o URL) para conservar OUIGO; por defecto, --salida si existe")
    ap.add_argument("--tmp", default=None, help="carpeta de trabajo (por defecto /tmp/puerta-regenerar)")
    ap.add_argument("--conservar", action="store_true", help="no borrar la carpeta de trabajo al acabar")
    args = ap.parse_args()

    salida = Path(args.salida).resolve()
    anterior_fuente = args.anterior
    if anterior_fuente is None and salida.exists():
        anterior_fuente = str(salida)
    tmp = Path(args.tmp) if args.tmp else Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "puerta-regenerar"
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)

    t0 = time.time()
    log("Puerta a puerta · regeneración de horarios" + (" · hoy %s" % args.hoy if args.hoy else ""))

    try:
        # 1) Descargas ---------------------------------------------------------
        zips = {}
        for clave, etiqueta, url in FEEDS:
            log("Descargando %s…" % etiqueta)
            zips[clave] = tmp / ("%s.zip" % clave)
            descargar(url, zips[clave])

        # 2) Extracción de lo necesario ---------------------------------------
        log("Extrayendo tablas…")
        for clave in ("av", "cer", "ouigo", "iryo", "ie"):
            log("  %s:" % clave)
            extraer(zips[clave], tmp / clave)

        # 3) Conversión --------------------------------------------------------
        log("Convirtiendo España…")
        es_salida = tmp / "tren_es.json.gz"
        args_es = [BASE / "gtfs_a_modelo.py",
                   "--av", tmp / "av", "--cer", tmp / "cer",
                   "--ouigo", tmp / "ouigo", "--iryo", tmp / "iryo",
                   "--salida", es_salida]
        if args.hoy:
            args_es += ["--hoy", args.hoy]
        correr(args_es)

        log("Convirtiendo Irlanda…")
        ie_salida = tmp / "tren_ie.json.gz"
        args_ie = [BASE / "gtfs_irlanda.py", "--feed", tmp / "ie", "--salida", ie_salida]
        if args.hoy:
            args_ie += ["--hoy", args.hoy]
        correr(args_ie)

        # 4) Combinación y escritura ------------------------------------------
        es_datos = leer_gz(es_salida)
        ie_datos = leer_gz(ie_salida)
        previo = leer_anterior(anterior_fuente)
        datos = combinar(es_datos, ie_datos, previo)
        if not datos["models"]:
            raise RuntimeError("no hay ningún modelo que publicar")

        crudo = json.dumps(datos, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        comprimido = gzip.compress(crudo, compresslevel=9, mtime=0)
        salida.parent.mkdir(parents=True, exist_ok=True)
        temporal = salida.with_suffix(salida.suffix + ".tmp")
        temporal.write_bytes(comprimido)
        os.replace(temporal, salida)   # atómico: nunca queda a medias

        log("")
        log("Resultado: %s" % salida)
        log("  built %s · %.0f KB JSON · %.0f KB gzip" % (datos["built"], len(crudo) / 1024,
                                                         len(comprimido) / 1024))
        for m in datos["models"]:
            meta = m.get("meta") or {}
            log("  %-22s servicios=%-6d paradas=%-5d %s..%s (built %s)"
                % (m.get("label", "?"), len(m.get("S", [])), len(m.get("C", [])),
                   meta.get("desde", "?"), meta.get("hasta", "?"), meta.get("built", "?")))
        log("  tiempo total: %.0f s" % (time.time() - t0))
        return 0
    except Exception as e:
        log("ERROR: %s" % e)
        log("No se ha escrito %s: se conserva la versión que ya había." % salida)
        return 1
    finally:
        if not args.conservar:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
