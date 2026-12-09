"""Ciudades de una planilla sobre operacion.guias (paso 7 de la Ola 1, consumidor 3 de 8).

Reemplaza `bases_web._fetch_ciudades_sync` (MariaDB del servidor WEB, hallazgo S1) con la misma regla:
las guías cuya `planilla` o cuyo `lot_esc` es la planilla pedida, con su `ciudad1` (vacía = NULL).
En MySQL el `=` no distingue mayúsculas ni espacios al final; aquí va con upper(trim(...)), y la
migración 071 deja índices sobre esas mismas expresiones.

`ciudad1` no está cifrada (S6 solo cifra nombre, identificación, direcciones y teléfono), así que
esta consulta no descifra nada ni se registra en audit.accesos.
"""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


async def ciudades(conn: AsyncConnection, planilla: str) -> list[tuple[str, str | None]]:
    """[(serial, ciudad1), ...] de las guías de esa planilla, como las devuelve bases_web."""
    p = (planilla or "").strip().upper()
    if not p:
        return []
    filas = await conn.execute(text("""
        SELECT serial, NULLIF(trim(ciudad1), '') AS ciudad
          FROM operacion.guias
         WHERE upper(trim(planilla)) = :p
            OR upper(trim(lot_esc)) = :p
    """), {"p": p})
    return [(f.serial, f.ciudad) for f in filas if f.serial]
