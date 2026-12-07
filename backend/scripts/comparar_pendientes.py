"""Paso 7 de la Ola 1: compara los pendientes de entrega de bases_web.histo y de operacion.guias.

Corre la consulta de pendientes en las dos fuentes, con las mismas reglas (lote de órdenes,
corte de 180 días y códigos del personal activo), y explica cada serial que solo sale en una:
- solo en histo y ya cerrado en el ERP (seriales_gestion) o en operacion.guias (el legado lo
  cerró después de las 4:00): histo está atrasado;
- solo en histo y no está en operacion.guias: falta en el ETL (sin explicar);
- solo en operacion.guias y no está en histo: guía nueva desde las 4:00 o tabla que histo no trae.
Solo muestra seriales y conteos: no descifra nada, así que no se registra en audit.accesos.

Uso, dentro del backend de producción:
    docker exec servilla_backend python -m scripts.comparar_pendientes
"""

import argparse
import asyncio
from datetime import date, timedelta

from sqlalchemy import select, text

from app.database import AsyncSessionLocal
from app.models.personal import Personal
from app.services import pendientes_guias
from app.services.bases_web import buscar_histo_seriales, fetch_pendientes_courier
from app.services.pendientes_entrega_service import TIPOS_PERSONAL, _codigos_numericos


def _clave(r: dict) -> str:
    return str(r.get("serial") or "").strip()


async def main(dias: int, muestra: int) -> None:
    async with AsyncSessionLocal() as db:
        personas = (await db.execute(select(Personal).where(
            Personal.tipo_personal.in_(TIPOS_PERSONAL), Personal.activo == True))).scalars().all()  # noqa: E712
        codigos = list(_codigos_numericos(list(personas)))

        histo = {_clave(r): r for r in await fetch_pendientes_courier(codigos, dias)}
        c = await db.connection()
        guias = {_clave(r): r for r in await pendientes_guias.pendientes(c, codigos, date.today() - timedelta(days=dias))}
        if not histo:
            print("bases_web.histo no devolvió nada: ¿hay conexión al MariaDB del WEB (BASES_WEB_URL)?")

        solo_histo = sorted(set(histo) - set(guias))
        solo_guias = sorted(set(guias) - set(histo))
        todos = sorted(set(histo) | set(guias))
        cerrados_erp = set((await c.execute(text(
            "SELECT serial FROM seriales_gestion WHERE serial = ANY(:s)"), {"s": todos})).scalars())

        # Cómo está en operacion.guias lo que solo sale en histo
        estado_guias = {f.serial: f for f in await c.execute(text("""
            SELECT serial, orden, cod_men, f_emi, retorno, ret_esc FROM operacion.guias WHERE serial = ANY(:s)
        """), {"s": solo_histo})}
        en_histo = {_clave(r) for r in await buscar_histo_seriales(solo_guias)}

    grupos: dict[str, list[str]] = {}

    def anotar(grupo: str, serial: str) -> None:
        grupos.setdefault(grupo, []).append(serial)

    for s in solo_histo:
        g = estado_guias.get(s)
        if s in cerrados_erp:
            anotar("solo histo: ya cerrado en el ERP (seriales_gestion)", s)
        elif g is None:
            anotar("solo histo: NO está en operacion.guias (sin explicar)", s)
        elif (g.retorno or "").strip().lower() in ("d", "o") or (g.ret_esc or "").strip().lower() not in ("i", "p"):
            anotar("solo histo: el legado ya lo cerró (operacion.guias al día)", s)
        else:
            anotar("solo histo: otro motivo (orden, cod_men o f_emi distintos; sin explicar)", s)
    for s in solo_guias:
        if s not in en_histo:
            anotar("solo guias: no está en histo (nuevo desde las 4:00 o tabla que histo no trae)", s)
        else:
            anotar("solo guias: está en histo con otro estado (sin explicar)", s)

    print(f"Corte: {dias} días; códigos de personal activo: {len(codigos)}")
    print(f"Pendientes en bases_web.histo:  {len(histo)}")
    print(f"Pendientes en operacion.guias:  {len(guias)}")
    print(f"En las dos: {len(set(histo) & set(guias))}")
    print(f"Ya cerrados en el ERP (se quitan con cualquier fuente): "
          f"histo {len(set(histo) & cerrados_erp)}, guias {len(set(guias) & cerrados_erp)}")
    for grupo, seriales in sorted(grupos.items()):
        print(f"  {grupo}: {len(seriales)} {seriales[:muestra]}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--dias", type=int, default=180)
    p.add_argument("--muestra", type=int, default=10, help="cuántos seriales mostrar por grupo")
    a = p.parse_args()
    asyncio.run(main(a.dias, a.muestra))
