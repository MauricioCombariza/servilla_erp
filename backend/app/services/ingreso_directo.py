"""Ingreso de una orden directo en operacion.guias, sin puente ni SCO (corte del SCO, fase 3).

Hace en una sola transacción lo que hacían ord_erp.prg y arr_erp.prg: pone los seriales, arma la guía como
quedaba en el histórico (mayúsculas sin tildes y con los mismos anchos: el arrastre compara con esos textos),
calcula el arrastre y la escribe con origen 'erp'.

Las devoluciones por historia no se aplican solas (decidido el 2026-12-30): quedan en ingreso_guias.propuesta y
la guía conserva su sector. La orden no se imprime mientras falte decidir alguna.

El commit es de quien llama.
"""
from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.config import settings
from app.services import arrastre, cifrado_s6, escritura_guias, numeracion
from app.services.ingreso_archivo import Orden, ascii_sco, valores_guia
from app.services.ingreso_preparar import Destino, Guia

ALIADAS = ("PRINDEL", "LECTA")  # solo se les manda la base: van p/93, sin ingreso ni seguimiento

# Anchos del histórico de cada destino (ver ingreso_preparar.ANCHOS). El Banco guarda el texto completo aparte
_ANCHOS: dict[Destino, dict[str, int]] = {
    "general": {"nombre": 50, "direccion": 55, "barrio": 25, "ciudad": 15, "dpto": 15},
    "bcs": {"nombre": 30, "direccion": 43, "barrio": 15, "ciudad": 15, "dpto": 15},
    "serial_cliente": {"nombre": 30, "direccion": 43, "barrio": 15, "ciudad": 15, "dpto": 15},
}
# Lo que ord_erp.prg copia de la última orden del cliente y se usa en el ERP
_CONFIGURACION = ("t_dir_cor", "imp_iden", "imp_tel", "pes_vol", "valor")


class NoSePuede(ValueError):
    """El mensaje se muestra tal cual en pantalla."""


@dataclass(frozen=True)
class Escrita:
    primero: str
    ultimo: str
    por_revisar: int


def corresponde(destino: Destino, pedida: bool) -> bool:
    """Si la orden se escribe directo. Lanza NoSePuede si se pidió y todavía no se puede."""
    modo = settings.escritura_directa
    if modo == "no" or (modo == "piloto" and not pedida):
        if pedida:
            raise NoSePuede("El ingreso directo en el ERP no está encendido")
        return False
    if modo == "piloto" and destino != "serial_cliente":
        raise NoSePuede("En el piloto solo van directo las órdenes con serial del cliente (Pronticourrier)")
    if settings.ingreso_ordenes_prueba:
        raise NoSePuede("El ingreso está en modo prueba: una orden directa quedaría como real")
    return True


async def _configuracion(c: AsyncConnection, entidad: str) -> dict[str, Any]:
    if not await arrastre.existe(c, "ordenes"):
        return {}
    o = await c.scalar(text("""
        SELECT to_jsonb(o) FROM legacy.ordenes o WHERE NOT _borrado
         ORDER BY btrim(coalesce(entidad, '')) = :e DESC, _recno DESC LIMIT 1"""), {"e": entidad}) or {}
    return {k: o[k] for k in _CONFIGURACION if o.get(k) is not None}


async def cajas_por_sector(c: AsyncConnection, comentario: str) -> dict[str, str]:
    """barrd2 de los clientes generales: caja del sector y, si la orden trae comentario, el ciclo."""
    if not await arrastre.existe(c, "sec_uni"):
        return {}
    cajas: dict[str, str] = {}
    for s in await c.scalars(text("SELECT to_jsonb(s) FROM legacy.sec_uni s WHERE NOT _borrado")):
        ciclo = f"  C{s.get('ciclo') or ''}" if len(comentario) > 5 else ""
        cajas.setdefault(str(s.get("cod_sec") or "").strip(), f"CJ:{s.get('caja') or ''}{ciclo}".rstrip())
    return cajas


_SQL_GUIAS = text(f"""
    INSERT INTO operacion.guias (serial, origen, secuencia, orden, entidad, no_entidad, servicio, f_emi, f_rad, f_ven,
        f_grab, nombred_c, identdes_c, dirdes1_c, dir_ori_c, teled1_c, identdes_ix, teled1_ix, clave_arrastre, dirdes1_ix,
        llave_version,
        dir_num, barrd1, ciudad1, dpto1, oficina, empresa, cod_sec, ruta, valor, peso_volum, est_his, comentario,
        retorno, cod_mot, ret_esc, cod_esc, datos_cliente)
    SELECT x.serial, 'erp', x.secuencia, :orden, x.entidad, :no_entidad, :servicio, :hoy, :f_rad, :f_ven, :hoy,
           {", ".join(f"pgp_sym_encrypt(nullif(x.{k}, ''), :llave, :opc)" for k in cifrado_s6.CIFRADAS)},
           hmac({cifrado_s6.sql_norm_cedula('x.identdes')}, :llave_indice, 'sha256'),
           hmac({cifrado_s6.sql_norm_telefono('x.teled1')}, :llave_indice, 'sha256'),
           {cifrado_s6.sql_clave_arrastre(':no_entidad', 'x.identdes', 'x.nombred')},
           {cifrado_s6.sql_indice_direccion('x.dirdes1')}, :version,
           nullif(x.dir_num, ''), x.barrd1, x.ciudad1, x.dpto1, x.oficina, x.empresa, x.cod_sec, x.ruta,
           x.valor, x.peso, x.est_his, :comentario, x.retorno, x.motivo, x.retorno, x.motivo,
           nullif(jsonb_strip_nulls(jsonb_build_object(
               'nom_bcs_c', encode(pgp_sym_encrypt(nullif(x.nom_bcs, ''), :llave, :opc), 'base64'),
               'dir_bcs_c', encode(pgp_sym_encrypt(nullif(x.dir_bcs, ''), :llave, :opc), 'base64'))
               || coalesce(x.datos, '{{}}'::jsonb)), '{{}}'::jsonb)
      FROM jsonb_to_recordset(CAST(:guias AS jsonb)) AS x(serial text, secuencia integer, entidad text, nombred text,
           identdes text, dirdes1 text, dir_ori text, teled1 text, dir_num text, barrd1 text, ciudad1 text,
           dpto1 text, oficina text, empresa text, cod_sec text, ruta text, valor numeric, peso numeric,
           est_his text, retorno text, motivo text, nom_bcs text, dir_bcs text, datos jsonb)
""")

_SQL_INGRESO = text("""
    UPDATE operacion.ingreso_guias g SET serial = x.serial, mot_esp = nullif(x.mot_esp, ''),
           barrd2 = nullif(x.barrd2, ''), dirdes2_c = pgp_sym_encrypt(nullif(x.dirdes2, ''), :llave, :opc),
           sector_arrastre = x.cod_sec, propuesta = nullif(x.propuesta, '')
      FROM jsonb_to_recordset(CAST(:guias AS jsonb)) AS x(serial text, secuencia integer, mot_esp text, barrd2 text,
           dirdes2 text, cod_sec text, propuesta text)
     WHERE g.ingreso_id = :i AND g.secuencia = x.secuencia
""")

# Lo que quedó al ingresar. Lo que cambió el arrastre se ve comparando con ingreso_guias.cod_sec
_SQL_MOVIMIENTOS = text("""
    INSERT INTO operacion.movimientos_guia (serial, tipo, despues, usuario_id)
    SELECT serial, 'ingreso', jsonb_build_object('retorno', retorno, 'cod_mot', cod_mot, 'ret_esc', ret_esc,
           'cod_esc', cod_esc, 'cod_sec', cod_sec, 'ruta', ruta), :u
      FROM operacion.guias WHERE serial = ANY(CAST(:s AS text[]))
""")


async def escribir(c: AsyncConnection, ingreso: int, orden: Orden, guias: Sequence[Guia], numeros: Sequence[str], *,
                   llaves: cifrado_s6.Llaves, usuario_id: int | None) -> Escrita:
    """La orden ya está en ingreso_ordenes e ingreso_guias, en el mismo orden que `guias`. `numeros`: su dir_num."""
    seriales = [g.serial or "" for g in guias] if orden.destino == "serial_cliente" \
        else await numeracion.tomar_seriales(c, orden.historico, len(guias))
    banco, anchos = orden.destino == "bcs", _ANCHOS[orden.destino]
    entidad, comentario = ascii_sco(orden.entidad).strip(), ascii_sco(orden.comentario).strip()
    valores = [{k: ascii_sco(v).strip() for k, v in valores_guia(orden, g).items()} for g in guias]
    crudas = []
    for n, (v, dir_num) in enumerate(zip(valores, numeros, strict=True), start=1):
        aliada = banco and v["courrier"] in ALIADAS
        corto = {k: v[k][:ancho].rstrip() for k, ancho in anchos.items()}
        # Banco: dirdes1 abreviada y dir_ori como llegó
        crudas.append(arrastre.Guia(
            secuencia=str(n), no_entidad=entidad, identdes=v["ident"], nombred=corto["nombre"],
            dirdes1=(v["dir_cor"] or v["direccion"])[:anchos["direccion"]].rstrip(), dir_ori=corto["direccion"],
            ciudad1=corto["ciudad"], cod_sec=v["cod_sec"], dir_num=dir_num,
            retorno="p" if aliada else "i", ret_esc="p" if aliada else "i"))

    config = await _configuracion(c, entidad)
    reglas, faltan = await arrastre.cargar_reglas(c, crudas, corregir=config.get("t_dir_cor") == "T")
    cajas = await cajas_por_sector(c, comentario) if orden.destino == "general" else {}
    # barrd2 se llena con el sector de antes del arrastre, como en ord_erp
    nuevas = [replace(arrastre.recien_ingresada(g, orden.destino, reglas), barrd2=cajas.get(g.cod_sec, ""))
              for g in crudas]
    hoy = orden.llego_en.date()
    historia = await arrastre.historia(c, nuevas, modo="meses", historico=orden.historico, f_emi=hoy,
                                       llaves=llaves)

    filas = []
    for serial, v, g in zip(seriales, valores, nuevas, strict=True):
        r, propuesta = arrastre.proponer(g, *historia.get(g.llave, (arrastre.NADA, arrastre.NADA)), reglas)
        corto = {k: v[k][:ancho].rstrip() for k, ancho in anchos.items()}
        filas.append({
            "serial": serial, "secuencia": int(g.secuencia), "entidad": r.entidad, "nombred": r.nombred,
            "identdes": r.identdes, "dirdes1": r.dirdes1, "dir_ori": r.dir_ori, "teled1": v["tel1"],
            "dir_num": r.dir_num, "barrd1": corto["barrio"], "ciudad1": r.ciudad1, "dpto1": corto["dpto"],
            "oficina": v["oficina"], "empresa": v["empresa"], "cod_sec": r.cod_sec, "ruta": r.ruta,
            "valor": v["valor"], "peso": v["peso"], "est_his": r.est_his.rstrip(), "retorno": r.retorno,
            "motivo": "93" if r.retorno == "p" else "97", "mot_esp": r.mot_esp, "barrd2": r.barrd2,
            "dirdes2": r.dirdes2, "propuesta": propuesta,
            **({"nom_bcs": v["nombre"], "dir_bcs": v["direccion"], "datos": {k: x for k, x in (
                ("bar_bcs", v["barrio"]), ("ciu_bcs", v["ciudad"]), ("dpto_bcs", v["dpto"]),
                ("niv_cor", v["tipdoc"]), ("courrier", v["courrier"]), ("consecut", v["consecut"]), ("remision", str(orden.numero)),
                ("cant", 1)) if x}} if banco else {})})
    lote = json.dumps(filas)
    cifrado = {"llave": llaves.cifrado, "opc": cifrado_s6.OPCIONES}
    await c.execute(_SQL_GUIAS, {
        **cifrado, "llave_indice": llaves.indice, "version": llaves.version, "guias": lote, "orden": str(orden.numero),
        "no_entidad": entidad, "servicio": ascii_sco(orden.cod_ser).strip(), "comentario": comentario, "hoy": hoy,
        "f_rad": orden.f_radica, "f_ven": orden.f_vence})
    await c.execute(_SQL_INGRESO, {**cifrado, "guias": lote, "i": ingreso})
    await c.execute(_SQL_MOVIMIENTOS, {"s": seriales, "u": usuario_id})
    await c.execute(text("""
        UPDATE operacion.ingreso_ordenes SET directa = true, serial_primero = :p, serial_ultimo = :f,
               configuracion = CAST(:c AS jsonb), arrastre_aviso = :a WHERE id = :i"""),
                    {"p": seriales[0], "f": seriales[-1], "c": json.dumps(config), "i": ingreso,
                     "a": "; ".join(faltan).replace("la ruta no se compara", "las guías quedan sin ruta") or None})
    return Escrita(seriales[0], seriales[-1], sum(bool(f["propuesta"]) for f in filas))


# ── Devoluciones por revisar ─────────────────────────────────────────────────────

async def devoluciones(c: AsyncConnection, ingreso: int) -> list[dict[str, Any]]:
    """Las propuestas de la orden, decididas o no. Sin datos personales: basta la historia para decidir."""
    return [dict(f._mapping) for f in await c.execute(text("""
        SELECT i.secuencia, i.serial, i.ciudad, i.sector_arrastre AS sector, i.propuesta, i.devolver,
               coalesce(g.est_his, '') AS historia
          FROM operacion.ingreso_guias i JOIN operacion.guias g ON g.serial = i.serial
         WHERE i.ingreso_id = :i AND i.propuesta IS NOT NULL ORDER BY i.propuesta, i.secuencia"""), {"i": ingreso})]


async def decidir(c: AsyncConnection, ingreso: int, secuencias: Sequence[int], *, devolver: bool,
                  usuario_id: int | None) -> int:
    """devolver=True las deja en *DEV_n; False, con su sector. Se puede cambiar mientras no hayan pasado a cajonera."""
    o = (await c.execute(text("""SELECT directa, anulado_en FROM operacion.ingreso_ordenes WHERE id = :i FOR UPDATE"""),
                         {"i": ingreso})).first()
    if o is None or not o.directa or o.anulado_en is not None:
        raise NoSePuede("La orden no existe, está anulada o se ingresó por el SCO")
    pedidas = sorted(set(secuencias))
    filas = (await c.execute(text("""
        SELECT secuencia, serial, sector_arrastre, propuesta FROM operacion.ingreso_guias
         WHERE ingreso_id = :i AND secuencia = ANY(CAST(:s AS integer[])) AND propuesta IS NOT NULL
    """), {"i": ingreso, "s": pedidas})).all()
    if len(filas) != len(pedidas):
        raise NoSePuede("Alguna de esas guías no tiene devolución por revisar")
    por_sector: dict[str, list[str]] = defaultdict(list)
    for f in filas:
        por_sector[f.propuesta if devolver else f.sector_arrastre].append(f.serial)
    omitidas = 0
    for sector, seriales in sorted(por_sector.items()):
        r = await escritura_guias.cambiar(c, seriales, {"cod_sec": sector}, tipo="devolucion",
                                          espera={"retorno": ["i", "p"], "ret_esc": ["i", "p"]}, usuario_id=usuario_id)
        omitidas += len(r.omitidas)
    if omitidas:  # quien llama deshace todo: no queda una decisión a medias
        raise NoSePuede(f"{omitidas} guías ya salieron de su estado inicial: no se cambió ninguna")
    await c.execute(text("""
        UPDATE operacion.ingreso_guias SET devolver = :d, decidido_por = :u, decidido_en = now()
         WHERE ingreso_id = :i AND secuencia = ANY(CAST(:s AS integer[]))"""),
                    {"d": devolver, "u": usuario_id, "i": ingreso, "s": pedidas})
    return len(filas)


async def anular(c: AsyncConnection, ingreso: int, orden: int) -> None:
    """Quita las guías de una orden que nadie ha trabajado ni impreso. Con la fila de la orden bloqueada.

    Los números que dio el ERP no se vuelven a usar; los del cliente quedan libres."""
    if await c.scalar(text("""SELECT EXISTS (SELECT 1 FROM audit.accesos
            WHERE recurso = 'impresion_guias' AND detalle->>'termino' = :o AND fecha >=
                  (SELECT creado_en FROM operacion.ingreso_ordenes WHERE id = :i))"""), {"o": str(orden), "i": ingreso}):
        raise NoSePuede("La orden ya se imprimió: no se puede anular")
    seriales = list(await c.scalars(text("SELECT serial FROM operacion.ingreso_guias WHERE ingreso_id = :i"),
                                    {"i": ingreso}))
    borradas = list(await c.scalars(text("""
        DELETE FROM operacion.guias WHERE serial = ANY(CAST(:s AS text[])) AND origen = 'erp'
           AND (retorno, ret_esc) IN (('i', 'i'), ('p', 'p')) AND planilla IS NULL RETURNING serial"""), {"s": seriales}))
    if len(borradas) != len(seriales):
        raise NoSePuede("La orden ya tiene guías en cajonera o en planilla: no se puede anular")
    await c.execute(text("""INSERT INTO operacion.movimientos_guia (serial, tipo, antes)
                            SELECT s, 'ajuste', '{"orden": "anulada"}'::jsonb FROM unnest(CAST(:s AS text[])) s"""),
                    {"s": seriales})
