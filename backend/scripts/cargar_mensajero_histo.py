"""Copia una vez el mensajero (cod_men) de bases_web.histo a operacion.guias_mensajero.

En el legado `cod_men` lo pone la asignación de zonas, que a veces falla; histo lo tiene para guías
que no pasaron por /planillas. Con esta copia, /pendientes-entrega puede leer operacion.guias sin
perder esas guías (orden: planillas, legado y al final esta copia; migración 070).

Solo lee serial, cod_men, orden y f_emi (nada personal). Toma las guías del lote de órdenes de
pendientes con f_emi en los últimos --dias días. Si un serial se repite en histo, gana la fila de
f_emi más reciente. Se puede volver a correr: actualiza lo que haya cambiado.

Uso, dentro del backend de producción:
    docker exec servilla_backend python -m scripts.cargar_mensajero_histo --solo-contar
    docker exec servilla_backend python -m scripts.cargar_mensajero_histo
"""

import argparse
import asyncio
from datetime import date, timedelta

import pymysql
from sqlalchemy import text

from app.database import engine
from app.services.bases_web import PENDIENTES_ORDEN_FIN, PENDIENTES_ORDEN_INICIO, _parse_dsn

LOTE = 5000


def _leer_histo(dias: int) -> dict[str, str]:
    dsn = _parse_dsn()
    if not dsn:
        raise SystemExit("No hay BASES_WEB_URL: no se puede leer histo.")
    corte = (date.today() - timedelta(days=dias)).strftime("%Y.%m.%d")  # histo.f_emi es 'YYYY.MM.DD'
    conn = pymysql.connect(**dsn, connect_timeout=5, read_timeout=300)
    with conn, conn.cursor() as cur:
        cur.execute(
            "SELECT TRIM(serial), TRIM(cod_men) FROM histo "
            "WHERE TRIM(cod_men) <> '' AND TRIM(serial) <> '' AND f_emi >= %s "
            "AND CAST(TRIM(orden) AS UNSIGNED) BETWEEN %s AND %s ORDER BY f_emi",
            (corte, PENDIENTES_ORDEN_INICIO, PENDIENTES_ORDEN_FIN),
        )
        return {serial: cod for serial, cod in cur.fetchall()}  # el último (f_emi más reciente) gana


async def main(dias: int, solo_contar: bool) -> None:
    histo = _leer_histo(dias)
    seriales, codigos = list(histo), list(histo.values())
    async with engine.begin() as c:
        r = (await c.execute(text("""
            SELECT count(g.serial) AS en_guias,
                   count(*) FILTER (WHERE g.serial IS NOT NULL AND coalesce(trim(g.cod_men), '') !~ '^[0-9]+$') AS legado_vacio,
                   count(sg.serial) AS en_planillas
              FROM unnest(CAST(:s AS text[])) AS h(serial)
              LEFT JOIN operacion.guias g ON g.serial = h.serial
              LEFT JOIN seriales_gestion sg ON sg.serial = h.serial
        """), {"s": seriales})).one()
        print(f"Guías con mensajero en histo (últimos {dias} días, lote de pendientes): {len(histo)}")
        print(f"  están en operacion.guias: {r.en_guias}; de esas sin mensajero numérico en el legado (vacío o 'NA'): {r.legado_vacio}")
        print(f"  ya tienen planilla (/planillas manda sobre histo): {r.en_planillas}")
        if solo_contar:
            print("Solo contar: no se escribió nada.")
            return
        cambiadas = 0
        for i in range(0, len(seriales), LOTE):
            res = await c.execute(text("""
                INSERT INTO operacion.guias_mensajero (serial, cod_men, fuente)
                SELECT s, cm, 'histo' FROM unnest(CAST(:s AS text[]), CAST(:c AS text[])) AS h(s, cm)
                ON CONFLICT (serial) DO UPDATE SET cod_men = EXCLUDED.cod_men, cargado = now()
                 WHERE operacion.guias_mensajero.cod_men <> EXCLUDED.cod_men
            """), {"s": seriales[i:i + LOTE], "c": codigos[i:i + LOTE]})
            cambiadas += res.rowcount
        total = (await c.execute(text("SELECT count(*) FROM operacion.guias_mensajero"))).scalar_one()
    print(f"Escritas o actualizadas: {cambiadas}; total en operacion.guias_mensajero: {total}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--dias", type=int, default=400, help="f_emi desde hace cuántos días (el corte más largo es 180)")
    p.add_argument("--solo-contar", action="store_true")
    a = p.parse_args()
    asyncio.run(main(a.dias, a.solo_contar))
