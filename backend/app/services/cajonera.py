"""Cargue a cajonera desde el ERP: opción 1 del menú `plan` del SCO (PLA_RET, "Automática", salida2e.prg).

Un grupo es un sector de una orden, lo que en el SCO es una ficha de cajonera (FIS). Al leerlo, todas sus guías en
retorno 'i' pasan a 'j', motivo 71 "cajonera inicial". Se puede leer la FIS (legacy.cajon) o cualquier guía del
grupo: las órdenes ingresadas en el ERP no tienen FIS. También se pueden marcar varios grupos en la lista.

Durante el piloto solo entran las guías del ERP; las del SCO se siguen pasando allá. El commit es de quien llama.
No lee datos personales.
"""
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.services import escritura_guias
from app.services.ingreso_ordenes import ahora

DIAS = 60  # la lista sin buscar una orden: el SCO tiene cientos de miles de guías viejas que se quedaron en 'i'
MAX_GRUPOS = 1000
N_ORDEN = "(substring(btrim(g.orden) from '^-?[0-9]+')::bigint)"  # la expresión de su índice


class NoSePuede(ValueError):
    """El mensaje se muestra tal cual en pantalla."""


class Grupo(BaseModel):
    orden: str
    cod_sec: str


class GrupoPendiente(Grupo):
    entidad: str
    por_pasar: int
    en_cajonera: int
    por_revisar: bool  # a la orden le faltan devoluciones por decidir: no pasa


class Paso(BaseModel):
    grupo: int
    guias: int
    orden: str = ""  # vacíos si fueron varios
    cod_sec: str = ""
    entidad: str = ""


class Movimiento(BaseModel):
    grupo: int
    creado_en: datetime
    usuario: str | None
    ordenes: list[str]
    sectores: list[str]
    guias: int
    deshecho: bool


_POR_REVISAR = text("""
    SELECT DISTINCT o.orden::text FROM operacion.ingreso_ordenes o JOIN operacion.ingreso_guias i ON i.ingreso_id = o.id
     WHERE o.directa AND o.anulado_en IS NULL AND i.propuesta IS NOT NULL AND i.devolver IS NULL""")


async def por_revisar(c: AsyncConnection) -> set[str]:
    """Las órdenes con devoluciones por decidir: no se mueven hasta que alguien las revise."""
    return set(await c.scalars(_POR_REVISAR))


async def pendientes(c: AsyncConnection, orden: int | None = None) -> list[GrupoPendiente]:
    """Los grupos con guías por pasar: de una orden, o de las que se emitieron en los últimos DIAS días."""
    filtro = f"{N_ORDEN} = :n" if orden else "g.f_emi > current_date - CAST(:n AS integer)"
    filas = await c.execute(text(f"""
        SELECT btrim(g.orden) AS orden, btrim(coalesce(g.cod_sec, '')) AS cod_sec,
               max(btrim(coalesce(g.no_entidad, ''))) AS entidad,
               count(*) FILTER (WHERE btrim(g.retorno) = 'i') AS por_pasar,
               count(*) FILTER (WHERE btrim(g.retorno) = 'j') AS en_cajonera
          FROM operacion.guias g
         WHERE {filtro} AND g.origen = ANY(CAST(:o AS text[])) AND btrim(g.retorno) IN ('i', 'j')
         GROUP BY 1, 2 HAVING count(*) FILTER (WHERE btrim(g.retorno) = 'i') > 0
         ORDER BY 1 DESC, 2 LIMIT :lim
    """), {"n": orden or DIAS, "o": escritura_guias.origenes(), "lim": MAX_GRUPOS})
    revisar = await por_revisar(c)
    return [GrupoPendiente(**f._mapping, por_revisar=f.orden in revisar) for f in filas]


def codigos(leido: str) -> list[str]:
    """El código de barras lleva un 0 adelante si el serial es de largo impar (impresion_guias), y la FIS puede
    venir rellena de ceros. Primero, tal como se leyó."""
    s = leido.strip()
    return list(dict.fromkeys(x for x in (s, s.removeprefix("0"), s.lstrip("0")) if x))


async def buscar(c: AsyncConnection, leido: str) -> Grupo:
    """El grupo de una FIS o de una guía."""
    leidos = codigos(leido)
    if not leidos:
        raise NoSePuede("No se leyó ningún código")
    guias = {f.serial: f for f in await c.execute(text("""
        SELECT btrim(serial) AS serial, btrim(coalesce(orden, '')) AS orden, btrim(coalesce(cod_sec, '')) AS cod_sec,
               origen FROM operacion.guias WHERE serial = ANY(CAST(:s AS text[]))"""), {"s": leidos})}
    for s in leidos:
        if f := guias.get(s):
            if f.origen not in escritura_guias.origenes():
                raise NoSePuede(f"La guía {s} es del SCO: se pasa a cajonera allá")
            return Grupo(orden=f.orden, cod_sec=f.cod_sec)
    if "sco" in escritura_guias.origenes() and await c.scalar(text("SELECT to_regclass('legacy.cajon') IS NOT NULL")):
        fichas = {f.serial: f for f in await c.execute(text("""
            SELECT btrim(serial) AS serial, btrim(coalesce(orden, '')) AS orden,
                   btrim(coalesce(cod_sec, '')) AS cod_sec FROM legacy.cajon
             WHERE NOT _borrado AND btrim(serial) = ANY(CAST(:s AS text[])) ORDER BY _recno"""), {"s": leidos})}
        for s in leidos:
            if f := fichas.get(s):
                return Grupo(orden=f.orden, cod_sec=f.cod_sec)
    raise NoSePuede(f"El código {leido.strip()} no es de una guía ni de una ficha de cajonera")


async def pasar(c: AsyncConnection, grupos: Sequence[Grupo], *, usuario_id: int | None) -> tuple[Paso, list[str]]:
    """Pasa a 'j' lo que siga en 'i' de esos grupos. Devuelve también los seriales, para gestion_guias."""
    origenes = escritura_guias.origenes()
    pedidos = list(dict.fromkeys((g.orden.strip(), g.cod_sec.strip()) for g in grupos))
    if not pedidos or not all(o.isdigit() for o, _ in pedidos):
        raise NoSePuede("Falta la orden")
    if malas := sorted({o for o, _ in pedidos} & await por_revisar(c)):
        raise NoSePuede(f"A la orden {', '.join(malas)} le faltan devoluciones por revisar en Ingreso de Órdenes")
    filas = (await c.execute(text(f"""
        SELECT g.serial, btrim(coalesce(g.no_entidad, '')) AS entidad, btrim(g.retorno) AS retorno
          FROM operacion.guias g
          JOIN unnest(CAST(:n AS bigint[]), CAST(:s AS text[])) AS p(n, sec)
            ON {N_ORDEN} = p.n AND btrim(coalesce(g.cod_sec, '')) = p.sec
         WHERE g.origen = ANY(CAST(:o AS text[]))
    """), {"n": [int(o) for o, _ in pedidos], "s": [s for _, s in pedidos], "o": origenes})).all()
    seriales = [f.serial for f in filas if f.retorno == "i"]
    r = await escritura_guias.cambiar(
        c, seriales, {"retorno": "j", "cod_mot": "71", "motivo": "cajonera inicial", "f_ret": ahora().date()},
        tipo="cajonera", espera={"retorno": ["i"]}, usuario_id=usuario_id) if seriales else None
    if r is None or not r.aplicadas:
        if not filas:
            raise NoSePuede("Ese sector no tiene guías en el ERP")
        en_j = sum(f.retorno == "j" for f in filas)
        raise NoSePuede("Ese sector ya está en cajonera" if en_j else "Ese sector ya se procesó")
    uno = dict(zip(("orden", "cod_sec"), pedidos[0])) | {"entidad": filas[0].entidad} if len(pedidos) == 1 else {}
    return Paso(grupo=r.grupo, guias=len(r.aplicadas), **uno), r.aplicadas


async def movimientos(c: AsyncConnection, limite: int = 30) -> list[Movimiento]:
    """Lo último que se pasó a cajonera, para revisarlo o deshacerlo."""
    return [Movimiento(**f._mapping) for f in await c.execute(text("""
        WITH u AS (SELECT grupo FROM operacion.movimientos_guia
                    WHERE tipo = 'cajonera' AND creado_en > now() - interval '3 days'
                    GROUP BY grupo ORDER BY grupo DESC LIMIT :lim)
        SELECT m.grupo, min(m.creado_en) AS creado_en, max(us.username) AS usuario, count(*) AS guias,
               array_agg(DISTINCT btrim(g.orden)) AS ordenes,
               array_agg(DISTINCT btrim(coalesce(g.cod_sec, ''))) AS sectores,
               bool_and(m.deshecho_en IS NOT NULL) AS deshecho
          FROM u JOIN operacion.movimientos_guia m ON m.grupo = u.grupo
          JOIN operacion.guias g ON g.serial = m.serial
          LEFT JOIN usuarios us ON us.id = m.usuario_id
         GROUP BY m.grupo ORDER BY m.grupo DESC"""), {"lim": limite})]


async def deshacer(c: AsyncConnection, grupo: int, *, usuario_id: int | None) -> escritura_guias.Resultado:
    """Devuelve el grupo a 'i'. Las que ya salieron en una planilla se omiten."""
    if not await c.scalar(text("""SELECT EXISTS (SELECT 1 FROM operacion.movimientos_guia
                                   WHERE grupo = :g AND tipo = 'cajonera')"""), {"g": grupo}):
        raise NoSePuede("Ese movimiento de cajonera no existe")
    r = await escritura_guias.deshacer(c, grupo, usuario_id=usuario_id)
    if not r.aplicadas:
        raise NoSePuede("No hay nada que deshacer: ya se deshizo o las guías salieron en una planilla")
    return r
