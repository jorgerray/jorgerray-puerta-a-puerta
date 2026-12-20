#!/usr/bin/env python3
"""
GTFS -> modelo compacto de Puerta a puerta
==========================================

Convierte los GTFS de Renfe (AV/LD/MD y Cercanías), OUIGO e IRYO en el
formato que consume el motor de la web:

    { "built": "20261123",
      "models": [ { "label", "op", "link", "C", "K", "P", "S", "meta" } ] }

  C  estaciones            [nombre, ...]
  K  calendarios           [["1111100", "20261123", "20261207", "20261225:0,..."], ...]
  P  patrones (recorridos) [[[estacion, minuto], ...], ...]
  S  servicios             [[patron, salida_min, calendario, linea], ...]

El objetivo es que el navegador pueda cargar meses de horarios en unos cientos
de KB, sin volver a parsear el GTFS.

Uso:
    python3 gtfs_a_modelo.py --av av --cer cer --ouigo ou --iryo ir --salida modelo.json
"""

import argparse
import csv
import gzip
import json
import os
import sys
from datetime import date, datetime, timedelta

DIAS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def leer_csv(ruta):
    """CSV del GTFS: coma, comillas y BOM. Devuelve dict por fila."""
    with open(ruta, newline="", encoding="utf-8-sig") as f:
        r = csv.DictReader(f)
        r.fieldnames = [(c or "").strip() for c in (r.fieldnames or [])]
        for fila in r:
            yield {(k or "").strip(): (v.strip() if isinstance(v, str) else v)
                   for k, v in fila.items() if k is not None}


def minutos(hhmmss):
    """'8:30:00' o '25:10:00' -> minutos desde medianoche (puede pasar de 1440)."""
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
    """
    Convierte un conjunto de fechas en (flags, desde, hasta, excepciones).

    flags es de lunes a domingo. Las excepciones solo recogen los días que no
    siguen el patrón semanal; si son demasiados, se usa flags '0000000' y todas
    las fechas van como excepción (más compacto que un rango lleno de huecos).
    """
    if not fechas:
        return None
    orden = sorted(fechas)
    desde, hasta = orden[0], orden[-1]
    presentes = {f.weekday() for f in orden}
    flags = "".join("1" if i in presentes else "0" for i in range(7))

    # Días que el patrón semanal predice y que no están: excepciones a 0.
    # Días que están y el patrón no predice: excepciones a 1.
    exc = []
    d = desde
    while d <= hasta:
        toca = flags[d.weekday()] == "1"
        esta = d in fechas
        if toca != esta:
            exc.append(f"{d.strftime('%Y%m%d')}:{1 if esta else 0}")
        d += timedelta(days=1)

    # Si el rango es corto y hay muchos huecos, el patrón semanal no compensa.
    total = (hasta - desde).days + 1
    if len(exc) > max(8, total * 0.45):
        flags = "0000000"
        exc = [f"{d.strftime('%Y%m%d')}:1" for d in orden]
        # Si el rango es enorme y las fechas son pocas, no merece la pena.
        if total > len(orden) * 12 and len(orden) > 40:
            flags = "0000000"

    return (flags, desde.strftime("%Y%m%d"), hasta.strftime("%Y%m%d"), ",".join(exc))


def cargar_feed(carpeta, etiqueta, operador, enlace, hoy, meses=14):
    """Devuelve (estaciones, calendarios, patrones, servicios, meta)."""
    stops_p = os.path.join(carpeta, "stops.txt")
    trips_p = os.path.join(carpeta, "trips.txt")
    times_p = os.path.join(carpeta, "stop_times.txt")
    routes_p = os.path.join(carpeta, "routes.txt")
    cal_p = os.path.join(carpeta, "calendar.txt")
    cald_p = os.path.join(carpeta, "calendar_dates.txt")
    for p in (stops_p, trips_p, times_p):
        if not os.path.exists(p):
            raise SystemExit(f"Falta {p}")

    # --- estaciones -------------------------------------------------------
    nombres = {}
    padre = {}
    for f in leer_csv(stops_p):
        sid = f.get("stop_id")
        if not sid:
            continue
        nombres[sid] = f.get("stop_name") or sid
        if f.get("parent_station"):
            padre[sid] = f["parent_station"]

    # --- líneas -----------------------------------------------------------
    lineas = {}
    if os.path.exists(routes_p):
        for f in leer_csv(routes_p):
            rid = f.get("route_id")
            if rid:
                lineas[rid] = (f.get("route_short_name") or f.get("route_long_name") or "").strip()

    # --- calendarios ------------------------------------------------------
    # service_id -> conjunto de fechas (solo el horizonte útil)
    limite = hoy + timedelta(days=30 * meses)
    servicios_fechas = {}

    if os.path.exists(cal_p):
        for f in leer_csv(cal_p):
            sid = f.get("service_id")
            ini, fin = a_fecha(f.get("start_date")), a_fecha(f.get("end_date"))
            if not sid or not ini or not fin:
                continue
            if fin < hoy:
                continue
            ini = max(ini, hoy)
            fin = min(fin, limite)
            if ini > fin:
                continue
            dias = {i for i, d in enumerate(DIAS) if str(f.get(d, "0")).strip() == "1"}
            if not dias:
                continue
            d = ini
            # Rango máximo de 400 días: más allá no aporta y dispara la memoria.
            while d <= fin and (d - ini).days <= 400:
                if d.weekday() in dias:
                    servicios_fechas.setdefault(sid, set()).add(d)
                d += timedelta(days=1)

    if os.path.exists(cald_p):
        for f in leer_csv(cald_p):
            sid = f.get("service_id")
            d = a_fecha(f.get("date"))
            if not sid or not d or d < hoy or d > limite:
                continue
            tipo = str(f.get("exception_type", "")).strip()
            if tipo == "1":
                servicios_fechas.setdefault(sid, set()).add(d)
            elif tipo == "2":
                servicios_fechas.setdefault(sid, set()).discard(d)

    # --- viajes -----------------------------------------------------------
    viaje_info = {}
    for f in leer_csv(trips_p):
        tid = f.get("trip_id")
        if not tid:
            continue
        viaje_info[tid] = (f.get("route_id") or "", f.get("service_id") or "")

    # --- stop_times en streaming -----------------------------------------
    # Se agrupa por trip_id; el fichero viene ordenado, pero no se asume.
    por_viaje = {}
    with open(times_p, newline="", encoding="utf-8-sig") as f:
        r = csv.DictReader(f)
        r.fieldnames = [(c or "").strip() for c in (r.fieldnames or [])]
        for fila in r:
            tid = (fila.get("trip_id") or "").strip()
            if not tid or tid not in viaje_info:
                continue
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
            por_viaje.setdefault(tid, []).append((seq, sid, arr, dep))

    # --- construcción -----------------------------------------------------
    estaciones, idx_est = [], {}
    patrones, idx_pat = [], {}
    calendarios, idx_cal = [], {}
    servicios = []
    # (patron, salida, fechas) -> línea; así se funden los viajes que solo
    # cambian de service_id porque el GTFS parte el calendario por días.
    fusion = {}

    def estacion(sid):
        nombre = nombres.get(sid, sid)
        # Si el stop es un andén hijo de una estación, se usa la estación.
        if sid in padre:
            nombre = nombres.get(padre[sid], nombre)
        clave = nombre.strip()
        if clave not in idx_est:
            idx_est[clave] = len(estaciones)
            estaciones.append(clave)
        return idx_est[clave]

    for tid, paradas in por_viaje.items():
        paradas.sort(key=lambda x: x[0])
        if len(paradas) < 2:
            continue
        # Sin paradas repetidas seguidas (algunos GTFS duplican el mismo andén).
        limpias = []
        for p in paradas:
            if limpias and limpias[-1][1] == p[1]:
                continue
            limpias.append(p)
        if len(limpias) < 2:
            continue
        base = next((p[3] if p[3] is not None else p[2] for p in limpias), None)
        if base is None:
            continue
        recorrido = []
        for (_, sid, arr, dep) in limpias:
            t = dep if dep is not None else arr
            if t is None:
                continue
            recorrido.append((estacion(sid), t - base))
        if len(recorrido) < 2:
            continue
        # Un recorrido con tiempos que retroceden es un GTFS roto: se descarta.
        if any(recorrido[i][1] > recorrido[i + 1][1] for i in range(len(recorrido) - 1)):
            continue
        clave_pat = tuple(recorrido)
        if clave_pat not in idx_pat:
            idx_pat[clave_pat] = len(patrones)
            patrones.append([[e, m] for e, m in recorrido])

        rid, sid = viaje_info[tid]
        fechas = servicios_fechas.get(sid)
        if not fechas:
            continue
        k = (idx_pat[clave_pat], base)
        if k in fusion:
            fusion[k][1] |= fechas
            fusion[k][2].append(tid)        # trip_id para GTFS-Realtime
            if rid and rid not in fusion[k][3]:
                fusion[k][3].append(rid)     # route_id para avisos
        else:
            fusion[k] = [lineas.get(rid, ""), set(fechas), [tid], [rid]]

    for (pat, salida), (linea, fechas, tids, rids) in fusion.items():
        cal = comprimir_fechas(fechas)
        if not cal:
            continue
        if cal not in idx_cal:
            idx_cal[cal] = len(calendarios)
            calendarios.append(list(cal))
        # [pat, salida, calendario, línea, tipo (''), trip_ids, route_ids]
        # Los trip_id enlazan con GTFS-Realtime (gtfsrt.renfe.com) y los
        # route_id con sus avisos. Van como texto separado por «|».
        servicios.append([pat, salida, idx_cal[cal], linea, "",
                          "|".join(sorted(tids)), "|".join(rids)])

    servicios.sort(key=lambda s: (s[3], s[1], s[0]))

    fechas_todas = [d for s in servicios_fechas.values() for d in s]
    meta = {
        "built": hoy.strftime("%Y%m%d"),
        "desde": min(fechas_todas).strftime("%Y%m%d") if fechas_todas else "",
        "hasta": max(fechas_todas).strftime("%Y%m%d") if fechas_todas else "",
    }
    return estaciones, calendarios, patrones, servicios, meta, etiqueta, operador, enlace


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--av")
    ap.add_argument("--cer")
    ap.add_argument("--ouigo")
    ap.add_argument("--iryo")
    ap.add_argument("--salida", required=True)
    ap.add_argument("--hoy", default=None, help="YYYYMMDD; por defecto, hoy")
    ap.add_argument("--meses", type=int, default=14)
    args = ap.parse_args()

    hoy = datetime.strptime(args.hoy, "%Y%m%d").date() if args.hoy else date.today()
    feeds = [
        (args.av, "RENFE AV/LD/MD", "renfe", "https://www.renfe.com/es/es", "avldmd"),
        (args.cer, "RENFE CERCANÍAS", "renfe", "https://www.renfe.com/es/es/cercanias", "cer"),
        (args.ouigo, "OUIGO", "ouigo", "https://www.ouigo.com/es/es", "ouigo"),
        (args.iryo, "IRYO", "iryo", "https://iryo.eu/", "iryo"),
    ]
    modelos = []
    for carpeta, etiqueta, op, enlace, clave in feeds:
        if not carpeta or not os.path.isdir(carpeta):
            continue
        est, cal, pat, srv, meta, etq, oper, enl = cargar_feed(
            carpeta, etiqueta, op, enlace, hoy, args.meses)
        modelos.append({
            "label": etq, "op": oper, "link": enl, "feed": clave,
            "C": est, "K": cal, "P": pat, "S": srv, "meta": meta,
        })
        print(f"{etq:16s} estaciones={len(est):5d} patrones={len(pat):5d} "
              f"servicios={len(srv):6d} calendarios={len(cal):4d} "
              f"fechas={meta['desde']}..{meta['hasta']}", file=sys.stderr)

    salida = {"built": hoy.strftime("%Y%m%d"), "models": modelos}
    crudo = json.dumps(salida, ensure_ascii=False, separators=(",", ":")).encode()
    with open(args.salida, "wb") as f:
        f.write(gzip.compress(crudo, 9))
    print(f"{args.salida}: {len(crudo)/1024:.0f} KB JSON, "
          f"{os.path.getsize(args.salida)/1024:.0f} KB gzip", file=sys.stderr)


if __name__ == "__main__":
    main()