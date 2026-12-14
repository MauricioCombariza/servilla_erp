"""Paso 7 de la Ola 1, consumidor 6: compara las filas de una orden para Generar DAT BCS en
bases_web.histo (fetch_histo_orden) y en operacion.guias (generar_dat_guias.filas_orden).

Para una muestra de órdenes reales, trae las dos versiones y las deja como las usan los servicios
de /generar-dat: serial normalizado (normalizar_serial), la última fila de cada serial repetido y
cada campo como lo escribe `campo()` en el .dat (sin espacios a los lados; f_emi como AAAAMMDD).
Si todos los campos son iguales, el .dat sale igual byte a byte con cualquiera de las dos fuentes.

Para comparar descifra cédula y nombre, pero NO los muestra: de los campos personales (identdes,
nombred, dir_pred) solo salen la orden y el serial. De los demás muestra los dos valores. La corrida
queda en audit.accesos (recurso generar_dat, usuario script:comparar_generar_dat) con todos los
seriales comparados.

Uso, dentro del backend de producción (no depende de GENERAR_DAT_FUENTE):
    docker exec servilla_backend python -m scripts.comparar_generar_dat --dias 45 --n 20
    docker exec servilla_backend python -m scripts.comparar_generar_dat --ordenes 125001,125002
"""

import argparse
import asyncio
import time
from collections import Counter, defaultdict
from datetime import date, timedelta

import pandas as pd
from sqlalchemy import text

from app.database import AsyncSessionLocal
from app.services import cifrado_s6, generar_dat_guias, guias_consulta
from app.services.bases_web import fetch_histo_orden
from app.services.formato_servilla_service import fecha_f_emi
from app.services.generar_dat_service import normalizar_serial

CAMPOS = tuple(c for c in generar_dat_guias.COLUMNAS if c != "serial")
PERSONALES = {"identdes", "nombred", "dir_pred"}


def _v(campo: str, v) -> str:
    """Como lo escribe campo() en el .dat: texto sin espacios a los lados; f_emi como AAAAMMDD."""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    if campo == "f_emi":
        f = fecha_f_emi(str(v).split(" ")[0])
        return f.strftime("%Y%m%d") if f else f"(no es fecha: {str(v).strip()!r})"
    return str(v).strip()


def _por_serial(filas: list[dict]) -> tuple[dict[str, dict], int]:
    """Como los servicios: serial normalizado y la última fila de cada serial repetido."""
    if not filas:
        return {}, 0
    df = pd.DataFrame(filas)
    df["serial"] = normalizar_serial(df["serial"])
    df = df[df["serial"] != ""]
    repetidos = int(df["serial"].duplicated().sum())
    df = df.drop_duplicates(subset=["serial"], keep="last")
    return {r["serial"]: r for r in df.to_dict("records")}, repetidos


async def _ordenes(c, dias: int, n: int, tablas: list[str]) -> list[str]:
    return [r[0] for r in await c.execute(text("""
        SELECT o FROM (
            SELECT DISTINCT btrim(orden) AS o FROM operacion.guias
             WHERE f_emi >= :desde AND tabla_legacy = ANY(:tablas) AND btrim(orden) ~ '^[0-9]+$'
        ) x ORDER BY random() LIMIT :n
    """), {"desde": date.today() - timedelta(days=dias), "tablas": tablas, "n": n})]


async def main(dias: int, n: int, tablas: list[str], ordenes: list[str], muestra: int) -> None:
    llaves = cifrado_s6.cargar()
    async with AsyncSessionLocal() as db:
        c = await db.connection()
        if not ordenes:
            ordenes = await _ordenes(c, dias, n, tablas)
        print(f"Órdenes en la muestra: {len(ordenes)} ({', '.join(sorted(ordenes))})")

        tot = Counter()
        por_campo = Counter()
        distintos: dict[str, list] = defaultdict(list)
        solo: dict[str, list] = defaultdict(list)
        comparados: set[str] = set()
        t_h = t_g = 0.0
        for o in ordenes:
            t0 = time.perf_counter()
            h_filas = await fetch_histo_orden(o)
            t1 = time.perf_counter()
            g_filas = await generar_dat_guias.filas_orden(c, llaves, o)
            t2 = time.perf_counter()
            t_h += t1 - t0
            t_g += t2 - t1
            h, rep_h = _por_serial(h_filas)
            g, rep_g = _por_serial(g_filas)
            tot["filas histo"] += len(h_filas)
            tot["filas guias"] += len(g_filas)
            tot["seriales repetidos en histo (se toma la última fila)"] += rep_h
            tot["seriales repetidos en guias (se toma la última fila)"] += rep_g
            for s in sorted(set(h) - set(g)):
                tot["seriales solo en histo"] += 1
                solo["histo"].append((o, s))
            for s in sorted(set(g) - set(h)):
                tot["seriales solo en guias"] += 1
                solo["guias"].append((o, s))
            orden_igual = True
            for s in sorted(set(h) & set(g)):
                comparados.add(s)
                tot["seriales en las dos"] += 1
                iguales = True
                for campo in CAMPOS:
                    vh, vg = _v(campo, h[s].get(campo)), _v(campo, g[s].get(campo))
                    if vh != vg:
                        iguales = False
                        por_campo[campo] += 1
                        distintos[campo].append((o, s) if campo in PERSONALES else (o, s, vh, vg))
                tot["  todos los campos iguales" if iguales else "  con algún campo distinto"] += 1
                orden_igual = orden_igual and iguales
            orden_igual = orden_igual and set(h) == set(g)
            tot["órdenes idénticas (el .dat sale igual)" if orden_igual else "órdenes con diferencias"] += 1

        await guias_consulta.registrar_acceso(
            c, usuario={"id": None, "username": "script:comparar_generar_dat"}, ip=None,
            equipo="scripts.comparar_generar_dat", recurso=generar_dat_guias.RECURSO, modo="comparacion",
            termino=f"{len(ordenes)} órdenes", seriales=sorted(comparados), canal="script",
        )
        await db.commit()

    print("\nResultado:")
    for k, v in sorted(tot.items()):
        print(f"  {k}: {v}")
    print(f"\nTiempo total: histo {t_h:.1f} s, guias {t_g:.1f} s")
    for fuente, filas in solo.items():
        print(f"\nSeriales solo en {fuente} (orden, serial), primeros {muestra}:")
        for f in filas[:muestra]:
            print("  ", " | ".join(f))
    if por_campo:
        print("\nCampos distintos (seriales):")
        for campo, v in por_campo.most_common():
            print(f"  {campo}: {v}")
        for campo, filas in distintos.items():
            cab = "orden | serial" if campo in PERSONALES else "orden | serial | histo | guias"
            print(f"\n{campo} ({cab}), primeros {muestra}:")
            for f in filas[:muestra]:
                print("  ", " | ".join(f))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dias", type=int, default=45, help="órdenes con guías de los últimos N días")
    ap.add_argument("--n", type=int, default=20, help="cuántas órdenes al azar")
    ap.add_argument("--tablas", default="guia8853,guia8851", help="tablas del legado (BCS por defecto)")
    ap.add_argument("--ordenes", default="", help="órdenes puntuales, separadas por coma (ignora --dias y --n)")
    ap.add_argument("--muestra", type=int, default=10)
    a = ap.parse_args()
    asyncio.run(main(a.dias, a.n, [t.strip() for t in a.tablas.split(",") if t.strip()],
                     [o.strip() for o in a.ordenes.split(",") if o.strip()], a.muestra))
