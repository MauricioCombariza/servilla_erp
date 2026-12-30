"""Planillas de ciudades escritas por el ERP: lo que hace ciu_erp.prg en el SCO, sin el puente.

- Sectores: todas las guías de una orden y un sector que sigan en 'i' o en cajonera pasan a 'l', motivo 74 "Lleva
  Ciudad". En el SCO es una FIS; las órdenes ingresadas en el ERP no tienen, así que se escoge el sector o se lee
  cualquiera de sus guías. (El SCO solo toma 'i': aquí también 'j', por si ya se pasaron en la pantalla de Cajonera.)
- Ajustes: guías sueltas que se leen una por una y pasan a 'l', motivo 69 "Lleva Ajuste". Reemplazan el Lote AJ: no
  hay que cargarlas antes a un lote 'k'. Pueden venir de otra planilla, pero no estar entregadas ni devueltas.

Los sectores *DEV_ (devoluciones) no se mandan: si una guía de esas sí va, se lee como ajuste.

El número sale de la serie propia (compania.cs_cajon en el SCO). Durante el piloto solo entran las guías del ERP.
El commit es de quien llama. No lee datos personales.
"""
from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.services import cajonera, escritura_guias, numeracion
from app.services.escaneo_guias import CERRADAS, codigos
from app.services.ingreso_ordenes import ahora
from app.services.planilla_ciudad_crear import EnvioCiudad, Fis, NoSePuede, listar
from app.services.planilla_lleva import EnvioVacio

SIN_PLANILLA = ["i", "j"]  # retornos de los que sale un sector
RANGO = range(333000, 360001)  # el de ciu_erp.prg: por el número se sabe que es de ciudades


class Ajuste(BaseModel):
    serial: str
    orden: str
    cod_sec: str
    entidad: str
    ciudad: str
    aviso: str | None = None


async def _hay_por_revisar(c: AsyncConnection, ordenes: set[str]) -> None:
    if malas := sorted(ordenes & await cajonera.por_revisar(c)):
        raise NoSePuede(f"A la orden {', '.join(malas)} le faltan devoluciones por revisar en Ingreso de Órdenes")


def _sin_devoluciones(cod_sec: str) -> None:
    if cod_sec.startswith("*DEV_"):
        raise NoSePuede(f"El sector {cod_sec} es de devoluciones: no se manda")


async def leer_sector(c: AsyncConnection, codigo: str) -> Fis:
    """El sector de una FIS o de una guía, con lo que falta por planillar."""
    try:
        g = await cajonera.buscar(c, codigo)
    except cajonera.NoSePuede as e:
        raise NoSePuede(str(e))
    _sin_devoluciones(g.cod_sec)
    await _hay_por_revisar(c, {g.orden})
    f = (await c.execute(text(f"""
        SELECT count(*) AS n, max(btrim(coalesce(g.no_entidad, ''))) AS entidad FROM operacion.guias g
         WHERE {cajonera.N_ORDEN} = :o AND btrim(coalesce(g.cod_sec, '')) = :s AND g.origen = ANY(CAST(:orig AS text[]))
           AND btrim(g.retorno) = ANY(CAST(:r AS text[])) AND btrim(coalesce(g.ret_esc, '')) = 'i'
    """), {"o": int(g.orden or 0), "s": g.cod_sec, "orig": escritura_guias.origenes(), "r": SIN_PLANILLA})).one()
    if not f.n:
        raise NoSePuede(f"El sector {g.cod_sec or 'vacío'} de la orden {g.orden} ya no tiene guías por planillar")
    return Fis(fis="", cod_sec=g.cod_sec, orden=g.orden, entidad=f.entidad, sobres=f.n)


_GUIA = """
    SELECT g.id, g.serial, g.origen, btrim(coalesce(g.orden, '')) AS orden, btrim(coalesce(g.cod_sec, '')) AS cod_sec,
           btrim(coalesce(g.no_entidad, '')) AS entidad, btrim(coalesce(g.ciudad1, '')) AS ciudad,
           btrim(coalesce(g.retorno, '')) AS retorno, btrim(coalesce(g.ret_esc, '')) AS ret_esc,
           btrim(coalesce(g.planilla, '')) AS planilla, btrim(coalesce(g.cod_men, '')) AS cod_men
      FROM operacion.guias g """


def _revisar_ajuste(f) -> None:
    if f.origen not in escritura_guias.origenes():
        raise NoSePuede(f"La guía {f.serial} es del SCO: va en una planilla de allá")
    for estado in ("E", "D"):
        if estado in (f.retorno, f.ret_esc):
            raise NoSePuede(f"La guía {f.serial} está {CERRADAS[estado]}: no se puede mandar")


async def leer_ajuste(c: AsyncConnection, codigo: str) -> Ajuste:
    posibles = codigos(codigo)
    guias = {f.serial: f for f in await c.execute(text(_GUIA + "WHERE g.serial = ANY(CAST(:s AS text[]))"),
                                                  {"s": posibles})}
    f = next((guias[s] for s in posibles if s in guias), None)
    if f is None:
        raise NoSePuede(f"La guía {codigo.strip()} no existe")
    _revisar_ajuste(f)
    await _hay_por_revisar(c, {f.orden})
    aviso = f"Sale de la planilla {f.planilla}, del {f.cod_men or 'operador vacío'}" if f.retorno == "l" and f.planilla else None
    return Ajuste(serial=f.serial, orden=f.orden, cod_sec=f.cod_sec, entidad=f.entidad, ciudad=f.ciudad, aviso=aviso)


async def crear(
    c: AsyncConnection, cod_men: str, transporta: str, num_guia: str, sectores: Sequence[cajonera.Grupo],
    ajustes: Sequence[str], usuario_id: int | None,
) -> tuple[EnvioCiudad, list[str]]:
    """La planilla completa, con su número. Devuelve también los seriales, para gestion_guias."""
    permitidos = escritura_guias.origenes()
    if not (await c.execute(text("SELECT 1 FROM personal WHERE codigo = :c"), {"c": cod_men})).first():
        raise NoSePuede(f"El courier {cod_men} no está en Personal.")
    pedidos = list(dict.fromkeys((g.orden.strip(), g.cod_sec.strip()) for g in sectores))
    sueltas = list(dict.fromkeys(ajustes))
    pedidas = set(sueltas)
    for _, sector in pedidos:
        _sin_devoluciones(sector)
    # Se bloquean todas juntas y en orden de id, para no trabarse con otra planilla o con el escáner. Si otra
    # persona se las llevó mientras tanto, se ve aquí: el número se pide después y no se gasta.
    ids = list(await c.scalars(text(f"""
        SELECT g.id FROM operacion.guias g
          JOIN unnest(CAST(:n AS bigint[]), CAST(:s AS text[])) AS p(n, sec)
            ON {cajonera.N_ORDEN} = p.n AND btrim(coalesce(g.cod_sec, '')) = p.sec
         WHERE g.origen = ANY(CAST(:o AS text[])) AND btrim(g.retorno) = ANY(CAST(:r AS text[]))
        UNION SELECT id FROM operacion.guias WHERE serial = ANY(CAST(:a AS text[]))
    """), {"n": [int(o) for o, _ in pedidos], "s": [s for _, s in pedidos], "o": permitidos, "r": SIN_PLANILLA,
           "a": sueltas}))
    filas = (await c.execute(text(_GUIA + "WHERE g.id = ANY(CAST(:i AS bigint[])) ORDER BY g.id FOR UPDATE"),
                             {"i": ids})).all()
    aj = {f.serial: f for f in filas if f.serial in pedidas}
    if faltan := [s for s in sueltas if s not in aj]:
        raise NoSePuede(f"La guía {faltan[0]} no existe")
    for f in aj.values():
        _revisar_ajuste(f)
    por: dict[tuple[str, str], list[str]] = {k: [] for k in pedidos}
    for f in filas:
        if f.serial not in aj and (f.orden, f.cod_sec) in por and f.retorno in SIN_PLANILLA and f.ret_esc == "i":
            por[f.orden, f.cod_sec].append(f.serial)
    de_sector = [s for x in por.values() for s in x]
    if not de_sector and not aj:
        raise EnvioVacio
    await _hay_por_revisar(c, {o for (o, _), x in por.items() if x} | {f.orden for f in aj.values()})

    numero = await numeracion.tomar_planilla_ciudad(c)
    if numero not in RANGO:
        raise NoSePuede(f"El número {numero} no es de ciudades ({RANGO[0]} a {RANGO[-1]}): hay que revisar el contador")
    planilla, hoy = str(numero), ahora().date()
    lleva = {"retorno": "l", "planilla": planilla, "cod_men": cod_men, "f_lleva": hoy}
    grupo = None
    for seriales, valores in (
        (de_sector, {"cod_mot": "74", "motivo": "Lleva Ciudad", "lote": planilla, "f_ret": hoy}),
        ([s for s, f in aj.items() if f.ret_esc != "k"], {"cod_mot": "69", "motivo": "Lleva Ajuste"}),
        # Las de un lote 'k' del SCO: el escaneo vuelve a quedar pendiente
        ([s for s, f in aj.items() if f.ret_esc == "k"],
         {"cod_mot": "69", "motivo": "Lleva Ajuste", "ret_esc": "i", "cod_esc": "97"}),
    ):
        if seriales:
            grupo = (await escritura_guias.cambiar(
                c, seriales, lleva | valores, tipo="ciudad", espera={}, usuario_id=usuario_id, planilla=planilla,
                grupo=grupo)).grupo
    eid = await c.scalar(text("""
        INSERT INTO operacion.ciudad_envios (cod_men, transporta, num_guia, lote_aj, sobres_aj, creado_por, directo,
                                             planilla, sobres_fis, ajustes, omitidas, grupo)
        VALUES (:c, :t, :g, '', :a, :u, true, :p, :s, :a, :o, :gr) RETURNING id
    """), {"c": cod_men, "t": transporta, "g": num_guia, "a": len(aj), "u": usuario_id, "p": planilla,
           "s": len(de_sector), "o": sum(not x for x in por.values()), "gr": grupo})
    if con := [(o, s, len(x)) for (o, s), x in por.items() if x]:
        await c.execute(text("""INSERT INTO operacion.ciudad_envio_fis (envio_id, fis, cod_sec, orden, sobres)
                                VALUES (:e, '', :s, :o, :n)"""), [{"e": eid, "s": s, "o": o, "n": n} for o, s, n in con])
    return (await listar(c, eid))[0], de_sector + list(aj)


async def deshacer(c: AsyncConnection, envio_id: int, *, usuario_id: int | None) -> list[str]:
    """Devuelve todas las guías a como estaban. Todo o nada: quien llama hace rollback si lanza."""
    e = (await c.execute(text("SELECT planilla, grupo, anulado_en FROM operacion.ciudad_envios WHERE id = :i FOR UPDATE"),
                         {"i": envio_id})).one()
    if e.anulado_en is not None:
        raise NoSePuede("Esa planilla ya se deshizo")
    if await c.scalar(text("""SELECT EXISTS (SELECT 1 FROM operacion.planilla_ciudad_correos
                               WHERE planilla = :p AND estado = 'enviado')"""), {"p": e.planilla}):
        raise NoSePuede("La planilla ya se le envió al courier por correo: no se puede deshacer. "
                        "Para mandar una guía con otro, léela como ajuste en una planilla nueva")
    r = await escritura_guias.deshacer(c, e.grupo, usuario_id=usuario_id)
    if r.omitidas or not r.aplicadas:
        raise NoSePuede("La planilla ya tiene guías escaneadas o cambiadas: no se puede deshacer")
    if await c.scalar(text("""SELECT EXISTS (SELECT 1 FROM operacion.guias
                               WHERE upper(trim(planilla)) = :p)"""), {"p": e.planilla}):
        raise NoSePuede("Quedan guías con ese número de planilla: hay que revisarla")
    await c.execute(text("UPDATE operacion.ciudad_envios SET anulado_en = now() WHERE id = :i"), {"i": envio_id})
    return r.aplicadas
