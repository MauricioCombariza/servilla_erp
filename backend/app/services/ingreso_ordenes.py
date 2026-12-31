"""Ingreso de órdenes: lo que lee y escribe en la base. El número de orden viene del cuaderno.

El ERP arma y valida; ord_erp.prg escribe en el SCO (ver la migración 075). Los datos personales se
guardan cifrados con la llave S6 y van por el puente cifrados con otra llave, que también tiene el
replicador. El commit es de quien llama.
"""
from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.config import settings
from app.services import cifrado_s6, ingreso_arrastre, ingreso_directo
from app.services import ingreso_reglas as reglas
from app.services.ingreso_archivo import Orden, armar
from app.services.ingreso_importador import Fila
from app.services.ingreso_preparar import Destino, Guia, OrdenGuias, ordenar, preparar
from app.services.sector_sobres import dir_num_sco, version_sur
from app.services.sector_sobres_tabla import RANGOS

BOGOTA = ZoneInfo("America/Bogota")
MESES_HISTORIAL = 12


class OrdenRepetida(ValueError):
    """El número ya está usado. El mensaje se muestra tal cual en pantalla."""


class OrdenInvalida(ValueError):
    """La orden no se puede enviar. El mensaje se muestra tal cual en pantalla."""


class YaEnSco(Exception):
    """El replicador ya subió el archivo: no se puede anular desde el ERP."""


class SinLlavePuente(RuntimeError):
    """Falta la llave del puente: no se envía nada en claro."""


@dataclass(frozen=True)
class Encabezado:
    """Lo que se digita de la orden."""
    numero: int
    destino: Destino
    entidad: str
    servicio: str
    cod_ser: str
    comentario: str
    f_radica: date
    f_vence: date
    ordenar_por: OrdenGuias
    nro_guia: int = 0


def ahora() -> datetime:
    """Hora de Bogotá sin zona, como f_llego y h_llego del SCO."""
    return datetime.now(BOGOTA).replace(tzinfo=None, microsecond=0)


def historico(destino: Destino) -> str:
    return {"general": settings.ingreso_historico_general, "bcs": settings.ingreso_historico_bcs,
            "serial_cliente": settings.ingreso_historico_serial_cliente}[destino]


def llave_puente() -> str:
    try:
        llave = Path(settings.ordenes_llave_archivo).read_text(encoding="utf-8").strip()
    except OSError as e:
        raise SinLlavePuente(f"no se pudo leer la llave del puente: {e.strerror}") from None
    if len(llave) < cifrado_s6.LARGO_MINIMO:
        raise SinLlavePuente("la llave del puente es muy corta")
    return llave


async def comprobar_numero(c: AsyncConnection | AsyncSession, numero: int) -> None:
    """Lanza OrdenRepetida si el número ya existe en el SCO (legacy.ordenes, al día con el replicador)
    o en otra orden del ERP. Una creada en el SCO hace pocos minutos la detecta ord_erp.prg."""
    sco = (await c.execute(text("""
        SELECT btrim(entidad) AS entidad, to_char(f_llego, 'DD/MM/YYYY') AS llego
          FROM legacy.ordenes WHERE nro_orden = :n AND NOT _borrado LIMIT 1
    """), {"n": numero})).first()
    if sco is not None:
        detalle = ", ".join(x for x in (sco.entidad, f"del {sco.llego}" if sco.llego else "") if x)
        raise OrdenRepetida(f"La orden {numero} ya existe en el SCO ({detalle}). Revisa el número en el cuaderno.")
    erp = (await c.execute(text("""
        SELECT id, entidad, to_char(creado_en AT TIME ZONE 'America/Bogota', 'DD/MM/YYYY') AS creada
          FROM operacion.ingreso_ordenes
         WHERE orden = :n AND anulado_en IS NULL AND NOT rechazada AND NOT prueba LIMIT 1
    """), {"n": numero})).first()
    if erp is not None:
        raise OrdenRepetida(f"La orden {numero} ya se ingresó en el ERP ({erp.entidad}, del {erp.creada}). "
                            "Revisa el número en el cuaderno.")


# ── Lo que necesita la pantalla ──────────────────────────────────────────────────

async def siguiente_numero(c: AsyncConnection) -> int | None:
    """Solo una sugerencia: la mayor de los últimos 30 días más uno. Manda el cuaderno."""
    return await c.scalar(text("""
        SELECT max(n)::int + 1 FROM (
            SELECT nro_orden AS n FROM legacy.ordenes WHERE NOT _borrado AND f_llego > current_date - 30
             UNION ALL
            SELECT orden FROM operacion.ingreso_ordenes
             WHERE anulado_en IS NULL AND NOT rechazada AND NOT prueba
               AND creado_en > now() - interval '30 days') x
    """))


async def clientes(c: AsyncConnection) -> list[dict]:
    """Cliente y servicio de las órdenes del último año, el más reciente primero: son los mismos textos
    que ya usa el SCO, para no crear otro nombre del mismo cliente. Las directas solo están en el ERP."""
    filas = await c.execute(text("""
        SELECT btrim(entidad) AS entidad, btrim(servicio) AS servicio,
               btrim(coalesce(cod_ser, '')) AS cod_ser, count(*)::int AS ordenes, max(f_llego) AS ultima
          FROM (SELECT entidad, servicio, cod_ser, f_llego FROM legacy.ordenes WHERE NOT _borrado
                 UNION ALL
                SELECT upper(entidad), upper(servicio), cod_ser, llego_en::date FROM operacion.ingreso_ordenes
                 WHERE directa AND anulado_en IS NULL) x
         WHERE f_llego > current_date - 365 AND btrim(coalesce(entidad, '')) <> ''
         GROUP BY 1, 2, 3 ORDER BY 1, 4 DESC
    """))
    return [dict(f._mapping) for f in filas]


async def sectores_validos(c: AsyncConnection) -> set[str]:
    sec_uni = await c.scalars(text("""SELECT DISTINCT btrim(cod_sec) FROM legacy.sec_uni
                                       WHERE NOT _borrado AND btrim(coalesce(cod_sec, '')) <> ''"""))
    por_dpto = {s for _, s in (*reglas.SECTOR_DPTO, *reglas.SECTOR_DPTO_CONTIENE)}
    return set(sec_uni) | {r[0] for r in RANGOS} | por_dpto | {"A_SOACHA_1"}


# ── Revisión ─────────────────────────────────────────────────────────────────────

async def _tarifas(c: AsyncConnection) -> list[reglas.Tarifa]:
    filas = await c.execute(text(
        "SELECT peso, valor, destino, entidad, servicio, zona FROM operacion.tarifas_guia"))
    return [reglas.Tarifa(**f._mapping) for f in filas]


async def _cundinamarca(c: AsyncConnection) -> dict[str, str]:
    filas = await c.execute(text("""
        SELECT coalesce(ciudad1, ''), coalesce(cod_sec, '') FROM legacy.sec_uni
         WHERE NOT _borrado AND upper(dpto1) LIKE 'CUND%'
    """))
    return reglas.sectores_cundinamarca([(f[0], f[1]) for f in filas])


async def conocidas(c: AsyncConnection, direcciones: Sequence[str]) -> set[str]:
    """De estas direcciones de Bogotá, las que ya llegaron antes (como norte o sur), en dir_num."""
    buscar: set[str] = set()
    for direccion in direcciones:
        if d := dir_num_sco(direccion):
            buscar |= {d, version_sur(d) or d}
    if not buscar:
        return set()
    return set(await c.scalars(text("""
        SELECT DISTINCT btrim(dir_num) FROM operacion.guias
         WHERE btrim(dir_num) = ANY(CAST(:d AS text[]))
           AND f_emi > current_date - make_interval(months => :m)
    """), {"d": sorted(buscar), "m": MESES_HISTORIAL}))


async def _usados(c: AsyncConnection, filas: Sequence[Fila]) -> set[str]:
    seriales = sorted({s for f in filas if (s := f.datos.get("guia_cliente"))})
    return set(await c.scalars(text("""
        SELECT btrim(serial) FROM operacion.guias WHERE serial = ANY(CAST(:s AS text[]))
         UNION
        SELECT g.serial FROM operacion.ingreso_guias g
          JOIN operacion.ingreso_ordenes o ON o.id = g.ingreso_id
         WHERE g.serial = ANY(CAST(:s AS text[])) AND o.anulado_en IS NULL AND NOT o.rechazada AND NOT o.prueba
    """), {"s": seriales}))


async def revisar(c: AsyncConnection, filas: Sequence[Fila], *, destino: Destino, entidad: str,
                  servicio: str, sectores: dict[int, str], llaves: cifrado_s6.Llaves) -> list[Guia]:
    bogota = [f.datos.get("direccion", "") for f in filas if reglas.es_bogota(f.datos.get("ciudad"))]
    guias = preparar(
        filas, destino=destino, entidad=entidad, servicio=servicio, tarifas=await _tarifas(c),
        cundinamarca=await _cundinamarca(c), sectores=sectores, conocidas=await conocidas(c, bogota),
        antes=await ingreso_arrastre.anteriores(c, bogota, llaves),
        seriales_usados=await _usados(c, filas) if destino == "serial_cliente" else ())
    if sectores:
        validos = await sectores_validos(c)
        for g in guias:
            if g.numero in sectores and g.cod_sec not in validos:
                g.errores.append(f"el sector {g.cod_sec or 'vacío'} no existe")
    return guias


async def orden_del_archivo(c: AsyncConnection, sha256: str) -> int | None:
    """Número de la orden con la que ya se ingresó este mismo archivo."""
    return await c.scalar(text("""
        SELECT orden FROM operacion.ingreso_ordenes
         WHERE archivo_sha256 = :h AND anulado_en IS NULL AND NOT rechazada AND NOT prueba
         ORDER BY id DESC LIMIT 1
    """), {"h": sha256})


def huella(contenido: bytes) -> str:
    return hashlib.sha256(contenido).hexdigest()


# ── Envío ────────────────────────────────────────────────────────────────────────

_SQL_GUIAS = text("""
    INSERT INTO operacion.ingreso_guias (ingreso_id, secuencia, serial, nombre_c, direccion_c, documento_c,
        telefono_c, celular_c, llave_version, barrio, ciudad, departamento, referencia, producto, cod_sec,
        peso, valor)
    SELECT :id, x.n, x.serial, pgp_sym_encrypt(x.nombre, :llave, :opc), pgp_sym_encrypt(x.direccion, :llave, :opc),
           pgp_sym_encrypt(nullif(x.documento, ''), :llave, :opc),
           pgp_sym_encrypt(nullif(x.telefono, ''), :llave, :opc),
           pgp_sym_encrypt(nullif(x.celular, ''), :llave, :opc),
           :ver, x.barrio, x.ciudad, x.departamento, x.referencia, x.producto, x.cod_sec,
           CAST(x.peso AS integer), CAST(x.valor AS numeric)
      FROM unnest(CAST(:serial AS text[]), CAST(:nombre AS text[]), CAST(:direccion AS text[]),
                  CAST(:documento AS text[]), CAST(:telefono AS text[]), CAST(:celular AS text[]),
                  CAST(:barrio AS text[]), CAST(:ciudad AS text[]), CAST(:departamento AS text[]),
                  CAST(:referencia AS text[]), CAST(:producto AS text[]), CAST(:cod_sec AS text[]),
                  CAST(:peso AS text[]), CAST(:valor AS text[]))
           WITH ORDINALITY AS x(serial, nombre, direccion, documento, telefono, celular, barrio, ciudad,
                                departamento, referencia, producto, cod_sec, peso, valor, n)
""")


async def crear(c: AsyncConnection, e: Encabezado, filas: Sequence[Fila], *, sectores: dict[int, str],
                llaves: cifrado_s6.Llaves, llave_salida: str | None, usuario_id: int | None,
                archivo_nombre: str | None = None, archivo_sha256: str | None = None, directa: bool = False) -> int:
    """Vuelve a revisar todo (no confía en lo que mostró la pantalla), guarda y deja el archivo en el puente. Con
    `directa` la escribe en operacion.guias y no usa el puente (ingreso_directo.corresponde)."""
    # De a una: así dos personas no pueden usar el mismo número ni el mismo serial de cliente
    await c.execute(text("SELECT pg_advisory_xact_lock(hashtext('ingreso_ordenes'))"))
    prueba = settings.ingreso_ordenes_prueba
    if not prueba:
        await comprobar_numero(c, e.numero)
    if e.f_vence < e.f_radica:
        raise OrdenInvalida("La fecha de vencimiento es anterior a la de radicación")
    guias = await revisar(c, filas, destino=e.destino, entidad=e.entidad, servicio=e.servicio, sectores=sectores,
                          llaves=llaves)
    if not guias:
        raise OrdenInvalida("La orden no tiene guías")
    if malas := sum(bool(g.errores) for g in guias):
        raise OrdenInvalida(f"Hay {malas} guías con errores: corrígelas o quítalas antes de enviar")
    guias = ordenar(guias, e.ordenar_por)
    orden = Orden(numero=e.numero, destino=e.destino, historico=historico(e.destino), entidad=e.entidad,
                  servicio=e.servicio, cod_ser=e.cod_ser, comentario=e.comentario, llego_en=ahora(),
                  f_radica=e.f_radica, f_vence=e.f_vence, nro_guia=e.nro_guia, prueba=prueba)
    try:
        contenido = armar(orden, guias)
    except ValueError as err:
        raise OrdenInvalida(str(err)) from None
    numeros = None
    if directa or settings.ingreso_arrastre:
        bogota = [g.datos["direccion"] for g in guias if reglas.es_bogota(g.datos["ciudad"])]
        vistas = await conocidas(c, bogota)
        antes = await ingreso_arrastre.anteriores(c, bogota, llaves)
        numeros = [ingreso_arrastre.dir_num(g.datos["direccion"], g.datos["ciudad"], vistas, antes) for g in guias]
    ingreso = await c.scalar(text("""
        INSERT INTO operacion.ingreso_ordenes (destino, historico, prueba, entidad, servicio, cod_ser, comentario,
            llego_en, f_radica, f_vence, guias, archivo_nombre, archivo_sha256, creado_por, orden, nro_guia,
            ordenar_por)
        VALUES (:destino, :historico, :prueba, :entidad, :servicio, :cod_ser, :comentario, :llego_en, :f_radica,
            :f_vence, :guias, :archivo_nombre, :sha, :usuario, :numero, :nro_guia, :ordenar_por) RETURNING id
    """), {**{k: getattr(orden, k) for k in ("destino", "historico", "prueba", "entidad", "servicio", "cod_ser",
                                             "comentario", "llego_en", "f_radica", "f_vence", "numero", "nro_guia")},
           "ordenar_por": e.ordenar_por, "guias": len(guias), "archivo_nombre": archivo_nombre, "sha": archivo_sha256, "usuario": usuario_id})
    await c.execute(_SQL_GUIAS, {
        "id": ingreso, "llave": llaves.cifrado, "opc": cifrado_s6.OPCIONES, "ver": llaves.version,
        "serial": [g.serial for g in guias], "cod_sec": [g.cod_sec for g in guias],
        "peso": [str(g.peso) for g in guias], "valor": [g.valor for g in guias],
        **{campo: [g.datos.get(campo, "") for g in guias]
           for campo in ("nombre", "direccion", "documento", "telefono", "celular", "barrio", "ciudad",
                         "departamento", "referencia", "producto")}})
    if directa:
        await ingreso_directo.escribir(c, ingreso, orden, guias, numeros or [], llaves=llaves, usuario_id=usuario_id)
        return ingreso
    await c.execute(text("""INSERT INTO puente.orden_salida (id, archivo_c)
                            VALUES (:i, pgp_sym_encrypt_bytea(:a, :llave, :opc))"""),
                    {"i": ingreso, "a": contenido, "llave": llave_salida, "opc": cifrado_s6.OPCIONES})
    if numeros is not None:
        await ingreso_arrastre.enviar(c, ingreso, ingreso_arrastre.armar(e.numero, orden.historico, prueba, numeros),
                                      llave_salida=llave_salida, usuario_id=usuario_id)
    return ingreso


# ── Resultado e historial ────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Resultado:
    estado: str  # ingresada | rechazada | error
    guias: int
    primero: str
    ultimo: str
    mensaje: str


def leer_resultado(linea: str) -> Resultado:
    """'OK|124040|230|1234567895|1234567901|Orden ingresada'."""
    p = [x.strip() for x in (linea or "").split("|", 5)] + [""] * 6
    estado = {"OK": "ingresada", "RECHAZADO": "rechazada"}.get(p[0].upper(), "error")
    return Resultado(estado, int(p[2]) if p[2].isdigit() else 0, p[3], p[4], p[5] or p[0])


async def asentar(c: AsyncConnection) -> None:
    """Pasa a la orden lo que respondió el SCO: si la rechazó (queda libre el número) y los seriales."""
    nuevas = (await c.execute(text("""
        SELECT o.id, o.destino, o.guias, r.linea FROM operacion.ingreso_ordenes o
          JOIN puente.orden_resultado r ON r.id = o.id
         WHERE NOT o.rechazada AND o.serial_primero IS NULL AND r.linea NOT LIKE 'ERROR%'
         FOR UPDATE OF o
    """))).all()
    for f in nuevas:
        r = leer_resultado(f.linea)
        if r.estado == "rechazada":
            await c.execute(text("UPDATE operacion.ingreso_ordenes SET rechazada = true WHERE id = :i"), {"i": f.id})
        elif r.estado == "ingresada" and r.primero:
            await c.execute(text("""UPDATE operacion.ingreso_ordenes SET serial_primero = :p, serial_ultimo = :u
                                     WHERE id = :i"""), {"i": f.id, "p": r.primero, "u": r.ultimo})
            if f.destino != "serial_cliente" and reglas.serial_valido(r.primero):
                base = int(r.primero[:9])
                seriales = [b + str(reglas.digito_verificador(b)) for b in map(str, range(base, base + f.guias))]
                if seriales[-1] == r.ultimo:
                    await c.execute(text("""
                        UPDATE operacion.ingreso_guias g SET serial = x.serial
                          FROM unnest(CAST(:s AS text[])) WITH ORDINALITY AS x(serial, n)
                         WHERE g.ingreso_id = :i AND g.secuencia = x.n"""), {"i": f.id, "s": seriales})


async def listar(c: AsyncConnection, limite: int = 50, ingreso: int | None = None) -> list[dict]:
    """Sin datos personales: no descifra nada."""
    await asentar(c)
    filas = await c.execute(text("""
        SELECT o.id, o.orden, o.destino, o.prueba, o.entidad, o.servicio, o.comentario, o.guias, o.f_radica,
               o.f_vence, o.archivo_nombre, o.creado_en, o.anulado_en, o.serial_primero, o.serial_ultimo,
               o.directa, o.arrastre_aviso,
               (SELECT count(*) FROM operacion.ingreso_guias p WHERE p.ingreso_id = o.id AND p.propuesta IS NOT NULL
                   AND p.devolver IS NULL) AS por_revisar,
               (SELECT count(*) FROM operacion.ingreso_guias p WHERE p.ingreso_id = o.id
                   AND p.propuesta IS NOT NULL) AS propuestas,
               CASE WHEN o.directa AND o.anulado_en IS NULL THEN
                   (SELECT count(*) FROM operacion.ingreso_guias p JOIN operacion.guias g ON g.serial = p.serial
                     WHERE p.ingreso_id = o.id AND btrim(coalesce(g.cod_sec, '')) = '' AND btrim(g.retorno) = 'i')
                   ELSE 0 END AS sin_sector,
               s.entregado_en, r.linea, a.id AS a_id, a.entregado_en IS NOT NULL AS a_entregado, a.linea AS a_linea
          FROM operacion.ingreso_ordenes o
          LEFT JOIN puente.orden_salida s ON s.id = o.id
          LEFT JOIN puente.orden_resultado r ON r.id = o.id
          LEFT JOIN LATERAL (SELECT x.id, x.entregado_en, y.linea FROM puente.arrastre_salida x
                               LEFT JOIN puente.arrastre_resultado y ON y.id = x.id
                              WHERE x.ingreso_id = o.id ORDER BY x.id DESC LIMIT 1) a ON true
         WHERE CAST(:i AS integer) IS NULL OR o.id = :i
         ORDER BY o.id DESC LIMIT :lim
    """), {"lim": limite, "i": ingreso})
    out = []
    for f in filas:
        d = dict(f._mapping)
        linea, entregado, anulado = d.pop("linea"), d.pop("entregado_en"), d.pop("anulado_en")
        arrastre, arrastre_mensaje = ingreso_arrastre.estado(d.pop("a_id"), d.pop("a_entregado"), d.pop("a_linea"))
        mensaje, aviso = None, d.pop("arrastre_aviso")
        if anulado is not None:
            estado = "anulada"
        elif f.directa:
            estado, arrastre = "ingresada", "hecho"
            arrastre_mensaje = f"Falta en el cálculo: {aviso}" if aviso else None
        elif linea is not None:
            r = leer_resultado(linea)
            estado, mensaje = r.estado, r.mensaje
        else:
            estado = "en_sco" if entregado is not None else "en_cola"
        if estado in ("anulada", "rechazada", "error"):  # sin orden no hay arrastre
            arrastre = arrastre_mensaje = None
        out.append({**d, "estado": estado, "mensaje": mensaje, "arrastre": arrastre,
                    "arrastre_mensaje": arrastre_mensaje,
                    "puede_arrastre": settings.ingreso_arrastre and estado == "ingresada"
                    and arrastre in (None, "error")})
    return out


async def anular(c: AsyncConnection, ingreso: int) -> bool:
    """Solo mientras esté en cola. False si no existe o ya estaba anulada."""
    o = (await c.execute(text("SELECT anulado_en, directa, orden FROM operacion.ingreso_ordenes WHERE id = :i FOR UPDATE"),
                         {"i": ingreso})).first()
    if o is None or o.anulado_en is not None:
        return False
    if o.directa:
        await ingreso_directo.anular(c, ingreso, o.orden)
        await c.execute(text("UPDATE operacion.ingreso_ordenes SET anulado_en = now() WHERE id = :i"), {"i": ingreso})
        return True
    if not (await c.execute(text("DELETE FROM puente.orden_salida WHERE id = :i AND entregado_en IS NULL"),
                            {"i": ingreso})).rowcount:
        raise YaEnSco
    await c.execute(text("DELETE FROM puente.arrastre_salida WHERE ingreso_id = :i AND entregado_en IS NULL"),
                    {"i": ingreso})
    await c.execute(text("UPDATE operacion.ingreso_ordenes SET anulado_en = now() WHERE id = :i"), {"i": ingreso})
    return True
