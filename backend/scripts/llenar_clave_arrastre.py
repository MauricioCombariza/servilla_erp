"""Llena operacion.guias.clave_arrastre en las guías que ya estaban (migración 089).

Va por lotes, cada uno en su transacción y con el candado del ETL: mientras corre un lote el ETL se salta su turno
y sigue en el siguiente. Se puede cortar y volver a correr: sigue donde iba. Cada tanto hace VACUUM, para que la
tabla reutilice el espacio de las versiones viejas en vez de crecer.

No muestra ni escribe ningún dato personal: descifra dentro de Postgres y guarda solo el HMAC.

Uso, dentro del backend de producción (mejor cuando nadie esté ingresando órdenes):
    docker exec servilla_backend python -m scripts.llenar_clave_arrastre --revisar
    docker exec servilla_backend python -m scripts.llenar_clave_arrastre
"""
from __future__ import annotations

import argparse
import asyncio
import time

from sqlalchemy import TextClause, text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.database import engine
from app.services import cifrado_s6
from app.services.etl_guias import CANDADO

LOTE = 5_000
VACUUM_CADA = 200_000

_LOTE = text(f"""
    WITH p AS (SELECT id FROM operacion.guias
                WHERE clave_arrastre IS NULL AND llave_version = :version AND id > :desde
                ORDER BY id LIMIT :lote FOR UPDATE)
    , u AS (UPDATE operacion.guias g SET clave_arrastre = {cifrado_s6.sql_clave_arrastre_cifrada('g')}
              FROM p WHERE g.id = p.id RETURNING g.id)
    SELECT count(*) AS n, max(id) AS ultimo FROM u
""")


async def faltan(e: AsyncEngine) -> int:
    async with e.connect() as c:
        return await c.scalar(text("SELECT count(*) FROM operacion.guias WHERE clave_arrastre IS NULL"))


async def llenar(e: AsyncEngine, llaves: cifrado_s6.Llaves, *, lote: int = LOTE, pausa: float = 0.2,
                 vacuum_cada: int = VACUUM_CADA, sql: TextClause = _LOTE) -> int:
    """`sql`: el lote de otra columna (llenar_indice_direccion); devuelve n y ultimo."""
    total = desde = desde_vacuum = 0
    inicio = time.monotonic()
    while True:
        async with e.begin() as c:
            await c.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": CANDADO})
            f = (await c.execute(sql, {"version": llaves.version, "llave": llaves.cifrado,
                                         "llave_indice": llaves.indice, "desde": desde, "lote": lote})).one()
        if not f.n:
            break
        total, desde, desde_vacuum = total + f.n, f.ultimo, desde_vacuum + f.n
        if desde_vacuum >= vacuum_cada:
            await _vacuum(e)
            desde_vacuum = 0
            print(f"  {total:,} guías en {time.monotonic() - inicio:.0f} s", flush=True)
        await asyncio.sleep(pausa)
    if total:
        await _vacuum(e)
    return total


async def _vacuum(e: AsyncEngine) -> None:
    # PARALLEL 0: en paralelo pide 64 MB de memoria compartida, justo lo que tiene el contenedor de Postgres
    async with e.connect() as c:
        await (await c.execution_options(isolation_level="AUTOCOMMIT")).execute(text("VACUUM (ANALYZE, PARALLEL 0) operacion.guias"))


async def main(revisar: bool, lote: int, pausa: float) -> None:
    async with engine.connect() as c:
        peso = await c.scalar(text("SELECT pg_size_pretty(pg_total_relation_size('operacion.guias'))"))
    print(f"Guías sin clave: {await faltan(engine):,}. La tabla pesa {peso}.")
    if not revisar:
        print(f"Llenadas: {await llenar(engine, cifrado_s6.cargar(), lote=lote, pausa=pausa):,}")
        if quedan := await faltan(engine):
            print(f"QUEDAN {quedan:,} sin clave (cifradas con otra llave): el arrastre no va a dejar ingresar órdenes")
    await engine.dispose()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--revisar", action="store_true", help="solo cuenta las que faltan")
    ap.add_argument("--lote", type=int, default=LOTE)
    ap.add_argument("--pausa", type=float, default=0.2, help="segundos entre lotes")
    a = ap.parse_args()
    asyncio.run(main(a.revisar, a.lote, a.pausa))
