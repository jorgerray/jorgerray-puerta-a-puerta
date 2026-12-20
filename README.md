# Puerta a puerta · robot de horarios

Este repositorio regenera a diario los horarios de **Puerta a puerta**
(el planificador de viajes «vuelos + tren o bus») y publica el resultado en
la rama `feed` y en esta dirección estable:

```
https://raw.githubusercontent.com/jorgerray/puerta-a-puerta/feed/tren.json.gz
```

La web lo comprueba como mucho una vez cada 2 días por navegador, guarda la
copia y ofrece «recargar» cuando hay una versión más nueva.

## Qué contiene

| Ruta | Qué es |
|---|---|
| `.github/workflows/regenerar.yml` | Tarea diaria (05:00 UTC = 06:00 en Madrid; también a mano con *Run workflow*) |
| `build/regenerar.py` | Orquestador: descarga los 5 GTFS, convierte y combina |
| `build/gtfs_a_modelo.py` | Conversor España → modelo compacto |
| `build/gtfs_irlanda.py` | Conversor Transport for Ireland (en streaming) |
| `semilla/tren.json.gz` | Última versión buena para la primera ejecución y como red de seguridad de OUIGO |

Los tres scripts de `build/` se copian del proyecto Puerta a puerta con
`python3 build/preparar_robot.py`. No se editan aquí.

## Qué hace cada ejecución

1. Descarga los cinco GTFS públicos (~185 MB):
   - RENFE AV/LD/MD — `ssl.renfe.com/gtransit/Fichero_AV_LD/google_transit.zip`
   - RENFE Cercanías — `ssl.renfe.com/ftransit/Fichero_CER_FOMENTO/fomento_transit.zip`
   - OUIGO — `files.mobilitydatabase.org/mdb-2785/latest.zip`
   - IRYO — `files.mobilitydatabase.org/mdb-3645/latest.zip`
   - Transport for Ireland — `files.mobilitydatabase.org/mdb-2364/latest.zip`
2. Convierte España e Irlanda (aprox. 1 min 30 s en total).
3. Combina los cinco modelos en `tren.json.gz` (≈ 2,3 MB).
4. Fuerza la publicación en la rama `feed` (`tren.json.gz` en la raíz).

Si una descarga falla tras 3 intentos, el trabajo termina en error y **no**
publica nada: la versión anterior sigue servida. Si el feed de OUIGO llega
vacío o caducado (desde diciembre de 2026), se conserva su modelo del archivo
anterior (o de `semilla/tren.json.gz` en la primera ejecución).

## Puesta en marcha (solo la primera vez)

1. En GitHub, crea un repositorio público llamado **`puerta-a-puerta`** en tu
   cuenta (`jorgerray`). Si le pones otro nombre, edita en el proyecto
   `URL_TREN_POR_DEFECTO` o crea la propiedad **`URL_TREN`** con
   `https://raw.githubusercontent.com/<tu-usuario>/<tu-repo>/feed/tren.json.gz`.
2. Sube el contenido de la carpeta `robot/` a la raíz del repositorio
   (incluida la carpeta oculta `.github`).
3. Ve a la pestaña **Actions** y ejecuta **Regenerar horarios → Run workflow**
   para la primera publicación. Tarda unos 3 minutos.
4. Comprueba que `https://raw.githubusercontent.com/jorgerray/puerta-a-puerta/feed/tren.json.gz`
   devuelve un archivo (≈ 2,3 MB). En la web de Puerta a puerta, al abrirla
   con esa URL configurada, el pie dirá la fecha que trae el archivo.

## Si algo va mal

- **Actions en rojo**: abre el registro. Lo normal es un feed que no responde;
  se reintenta a los dos días (o con *Run workflow*). No se ha publicado nada
  dañado.
- **OUIGO sin datos**: su feed llega vacío; el pie de la web lo dice
  («sin datos vigentes de OUIGO»). Es esperado y no rompe nada.
- **La web no ve la versión nueva**: la comprobación es como mucho cada
  2 días por navegador; las copias viejas de la página se refrescan al
  recargar (el parámetro `t=` evita la caché).

## Fuentes y licencias

- Renfe Operadora (GTFS público).
- IRYO y OUIGO (Mobility Database, `mdb-3645` y `mdb-2785`).
- Transport for Ireland / National Transport Authority (CC BY 4.0).

Los autobuses españoles (14 operadores) NO entran en este robot: viven en
`DatosBus.html` dentro del propio proyecto.
