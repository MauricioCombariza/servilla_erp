"""Pendientes de entrega sobre operacion.guias (paso 7 de la Ola 1, consumidor 2 de 8).

Reemplaza la consulta a bases_web.histo (MariaDB del servidor WEB, hallazgo S1), con las mismas
reglas que `bases_web._fetch_pendientes_courier_sync`:
- `cod_men` entre los códigos pedidos, `orden` en el lote activo (PENDIENTES_ORDEN_INICIO..FIN)
  y `f_emi >= corte`;
- ni entregada ni devuelta en el legado: `retorno` no es D/o y `ret_esc` es i/p. En MySQL esas
  comparaciones no distinguen mayúsculas ni espacios al final, así que aquí van con
  lower(trim(...)); un `retorno` vacío o NULL cuenta como pendiente (en histo es '').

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


_PENDIENTES = f"""
    SELECT serial, orden, CAST({_entero('cod_men')} AS text) AS cod_men,
           to_char(f_emi, 'YYYY.MM.DD') AS f_emi, to_char(f_lleva, 'YYYY.MM.DD') AS f_lleva,
           no_entidad, NULL AS nombred, NULL AS dirdes1, cod_sec, ciudad1, dpto1,
           retorno, ret_esc, motivo, NULLIF(trim(planilla), '') AS planilla
      FROM operacion.guias
     WHERE {_entero('cod_men')} = ANY(:codigos)
       AND f_emi >= :corte
       AND {_entero('orden')} BETWEEN :inicio AND :fin
       AND coalesce(lower(trim(retorno)), '') NOT IN ('d', 'o')
       AND lower(trim(ret_esc)) IN ('i', 'p')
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


async def descifrar(c: AsyncConnection, llaves: Llaves, seriales: list[str]) -> dict[str, tuple[str | None, str | None]]:
    """{serial: (nombre, dirección)} de esas guías. El registro en audit.accesos es de quien llama."""
    if not seriales:
        return {}
    filas = await c.execute(text(_DESCIFRAR), {
        "version": llaves.version, "llave": llaves.cifrado, "seriales": list(seriales),
    })
    return {f.serial: (f.nombred, f.dirdes1) for f in filas}
