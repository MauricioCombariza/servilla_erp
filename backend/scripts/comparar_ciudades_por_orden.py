"""Qué tan bien acierta "por orden" (planilla_ciudad_ordenes): toma las planillas de ciudades reales de los
últimos días y revisa si, con lo mandado hasta el día anterior, el ERP habría marcado cada sector de cada
orden para el courier que lo llevó.

Solo muestra códigos de courier, órdenes, sectores y cantidades. No descifra nada.

Uso, dentro del backend de producción (solo lectura):
    docker exec servilla_backend python -m scripts.comparar_ciudades_por_orden --dias 30
"""
import argparse
import asyncio
from collections import Counter, defaultdict
from datetime import date, timedelta

from sqlalchemy import text

from app.database import AsyncSessionLocal
from app.services import planilla_ciudad_ordenes as po
from app.services import planilla_ciudades


async def main(dias: int, muestra: int) -> None:
    tot, dif = Counter(), []
    async with AsyncSessionLocal() as db:
        await db.execute(text("SET TRANSACTION READ ONLY"))
        conn = await db.connection()
        for i in range(dias, -1, -1):
            dia = date.today() - timedelta(days=i)
            planillas = (await planilla_ciudades.del_dia(db, dia)).planillas
            if not planillas:
                continue
            d = await po.destinos(conn, hasta=dia)
            for p in planillas:
                sectores = defaultdict(list)
                for f in await conn.execute(text("""
                    SELECT btrim(orden) AS orden, btrim(cod_sec) AS cod_sec, dpto1, ciudad1, count(*) AS n
                      FROM operacion.guias WHERE upper(trim(planilla)) = :p GROUP BY 1, 2, 3, 4"""), {"p": p.planilla}):
                    sectores[f.orden, f.cod_sec].append((f.dpto1, f.ciudad1, f.n))
                for (orden, sector), gs in sectores.items():
                    n = sum(x[2] for x in gs)
                    alguna, todas, otro = po.clasificar(d, po._codigo(p.cod_men), gs)
                    r = "marcada" if todas else "sale sin marcar" if alguna else "no saldría"
                    tot[r] += 1
                    tot[r + " (sobres)"] += n
                    if not todas:
                        dif.append(f"{p.planilla} courier {p.cod_men} orden {orden} [{sector}] {n} sobres: {r}, "
                                   f"suele ir con {otro or 'nadie'}")
    print(f"Sectores planillados en {dias} días:")
    for k, v in sorted(tot.items()):
        print(f"  {k}: {v}")
    print(f"\nDistintos: {len(dif)}")
    for x in dif[:muestra]:
        print("  ", x)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dias", type=int, default=30)
    ap.add_argument("--muestra", type=int, default=30)
    a = ap.parse_args()
    asyncio.run(main(a.dias, a.muestra))
