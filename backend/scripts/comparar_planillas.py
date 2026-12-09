"""Paso 7 de la Ola 1, consumidor 3: compara las ciudades de /planillas en bases_web.histo y en
operacion.guias, para las planillas escaneadas en los últimos días.

Para cada planilla trae (serial, ciudad1) de las dos fuentes, con la misma regla (planilla o lot_esc),
y cuenta:
- misma ciudad;
- otra ciudad (con ejemplos: serial, ciudad en histo y en guias);
- solo en histo: si el serial está en operacion.guias con otra planilla, o si no está;
- solo en guias: nuevo desde las 4:00, o tabla que histo no trae.
Solo muestra seriales, planillas y ciudades: no descifra nada, así que no se registra en audit.accesos.

Uso, dentro del backend de producción (no depende de PLANILLAS_FUENTE):
    docker exec servilla_backend python -m scripts.comparar_planillas --dias 3
"""

import argparse
import asyncio
import time
from collections import Counter
from datetime import date, timedelta

from sqlalchemy import text

from app.database import AsyncSessionLocal
from app.services import planillas_guias
from app.services.bases_web import fetch_ciudades_planilla


def _n(v) -> str:
    """Normaliza la ciudad como la compara una persona: sin espacios de más y en mayúsculas."""
    return " ".join(str(v or "").split()).upper()


async def main(dias: int, muestra: int) -> None:
    async with AsyncSessionLocal() as db:
        c = await db.connection()
        planillas = [r[0] for r in await c.execute(text("""
            SELECT DISTINCT planilla FROM seriales_gestion
             WHERE f_esc >= :desde AND trim(planilla) <> '' ORDER BY 1
        """), {"desde": date.today() - timedelta(days=dias)})]
        print(f"Planillas escaneadas desde hace {dias} días: {len(planillas)}")

        tot = Counter()
        otra, solo_h, solo_g = [], [], []
        t_histo = t_guias = 0.0
        for p in planillas:
            t0 = time.perf_counter()
            h = {s.strip(): _n(ci) for s, ci in await fetch_ciudades_planilla(p)}
            t1 = time.perf_counter()
            g = {s.strip(): _n(ci) for s, ci in await planillas_guias.ciudades(c, p)}
            t2 = time.perf_counter()
            t_histo += t1 - t0
            t_guias += t2 - t1
            if not h and not g:
                tot["planillas sin guías en ninguna fuente (paqueteo, iMile…)"] += 1
                continue
            for s in set(h) & set(g):
                if h[s] == g[s]:
                    tot["misma ciudad"] += 1
                else:
                    tot["otra ciudad"] += 1
                    otra.append((p, s, h[s], g[s]))
            for s in set(h) - set(g):
                tot["solo en histo"] += 1
                solo_h.append((p, s))
            for s in set(g) - set(h):
                tot["solo en guias"] += 1
                solo_g.append((p, s))

        # Por qué falta en guias lo que está en histo
        if solo_h:
            en_guias = {f.serial: f for f in await c.execute(text("""
                SELECT serial, planilla, lot_esc, tabla_legacy FROM operacion.guias WHERE serial = ANY(:s)
            """), {"s": [s for _, s in solo_h]})}
            for p, s in solo_h:
                f = en_guias.get(s)
                tot["  solo histo: " + ("está en guias con otra planilla/lot_esc" if f else "no está en operacion.guias")] += 1

        print("\nResultado (seriales):")
        for k, v in sorted(tot.items()):
            print(f"  {k}: {v}")
        print(f"\nTiempo total: histo {t_histo:.1f} s, guias {t_guias:.1f} s")
        for titulo, filas in (("Otra ciudad (planilla, serial, histo, guias)", otra),
                              ("Solo en histo (planilla, serial)", solo_h),
                              ("Solo en guias (planilla, serial)", solo_g)):
            if filas:
                print(f"\n{titulo}, primeros {muestra}:")
                for f in filas[:muestra]:
                    print("  ", " | ".join(str(x) for x in f))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dias", type=int, default=3)
    ap.add_argument("--muestra", type=int, default=10)
    a = ap.parse_args()
    asyncio.run(main(a.dias, a.muestra))
