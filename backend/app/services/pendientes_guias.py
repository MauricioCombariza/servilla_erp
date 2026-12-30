"""Pendientes de entrega sobre operacion.guias (paso 7 de la Ola 1, consumidor 2 de 8).

Reemplaza la consulta a bases_web.histo (MariaDB del servidor WEB, hallazgo S1), con las mismas
reglas que `bases_web._fetch_pendientes_courier_sync`:
- el mensajero entre los códigos pedidos, `orden` en el lote activo
  (PENDIENTES_ORDEN_INICIO..FIN) y `f_emi >= corte`;
- ni entregada ni devuelta en el legado, ni faltante: `retorno` no es D/o/F (F = faltante: la guía
  aún no nos llega, así que no se le pide al courier; decisión del 2026-12-11) y `ret_esc` es i/p. En MySQL esas
  comparaciones no distinguen mayúsculas ni espacios al final, así que aquí van con
  lower(trim(...)); un `retorno` vacío o NULL cuenta como pendiente (en histo es '').

El mensajero de cada guía, en este orden (decisión del 2026-12-07):
1. el de /planillas (seriales_gestion.cod_men): se corrige al escanear y ya no cambia;
2. el del legado (operacion.guias.cod_men): lo pone la asignación de zonas, que a veces falla;
3. el que se trajo una vez de histo (operacion.guias_mensajero, migración 070).
Una fuente cuenta solo si su código es numérico ('NA', vacío o NULL pasan a la siguiente).
seriales_gestion NO dice si la guía se entregó: es la planilla. Lo cerrado sale del legado.

Las filas salen con la forma de histo (`f_emi` y `f_lleva` 'YYYY.MM.DD', `cod_men` sin ceros a la
izquierda) para que el resto del servicio no cambie.

Nombre y dirección están cifrados (S6) y aquí no se descifran: los conteos no los necesitan.
`descifrar` los trae solo para las filas que van a un Excel o a un correo.
"""
from __future__ import annotations

from datetime import date

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.services.bases_web import PENDIENTES_ORDEN_FIN, PENDIENTES_ORDEN_INICIO
from app.services.cifrado_s6 import Llaves


def _entero(col: str) -> str:
    """El valor como número si es solo dígitos, si no NULL. Con CASE, porque Postgres no garantiza
    el orden de las condiciones de un WHERE y un CAST directo fallaría con un 'CE99'."""
    return f"CASE WHEN trim({col}) ~ '^[0-9]{{1,15}}$' THEN CAST(trim({col}) AS bigint) END"


# Mensajero efectivo: planillas, luego el legado y al final lo traído de histo. Solo cuenta un código
# numérico: el legado trae 'NA' cuando falló la asignación de zonas, y eso no puede ganarle a histo.
_SG, _LEG, _HIS = _entero("sg.cod_men"), _entero("g.cod_men"), _entero("gm.cod_men")

# Guía abierta en el legado (alias `g` = operacion.guias): del lote activo y ni entregada, ni devuelta,
# ni faltante. Pide :inicio y :fin. La usan los pendientes y el aviso de /pagos-ciudades.
ABIERTA = f"""{_entero('g.orden')} BETWEEN :inicio AND :fin
           AND coalesce(lower(trim(g.retorno)), '') NOT IN ('d', 'o', 'f')
           AND lower(trim(g.ret_esc)) IN ('i', 'p')"""

_PENDIENTES = f"""
    SELECT serial, orden, CAST(cod AS text) AS cod_men, fuente_cod_men, f_emi, f_lleva, no_entidad,
           NULL AS nombred, NULL AS dirdes1, cod_sec, ciudad1, dpto1, retorno, ret_esc, motivo, planilla
      FROM (
        SELECT g.serial, g.orden, coalesce({_SG}, {_LEG}, {_HIS}) AS cod,
               CASE WHEN {_SG} IS NOT NULL THEN 'planillas'
                    WHEN {_LEG} IS NOT NULL THEN 'legado'
                    WHEN {_HIS} IS NOT NULL THEN 'histo' END AS fuente_cod_men,
               to_char(g.f_emi, 'YYYY.MM.DD') AS f_emi, to_char(g.f_lleva, 'YYYY.MM.DD') AS f_lleva,
               g.no_entidad, g.cod_sec, g.ciudad1, g.dpto1, g.retorno, g.ret_esc, g.motivo,
               NULLIF(trim(g.planilla), '') AS planilla
          FROM operacion.guias g
          LEFT JOIN seriales_gestion sg ON sg.serial = g.serial
          LEFT JOIN operacion.guias_mensajero gm ON gm.serial = g.serial
         WHERE g.f_emi >= :corte
           AND {ABIERTA}
      ) p
     WHERE cod = ANY(:codigos)
"""

# Guías abiertas de cada planilla escaneada en /planillas: las que aún no se cierran en el legado.
_ABIERTAS_POR_PLANILLA = f"""
    SELECT sg.planilla, sg.cod_men, count(DISTINCT g.serial) AS abiertas
      FROM seriales_gestion sg
      JOIN operacion.guias g ON g.serial = sg.serial
     WHERE sg.planilla = ANY(:planillas)
       AND sg.cod_men = ANY(:codigos)
       AND sg.estado != 'anulado'
       AND {ABIERTA}
     GROUP BY sg.planilla, sg.cod_men
"""

# Descifra solo si la fila está cifrada con la llave cargada (igual que guias_consulta._SELECT)
_DESCIFRAR = """
    SELECT serial,
           CASE WHEN llave_version = :version THEN pgp_sym_decrypt(nombred_c, :llave) END AS nombred,
           CASE WHEN llave_version = :version THEN pgp_sym_decrypt(dirdes1_c, :llave) END AS dirdes1
      FROM operacion.guias
     WHERE serial = ANY(:seriales)
"""


async def pendientes(c: AsyncConnection, codigos: list[int], corte: date) -> list[dict]:
    """Guías pendientes de entrega de esos códigos de mensajero, sin nombre ni dirección."""
    if not codigos:
        return []
    filas = await c.execute(text(_PENDIENTES), {
        "codigos": list(codigos), "corte": corte,
        "inicio": PENDIENTES_ORDEN_INICIO, "fin": PENDIENTES_ORDEN_FIN,
    })
    return [dict(f._mapping) for f in filas]


async def abiertas_por_planilla(
    c: AsyncConnection, codigos: list[str], planillas: list[str],
) -> dict[tuple[str, str], int]:
    """{(planilla, cod_men): guías aún pendientes en el legado}; las que están en cero no aparecen."""
    if not planillas:
        return {}
    filas = await c.execute(text(_ABIERTAS_POR_PLANILLA), {
        "planillas": list(planillas), "codigos": list(codigos),
        "inicio": PENDIENTES_ORDEN_INICIO, "fin": PENDIENTES_ORDEN_FIN,
    })
    return {(f.planilla, f.cod_men): f.abiertas for f in filas}


async def descifrar(c: AsyncConnection, llaves: Llaves, seriales: list[str]) -> dict[str, tuple[str | None, str | None]]:
    """{serial: (nombre, dirección)} de esas guías. El registro en audit.accesos es de quien llama."""
    if not seriales:
        return {}
    filas = await c.execute(text(_DESCIFRAR), {
        "version": llaves.version, "llave": llaves.cifrado, "seriales": list(seriales),
    })
    return {f.serial: (f.nombred, f.dirdes1) for f in filas}
