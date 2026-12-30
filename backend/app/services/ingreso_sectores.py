"""Corregir el sector de una guía ya ingresada directo en el ERP (en el SCO se hacía sobre guiaNNNN).

Solo mientras la guía siga en 'i': después de cajonera el sector ya está en el grupo físico. Las devoluciones
(*DEV) no se cambian aquí, sino en su propia lista. El commit es de quien llama.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.services import arrastre, cifrado_s6, escritura_guias, ingreso_ordenes
from app.services.cajonera import codigos
from app.services.ingreso_archivo import ascii_sco
from app.services.ingreso_directo import NoSePuede, cajas_por_sector

RECURSO = "ingreso_sectores"
MAX_LISTA = 500

# Las aliadas del Banco (p/93) van sin sector y no cuentan
SIN_SECTOR = "btrim(coalesce(g.cod_sec, '')) = '' AND btrim(g.retorno) = 'i'"


@dataclass(frozen=True)
class Lista:
    orden: int
    sin_sector: int  # las que faltan en toda la orden, aunque se busque una sola
    impresa: bool
    guias: list[dict[str, Any]]


async def _orden(c: AsyncConnection, ingreso: int, *, bloquear: bool = False) -> Any:
    o = (await c.execute(text(f"""
        SELECT orden, destino, comentario, creado_en FROM operacion.ingreso_ordenes
         WHERE id = :i AND directa AND anulado_en IS NULL {"FOR UPDATE" if bloquear else ""}"""), {"i": ingreso})).first()
    if o is None:
        raise NoSePuede("La orden no existe, está anulada o se ingresó por el SCO")
    return o


async def listar(c: AsyncConnection, ingreso: int, buscar: str = "") -> Lista:
    """Las guías sin sector o, con `buscar`, la que tenga ese serial o número. Trae la dirección, sin la cual no
    se puede escoger el sector: quien llama deja el acceso en la auditoría."""
    o = await _orden(c, ingreso)
    filtro = ("(i.serial = ANY(CAST(:s AS text[])) OR i.secuencia::text = :b)" if buscar else SIN_SECTOR)
    filas = await c.execute(text(f"""
        SELECT i.secuencia, i.serial, coalesce(g.ciudad1, '') AS ciudad, coalesce(g.barrd1, '') AS barrio,
               coalesce(pgp_sym_decrypt(g.dirdes1_c, :llave), '') AS direccion, btrim(coalesce(g.cod_sec, '')) AS sector,
               btrim(g.retorno) = 'i' AND btrim(g.ret_esc) = 'i' AND coalesce(g.cod_sec, '') NOT LIKE '*%' AS se_puede
          FROM operacion.ingreso_guias i JOIN operacion.guias g ON g.serial = i.serial
         WHERE i.ingreso_id = :i AND {filtro} ORDER BY i.secuencia LIMIT {MAX_LISTA}
    """), {"i": ingreso, "llave": cifrado_s6.cargar().cifrado, **({"s": codigos(buscar), "b": buscar} if buscar else {})})
    faltan = await c.scalar(text(f"""SELECT count(*) FROM operacion.ingreso_guias i
        JOIN operacion.guias g ON g.serial = i.serial WHERE i.ingreso_id = :i AND {SIN_SECTOR}"""), {"i": ingreso})
    impresa = await c.scalar(text("""SELECT EXISTS (SELECT 1 FROM audit.accesos WHERE recurso = 'impresion_guias'
        AND detalle->>'termino' = :o AND fecha >= :f)"""), {"o": str(o.orden), "f": o.creado_en})
    return Lista(o.orden, faltan, impresa, [dict(f._mapping) for f in filas])


async def cambiar(c: AsyncConnection, ingreso: int, secuencias: Sequence[int], sector: str, *,
                  usuario_id: int | None) -> int:
    """Todas o ninguna. Vuelve a calcular la ruta y la caja, que dependen del sector."""
    o = await _orden(c, ingreso, bloquear=True)
    sector = sector.strip().upper()
    if sector.startswith("*"):
        raise NoSePuede("Las devoluciones se deciden en su propia lista, no cambiando el sector")
    if sector not in await ingreso_ordenes.sectores_validos(c):
        raise NoSePuede(f"El sector {sector or 'vacío'} no existe")
    pedidas = sorted(set(secuencias))
    filas = (await c.execute(text("""
        SELECT i.secuencia, i.serial, coalesce(g.ciudad1, '') AS ciudad, coalesce(g.cod_sec, '') AS sector,
               coalesce(g.ruta, '') AS ruta, coalesce(pgp_sym_decrypt(g.dirdes1_c, :llave), '') AS direccion
          FROM operacion.ingreso_guias i JOIN operacion.guias g ON g.serial = i.serial
         WHERE i.ingreso_id = :i AND i.secuencia = ANY(CAST(:s AS integer[]))
    """), {"i": ingreso, "s": pedidas, "llave": cifrado_s6.cargar().cifrado})).all()
    if len(filas) != len(pedidas):
        raise NoSePuede("Alguna de esas guías no es de esta orden")
    if n := sum(f.sector.startswith("*") for f in filas):
        raise NoSePuede(f"{n} de esas guías están como devolución: cámbialas en Ver devoluciones")
    rutas = await arrastre.cargar_rutas(c)
    por_ruta: dict[str, list[str]] = defaultdict(list)
    for f in filas:
        ruta = f.ruta if rutas is None else arrastre.ruta_de(rutas, f.ciudad, sector, f.direccion)
        por_ruta[ruta].append(f.serial)
    grupo, omitidas = None, 0
    for ruta, seriales in sorted(por_ruta.items()):
        r = await escritura_guias.cambiar(c, seriales, {"cod_sec": sector, "ruta": ruta}, tipo="ajuste",
                                          espera={"retorno": ["i"], "ret_esc": ["i"]}, usuario_id=usuario_id, grupo=grupo)
        grupo, omitidas = r.grupo, omitidas + len(r.omitidas)
    if omitidas:  # quien llama deshace todo
        raise NoSePuede(f"{omitidas} guías ya pasaron a cajonera o son de una aliada: no se cambió ninguna")
    # sector_arrastre es el que conserva la guía si después se decide no devolverla
    caja = (await cajas_por_sector(c, ascii_sco(o.comentario).strip())).get(sector) if o.destino == "general" else None
    await c.execute(text("""
        UPDATE operacion.ingreso_guias SET sector_arrastre = :sector, barrd2 = coalesce(CAST(:caja AS text), barrd2)
         WHERE ingreso_id = :i AND secuencia = ANY(CAST(:s AS integer[]))"""),
                    {"sector": sector, "caja": caja, "i": ingreso, "s": pedidas})
    return len(filas)
