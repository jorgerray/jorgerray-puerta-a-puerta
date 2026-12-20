#!/usr/bin/env python3
"""
GTFS de Irlanda -> modelo compacto de Puerta a puerta
=====================================================

El feed nacional de Transport for Ireland (NTA) es enorme: 9,1 millones de
filas en stop_times.txt y 266.000 viajes. Cargarlo entero en memoria no cabe,
así que este conversor trabaja en streaming: lee stop_times.txt una sola vez,
agrupando por trip_id consecutivo (el fichero viene ordenado).

Salida: mismo formato que gtfs_a_modelo.py, un modelo más en la lista.

    python3 gtfs_irlanda.py --feed ie --salida datos/tren_ie.json.gz --hoy 20261127
"""

import argparse
import csv
import gzip
import json
import os
import sys
from datetime import date, datetime, timedelta

DIAS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]

# El feed de la NTA nombra las paradas del aeropuerto de Dublín como
# «Airport Zone 10»…«Airport Zone 16», sin decir de qué aeropuerto son: en el
# planificador eso no dice nada. Se renombran aquí, con las coordenadas
# comprobadas (53.428, -6.242 es DUB).
RENOMBRES = {
    "Airport Zone 10": "Dublin Airport",
    "Airport Zone 11": "Dublin Airport",
    "Airport Zone 12": "Dublin Airport",
    "Airport Zone 13": "Dublin Airport",
    "Airport Zone 14": "Dublin Airport",
    "Airport Zone 15": "Dublin Airport",
    "Airport Zone 16": "Dublin Airport",
    "Ireland W Airport": "Ireland West Airport Knock",
}


def leer_csv(ruta):
    with open(ruta, newline="", encoding="utf-8-sig") as f:
        r = csv.DictReader(f)
        r.fieldnames = [(c or "").strip() for c in (r.fieldnames or [])]
        for fila in r:
            yield {(k or "").strip(): (v.strip() if isinstance(v, str) else v)
                   for k, v in fila.items() if k is not None}


def minutos(hhmmss):
    if not hhmmss:
        return None
    p = hhmmss.split(":")
    if len(p) < 2:
        return None
    try:
        h, m = int(p[0]), int(p[1])
        s = int(p[2]) if len(p) > 2 and p[2] else 0
    except ValueError:
        return None
    return h * 60 + m + (1 if s >= 30 else 0)


def a_fecha(txt):
    try:
        return datetime.strptime(txt, "%Y%m%d").date()
    except (TypeError, ValueError):
        return None


def comprimir_fechas(fechas):
    """Igual que en el conversor español: patrón semanal + excepciones."""
    if not fechas:
        return None
    orden = sorted(fechas)
    desde, hasta = orden[0], orden[-1]
    presentes = {f.weekday() for f in orden}
    flags = "".join("1" if i in presentes else "0" for i in range(7))
    exc = []
    d = desde
    while d <= hasta:
        toca = flags[d.weekday()] == "1"
        esta = d in fechas
        if toca != esta:
            exc.append("%s:%d" % (d.strftime("%Y%m%d"), 1 if esta else 0))
        d += timedelta(days=1)
    total = (hasta - desde).days + 1
    if len(exc) > max(8, total * 0.45):
        flags = "0000000"
        exc = ["%s:1" % d.strftime("%Y%m%d") for d in orden]
    return (flags, desde.strftime("%Y%m%d"), hasta.strftime("%Y%m%d"), ",".join(exc))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--feed", required=True, help="carpeta con el GTFS descomprimido")
    ap.add_argument("--salida", required=True)
    ap.add_argument("--hoy", default=None)
    ap.add_argument("--meses", type=int, default=13)
    ap.add_argument("--solo-interurbano", action="store_true",
                    help="descarta rutas urbanas (menos peso, menos cobertura local)")
    args = ap.parse_args()

    hoy = datetime.strptime(args.hoy, "%Y%m%d").date() if args.hoy else date.today()
    limite = hoy + timedelta(days=30 * args.meses)
    c = args.feed

    # --- paradas: nombre y estación padre ---------------------------------
    nombres, padre = {}, {}
    for f in leer_csv(os.path.join(c, "stops.txt")):
        sid = f.get("stop_id")
        if not sid:
            continue
        nombres[sid] = RENOMBRES.get((f.get("stop_name") or "").strip(),
                                     f.get("stop_name") or sid)
        if f.get("parent_station"):
            padre[sid] = f["parent_station"]
    print("paradas:", len(nombres), file=sys.stderr)

    # --- líneas ------------------------------------------------------------
    lineas, tipos = {}, {}
    for f in leer_csv(os.path.join(c, "routes.txt")):
        rid = f.get("route_id")
        if not rid:
            continue
        corto = (f.get("route_short_name") or "").strip()
        largo = (f.get("route_long_name") or "").strip()
        lineas[rid] = corto or largo
        tipos[rid] = f.get("route_type") or "3"
    print("líneas:", len(lineas), file=sys.stderr)

    # --- calendarios -------------------------------------------------------
    servicios_fechas = {}
    for f in leer_csv(os.path.join(c, "calendar.txt")):
        sid = f.get("service_id")
        ini, fin = a_fecha(f.get("start_date")), a_fecha(f.get("end_date"))
        if not sid or not ini or not fin or fin < hoy:
            continue
        ini, fin = max(ini, hoy), min(fin, limite)
        if ini > fin:
            continue
        dias = {i for i, d in enumerate(DIAS) if str(f.get(d, "0")).strip() == "1"}
        if not dias:
            continue
        d = ini
        while d <= fin and (d - ini).days <= 400:
            if d.weekday() in dias:
                servicios_fechas.setdefault(sid, set()).add(d)
            d += timedelta(days=1)
    for f in leer_csv(os.path.join(c, "calendar_dates.txt")):
        sid = f.get("service_id")
        d = a_fecha(f.get("date"))
        if not sid or not d or d < hoy or d > limite:
            continue
        tipo = str(f.get("exception_type", "")).strip()
        if tipo == "1":
            servicios_fechas.setdefault(sid, set()).add(d)
        elif tipo == "2":
            servicios_fechas.setdefault(sid, set()).discard(d)
    print("servicios de calendario:", len(servicios_fechas), file=sys.stderr)

    # --- viajes ------------------------------------------------------------
    viaje_info = {}
    for f in leer_csv(os.path.join(c, "trips.txt")):
        tid = f.get("trip_id")
        if tid:
            viaje_info[tid] = (f.get("route_id") or "", f.get("service_id") or "")
    print("viajes:", len(viaje_info), file=sys.stderr)

    # --- construcción ------------------------------------------------------
    estaciones, idx_est = [], {}
    patrones, idx_pat = [], {}
    calendarios, idx_cal = [], {}
    fusion = {}
    procesados = descartados = 0

    def estacion(sid):
        nombre = nombres.get(sid, sid)
        if sid in padre:
            nombre = nombres.get(padre[sid], nombre)
        clave = nombre.strip()
        if clave not in idx_est:
            idx_est[clave] = len(estaciones)
            estaciones.append(clave)
        return idx_est[clave]

    def cerrar(tid, paradas):
        """Convierte las paradas de un viaje en patrón + servicio."""
        nonlocal procesados, descartados
        if len(paradas) < 2:
            descartados += 1
            return
        paradas.sort(key=lambda x: x[0])
        limpias = []
        for p in paradas:
            if limpias and limpias[-1][1] == p[1]:
                continue
            limpias.append(p)
        if len(limpias) < 2:
            descartados += 1
            return
        base = next((p[3] if p[3] is not None else p[2] for p in limpias), None)
        if base is None:
            descartados += 1
            return
        recorrido = []
        for (_, sid, arr, dep) in limpias:
            t = dep if dep is not None else arr
            if t is None:
                continue
            recorrido.append((estacion(sid), t - base))
        if len(recorrido) < 2:
            descartados += 1
            return
        if any(recorrido[i][1] > recorrido[i + 1][1] for i in range(len(recorrido) - 1)):
            descartados += 1
            return
        clave = tuple(recorrido)
        if clave not in idx_pat:
            idx_pat[clave] = len(patrones)
            patrones.append([[e, m] for e, m in recorrido])
        rid, sid = viaje_info[tid]
        fechas = servicios_fechas.get(sid)
        if not fechas:
            descartados += 1
            return
        k = (idx_pat[clave], base)
        if k in fusion:
            fusion[k][1] |= fechas
        else:
            fusion[k] = [lineas.get(rid, ""), set(fechas), rid, tipos.get(rid, "3")]
        procesados += 1

    # stop_times.txt en streaming, agrupando por trip_id consecutivo.
    actual, buffer = None, []
    with open(os.path.join(c, "stop_times.txt"), newline="", encoding="utf-8-sig") as fh:
        r = csv.DictReader(fh)
        r.fieldnames = [(x or "").strip() for x in (r.fieldnames or [])]
        for fila in r:
            tid = (fila.get("trip_id") or "").strip()
            if not tid or tid not in viaje_info:
                continue
            if tid != actual:
                if actual is not None:
                    cerrar(actual, buffer)
                actual, buffer = tid, []
            sid = (fila.get("stop_id") or "").strip()
            if not sid:
                continue
            arr = minutos(fila.get("arrival_time"))
            dep = minutos(fila.get("departure_time"))
            if arr is None and dep is None:
                continue
            try:
                seq = int(fila.get("stop_sequence") or 0)
            except ValueError:
                seq = 0
            buffer.append((seq, sid, arr, dep))
    if actual is not None:
        cerrar(actual, buffer)

    print("viajes usados:", procesados, "descartados:", descartados, file=sys.stderr)

    servicios = []
    for (pat, salida), (linea, fechas, rid, tipo) in fusion.items():
        cal = comprimir_fechas(fechas)
        if not cal:
            continue
        if cal not in idx_cal:
            idx_cal[cal] = len(calendarios)
            calendarios.append(list(cal))
        servicios.append([pat, salida, idx_cal[cal], linea, tipo])
    servicios.sort(key=lambda s: (s[3], s[1], s[0]))

    fechas_todas = [d for s in servicios_fechas.values() for d in s]
    meta = {
        "built": hoy.strftime("%Y%m%d"),
        "desde": min(fechas_todas).strftime("%Y%m%d") if fechas_todas else "",
        "hasta": max(fechas_todas).strftime("%Y%m%d") if fechas_todas else "",
    }
    # Un solo modelo; cada servicio lleva su tipo de ruta en la 5.ª posición
    # (0 tranvía, 2 tren, 3 bus) para que el motor sepa qué medio es.
    modelo = {
        "label": "TRANSPORT FOR IRELAND",
        "op": "tfi",
        "link": "https://www.transportforireland.ie/",
        "feed": "ie",
        "C": estaciones, "K": calendarios, "P": patrones, "S": servicios,
        "meta": meta,
    }
    print("estaciones=%d patrones=%d servicios=%d calendarios=%d fechas=%s..%s"
          % (len(estaciones), len(patrones), len(servicios), len(calendarios),
             meta["desde"], meta["hasta"]), file=sys.stderr)

    crudo = json.dumps({"built": meta["built"], "models": [modelo]},
                       ensure_ascii=False, separators=(",", ":")).encode()
    with open(args.salida, "wb") as f:
        f.write(gzip.compress(crudo, 9))
    print("%s: %.0f KB JSON, %.0f KB gzip" % (
        args.salida, len(crudo) / 1024, os.path.getsize(args.salida) / 1024), file=sys.stderr)


if __name__ == "__main__":
    main()