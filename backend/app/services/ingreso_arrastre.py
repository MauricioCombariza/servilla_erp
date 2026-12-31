"""arrastre de las órdenes ingresadas desde el ERP: rutas, correcciones y devoluciones del histórico.

Las reglas las aplica arr_erp.prg en el SCO. El ERP manda solo dir_num, que antes calculaba el servidor
web. No manda la dirección: aquel la devolvía sin apartamento, torre ni casa, y es la que se imprime.

El envío se crea junto con la orden. El aplicador toma primero las órdenes; si la orden no entró,
arr_erp responde RECHAZADO y aquí no cuenta como error de la orden.
"""
from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.services import cifrado_s6
from app.services import ingreso_reglas as reglas
from app.services.dirnum_service import calcular_fila
from app.services.ingreso_direccion import abreviar
from app.services.sector_sobres import corregir_con_historial, dir_num_sco


class NoSePuede(ValueError):
    """El mensaje se muestra tal cual en pantalla."""


MESES_ANTERIORES = 12


def clave(direccion: str | None) -> str:
    """La dirección como se compara con dirdes1 de guías anteriores: mayúsculas y un solo espacio."""
    return re.sub(r"\s+", " ", (direccion or "").upper()).strip()


def _calculado(direccion: str) -> str:
    return dir_num_sco(direccion) or calcular_fila("", direccion).dir_num or ""


async def anteriores(c: AsyncConnection, direcciones: Sequence[str],
                     llaves: cifrado_s6.Llaves) -> dict[str, str]:
    """Para las direcciones que no se entienden (AV 1 DE MAYO …): el dir_num que les puso el SCO cuando la
    misma dirección llegó antes. Se busca como llegó y abreviada, que es como queda en dirdes1. Va por el índice
    ciego: la dirección está cifrada."""
    buscar: dict[str, str] = {}
    for d in direcciones:
        if d and len(_calculado(d)) != 18:
            for forma in (d, abreviar(d, 65)):
                buscar.setdefault(clave(forma), clave(d))
    if not buscar:
        return {}
    filas = await c.execute(text(f"""
        WITH b AS (SELECT d, {cifrado_s6.sql_indice_direccion('d')} AS ix FROM unnest(CAST(:d AS text[])) AS d)
        SELECT b.d, btrim(g.dir_num) AS n, count(*) AS veces
          FROM b JOIN operacion.guias g ON g.dirdes1_ix = b.ix
         WHERE btrim(g.dir_num) ~ '^[0-9]{{18}}$'
           AND g.f_emi > current_date - make_interval(months => :m)
         GROUP BY 1, 2 ORDER BY veces DESC, n
    """), {"d": sorted(buscar), "m": MESES_ANTERIORES, "llave_indice": llaves.indice})
    salida: dict[str, str] = {}
    for f in filas:
        salida.setdefault(buscar[f.d], f.n)
    return salida


def dir_num(direccion: str, ciudad: str, conocidas: Collection[str] = (),
            antes: Mapping[str, str] | None = None) -> str:
    """18 dígitos, o vacío si la dirección no se entiende. En Bogotá, la misma con la que se puso el sector.
    `antes`: de `anteriores`, para las que no se entienden pero ya llegaron."""
    d = _calculado(direccion)
    if len(d) != 18 and antes and reglas.es_bogota(ciudad):
        d = antes.get(clave(direccion), d)
    if d and (reglas.es_bogota(ciudad) or reglas.clave_municipio(ciudad) == "FONTIBON"):
        d = corregir_con_historial(d, set(conocidas))
    return d if len(d) == 18 and d.isdigit() else ""


def armar(orden: int, historico: str, prueba: bool, numeros: Sequence[str]) -> bytes:
    """ar<id>.txt: ancho fijo (tipo 1, secuencia 6, dato 18), como `create table &wcar` de arr_erp.prg."""
    if not numeros or len(historico) != 4:
        raise ValueError("arrastre sin guías o sin histórico")
    lineas = [f"C{len(numeros):<6}{orden:06d}{historico}{'S' if prueba else 'N'}".ljust(25)]
    lineas += [f"G{n:<6}{d:<18}" for n, d in enumerate(numeros, start=1)]
    return ("\r\n".join(lineas) + "\r\n").encode("ascii")


async def enviar(c: AsyncConnection, ingreso: int, contenido: bytes, *, llave_salida: str,
                 usuario_id: int | None) -> int:
    return await c.scalar(text("""
        INSERT INTO puente.arrastre_salida (ingreso_id, archivo_c, creado_por)
        VALUES (:i, pgp_sym_encrypt_bytea(:a, :llave, :opc), :u) RETURNING id
    """), {"i": ingreso, "a": contenido, "llave": llave_salida, "opc": cifrado_s6.OPCIONES, "u": usuario_id})


async def pedir(c: AsyncConnection, ingreso: int, *, conocidas, llaves: cifrado_s6.Llaves, llave_salida: str,
                usuario_id: int | None) -> int:
    """Para una orden que ya está en el SCO: las de antes de esto y las que fallaron.

    `conocidas(c, direcciones)`: las dir_num que ya llegaron antes (ingreso_ordenes)."""
    o = (await c.execute(text("""
        SELECT orden, historico, prueba, guias, serial_primero, anulado_en, rechazada
          FROM operacion.ingreso_ordenes WHERE id = :i FOR UPDATE
    """), {"i": ingreso})).first()
    if o is None:
        raise NoSePuede("La orden no existe")
    if o.anulado_en is not None or o.rechazada or not o.serial_primero:
        raise NoSePuede("La orden todavía no está ingresada en el SCO")
    ultimo = (await c.execute(text("""
        SELECT r.linea FROM puente.arrastre_salida s LEFT JOIN puente.arrastre_resultado r USING (id)
         WHERE s.ingreso_id = :i ORDER BY s.id DESC LIMIT 1
    """), {"i": ingreso})).first()
    if ultimo is not None and (ultimo.linea is None or ultimo.linea.startswith("OK")):
        raise NoSePuede("El arrastre de esta orden ya se hizo" if ultimo.linea else "El arrastre ya está en camino")
    filas = (await c.execute(text("""
        SELECT ciudad, llave_version, pgp_sym_decrypt(direccion_c, :llave) AS direccion
          FROM operacion.ingreso_guias WHERE ingreso_id = :i ORDER BY secuencia
    """), {"i": ingreso, "llave": llaves.cifrado})).all()
    if len(filas) != o.guias:
        raise NoSePuede("No están todas las guías de la orden en el ERP: corre arrastre en el SCO")
    bogota = [f.direccion for f in filas if reglas.es_bogota(f.ciudad)]
    vistas = await conocidas(c, bogota)
    antes = await anteriores(c, bogota, llaves)
    numeros = [dir_num(f.direccion, f.ciudad, vistas, antes) for f in filas]
    return await enviar(c, ingreso, armar(o.orden, o.historico, o.prueba, numeros),
                        llave_salida=llave_salida, usuario_id=usuario_id)


def estado(salida: int | None, entregado: bool, linea: str | None) -> tuple[str | None, str | None]:
    """(estado, mensaje) del último envío. 'OK|124036|1|0|0|…' → guías, devoluciones y sin número ni sector
    (arr_erp ya no las devuelve: quedan sin sector)."""
    if salida is None:
        return None, None
    if linea is None:
        return ("en_sco" if entregado else "en_cola"), None
    p = [x.strip() for x in linea.split("|", 5)] + [""] * 6
    if p[0].upper() != "OK":
        return "error", p[5] or p[0]
    partes = [f"{p[3]} marcadas como devolución"] if p[3] not in ("", "0") else []
    if p[4] not in ("", "0"):
        partes.append(f"{p[4]} sin número de dirección ni sector: ponérselo antes de imprimir")
    return "hecho", ", ".join(partes) or None
