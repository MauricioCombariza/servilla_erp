"""ETL legacy.guiaNNNN → operacion.guias (ola 1, paso 6; docs/diseno_ola1_replicador.md §7.2).

Todo corre en SQL dentro de Postgres (no se traen 1,4 M de filas a Python), en una sola
transacción REPEATABLE READ: ve una foto consistente aunque el replicador esté escribiendo.

Incremental por fila: el replicador pone `_visto_en` en cada fila que escribe. Por tabla se
guarda en operacion._etl el `visto_hasta` (máximo `_visto_en` ya procesado, con el reloj del
replicador) y solo se leen las filas posteriores, y solo de las tablas cuya
`legacy._archivos.ultima_buena` es posterior a la última corrida. La primera vez y una vez al
día se hace una corrida completa.

Reglas:
- Entran las filas vigentes (no borradas) con la misma retención del replicador: la primera
  fecha válida entre f_emi, f_grab y f_ret debe ser >= 2025-01-01.
- Serial repetido: gana el f_emi más reciente; si empata, el _recno mayor (y luego la tabla).
  Todas las versiones van a guias_conflictos con `gana` marcado.
- Sin serial: solo a guias_conflictos.

Para recalcular un ganador no se relee legacy (sus tablas no tienen índice por serial):
las versiones de un serial son las filas cambiadas, la que está en guias y las que están en
guias_conflictos (que guarda la fila completa en `datos`). Si un serial tiene una sola
versión, esa es la de guias.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

log = logging.getLogger(__name__)

DESDE = date(2025, 1, 1)  # retención: en la nube solo 2025 y 2026
FECHAS_RETENCION = ("f_emi", "f_grab", "f_ret")
RE_TABLA = re.compile(r"^guia[0-9]{4}$")
CANDADO = "operacion.etl_guias"
ZONA = ZoneInfo("America/Bogota")
MINUTOS = 10
DESFASE_MIN = 5  # corre a las hh:05, hh:15…: desfasado del ciclo del replicador
HORA_COMPLETA = 3  # 03:05 hora de Bogotá: corrida completa diaria

# Columnas de operacion.guias (igual que la migración 066) → tipo en Postgres
NUCLEO = {
    "orden": "text", "entidad": "text", "no_entidad": "text", "servicio": "text",
    "f_emi": "date", "f_rad": "date", "f_ven": "date", "f_grab": "date",
    "nombred": "text", "identdes": "text", "dirdes1": "text", "dir_ori": "text",
    "dir_num": "text", "dir_pred": "text", "barrd1": "text", "ciudad1": "text",
    "dpto1": "text", "teled1": "text", "oficina": "text", "empresa": "text",
    "cod_sec": "text", "ruta": "text", "costado": "text", "planilla": "text",
    "cod_men": "text", "f_lleva": "date", "valor": "numeric", "peso_volum": "numeric",
    "est_his": "text", "comentario": "text",
}
ADMINISTRATIVA = {
    "retorno": "text", "cod_mot": "text", "motivo": "text", "f_ret": "date",
    "lote": "text", "usua_ret": "text",
}
ESCANEO = {
    "ret_esc": "text", "cod_esc": "text", "mot_esc": "text", "f_esc": "date",
    "lot_esc": "text", "imagen": "text", "drive": "text",
}
COLUMNAS = {**NUCLEO, **ADMINISTRATIVA, **ESCANEO}

# Propias de un cliente (BCS de 8853, recaudo de 8851) → datos_cliente JSONB, tal cual.
# No van los campos 100 % vacíos del perfil (cedula_bcs, tel_bcs, tipo_envio, producto, nombre).
CLIENTE = (
    "est_bcs", "mot_bcs", "f_rec", "f_ges", "num_guia",
    "nom_bcs", "dir_bcs", "bar_bcs", "ciu_bcs", "dpto_bcs", "courrier", "consecut", "remision",
    "contenido", "cant_prod", "a_recaudar", "recaudado", "tipo_pago", "ref_pago", "reportado",
    "fec_repor", "cant",
)

# Lo que se copia a operacion.guias (sin id ni actualizado)
CARGA = ["serial", *COLUMNAS, "datos_cliente", "tabla_legacy", "recno_legacy", "hash_legacy"]

_NUM = r"^\s*-?[0-9]+(\.[0-9]+)?\s*$"


def _id(nombre: str) -> str:
    return '"' + nombre.replace('"', '""') + '"'


def _lista(cols, prefijo: str = "") -> str:
    return ", ".join(prefijo + _id(c) for c in cols)


def _expr(col: str, origen: str | None, destino: str) -> str:
    """Expresión que lleva la columna de legacy al tipo de operacion.guias."""
    if origen is None:
        return f"NULL::{destino}"
    c = _id(col)
    if origen == destino:
        return c
    if destino == "text":
        return f"{c}::text"
    if destino == "numeric" and origen == "text":
        return f"CASE WHEN {c} ~ '{_NUM}' THEN {c}::numeric END"
    if destino == "numeric" and origen in ("integer", "bigint", "smallint", "double precision"):
        return f"{c}::numeric"
    if destino == "date" and origen.startswith("timestamp"):
        return f"{c}::date"
    log.warning("etl_guias: %s es %s y en operacion.guias es %s; queda NULL", col, origen, destino)
    return f"NULL::{destino}"


@dataclass
class Resultado:
    completa: bool
    tablas: list[str] = field(default_factory=list)  # las que se procesaron
    candidatas: int = 0  # filas de legacy leídas
    escritas: int = 0  # insertadas o actualizadas en guias
    borradas: int = 0  # quitadas de guias
    repetidos: int = 0  # versiones en guias_conflictos al final
    sin_serial: int = 0
    segundos: float = 0.0
    omitida: bool = False  # otra corrida tenía el candado


async def _tablas_legacy(c: AsyncConnection) -> dict[str, dict[str, str]]:
    """Tablas guiaNNNN de legacy con sus columnas (nombre → tipo)."""
    filas = await c.execute(text("""
        SELECT cl.relname, a.attname, format_type(a.atttypid, a.atttypmod)
          FROM pg_class cl
          JOIN pg_namespace n ON n.oid = cl.relnamespace
          JOIN pg_attribute a ON a.attrelid = cl.oid AND a.attnum > 0 AND NOT a.attisdropped
         WHERE n.nspname = 'legacy' AND cl.relkind = 'r' AND cl.relname ~ '^guia[0-9]{4}$'
    """))
    tablas: dict[str, dict[str, str]] = {}
    for tabla, col, tipo in filas:
        if RE_TABLA.match(tabla):
            # numeric(10,2) → numeric: lo que importa es la familia
            tablas.setdefault(tabla, {})[col] = tipo.split("(")[0]
    return tablas


def _select_candidatas(tabla: str, cols: dict[str, str], con_desde: bool) -> str | None:
    if "serial" not in cols:
        log.warning("etl_guias: legacy.%s no tiene serial; se omite", tabla)
        return None
    exprs = {n: _expr(n, cols.get(n), t) for n, t in COLUMNAS.items()}
    fechas = [exprs[f] for f in FECHAS_RETENCION if f in cols]
    retencion = f"COALESCE({', '.join(fechas)}) >= :desde" if fechas else "false"
    cliente = [c for c in CLIENTE if c in cols]
    datos = (
        "NULLIF(jsonb_strip_nulls(jsonb_build_object("
        + ", ".join(f"'{c}', {_id(c)}" for c in cliente)
        + ")), '{}'::jsonb)"
    ) if cliente else "NULL::jsonb"
    donde = "_visto_en <= :hasta" + (" AND _visto_en > :desde_visto" if con_desde else "")
    return f"""
        INSERT INTO _cand ({_lista(CARGA)}, valido)
        SELECT NULLIF(btrim({_id('serial')}::text), ''),
               {', '.join(exprs[n] for n in COLUMNAS)},
               {datos}, :tabla, _recno, _hash,
               (NOT _borrado AND COALESCE({retencion}, false))
          FROM legacy.{_id(tabla)}
         WHERE {donde}
    """


async def correr(engine: AsyncEngine, completa: bool = False) -> Resultado:
    """Una corrida del ETL. completa=True relee todas las filas de todas las tablas."""
    inicio = time.monotonic()
    res = Resultado(completa=completa)
    async with engine.connect() as conexion:
        c = await conexion.execution_options(isolation_level="REPEATABLE READ")
        async with c.begin():
            if not await c.scalar(text("SELECT pg_try_advisory_xact_lock(hashtext(:k))"), {"k": CANDADO}):
                res.omitida = True
                return res
            await _correr(c, res)
    res.segundos = round(time.monotonic() - inicio, 2)
    return res


async def _correr(c: AsyncConnection, res: Resultado) -> None:
    tablas = await _tablas_legacy(c)
    estado = {t: (u, v) for t, u, v in await c.execute(
        text("SELECT tabla, ultima_corrida, visto_hasta FROM operacion._etl"))}
    buena = {t: u for t, u in await c.execute(
        text("SELECT tabla, ultima_buena FROM legacy._archivos"))}
    ahora = await c.scalar(text("SELECT now()"))

    await c.execute(text(
        f"CREATE TEMP TABLE _cand ON COMMIT DROP AS SELECT {_lista(CARGA)}, true AS valido "
        "FROM operacion.guias WITH NO DATA"))
    await c.execute(text(
        f"CREATE TEMP TABLE _pool ON COMMIT DROP AS SELECT {_lista(CARGA)} FROM operacion.guias WITH NO DATA"))
    await c.execute(text("CREATE TEMP TABLE _origen (tabla_legacy text, recno_legacy integer) ON COMMIT DROP"))

    hastas: dict[str, datetime | None] = {}
    for tabla, cols in sorted(tablas.items()):
        previo = estado.get(tabla)
        incremental = not res.completa and previo is not None
        if incremental and not (buena.get(tabla) and buena[tabla] > previo[0]):
            continue  # el replicador no la tocó desde la última corrida
        hasta = await c.scalar(text(f"SELECT max(_visto_en) FROM legacy.{_id(tabla)}"))
        hastas[tabla] = hasta
        res.tablas.append(tabla)
        desde_visto = previo[1] if incremental else None
        sql = _select_candidatas(tabla, cols, con_desde=desde_visto is not None)
        if sql is None or hasta is None:
            continue
        params = {"tabla": tabla, "desde": DESDE, "hasta": hasta}
        if desde_visto is not None:
            params["desde_visto"] = desde_visto
        r = await c.execute(text(sql), params)
        res.candidatas += r.rowcount
        # Filas que estaban en operacion y ya no existen en legacy (PACK, retención, recorte)
        await c.execute(text(f"""
            INSERT INTO _origen
            SELECT x.tabla_legacy, x.recno_legacy
              FROM (SELECT tabla_legacy, recno_legacy FROM operacion.guias WHERE tabla_legacy = :tabla
                    UNION
                    SELECT tabla_legacy, recno_legacy FROM operacion.guias_conflictos WHERE tabla_legacy = :tabla) x
             WHERE NOT EXISTS (SELECT 1 FROM legacy.{_id(tabla)} l WHERE l._recno = x.recno_legacy)
        """), {"tabla": tabla})

    if res.completa:
        # Tablas que desaparecieron de legacy: sus filas salen
        await c.execute(text("""
            INSERT INTO _origen
            SELECT tabla_legacy, recno_legacy FROM operacion.guias WHERE NOT (tabla_legacy = ANY(:t))
            UNION
            SELECT tabla_legacy, recno_legacy FROM operacion.guias_conflictos WHERE NOT (tabla_legacy = ANY(:t))
        """), {"t": list(tablas)})

    if res.tablas:
        await _aplicar(c, res)
        await c.execute(text("""
            INSERT INTO operacion._etl (tabla, ultima_corrida, visto_hasta, filas)
            SELECT t.tabla, :ahora, t.hasta,
                   (SELECT count(*) FROM operacion.guias g WHERE g.tabla_legacy = t.tabla)
              FROM unnest(CAST(:tablas AS text[]), CAST(:hastas AS timestamptz[])) AS t(tabla, hasta)
            ON CONFLICT (tabla) DO UPDATE SET ultima_corrida = EXCLUDED.ultima_corrida,
                   visto_hasta = COALESCE(EXCLUDED.visto_hasta, operacion._etl.visto_hasta),
                   filas = EXCLUDED.filas
        """), {"ahora": ahora, "tablas": res.tablas, "hastas": [hastas[t] for t in res.tablas]})

    res.repetidos = await c.scalar(text(
        "SELECT count(*) FROM operacion.guias_conflictos WHERE motivo = 'repetido'"))
    res.sin_serial = await c.scalar(text(
        "SELECT count(*) FROM operacion.guias_conflictos WHERE motivo = 'sin_serial'"))


async def _aplicar(c: AsyncConnection, res: Resultado) -> None:
    carga = _lista(CARGA)
    misma_origen = "o.tabla_legacy = {a}.tabla_legacy AND o.recno_legacy = {a}.recno_legacy"
    pasos = [
        "INSERT INTO _origen SELECT tabla_legacy, recno_legacy FROM _cand",
        "CREATE INDEX ON _origen (tabla_legacy, recno_legacy)",
        "ANALYZE _cand", "ANALYZE _origen",
        # Seriales tocados: los nuevos y los que tenían las filas cambiadas o desaparecidas
        """CREATE TEMP TABLE _afectados ON COMMIT DROP AS
           SELECT serial FROM _cand WHERE serial IS NOT NULL
           UNION SELECT g.serial FROM operacion.guias g JOIN _origen o USING (tabla_legacy, recno_legacy)
           UNION SELECT k.serial FROM operacion.guias_conflictos k JOIN _origen o USING (tabla_legacy, recno_legacy)
                 WHERE k.serial IS NOT NULL""",
        "CREATE UNIQUE INDEX ON _afectados (serial)",
        "ANALYZE _afectados",
        # Versiones de cada serial tocado: las cambiadas vigentes…
        f"INSERT INTO _pool ({carga}) SELECT {carga} FROM _cand WHERE valido AND serial IS NOT NULL",
        # …la que está en guias, si su fila no cambió…
        f"""INSERT INTO _pool ({carga})
            SELECT {_lista(CARGA, 'g.')} FROM operacion.guias g JOIN _afectados USING (serial)
             WHERE NOT EXISTS (SELECT 1 FROM _origen o WHERE {misma_origen.format(a='g')})""",
        # …y las demás versiones repetidas que no cambiaron (fila completa en datos)
        f"""INSERT INTO _pool ({carga})
            SELECT {_lista(CARGA, 'r.')}
              FROM operacion.guias_conflictos k JOIN _afectados USING (serial),
                   jsonb_populate_record(NULL::pg_temp._pool, k.datos) r
             WHERE k.motivo = 'repetido'
               AND NOT EXISTS (SELECT 1 FROM _origen o WHERE {misma_origen.format(a='k')})
               AND NOT EXISTS (SELECT 1 FROM _pool p WHERE p.tabla_legacy = k.tabla_legacy
                                                     AND p.recno_legacy = k.recno_legacy)""",
        "ANALYZE _pool",
        """CREATE TEMP TABLE _ganadores ON COMMIT DROP AS
           SELECT DISTINCT ON (serial) * FROM _pool
            ORDER BY serial, f_emi DESC NULLS LAST, recno_legacy DESC, tabla_legacy DESC""",
    ]
    for p in pasos:
        await c.execute(text(p))

    sets = ", ".join(f"{_id(n)} = EXCLUDED.{_id(n)}" for n in CARGA if n != "serial")
    r = await c.execute(text(f"""
        INSERT INTO operacion.guias ({carga}) SELECT {carga} FROM _ganadores
        ON CONFLICT (serial) DO UPDATE SET {sets}, actualizado = now()
         WHERE (operacion.guias.hash_legacy, operacion.guias.tabla_legacy, operacion.guias.recno_legacy)
               IS DISTINCT FROM (EXCLUDED.hash_legacy, EXCLUDED.tabla_legacy, EXCLUDED.recno_legacy)
    """))
    res.escritas = r.rowcount
    r = await c.execute(text("""
        DELETE FROM operacion.guias g USING _afectados a
         WHERE g.serial = a.serial AND NOT EXISTS (SELECT 1 FROM _ganadores w WHERE w.serial = g.serial)
    """))
    res.borradas = r.rowcount

    await c.execute(text("""
        DELETE FROM operacion.guias_conflictos k
         WHERE k.serial IN (SELECT serial FROM _afectados)
            OR EXISTS (SELECT 1 FROM _origen o WHERE o.tabla_legacy = k.tabla_legacy
                                               AND o.recno_legacy = k.recno_legacy)
    """))
    await c.execute(text("""
        INSERT INTO operacion.guias_conflictos (tabla_legacy, recno_legacy, serial, hash_legacy, f_emi, motivo, gana, datos)
        SELECT p.tabla_legacy, p.recno_legacy, p.serial, p.hash_legacy, p.f_emi, 'repetido',
               (w.tabla_legacy = p.tabla_legacy AND w.recno_legacy = p.recno_legacy), to_jsonb(p)
          FROM _pool p JOIN _ganadores w USING (serial)
         WHERE p.serial IN (SELECT serial FROM _pool GROUP BY serial HAVING count(*) > 1)
    """))
    await c.execute(text("""
        INSERT INTO operacion.guias_conflictos (tabla_legacy, recno_legacy, serial, hash_legacy, f_emi, motivo, gana, datos)
        SELECT tabla_legacy, recno_legacy, NULL, hash_legacy, f_emi, 'sin_serial', false, to_jsonb(k) - 'valido'
          FROM _cand k WHERE valido AND serial IS NULL
    """))


def _espera(ahora: datetime) -> float:
    """Segundos hasta el próximo minuto con resto DESFASE_MIN de MINUTOS (hh:05, hh:15…)."""
    base = ahora.replace(second=0, microsecond=0)
    m = base.minute
    falta = (DESFASE_MIN - m) % MINUTOS or MINUTOS
    return (base + timedelta(minutes=falta) - ahora).total_seconds()


async def ciclo(engine: AsyncEngine) -> None:
    """Corre el ETL cada 10 min; a las 03:05 (Bogotá) hace la corrida completa del día."""
    log.info("etl_guias: ciclo iniciado (cada %d min, desfase %d)", MINUTOS, DESFASE_MIN)
    while True:
        await asyncio.sleep(_espera(datetime.now(ZONA)))
        ahora = datetime.now(ZONA)
        completa = ahora.hour == HORA_COMPLETA and ahora.minute < MINUTOS
        try:
            r = await correr(engine, completa=completa)
            if r.omitida:
                log.info("etl_guias: otra corrida tiene el candado; se salta")
            elif r.tablas:
                log.info("etl_guias: %s", r)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("etl_guias: la corrida falló; se reintenta en la siguiente")
