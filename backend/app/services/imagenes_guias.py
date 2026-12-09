"""Detalle de una guía para /imagenes sobre operacion.guias (paso 7 de la Ola 1, consumidor 4).

Reemplaza `bases_web.buscar_histo_serial_exacto` (MariaDB del servidor WEB, hallazgo S1) en
GET /api/imagenes/{serial}: una fila por serial exacto, con los mismos campos.

- Solo se descifran el nombre y la dirección de esa fila; `dir_num` no está cifrado en S6.
- Quien llama registra la consulta en audit.accesos (S4) en la misma transacción
  (recurso `imagenes`). Con bases_web esa pantalla no dejaba registro.
- Las fechas salen como en histo ('YYYY.MM.DD') para que la pantalla no cambie.

La lista de /imagenes busca por nombre o dirección: sigue en bases_web porque esos campos están
cifrados y no tienen índice (mismo caso que el modo nombre de buscar).
"""
from __future__ import annotations

from datetime import date

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.services.cifrado_s6 import Llaves

RECURSO = "imagenes"


def _fecha(v: date | None) -> str | None:
    return v.strftime("%Y.%m.%d") if v else None


async def detalle(c: AsyncConnection, llaves: Llaves, serial: str) -> dict | None:
    """La guía con ese serial exacto, con las llaves de histo, o None. No registra."""
    serial = (serial or "").strip()
    if not serial:
        return None
    f = (await c.execute(text("""
        SELECT serial, no_entidad, servicio, ciudad1, cod_sec, retorno, ret_esc, orden, planilla,
               f_emi, f_lleva, cod_men, dir_num, comentario,
               CASE WHEN llave_version = :version THEN pgp_sym_decrypt(nombred_c, :llave) END AS nombred,
               CASE WHEN llave_version = :version THEN pgp_sym_decrypt(dirdes1_c, :llave) END AS dirdes1
          FROM operacion.guias
         WHERE serial = :serial
    """), {"serial": serial, "version": llaves.version, "llave": llaves.cifrado})).mappings().first()
    if f is None:
        return None
    fila = dict(f)
    fila["f_emi"] = _fecha(fila["f_emi"])
    fila["f_lleva"] = _fecha(fila["f_lleva"])
    return fila
