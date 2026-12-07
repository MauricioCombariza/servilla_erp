"""Paso 7 de la Ola 1: compara los pendientes de entrega de bases_web.histo y de operacion.guias.

Corre la consulta de pendientes en las dos fuentes, con el mismo lote de órdenes, el mismo corte y
los códigos del personal activo, y explica cada serial que no sale igual:
- en las dos, pero con otro mensajero: en guias manda /planillas (se corrige al escanear);
- solo en histo: el legado ya lo cerró (guias al día cada 10 min), /planillas lo pasó a otro
  mensajero, no tiene mensajero en ninguna fuente o no está en operacion.guias;
- solo en guias: no está en histo (nuevo desde las 4:00 o tabla que histo no trae) o histo no le
  tiene el mismo mensajero.
Solo muestra seriales y conteos: no descifra nada, así que no se registra en audit.accesos.

Uso, dentro del backend de producción (no depende de PENDIENTES_FUENTE):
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
from app.services.pendientes_entrega_service import SIN_ASIGNAR, TIPOS_PERSONAL, _codigos_numericos


def _s(v) -> str:
    return str(v or "").strip()


def _cod(v) -> int | None:
    v = _s(v)
    return int(v) if v.isdigit() else None


async def main(dias: int, muestra: int) -> None:
    async with AsyncSessionLocal() as db:
        personas = (await db.execute(select(Personal).where(
            Personal.tipo_personal.in_(TIPOS_PERSONAL), Personal.activo == True))).scalars().all()  # noqa: E712
        codigos = list(_codigos_numericos(list(personas)))

        histo = {_s(r["serial"]): r for r in await fetch_pendientes_courier(codigos, dias)}
        c = await db.connection()
        guias = {_s(r["serial"]): r for r in await pendientes_guias.pendientes(c, codigos, date.today() - timedelta(days=dias))}
        if not histo:
            print("bases_web.histo no devolvió nada: ¿hay conexión al MariaDB del WEB (BASES_WEB_URL)?")

        ambos = set(histo) & set(guias)
        solo_histo = sorted(set(histo) - set(guias))
        solo_guias = sorted(set(guias) - set(histo))
        detalle = {f.serial: f for f in await c.execute(text("""
            SELECT g.serial, g.retorno, g.ret_esc,
                   NULLIF(trim(sg.cod_men), '') AS planillas, NULLIF(trim(g.cod_men), '') AS legado,
                   NULLIF(trim(gm.cod_men), '') AS copia_histo
              FROM operacion.guias g
              LEFT JOIN seriales_gestion sg ON sg.serial = g.serial
              LEFT JOIN operacion.guias_mensajero gm ON gm.serial = g.serial
             WHERE g.serial = ANY(:s)
        """), {"s": solo_histo})}
        en_histo = {_s(r.get("serial")): r for r in await buscar_histo_seriales(solo_guias)}

    grupos: dict[str, list[str]] = {}

    def anotar(grupo: str, serial: str) -> None:
        grupos.setdefault(grupo, []).append(serial)

    for s in sorted(ambos):
        if _cod(histo[s]["cod_men"]) != _cod(guias[s]["cod_men"]):
            anotar(f"en las dos, otro mensajero (en guias viene de {guias[s].get('fuente_cod_men')})", s)
    for s in solo_histo:
        d = detalle.get(s)
        if d is None:
            anotar("solo histo: NO está en operacion.guias (sin explicar)", s)
        elif _s(d.retorno).lower() in ("d", "o") or _s(d.ret_esc).lower() not in ("i", "p"):
            anotar("solo histo: el legado ya lo cerró (guias al día)", s)
        elif _cod(d.planillas) == SIN_ASIGNAR:
            anotar("solo histo: /planillas lo pasó a 0000 (sin asignar, no sale en pendientes)", s)
        elif _cod(d.planillas) is not None and _cod(d.planillas) != _cod(histo[s]["cod_men"]):
            anotar("solo histo: /planillas lo tiene con otro mensajero (inactivo o fuera de la lista)", s)
        elif all(_cod(x) is None for x in (d.planillas, d.legado, d.copia_histo)):
            anotar("solo histo: sin mensajero en ninguna fuente (¿falta correr cargar_mensajero_histo?)", s)
        else:
            anotar("solo histo: otro motivo (orden o f_emi distintos; sin explicar)", s)
    for s in solo_guias:
        h = en_histo.get(s)
        if h is None:
            anotar("solo guias: no está en histo (nuevo desde las 4:00 o tabla que histo no trae)", s)
        elif _cod(h.get("cod_men")) != _cod(guias[s]["cod_men"]):
            anotar(f"solo guias: histo tiene otro mensajero (en guias viene de {guias[s].get('fuente_cod_men')})", s)
        else:
            anotar("solo guias: histo lo tiene cerrado o fuera del lote (sin explicar)", s)

    fuentes: dict[str, int] = {}
    for r in guias.values():
        fuentes[r.get("fuente_cod_men") or "?"] = fuentes.get(r.get("fuente_cod_men") or "?", 0) + 1

    print(f"Corte: {dias} días; códigos de personal activo: {len(codigos)}")
    print(f"Pendientes en bases_web.histo:  {len(histo)}")
    print(f"Pendientes en operacion.guias:  {len(guias)}  (mensajero tomado de: {fuentes})")
    print(f"En las dos: {len(ambos)}")
    for grupo, seriales in sorted(grupos.items()):
        print(f"  {grupo}: {len(seriales)} {seriales[:muestra]}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--dias", type=int, default=180)
    p.add_argument("--muestra", type=int, default=10, help="cuántos seriales mostrar por grupo")
    a = p.parse_args()
    asyncio.run(main(a.dias, a.muestra))
