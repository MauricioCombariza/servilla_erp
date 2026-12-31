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

S6 (§7.3): los campos personales (cifrado_s6.CIFRADAS) se cifran ya al leer legacy, así
que en las tablas temporales, en guias y en guias_conflictos.datos solo hay texto cifrado.
Si la fila no cambió desde la corrida anterior (mismo hash y misma versión de llave), se
reutiliza el cifrado que ya está en guias: la corrida completa diaria no recifra 1,4 M de
filas. Si cambia la versión de la llave, el ETL relee completa cada tabla y recifra todo.
Sin llaves no corre.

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
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.services import cifrado_s6
from app.services.cifrado_s6 import CIFRADAS, CLIENTE_CIFRADAS, OPCIONES, Llaves

log = logging.getLogger(__name__)

DESDE = date(2025, 1, 1)  # retención: en la nube solo 2025 y 2026
FECHAS_RETENCION = ("f_emi", "f_grab", "f_ret")
RE_TABLA = re.compile(r"^guia[0-9]{4}$")
CANDADO = "operacion.etl_guias"
ZONA = ZoneInfo("America/Bogota")
MINUTOS = 2  # si el replicador no tocó ninguna tabla desde la última corrida, no lee nada
DESFASE_MIN = 5  # corre en los minutos impares (hh:01, hh:03…)
HORA_COMPLETA = 3  # la primera corrida de las 3 a. m. (Bogotá) es la completa del día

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

# Lo que se copia a operacion.guias (sin id ni actualizado): los campos personales van
# solo cifrados (<campo>_c) y con su índice ciego (<campo>_ix).
INDICES = tuple(cifrado_s6.INDICES)
CARGA = [
    "serial", *(n for n in COLUMNAS if n not in CIFRADAS),
    *(f"{n}_c" for n in CIFRADAS), *(f"{n}_ix" for n in INDICES), "clave_arrastre", "dirdes1_ix", "llave_version",
    "datos_cliente", "tabla_legacy", "recno_legacy", "hash_legacy",
]
_NORMALIZA = {"cedula": cifrado_s6.sql_norm_cedula, "telefono": cifrado_s6.sql_norm_telefono}

_NUM = r"^\s*-?[0-9]+(\.[0-9]+)?\s*$"


def _id(nombre: str) -> str:
    return '"' + nombre.replace('"', '""') + '"'


def _lista(cols, prefijo: str = "") -> str:
    return ", ".join(prefijo + _id(c) for c in cols)


def _expr(col: str, origen: str | None, destino: str) -> str:
    """Expresión que lleva la columna l.<col> de legacy al tipo de operacion.guias."""
    if origen is None:
        return f"NULL::{destino}"
    c = "l." + _id(col)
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
    cifradas: int = 0  # filas de legacy que se cifraron (las demás reutilizaron su cifrado)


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

    valido = f"(NOT l._borrado AND COALESCE({retencion}, false))"

    # Reutiliza el cifrado de guias si la fila no cambió (g.id no nulo); las que no entran
    # (borradas o fuera de retención) no se cifran: solo sirven para sacarlas de operacion.
    def cifra(expr: str) -> str:
        return f"pgp_sym_encrypt(NULLIF({expr}, ''), :llave, '{OPCIONES}')"

    def reusa(columna: str, nuevo: str) -> str:
        return f"CASE WHEN g.id IS NOT NULL THEN g.{_id(columna)} WHEN NOT {valido} THEN NULL ELSE {nuevo} END"

    cifradas = [reusa(f"{n}_c", cifra(exprs[n])) for n in CIFRADAS]
    indices = [reusa(f"{n}_ix", f"hmac({_NORMALIZA[cifrado_s6.INDICES[n]](exprs[n])}, :llave_indice, 'sha256')")
               for n in INDICES]
    # Sin `reusa`: la de una guía que todavía no la tiene se calcula aquí
    clave = f"""CASE WHEN g.clave_arrastre IS NOT NULL THEN g.clave_arrastre WHEN {valido} THEN
                {cifrado_s6.sql_clave_arrastre(exprs['no_entidad'], exprs['identdes'], exprs['nombred'])} END"""
    direccion = f"""CASE WHEN g.dirdes1_ix IS NOT NULL THEN g.dirdes1_ix WHEN {valido} THEN
                    {cifrado_s6.sql_indice_direccion(exprs['dirdes1'])} END"""
    cliente = [c for c in CLIENTE if c in cols]
    pares = [
        f"'{c}_c', encode({cifra('l.' + _id(c) + '::text')}, 'base64')" if c in CLIENTE_CIFRADAS
        else f"'{c}', l.{_id(c)}"
        for c in cliente
    ]
    datos = reusa("datos_cliente", (
        "NULLIF(jsonb_strip_nulls(jsonb_build_object(" + ", ".join(pares) + ")), '{}'::jsonb)"
    )) if cliente else "NULL::jsonb"
    donde = "l._visto_en <= :hasta" + (" AND l._visto_en > :desde_visto" if con_desde else "")
    return f"""
        INSERT INTO _cand ({_lista(CARGA)}, valido, cifrada)
        SELECT NULLIF(btrim(l.{_id('serial')}::text), ''),
               {', '.join(exprs[n] for n in COLUMNAS if n not in CIFRADAS)},
               {', '.join(cifradas)}, {', '.join(indices)}, {clave}, {direccion}, :version,
               {datos}, :tabla, l._recno, l._hash,
               {valido},
               g.id IS NULL AND {valido}
          FROM legacy.{_id(tabla)} l
          LEFT JOIN operacion.guias g
            ON g.tabla_legacy = :tabla AND g.recno_legacy = l._recno
           AND g.hash_legacy = l._hash AND g.llave_version = :version
         WHERE {donde}
    """


async def correr(engine: AsyncEngine, completa: bool = False, llaves: Llaves | None = None) -> Resultado:
    """Una corrida del ETL. completa=True relee todas las filas de todas las tablas.

    Sin `llaves` las lee de los secrets (cifrado_s6.cargar); si faltan, lanza SinLlaves antes
    de tocar la base.
    """
    llaves = llaves or cifrado_s6.cargar()
    inicio = time.monotonic()
    res = Resultado(completa=completa)
    async with engine.connect() as conexion:
        c = await conexion.execution_options(isolation_level="REPEATABLE READ")
        async with c.begin():
            if not await c.scalar(text("SELECT pg_try_advisory_xact_lock(hashtext(:k))"), {"k": CANDADO}):
                res.omitida = True
                return res
            await _correr(c, res, llaves)
    res.segundos = round(time.monotonic() - inicio, 2)
    return res


async def _correr(c: AsyncConnection, res: Resultado, llaves: Llaves) -> None:
    tablas = await _tablas_legacy(c)
    estado = {t: (u, v, k) for t, u, v, k in await c.execute(
        text("SELECT tabla, ultima_corrida, visto_hasta, llave_version FROM operacion._etl"))}
    buena = {t: u for t, u in await c.execute(
        text("SELECT tabla, ultima_buena FROM legacy._archivos"))}
    ahora = await c.scalar(text("SELECT now()"))

    await c.execute(text(
        f"CREATE TEMP TABLE _cand ON COMMIT DROP AS SELECT {_lista(CARGA)}, true AS valido, "
        "true AS cifrada FROM operacion.guias WITH NO DATA"))
    await c.execute(text(
        f"CREATE TEMP TABLE _pool ON COMMIT DROP AS SELECT {_lista(CARGA)} FROM operacion.guias WITH NO DATA"))
    await c.execute(text("CREATE TEMP TABLE _origen (tabla_legacy text, recno_legacy integer) ON COMMIT DROP"))

    hastas: dict[str, datetime | None] = {}
    for tabla, cols in sorted(tablas.items()):
        previo = estado.get(tabla)
        # Con otra versión de llave la tabla se relee completa para recifrarla
        incremental = not res.completa and previo is not None and previo[2] == llaves.version
        if incremental and not (buena.get(tabla) and buena[tabla] > previo[0]):
            continue  # el replicador no la tocó desde la última corrida
        hasta = await c.scalar(text(f"SELECT max(_visto_en) FROM legacy.{_id(tabla)}"))
        hastas[tabla] = hasta
        res.tablas.append(tabla)
        desde_visto = previo[1] if incremental else None
        sql = _select_candidatas(tabla, cols, con_desde=desde_visto is not None)
        if sql is None or hasta is None:
            continue
        params = {"tabla": tabla, "desde": DESDE, "hasta": hasta, "version": llaves.version,
                  "llave": llaves.cifrado, "llave_indice": llaves.indice}
        if desde_visto is not None:
            params["desde_visto"] = desde_visto
        r = await c.execute(text(sql), params)
        res.candidatas += r.rowcount
        # Filas que estaban en operacion y ya no existen en legacy (PACK, retención, recorte)
        await c.execute(text(f"""
            INSERT INTO _origen
            SELECT x.tabla_legacy, x.recno_legacy
              FROM (SELECT tabla_legacy, recno_legacy FROM operacion.guias
                     WHERE tabla_legacy = :tabla AND origen = 'sco'
                    UNION
                    SELECT tabla_legacy, recno_legacy FROM operacion.guias_conflictos WHERE tabla_legacy = :tabla) x
             WHERE NOT EXISTS (SELECT 1 FROM legacy.{_id(tabla)} l WHERE l._recno = x.recno_legacy)
        """), {"tabla": tabla})

    if res.completa:
        # Tablas que desaparecieron de legacy: sus filas salen
        await c.execute(text("""
            INSERT INTO _origen
            SELECT tabla_legacy, recno_legacy FROM operacion.guias
             WHERE origen = 'sco' AND NOT (tabla_legacy = ANY(:t))
            UNION
            SELECT tabla_legacy, recno_legacy FROM operacion.guias_conflictos WHERE NOT (tabla_legacy = ANY(:t))
        """), {"t": list(tablas)})

    if res.tablas:
        res.cifradas = await c.scalar(text("SELECT count(*) FROM _cand WHERE cifrada"))
        await _aplicar(c, res, llaves)
        await c.execute(text("""
            INSERT INTO operacion._etl (tabla, ultima_corrida, visto_hasta, filas, llave_version)
            SELECT t.tabla, :ahora, t.hasta,
                   (SELECT count(*) FROM operacion.guias g WHERE g.tabla_legacy = t.tabla)
                   , :version
              FROM unnest(CAST(:tablas AS text[]), CAST(:hastas AS timestamptz[])) AS t(tabla, hasta)
            ON CONFLICT (tabla) DO UPDATE SET ultima_corrida = EXCLUDED.ultima_corrida,
                   visto_hasta = COALESCE(EXCLUDED.visto_hasta, operacion._etl.visto_hasta),
                   filas = EXCLUDED.filas, llave_version = EXCLUDED.llave_version
        """), {"ahora": ahora, "tablas": res.tablas, "hastas": [hastas[t] for t in res.tablas],
               "version": llaves.version})

    res.repetidos = await c.scalar(text(
        "SELECT count(*) FROM operacion.guias_conflictos WHERE motivo = 'repetido'"))
    res.sin_serial = await c.scalar(text(
        "SELECT count(*) FROM operacion.guias_conflictos WHERE motivo = 'sin_serial'"))


async def _aplicar(c: AsyncConnection, res: Resultado, llaves: Llaves) -> None:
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
                 WHERE g.origen = 'sco'
           UNION SELECT k.serial FROM operacion.guias_conflictos k JOIN _origen o USING (tabla_legacy, recno_legacy)
                 WHERE k.serial IS NOT NULL""",
        "CREATE UNIQUE INDEX ON _afectados (serial)",
        "ANALYZE _afectados",
        # Versiones de cada serial tocado: las cambiadas vigentes…
        f"INSERT INTO _pool ({carga}) SELECT {carga} FROM _cand WHERE valido AND serial IS NOT NULL",
        # …la que está en guias, si su fila no cambió…
        f"""INSERT INTO _pool ({carga})
            SELECT {_lista(CARGA, 'g.')} FROM operacion.guias g JOIN _afectados USING (serial)
             WHERE g.origen = 'sco' AND NOT EXISTS (SELECT 1 FROM _origen o WHERE {misma_origen.format(a='g')})""",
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
    # Hasta la migración 070 siguen las columnas en claro: al reescribir una fila se vacían
    en_claro = ", ".join(f"{_id(n)} = NULL" for n in CIFRADAS)
    r = await c.execute(text(f"""
        INSERT INTO operacion.guias ({carga}) SELECT {carga} FROM _ganadores
        ON CONFLICT (serial) DO UPDATE SET {sets}, {en_claro}, actualizado = now()
         WHERE operacion.guias.origen = 'sco'
           AND (operacion.guias.hash_legacy, operacion.guias.tabla_legacy, operacion.guias.recno_legacy,
                operacion.guias.llave_version)
               IS DISTINCT FROM (EXCLUDED.hash_legacy, EXCLUDED.tabla_legacy, EXCLUDED.recno_legacy,
                                 EXCLUDED.llave_version)
    """))
    res.escritas = r.rowcount
    # Una versión repetida que se guardó antes de que existiera la clave gana sin traerla
    await c.execute(text(f"""
        UPDATE operacion.guias g SET clave_arrastre = {cifrado_s6.sql_clave_arrastre_cifrada('g')}
          FROM _ganadores w
         WHERE w.serial = g.serial AND w.clave_arrastre IS NULL AND g.clave_arrastre IS NULL
           AND g.origen = 'sco' AND g.llave_version = :version
    """), {"llave": llaves.cifrado, "llave_indice": llaves.indice, "version": llaves.version})
    await c.execute(text(f"""
        UPDATE operacion.guias g
           SET dirdes1_ix = {cifrado_s6.sql_indice_direccion('pgp_sym_decrypt(g.dirdes1_c, :llave)')}
          FROM _ganadores w
         WHERE w.serial = g.serial AND w.dirdes1_ix IS NULL AND g.dirdes1_ix IS NULL AND g.dirdes1_c IS NOT NULL
           AND g.origen = 'sco' AND g.llave_version = :version
    """), {"llave": llaves.cifrado, "llave_indice": llaves.indice, "version": llaves.version})
    r = await c.execute(text("""
        DELETE FROM operacion.guias g USING _afectados a
         WHERE g.serial = a.serial AND g.origen = 'sco' AND NOT EXISTS (SELECT 1 FROM _ganadores w WHERE w.serial = g.serial)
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
        SELECT tabla_legacy, recno_legacy, NULL, hash_legacy, f_emi, 'sin_serial', false,
               to_jsonb(k) - 'valido' - 'cifrada'
          FROM _cand k WHERE valido AND serial IS NULL
    """))
    # Serial que el ERP ya escribió (origen 'erp'): la versión del SCO no entra; queda aquí para revisarla
    await c.execute(text("""
        INSERT INTO operacion.guias_conflictos (tabla_legacy, recno_legacy, serial, hash_legacy, f_emi, motivo, gana, datos)
        SELECT w.tabla_legacy, w.recno_legacy, w.serial, w.hash_legacy, w.f_emi, 'erp', false, to_jsonb(w)
          FROM _ganadores w JOIN operacion.guias g ON g.serial = w.serial AND g.origen = 'erp'
        ON CONFLICT (tabla_legacy, recno_legacy) DO UPDATE SET serial = EXCLUDED.serial,
               hash_legacy = EXCLUDED.hash_legacy, f_emi = EXCLUDED.f_emi, motivo = 'erp', gana = false,
               datos = EXCLUDED.datos, detectado = now()
    """))


def _espera(ahora: datetime) -> float:
    """Segundos hasta el próximo minuto con resto DESFASE_MIN de MINUTOS (hh:01, hh:03…)."""
    base = ahora.replace(second=0, microsecond=0)
    m = base.minute
    falta = (DESFASE_MIN - m) % MINUTOS or MINUTOS
    return (base + timedelta(minutes=falta) - ahora).total_seconds()


def _toca_completa(ahora: datetime, ultima: date | None) -> bool:
    """La primera corrida de la hora HORA_COMPLETA, una sola vez al día."""
    return ahora.hour == HORA_COMPLETA and ultima != ahora.date()


async def ciclo(
    engine: AsyncEngine, al_terminar: Callable[[Resultado], Awaitable[None]] | None = None,
) -> None:
    """Corre el ETL cada 2 min; a las 3 a. m. (Bogotá) hace la corrida completa del día.

    `al_terminar` se llama después de cada corrida buena (main.py le pasa la actualización de la
    gestión de seriales). Si falla, queda en el log y el ETL sigue.
    """
    ultima_completa: date | None = None
    log.info("etl_guias: ciclo iniciado (cada %d min, desfase %d)", MINUTOS, DESFASE_MIN)
    while True:
        await asyncio.sleep(_espera(datetime.now(ZONA)))
        ahora = datetime.now(ZONA)
        completa = _toca_completa(ahora, ultima_completa)
        try:
            r = await correr(engine, completa=completa)
            if r.omitida:
                log.info("etl_guias: otra corrida tiene el candado; se salta")
                continue
            if completa:
                ultima_completa = ahora.date()
            if r.tablas:
                log.info("etl_guias: %s", r)
        except asyncio.CancelledError:
            raise
        except cifrado_s6.SinLlaves as e:
            log.error("etl_guias: no corre: %s (no se escribe nada en claro)", e)
        except Exception:
            log.exception("etl_guias: la corrida falló; se reintenta en la siguiente")
        else:
            if al_terminar is None:
                continue
            try:
                await al_terminar(r)
            except Exception:
                log.exception("etl_guias: falló lo que sigue al ETL; se reintenta en la siguiente")
