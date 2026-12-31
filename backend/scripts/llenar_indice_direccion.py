"""Llena operacion.guias.dirdes1_ix en las guías que ya estaban (migración 090).

Solo las que consulta el ingreso (ingreso_arrastre.anteriores): las de los últimos 12 meses con un dir_num completo.
Va por lotes, como llenar_clave_arrastre: con el candado del ETL, se puede cortar y volver a correr. No muestra
ningún dato personal: descifra dentro de Postgres y guarda solo el HMAC.

Uso, dentro del backend de producción (mejor cuando nadie esté ingresando órdenes):
    docker exec servilla_backend python -m scripts.llenar_indice_direccion --revisar
    docker exec servilla_backend python -m scripts.llenar_indice_direccion
"""
from __future__ import annotations

import argparse
import asyncio

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.database import engine
from app.services import cifrado_s6
from app.services.ingreso_arrastre import MESES_ANTERIORES
from scripts.llenar_clave_arrastre import LOTE, llenar

_FALTAN = f"""dirdes1_ix IS NULL AND dirdes1_c IS NOT NULL AND btrim(dir_num) ~ '^[0-9]{{18}}$'
              AND f_emi > current_date - make_interval(months => {MESES_ANTERIORES})"""

SQL_LOTE = text(f"""
    WITH p AS (SELECT id FROM operacion.guias
                WHERE {_FALTAN} AND llave_version = :version AND id > :desde
                ORDER BY id LIMIT :lote FOR UPDATE)
    , u AS (UPDATE operacion.guias g
               SET dirdes1_ix = {cifrado_s6.sql_indice_direccion('pgp_sym_decrypt(g.dirdes1_c, :llave)')}
              FROM p WHERE g.id = p.id RETURNING g.id)
    SELECT count(*) AS n, max(id) AS ultimo FROM u
""")


async def faltan(e: AsyncEngine) -> int:
    async with e.connect() as c:
        return await c.scalar(text(f"SELECT count(*) FROM operacion.guias WHERE {_FALTAN}"))


async def main(revisar: bool, lote: int, pausa: float) -> None:
    print(f"Guías por llenar: {await faltan(engine):,}")
    if not revisar:
        print(f"Llenadas: {await llenar(engine, cifrado_s6.cargar(), lote=lote, pausa=pausa, sql=SQL_LOTE):,}")
        print(f"Quedan: {await faltan(engine):,}")
    await engine.dispose()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--revisar", action="store_true", help="solo cuenta las que faltan")
    ap.add_argument("--lote", type=int, default=LOTE)
    ap.add_argument("--pausa", type=float, default=0.2, help="segundos entre lotes")
    a = ap.parse_args()
    asyncio.run(main(a.revisar, a.lote, a.pausa))
