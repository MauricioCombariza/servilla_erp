"""Compara las guías de cada planilla de ciudades en operacion.guias (lo que envía el ERP) con las de
legacy.lote_apl (retorno 'l', lote = planilla), de donde las tomaba planilla_ciudades.PRG.

Solo muestra planillas y seriales: no descifra nada, así que no se registra en audit.accesos.
También avisa qué courier no están en Personal o no tienen contactos de seguimiento.

Uso, dentro del backend de producción (solo lectura):
    docker exec servilla_backend python -m scripts.comparar_planillas_ciudades --dias 30
"""
import argparse
import asyncio
from collections import Counter, defaultdict
from datetime import date, timedelta

from sqlalchemy import text

from app.database import AsyncSessionLocal
from app.services import planilla_ciudades


async def main(dias: int, muestra: int) -> None:
    async with AsyncSessionLocal() as db:
        await db.execute(text("SET TRANSACTION READ ONLY"))
        planillas = []
        for i in range(dias, -1, -1):
            planillas += (await planilla_ciudades.del_dia(db, date.today() - timedelta(days=i))).planillas
        nums = [p.planilla for p in planillas]
        print(f"Planillas de ciudades en {dias} días: {len(nums)}")

        legado, erp = defaultdict(set), defaultdict(set)
        for f in await db.execute(text("""
            SELECT upper(btrim(lote)) AS p, btrim(serial) AS s FROM legacy.lote_apl
             WHERE NOT _borrado AND btrim(retorno) = 'l' AND upper(btrim(lote)) = ANY(:p)"""), {"p": nums}):
            legado[f.p].add(f.s)
        for f in await db.execute(text("""
            SELECT upper(trim(planilla)) AS p, btrim(serial) AS s FROM operacion.guias
             WHERE upper(trim(planilla)) = ANY(:p)"""), {"p": nums}):
            erp[f.p].add(f.s)

        tot, dif = Counter(), []
        for p in nums:
            tot["iguales"] += len(legado[p] & erp[p])
            for s in legado[p] - erp[p]:
                dif.append((p, s, "solo en lote_apl"))
            for s in erp[p] - legado[p]:
                dif.append((p, s, "solo en guias"))
        # Dónde está ahora lo que falta en guias
        faltan = [s for _, s, d in dif if d == "solo en lote_apl"]
        ahora = {f.serial: f.planilla for f in await db.execute(text(
            "SELECT serial, btrim(coalesce(planilla, '')) AS planilla FROM operacion.guias WHERE serial = ANY(:s)"),
            {"s": faltan})}
        for i, (p, s, d) in enumerate(dif):
            if d == "solo en lote_apl":
                d += f": hoy en la planilla {ahora[s] or '(ninguna)'}" if s in ahora else ": no está en guias"
                dif[i] = (p, s, d)
            tot[d.split(":")[0] + (": en otra planilla" if "hoy en" in d else ": no está" if "no está" in d else "")] += 1

        print("Seriales:")
        for k, v in sorted(tot.items()):
            print(f"  {k}: {v}")
        for f in dif[:muestra]:
            print("  ", " | ".join(f))
        print("\nCourier sin poder enviar:")
        for cod, nombre in sorted({(p.cod_men, p.courier or "NO ESTÁ ACTIVO EN PERSONAL")
                                   for p in planillas if not p.destinatarios}):
            print(f"  {cod} {nombre}" + ("" if nombre.startswith("NO ") else ": sin contactos"))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dias", type=int, default=30)
    ap.add_argument("--muestra", type=int, default=20)
    a = ap.parse_args()
    asyncio.run(main(a.dias, a.muestra))
