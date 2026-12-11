"""
Utilidad de solo-lectura para bases_web.histo.
Sincroniza ciudad1 → seriales_gestion.ciudad de forma lazy (por planilla).
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, timedelta
from urllib.parse import parse_qs, unquote, urlparse

import pymysql
import pymysql.cursors

from app.config import settings

logger = logging.getLogger(__name__)

# Rango de `orden` que delimita el lote de órdenes activo para el reporte de
# pendientes de entrega (courier externo / mensajeros). Es un esquema de
# numeración estructural del sistema legado, no un parámetro de negocio que
# cambie por corrida — igual al hardcode del script Streamlit original.
PENDIENTES_ORDEN_INICIO = 122000
PENDIENTES_ORDEN_FIN = 128000

# Días hacia atrás (por f_emi) que entran al reporte de pendientes de entrega y al correo de
# pendientes, según el tipo de personal. Courier externo pasó de 60 a 180 (2026-12-04, pedido
# de operación: no dejar por fuera envíos viejos sin cerrar); mensajeros siguen en 60.
PENDIENTES_DIAS_CORTE: dict[str, int] = {"courier_externo": 180, "mensajero": 60}


def _parse_dsn() -> dict:
    """Extrae los parámetros de conexión desde settings.bases_web_url.

    Formato: mysql://usuario:clave@host:puerto/base[?ssl_ca=/ruta/ca.pem]
    (también acepta mysql+pymysql:// y mysql+aiomysql://).

    No hay valores por defecto: si falta host, usuario o base, la integración
    queda deshabilitada (devuelve {}) y se registra el error. Así nunca se
    intenta una conexión a una dirección escrita en el código. Con `ssl_ca`
    (o `ssl=1`) la conexión va cifrada con TLS.
    """
    url = settings.bases_web_url
    if not url:
        return {}
    # Normalizar: mysql+aiomysql:// → mysql://  o  mysql+pymysql:// → mysql://
    if "://" in url:
        _, rest = url.split("://", 1)
        url = f"mysql://{rest}"
    parsed = urlparse(url)
    database = (parsed.path or "").lstrip("/")
    if not (parsed.hostname and parsed.username and database):
        logger.error("BASES_WEB_URL incompleto (requiere usuario, host y base): integración deshabilitada")
        return {}
    dsn = {
        "host":     parsed.hostname,
        "port":     parsed.port or 3306,
        "user":     unquote(parsed.username),
        "password": unquote(parsed.password or ""),
        "database": database,
    }
    opciones = parse_qs(parsed.query)
    if "ssl_ca" in opciones:
        dsn["ssl"] = {"ca": opciones["ssl_ca"][0]}
    elif opciones.get("ssl", ["0"])[0].lower() in ("1", "true", "si", "sí"):
        dsn["ssl"] = {}
    return dsn


def _fetch_ciudades_sync(planilla: str) -> list[tuple[str, str | None]]:
    """
    Retorna [(serial, ciudad1), ...] para la planilla desde bases_web.histo.
    Corre en un thread aparte via asyncio.to_thread.
    """
    dsn = _parse_dsn()
    if not dsn:
        logger.warning("bases_web_url no configurado — ciudad no disponible")
        return []

    try:
        conn = pymysql.connect(
            **dsn,
            cursorclass=pymysql.cursors.DictCursor,
            connect_timeout=5,
            read_timeout=10,
        )
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT serial,
                           NULLIF(TRIM(ciudad1), '') AS ciudad
                    FROM histo
                    WHERE planilla = %s OR lot_esc = %s
                    """,
                    (planilla, planilla),
                )
                rows = cur.fetchall()
        return [(r["serial"], r["ciudad"]) for r in rows if r["serial"]]
    except Exception as exc:
        logger.error("Error conectando a bases_web: %s", exc)
        return []


def _buscar_histo_serial_sync(termino: str) -> list[dict]:
    dsn = _parse_dsn()
    if not dsn:
        return []
    try:
        conn = pymysql.connect(
            **dsn,
            cursorclass=pymysql.cursors.DictCursor,
            connect_timeout=5,
            read_timeout=15,
        )
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT serial, nombred, dirdes1, ciudad1, f_emi, cod_men, cod_esc "
                    "FROM histo WHERE serial LIKE %s ORDER BY f_emi DESC LIMIT 100",
                    (f"%{termino}%",),
                )
                return cur.fetchall()
    except Exception as exc:
        logger.error("Error buscando serial en bases_web.histo: %s", exc)
        return []


def _buscar_histo_nombre_sync(termino: str) -> list[dict]:
    dsn = _parse_dsn()
    if not dsn:
        return []
    palabras = [p for p in termino.strip().split() if p]
    if not palabras:
        return []
    try:
        conn = pymysql.connect(
            **dsn,
            cursorclass=pymysql.cursors.DictCursor,
            connect_timeout=5,
            read_timeout=15,
        )
        with conn:
            with conn.cursor() as cur:
                cond = " AND ".join(["LOWER(nombred) LIKE %s"] * len(palabras))
                params = tuple(f"%{p.lower()}%" for p in palabras)
                cur.execute(
                    f"SELECT serial, nombred, dirdes1, ciudad1, f_emi, cod_men, cod_esc, "
                    f"ret_esc, motivo "
                    f"FROM histo WHERE {cond} ORDER BY f_emi DESC LIMIT 200",
                    params,
                )
                return cur.fetchall()
    except Exception as exc:
        logger.error("Error buscando nombre en bases_web.histo: %s", exc)
        return []


def _buscar_histo_direccion_sync(termino: str) -> list[dict]:
    dsn = _parse_dsn()
    if not dsn:
        return []
    try:
        conn = pymysql.connect(
            **dsn,
            cursorclass=pymysql.cursors.DictCursor,
            connect_timeout=5,
            read_timeout=15,
        )
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT serial, nombred, dirdes1, ciudad1, f_emi, cod_men, cod_esc, "
                    "ret_esc, motivo "
                    "FROM histo WHERE LOWER(dirdes1) LIKE %s ORDER BY f_emi DESC LIMIT 200",
                    (f"%{termino.strip().lower()}%",),
                )
                return cur.fetchall()
    except Exception as exc:
        logger.error("Error buscando dirección en bases_web.histo: %s", exc)
        return []


def _buscar_histo_serial_exacto_sync(serial: str) -> dict | None:
    """Busca UNA fila por serial EXACTO en bases_web.histo (no LIKE)."""
    dsn = _parse_dsn()
    if not dsn:
        return None
    try:
        conn = pymysql.connect(
            **dsn,
            cursorclass=pymysql.cursors.DictCursor,
            connect_timeout=5,
            read_timeout=15,
        )
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT no_entidad, servicio, nombred, dirdes1, serial, ciudad1, "
                    "cod_sec, retorno, ret_esc, orden, planilla, f_emi, f_lleva, "
                    "cod_men, dir_num, comentario "
                    "FROM histo WHERE serial = %s LIMIT 1",
                    (serial,),
                )
                return cur.fetchone()
    except Exception as exc:
        logger.error("Error buscando serial exacto en bases_web.histo: %s", exc)
        return None


async def buscar_histo_serial_exacto(serial: str) -> dict | None:
    return await asyncio.to_thread(_buscar_histo_serial_exacto_sync, serial)


def _fetch_histo_orden_sync(orden: str) -> list[dict]:
    """Filas de una orden para el .dat de BCS. A diferencia de las búsquedas,
    propaga los errores de conexión: una orden vacía por fallo de red generaría
    un .dat incompleto sin avisar."""
    dsn = _parse_dsn()
    if not dsn:
        raise RuntimeError("bases_web_url no configurado")
    conn = pymysql.connect(
        **dsn,
        cursorclass=pymysql.cursors.DictCursor,
        connect_timeout=5,
        read_timeout=60,
    )
    with conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT identdes, oficina, nombred, dir_pred, barrd1, ciudad1, dpto1, "
                "serial, courrier, orden, retorno, ret_esc, motivo, cod_sec, f_emi "
                "FROM histo WHERE orden = %s",
                (orden,),
            )
            return cur.fetchall()


async def fetch_histo_orden(orden: str) -> list[dict]:
    return await asyncio.to_thread(_fetch_histo_orden_sync, orden)


async def buscar_histo(termino: str, modo: str) -> list[dict]:
    if modo == "serial":
        return await asyncio.to_thread(_buscar_histo_serial_sync, termino)
    elif modo == "nombre":
        return await asyncio.to_thread(_buscar_histo_nombre_sync, termino)
    elif modo == "direccion":
        return await asyncio.to_thread(_buscar_histo_direccion_sync, termino)
    return []


_LOTE_HISTO = 500


def _buscar_histo_seriales_sync(seriales: list[str]) -> list[dict]:
    """Filas de histo para una lista de seriales EXACTOS (en bloques de 500)."""
    dsn = _parse_dsn()
    if not dsn or not seriales:
        return []
    filas: list[dict] = []
    try:
        conn = pymysql.connect(
            **dsn,
            cursorclass=pymysql.cursors.DictCursor,
            connect_timeout=5,
            read_timeout=30,
        )
        with conn:
            with conn.cursor() as cur:
                for i in range(0, len(seriales), _LOTE_HISTO):
                    bloque = seriales[i:i + _LOTE_HISTO]
                    marcas = ", ".join(["%s"] * len(bloque))
                    cur.execute(
                        "SELECT serial, nombred, dirdes1, ciudad1, f_emi, cod_men, cod_esc "
                        f"FROM histo WHERE serial IN ({marcas})",
                        tuple(bloque),
                    )
                    filas.extend(cur.fetchall())
        return filas
    except Exception as exc:
        logger.error("Error buscando lote de seriales en bases_web.histo: %s", exc)
        return filas


async def buscar_histo_seriales(seriales: list[str]) -> list[dict]:
    return await asyncio.to_thread(_buscar_histo_seriales_sync, seriales)


def _fetch_pendientes_courier_sync(codigos: list[int], corte: str) -> list[dict]:
    """
    Retorna filas de bases_web.histo consideradas 'pendientes de entrega' para
    los cod_men dados: aún no entregadas ni devueltas (retorno/ret_esc), dentro
    del lote de órdenes activo (PENDIENTES_ORDEN_INICIO..FIN) y con f_emi >= corte.

    histo.cod_men/orden son VARCHAR — se castean a entero para comparar (igual
    al pd.to_numeric defensivo del script Streamlit original, que no asumía
    match exacto de string). histo.f_emi también es VARCHAR 'YYYY.MM.DD' (no
    DATE): el corte debe venir formateado igual para que la comparación de
    string funcione (ver updateDashboard.py: 'YYYY-MM-DD' NO filtra nada aquí,
    porque '.' > '-' en orden lexicográfico).
    """
    dsn = _parse_dsn()
    if not dsn or not codigos:
        return []
    try:
        conn = pymysql.connect(
            **dsn,
            cursorclass=pymysql.cursors.DictCursor,
            connect_timeout=5,
            read_timeout=30,
        )
        placeholders = ",".join(["%s"] * len(codigos))
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT serial, orden, cod_men, f_emi, f_lleva, no_entidad, nombred,
                           dirdes1, cod_sec, ciudad1, dpto1, retorno, ret_esc, motivo,
                           NULLIF(TRIM(planilla), '') AS planilla
                    FROM histo
                    WHERE CAST(TRIM(cod_men) AS UNSIGNED) IN ({placeholders})
                      AND f_emi >= %s
                      AND CAST(TRIM(orden) AS UNSIGNED) BETWEEN %s AND %s
                      AND retorno NOT IN ('D', 'o', 'F')
                      AND ret_esc IN ('i', 'p')
                    """,
                    (*codigos, corte, PENDIENTES_ORDEN_INICIO, PENDIENTES_ORDEN_FIN),
                )
                return cur.fetchall()
    except Exception as exc:
        logger.error("Error consultando pendientes de entrega en bases_web.histo: %s", exc)
        return []


async def fetch_pendientes_courier(codigos: list[int], dias_corte: int = 60) -> list[dict]:
    corte = (date.today() - timedelta(days=dias_corte)).strftime("%Y.%m.%d")
    return await asyncio.to_thread(_fetch_pendientes_courier_sync, codigos, corte)


async def fetch_ciudades_planilla(planilla: str) -> list[tuple[str, str | None]]:
    """[(serial, ciudad1), ...] de la planilla en bases_web.histo (PLANILLAS_FUENTE=bases_web)."""
    return await asyncio.to_thread(_fetch_ciudades_sync, planilla)


# Columnas de histo que usa updateDashboard.py para armar dashboard.csv (Flujo 3 de la carga
# masiva). Solo las que necesita gestion_guias.transformar_dashboard: ninguna es personal.
_COLUMNAS_DASHBOARD = (
    "serial", "orden", "no_entidad", "f_emi", "f_esc", "ciudad1", "cod_sec", "planilla",
    "lot_esc", "cod_men", "retorno", "ret_esc", "motivo", "courrier",
)


def _fetch_histo_dashboard_sync(corte: str) -> list[dict]:
    """Filas de histo con la misma consulta (filtro y orden) que updateDashboard.py.

    `corte` va con puntos ('YYYY.MM.DD'), igual que histo.f_emi/f_esc (VARCHAR). A diferencia
    de las demás funciones de este módulo, un error se propaga: la usa el comparador
    (scripts/comparar_gestion.py), que no debe confundir "no se pudo leer" con "histo vacío".
    """
    dsn = _parse_dsn()
    if not dsn:
        raise RuntimeError("BASES_WEB_URL no está configurado")
    conn = pymysql.connect(
        **dsn, cursorclass=pymysql.cursors.DictCursor, connect_timeout=10, read_timeout=600,
    )
    with conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT {", ".join(_COLUMNAS_DASHBOARD)} FROM histo
                 WHERE f_emi >= %s OR f_esc >= %s
                 ORDER BY GREATEST(
                     COALESCE(CAST(NULLIF(TRIM(planilla), '') AS UNSIGNED), 0),
                     COALESCE(CAST(NULLIF(TRIM(lot_esc),  '') AS UNSIGNED), 0)
                 ) DESC,
                 CAST(NULLIF(TRIM(orden), '') AS SIGNED) DESC
                """,
                (corte, corte),
            )
            return cur.fetchall()


async def fetch_histo_dashboard(dias: int = 60) -> list[dict]:
    corte = (date.today() - timedelta(days=dias)).strftime("%Y.%m.%d")
    return await asyncio.to_thread(_fetch_histo_dashboard_sync, corte)
