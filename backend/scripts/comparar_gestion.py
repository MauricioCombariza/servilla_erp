"""Compara la gestión de seriales (Flujo 3 de la carga masiva) armada desde bases_web.histo
(lo que hace hoy updateDashboard.py) y desde operacion.guias (gestion_guias.py).

Las dos fuentes pasan por el MISMO código: gestion_guias.transformar_dashboard (port de
updateDashboard.py, en paridad) y luego la derivación del ERP (ordenes_service
_preparar_columnas/_derivar_valores, exclusión Lecta/Prindel y corte 2026-01-01). Así cualquier
diferencia sale de los datos, no del código. No escribe nada en la base.

Para cada serial compara lo que termina en seriales_gestion/ordenes: orden, fecha de recepción
(f_esc), f_emi, cliente, ámbito, tipo de gestión (Entrega/Devolución), planilla y cod_men.

Al final cuenta, sobre operacion.guias, cuántas guías cambiarían de tipo de gestión si se
corrigen los tres errores de updateDashboard.py (retorno 'o', mapeo *DEV_ con espacio y
estado '0'). Eso cambia lo que se factura: es una decisión aparte, no la toma este script.

Solo muestra seriales, órdenes, planillas, códigos y conteos: no lee ni descifra columnas
personales, así que no se registra en audit.accesos.

Uso, dentro del backend de producción (no depende de GESTION_FUENTE):
    docker exec servilla_backend python -m scripts.comparar_gestion --dias 60
"""

import argparse
import asyncio
import time
from collections import Counter

import pandas as pd

from app.database import AsyncSessionLocal
from app.services import gestion_guias, ordenes_service
from app.services.bases_web import fetch_histo_dashboard

CAMPOS = ("orden", "f_esc", "f_emi", "cliente", "ambito", "tipo_gestion", "planilla", "cod_men")


def derivar(df: pd.DataFrame) -> pd.DataFrame:
    """Lo que el ERP haría con estas filas de dashboard.csv, indexado por serial."""
    cour = df["courrier"].fillna("").str.strip().str.upper()
    excluidas = cour.isin(ordenes_service._COURIERS_EXCLUIDOS)
    df = ordenes_service._preparar_columnas(df[~excluidas].copy(), False)
    df = ordenes_service._derivar_valores(df, False)
    fechas = ordenes_service._parse_fechas(df["fecha_recepcion"])
    vigentes = fechas.notna() & (fechas >= pd.Timestamp(ordenes_service.DATE_CORTE))
    df, fechas = df[vigentes], fechas[vigentes]
    f_emi = ordenes_service._parse_fechas(df["_f_emi_raw"]).dt.date
    out = pd.DataFrame({
        "serial": df["serial"].fillna("").str.strip(),
        "orden": df["k_orden"],
        "f_esc": fechas.dt.date,
        "f_emi": f_emi.where(f_emi.notna(), fechas.dt.date),
        "cliente": df["nombre_cliente"].fillna("").astype(str).str.strip(),
        "ambito": df["k_es_local"].map({True: "bogota", False: "nacional"}),
        "tipo_gestion": df["k_tipo_gestion"],
        "planilla": df["k_planilla"],
        "cod_men": df["k_cod_men"].astype(str).str.zfill(4).str[:4],
    })
    # El upsert procesa en orden: si un serial se repite, queda el último.
    return out.drop_duplicates("serial", keep="last").set_index("serial")


def _muestra(xs, n):
    xs = sorted(xs)
    return ", ".join(map(str, xs[:n])) + (f" … (+{len(xs) - n})" if len(xs) > n else "")


async def main(dias: int, muestra: int) -> None:
    t0 = time.perf_counter()
    crudo_h = pd.DataFrame(await fetch_histo_dashboard(dias))
    t1 = time.perf_counter()
    async with AsyncSessionLocal() as db:
        courier_externo = await gestion_guias.cargar_courier_externo(db)
        crudo_g = await gestion_guias.leer_guias(db, dias)
    t2 = time.perf_counter()
    print(f"Ventana: {dias} días · courier_externo: {len(courier_externo)} códigos")
    print(f"Filas leídas: histo {len(crudo_h):,} ({t1 - t0:.1f} s) · guias {len(crudo_g):,} ({t2 - t1:.1f} s)")

    tr = gestion_guias.transformar_dashboard
    h = derivar(gestion_guias.a_csv(tr(crudo_h, courier_externo)))
    g = derivar(gestion_guias.a_csv(tr(crudo_g, courier_externo)))
    print(f"Seriales que llegarían a seriales_gestion: histo {len(h):,} · guias {len(g):,}")

    comunes = h.index.intersection(g.index)
    solo_h = h.index.difference(g.index)
    solo_g = g.index.difference(h.index)
    hc, gc = h.loc[comunes], g.loc[comunes]
    distintos = Counter()
    ejemplos: dict[str, list] = {}
    iguales = pd.Series(True, index=comunes)
    for campo in CAMPOS:
        a = hc[campo].astype(str)
        b = gc[campo].astype(str)
        dif = a != b
        iguales &= ~dif
        if dif.any():
            distintos[campo] = int(dif.sum())
            ejemplos[campo] = [
                (s, a[s], b[s]) for s in dif[dif].index[:muestra]
            ]

    print(f"\nEn las dos: {len(comunes):,} · idénticos en todos los campos: {int(iguales.sum()):,}")
    for campo, n in distintos.most_common():
        print(f"  distinto en {campo}: {n:,}")
        for s, a, b in ejemplos[campo]:
            print(f"      {s}: histo={a!r} guias={b!r}")
    if distintos.get("tipo_gestion"):
        cambio = Counter(
            f"{hc.at[s, 'tipo_gestion']}→{gc.at[s, 'tipo_gestion']}"
            for s in comunes[(hc["tipo_gestion"] != gc["tipo_gestion"]).to_numpy()]
        )
        print(f"  tipo_gestion histo→guias: {dict(cambio)}")

    print(f"\nSolo en histo: {len(solo_h):,}  {_muestra(solo_h, muestra)}")
    print(f"Solo en guias: {len(solo_g):,}  {_muestra(solo_g, muestra)}")

    # Efecto de corregir los tres errores de updateDashboard.py (solo sobre guias).
    gc_ = derivar(gestion_guias.a_csv(tr(crudo_g, courier_externo, corregir=True)))
    cambia = g.index.intersection(gc_.index)
    cambia = cambia[(g.loc[cambia, "tipo_gestion"] != gc_.loc[cambia, "tipo_gestion"]).to_numpy()]
    por_tipo = Counter(
        f"{g.at[s, 'tipo_gestion']}→{gc_.at[s, 'tipo_gestion']}" for s in cambia
    )
    print(f"\nSi se corrigen los 3 errores de updateDashboard.py: {len(cambia):,} seriales cambian "
          f"de tipo de gestión {dict(por_tipo)}")
    print(f"  ejemplos: {_muestra(cambia, muestra)}")
    print(f"\nTiempo total: {time.perf_counter() - t0:.1f} s")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--dias", type=int, default=gestion_guias.DIAS_VENTANA)
    p.add_argument("--muestra", type=int, default=5, help="ejemplos por diferencia")
    a = p.parse_args()
    asyncio.run(main(a.dias, a.muestra))
