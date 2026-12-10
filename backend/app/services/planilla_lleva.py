"""Vista previa de la planilla-lleva: opción 4 del menú `plan` del SCO ("Planilla-LLevas
Operadores", datos/guias/plan_fis.prg, "Generación de planillas de Operadores de Ruta").

Hace la parte de consulta de plan_fis.prg, sin escribir nada:
1. Los sectores que se digitan van como números de 3 dígitos (`val(cod_sec) > 0`, rellenos con
   ceros). Los que no son numéricos se descartan, igual que en el legado.
2. Cada sector se reemplaza por sus homólogos de /u/admin2/sec_uni.dbf (legacy.sec_uni): las
   filas cuyo `sec_hom` empieza por ese sector. El legado borra el sector digitado y agrega los
   homólogos; si no tiene ninguno, el sector desaparece sin aviso. Aquí se reporta en
   `sin_homologos` para que se vea.
3. Busca en operacion.guias las guías en cajonera (retorno 'j' y ret_esc 'i') cuyo cod_sec
   empieza por cada homólogo (los primeros 6 caracteres, como `subs(cod_sec,1,6)`) y las cuenta
   por cod_sec, como `tota on cod_sec`.

La planilla se sigue generando en el SCO (plan → 4) con esos mismos sectores: el SCO es todavía
el maestro de la cajonera y de las planillas. Este módulo solo deja ver antes qué se va a llevar
cada operador. Cuando el ERP sea el maestro (Ola 2, ver
actualizacion_programa/docs/diseno_ola2_planillas.md), aquí va la generación.

`ANT` entre los sectores trae los guardados para el operador en /datos/guias/sec_gru.dbf
(legacy.sec_gru, replicada desde el 2026-12-10), como `appe from sec_gru for cod_men=wcod_ope`.
Pasan por la misma regla: los no numéricos (_NORTE, _VIP, *DEV_18…) se descartan.

Diferencias con el legado:
- Cuenta guías (una fila por serial) en vez de sumar nro_imp_g.
- Se puede filtrar por órdenes. El legado las pide pero no las usa al buscar.

No lee columnas personales: no descifra nada ni se registra en audit.accesos.
"""
from __future__ import annotations

import re
from collections import defaultdict

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


class SectorLleva(BaseModel):
    cod_sec: str
    sector_digitado: str
    guias: int
    ordenes: list[str]


class VistaPreviaLleva(BaseModel):
    cod_men: str
    operador: str | None
    sectores_ant: list[str]
    sectores_digitados: list[str]
    descartados: list[str]
    sin_homologos: list[str]
    homologos: dict[str, list[str]]
    sectores: list[SectorLleva]
    total_guias: int


class SinTabla(Exception):
    """Una tabla de legacy que se necesita (sec_uni, sec_gru) no está replicada en esta base."""


_SQL_HOMOLOGOS = text("""
    SELECT left(btrim(sec_hom), 3) AS sector, btrim(cod_sec) AS cod_sec
      FROM legacy.sec_uni
     WHERE NOT _borrado AND left(btrim(sec_hom), 3) = ANY(:s) AND btrim(cod_sec) <> ''
""")

_SQL_GUIAS = text("""
    SELECT btrim(cod_sec) AS cod_sec, btrim(orden) AS orden, count(*) AS n
      FROM operacion.guias
     WHERE btrim(retorno) = 'j' AND btrim(ret_esc) = 'i'
       AND btrim(cod_sec) LIKE ANY(:patrones)
       AND (cardinality(CAST(:ordenes AS text[])) = 0 OR btrim(orden) = ANY(:ordenes))
     GROUP BY 1, 2
""")

_SQL_SEC_GRU = text("""
    SELECT btrim(cod_sec) AS cod_sec FROM legacy.sec_gru
     WHERE NOT _borrado AND ltrim(btrim(cod_men), '0') = ltrim(:c, '0') AND btrim(cod_sec) <> ''
     ORDER BY _recno
""")

_SQL_OPERADOR = text("SELECT nombre_completo FROM personal WHERE codigo = :c LIMIT 1")


def normalizar_sectores(digitados: list[str]) -> tuple[list[str], list[str]]:
    """('12', ' 7 ', 'A1', '0') → (['012', '007'], ['A1', '0']), sin repetidos y en orden."""
    validos: list[str] = []
    descartados: list[str] = []
    for s in digitados:
        s = (s or "").strip().upper()
        if not s:
            continue
        if s.isdigit() and int(s) > 0:
            v = str(int(s)).zfill(3)[-3:]
            if v not in validos:
                validos.append(v)
        else:
            descartados.append(s)
    return validos, descartados


async def _leer(conn: AsyncConnection, sql, params: dict, tabla: str) -> list:
    try:
        async with conn.begin_nested():
            return (await conn.execute(sql, params)).all()
    except Exception as e:  # tabla no replicada (UndefinedTable)
        if f"legacy.{tabla}" in str(e) or f'"{tabla}"' in str(e):
            raise SinTabla(tabla) from e
        raise


def _like(prefijo: str) -> str:
    return re.sub(r"([\\%_])", r"\\\1", prefijo[:6]) + "%"


async def vista_previa(
    conn: AsyncConnection, cod_men: str, sectores: list[str], ordenes: list[str] | None = None,
) -> VistaPreviaLleva:
    cod = (cod_men or "").strip()
    ant: list[str] = []
    if any((s or "").strip().upper() == "ANT" for s in sectores):
        ant = [f.cod_sec for f in await _leer(conn, _SQL_SEC_GRU, {"c": cod}, "sec_gru")]
    pedidos = [s for s in sectores if (s or "").strip().upper() != "ANT"] + ant
    validos, descartados = normalizar_sectores(pedidos)
    ords = sorted({o.strip() for o in (ordenes or []) if o and o.strip()})

    homologos: dict[str, list[str]] = {s: [] for s in validos}
    if validos:
        filas = await _leer(conn, _SQL_HOMOLOGOS, {"s": validos}, "sec_uni")
        for f in filas:
            if f.cod_sec not in homologos[f.sector]:
                homologos[f.sector].append(f.cod_sec)
    for lista in homologos.values():
        lista.sort()
    sin_homologos = [s for s, h in homologos.items() if not h]

    # Cada homólogo con el sector digitado del que salió (el primero, si se repite).
    origen: dict[str, str] = {}
    for s, hs in homologos.items():
        for h in hs:
            origen.setdefault(h, s)

    por_sec: dict[str, dict] = defaultdict(lambda: {"guias": 0, "ordenes": set()})
    if origen:
        patrones = sorted({_like(h) for h in origen})
        for f in await conn.execute(_SQL_GUIAS, {"patrones": patrones, "ordenes": ords}):
            d = por_sec[f.cod_sec]
            d["guias"] += f.n
            d["ordenes"].add(f.orden)

    def sector_de(cod_sec: str) -> str:
        # El homólogo más largo que sea prefijo (comparando los primeros 6 caracteres).
        candidatos = [h for h in origen if cod_sec.startswith(h[:6])]
        return origen[max(candidatos, key=len)] if candidatos else ""

    filas_sec = [
        SectorLleva(cod_sec=c, sector_digitado=sector_de(c), guias=d["guias"],
                    ordenes=sorted(d["ordenes"]))
        for c, d in sorted(por_sec.items())
    ]
    operador = (await conn.execute(_SQL_OPERADOR, {"c": cod})).scalar() if cod else None
    return VistaPreviaLleva(
        cod_men=cod, operador=operador, sectores_ant=ant, sectores_digitados=validos, descartados=descartados,
        sin_homologos=sin_homologos, homologos=homologos, sectores=filas_sec,
        total_guias=sum(s.guias for s in filas_sec),
    )


# ── Puente al SCO: envíos de planilla-lleva (Ola 2, mientras el SCO sea el maestro) ──────────────
#
# El ERP arma la lista de guías y la guarda como un envío. El archivo del envío se deja en
# H:\datos\guias\erp_lleva\lleva_<id>.txt y en el SCO lo aplica plan_erp.prg (opción del menú
# `plan`): vuelve a verificar cada guía (retorno j, ret_esc i), numera con compania.cs_plani y
# escribe guía, lote_apl y planilla.his igual que plan_fis.prg. El ERP no escribe en el SCO; ve el
# resultado por el replicador (guías en 'l' con la planilla y el operador del envío).

ANCHO_COD_MEN = 4
ANCHO_PERIODO = 4
ANCHO_SERIAL = 30


class EnvioLleva(BaseModel):
    id: int
    cod_men: str
    operador: str | None = None
    sectores: list[str]
    quitados: list[str]
    guias: int
    creado_en: str
    anulado: bool
    estado: str                 # pendiente | aplicado | anulado
    aplicadas: int              # guías del envío que ya están en 'l' con ese operador
    planillas: list[str]        # números que les puso el SCO


class EnvioVacio(Exception):
    """No quedó ninguna guía para enviar."""


_SQL_GUIAS_ENVIO = text("""
    SELECT DISTINCT ON (btrim(serial)) btrim(serial) AS serial,
           substr(tabla_legacy, 5) AS periodo, btrim(cod_sec) AS cod_sec, btrim(orden) AS orden
      FROM operacion.guias
     WHERE btrim(retorno) = 'j' AND btrim(ret_esc) = 'i'
       AND tabla_legacy LIKE 'guia%' AND btrim(serial) <> ''
       AND btrim(cod_sec) = ANY(:secs)
       AND (cardinality(CAST(:ordenes AS text[])) = 0 OR btrim(orden) = ANY(:ordenes))
     ORDER BY btrim(serial), tabla_legacy DESC
""")


async def crear_envio(
    conn: AsyncConnection, cod_men: str, sectores: list[str], ordenes: list[str] | None,
    quitar: list[str] | None, usuario_id: int | None,
) -> EnvioLleva:
    vp = await vista_previa(conn, cod_men, sectores, ordenes)
    quitados = sorted({(q or "").strip() for q in (quitar or []) if (q or "").strip()})
    secs = [s.cod_sec for s in vp.sectores if s.cod_sec not in quitados]
    ords = sorted({o.strip() for o in (ordenes or []) if o and o.strip()})
    filas = (await conn.execute(_SQL_GUIAS_ENVIO, {"secs": secs, "ordenes": ords})).all() if secs else []
    filas = [f for f in filas if len(f.serial) <= ANCHO_SERIAL and len(f.periodo) == ANCHO_PERIODO]
    if not filas:
        raise EnvioVacio
    eid = (await conn.execute(text("""
        INSERT INTO operacion.lleva_envios (cod_men, sectores, quitados, ordenes, guias, creado_por)
        VALUES (:c, :s, :q, :o, :n, :u) RETURNING id
    """), {"c": vp.cod_men, "s": [s for s in sectores if (s or "").strip()], "q": quitados,
           "o": ords, "n": len(filas), "u": usuario_id})).scalar_one()
    await conn.execute(text("""
        INSERT INTO operacion.lleva_envio_guias (envio_id, serial, periodo, cod_sec, orden)
        SELECT :e, * FROM unnest(CAST(:se AS text[]), CAST(:pe AS text[]), CAST(:cs AS text[]),
                                 CAST(:od AS text[]))
    """), {"e": eid, "se": [f.serial for f in filas], "pe": [f.periodo for f in filas],
           "cs": [f.cod_sec for f in filas], "od": [f.orden for f in filas]})
    return (await listar_envios(conn, envio_id=eid))[0]


_SQL_ENVIOS = text("""
    SELECT e.id, e.cod_men, e.sectores, e.quitados, e.guias, e.creado_en, e.anulado_en IS NOT NULL AS anulado,
           (SELECT nombre_completo FROM personal p WHERE p.codigo = e.cod_men LIMIT 1) AS operador,
           count(g.serial) AS aplicadas,
           coalesce(array_agg(DISTINCT btrim(g.planilla)) FILTER (WHERE g.serial IS NOT NULL), '{}') AS planillas
      FROM operacion.lleva_envios e
      LEFT JOIN operacion.lleva_envio_guias eg ON eg.envio_id = e.id
      LEFT JOIN operacion.guias g
             ON btrim(g.serial) = eg.serial AND g.tabla_legacy = 'guia' || eg.periodo
            AND btrim(g.retorno) = 'l' AND btrim(g.planilla) <> ''
            AND ltrim(btrim(g.cod_men), '0') = ltrim(btrim(e.cod_men), '0')
            AND g.f_lleva >= (e.creado_en AT TIME ZONE 'America/Bogota')::date
     WHERE (CAST(:id AS integer) IS NULL OR e.id = :id)
     GROUP BY e.id
     ORDER BY e.id DESC
     LIMIT :lim
""")


async def listar_envios(conn: AsyncConnection, envio_id: int | None = None, limite: int = 20) -> list[EnvioLleva]:
    out = []
    for f in await conn.execute(_SQL_ENVIOS, {"id": envio_id, "lim": limite}):
        estado = "anulado" if f.anulado else ("aplicado" if f.aplicadas else "pendiente")
        out.append(EnvioLleva(
            id=f.id, cod_men=f.cod_men, operador=f.operador, sectores=list(f.sectores),
            quitados=list(f.quitados), guias=f.guias, creado_en=f.creado_en.isoformat(),
            anulado=f.anulado, estado=estado, aplicadas=f.aplicadas, planillas=sorted(f.planillas),
        ))
    return out


async def anular_envio(conn: AsyncConnection, envio_id: int) -> bool:
    r = await conn.execute(text(
        "UPDATE operacion.lleva_envios SET anulado_en = now() WHERE id = :i AND anulado_en IS NULL"
    ), {"i": envio_id})
    return r.rowcount > 0


async def archivo_envio(conn: AsyncConnection, envio_id: int) -> bytes | None:
    """Ancho fijo (SDF de FoxPro): cod_men(4) periodo(4) serial(30), una guía por línea, CRLF.
    El CR queda después del último campo, así que FoxPro en el SCO lo ignora."""
    e = (await conn.execute(text(
        "SELECT cod_men, anulado_en FROM operacion.lleva_envios WHERE id = :i"), {"i": envio_id})).first()
    if e is None or e.anulado_en is not None:
        return None
    filas = await conn.execute(text(
        "SELECT periodo, serial FROM operacion.lleva_envio_guias WHERE envio_id = :i ORDER BY periodo, serial"
    ), {"i": envio_id})
    cod = e.cod_men[:ANCHO_COD_MEN].ljust(ANCHO_COD_MEN)
    lineas = [cod + f.periodo.ljust(ANCHO_PERIODO) + f.serial.ljust(ANCHO_SERIAL) for f in filas]
    return ("\r\n".join(lineas) + "\r\n").encode("ascii", errors="replace")
