"""Paso 7 de la Ola 1, consumidor 4: compara el detalle de /imagenes en bases_web.histo y en
operacion.guias para una muestra de seriales reales.

Toma los seriales escaneados en /planillas en los últimos días (los que la gente mira en /imagenes)
y, para cada uno, trae la fila de histo por serial exacto y la de operacion.guias, y cuenta por
campo cuántas coinciden. Para eso descifra nombre y dirección, pero NO los muestra: de los campos
personales (nombre, dirección, número de dirección, comentario) solo salen el campo y el serial.
De los demás campos muestra los dos valores. La corrida queda en audit.accesos como una consulta
(recurso imagenes, usuario script:comparar_imagenes) con todos los seriales comparados.

Uso, dentro del backend de producción (no depende de IMAGENES_FUENTE):
    docker exec servilla_backend python -m scripts.comparar_imagenes --dias 7 --n 200
"""

import argparse
import asyncio
import time
from collections import Counter, defaultdict
from datetime import date, timedelta

from sqlalchemy import text

from app.database import AsyncSessionLocal
from app.services import cifrado_s6, guias_consulta, imagenes_guias
from app.services.bases_web import buscar_histo_serial_exacto

CAMPOS = ("no_entidad", "servicio", "nombred", "dirdes1", "ciudad1", "cod_sec", "retorno", "ret_esc", "orden",
          "planilla", "f_emi", "f_lleva", "cod_men", "dir_num", "comentario")
PERSONALES = {"nombred", "dirdes1", "dir_num", "comentario"}


def _n(v) -> str:
    """Como lo ve una persona en pantalla: sin espacios de más. Fechas de histo como 'YYYY.MM.DD'."""
    if hasattr(v, "strftime"):
        v = v.strftime("%Y.%m.%d")
    return " ".join(str(v or "").split())


async def main(dias: int, n: int, muestra: int) -> None:
    llaves = cifrado_s6.cargar()
    async with AsyncSessionLocal() as db:
        c = await db.connection()
        seriales = [r[0] for r in await c.execute(text("""
            SELECT serial FROM seriales_gestion
             WHERE f_esc >= :desde ORDER BY random() LIMIT :n
        """), {"desde": date.today() - timedelta(days=dias), "n": n})]
        print(f"Seriales de /planillas de los últimos {dias} días en la muestra: {len(seriales)}")

        tot = Counter()
        por_campo = Counter()
        distintos: dict[str, list] = defaultdict(list)
        t_h = t_g = 0.0
        for s in seriales:
            t0 = time.perf_counter()
            h = await buscar_histo_serial_exacto(s)
            t1 = time.perf_counter()
            g = await imagenes_guias.detalle(c, llaves, s)
            t2 = time.perf_counter()
            t_h += t1 - t0
            t_g += t2 - t1
            if h is None and g is None:
                tot["en ninguna fuente (paqueteo, iMile…)"] += 1
                continue
            if h is None:
                tot["solo en guias"] += 1
                continue
            if g is None:
                tot["solo en histo"] += 1
                continue
            tot["en las dos"] += 1
            iguales = True
            for campo in CAMPOS:
                if _n(h.get(campo)) != _n(g.get(campo)):
                    iguales = False
                    por_campo[campo] += 1
                    distintos[campo].append(s if campo in PERSONALES else (s, _n(h.get(campo)), _n(g.get(campo))))
            tot["  todos los campos iguales" if iguales else "  con algún campo distinto"] += 1

        await guias_consulta.registrar_acceso(
            c, usuario={"id": None, "username": "script:comparar_imagenes"}, ip=None, equipo="scripts.comparar_imagenes",
            recurso=imagenes_guias.RECURSO, modo="comparacion", termino=f"muestra de {len(seriales)}",
            seriales=seriales, canal="script",
        )
        await db.commit()

    print("\nResultado (seriales):")
    for k, v in sorted(tot.items()):
        print(f"  {k}: {v}")
    print(f"\nTiempo total: histo {t_h:.1f} s, guias {t_g:.1f} s")
    if por_campo:
        print("\nCampos distintos (seriales):")
        for campo, v in por_campo.most_common():
            print(f"  {campo}: {v}")
        for campo, filas in distintos.items():
            cab = "serial" if campo in PERSONALES else "serial | histo | guias"
            print(f"\n{campo} ({cab}), primeros {muestra}:")
            for f in filas[:muestra]:
                print("  ", f if isinstance(f, str) else " | ".join(f))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dias", type=int, default=7)
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--muestra", type=int, default=10)
    a = ap.parse_args()
    asyncio.run(main(a.dias, a.n, a.muestra))
