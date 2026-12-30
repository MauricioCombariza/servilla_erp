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

La planilla la escribe el SCO por el puente (crear_envio) o, con ESCRITURA_DIRECTA, el ERP
(crear_directa). Nunca se mezclan: en el piloto una planilla lleva solo guías del ERP o solo del SCO.

Diferencias con plan_fis al digitar (2026-12-11): `103-107` abre el rango del 103 al 107, y los
sectores con letras ya no se descartan: los de Bogotá (`V15`, `V15, 12`, `A 1, 2`) y los de nombre
(`_SANTAN`, `NORTE`, `A_SOACHA_1`) se buscan tal cual entre los cod_sec de la cajonera, sin pasar
por sec_uni (ver `separar_sectores` y `resolver_nombres`).

`ANT` entre los sectores trae los guardados para el operador en /datos/guias/sec_gru.dbf
(legacy.sec_gru, replicada desde el 2026-12-10), como `appe from sec_gru for cod_men=wcod_ope`.
Pasan por la misma regla: los con letras se buscan por nombre y lo que no aparece en cajonera se descarta.

Diferencias con el legado:
- Cuenta guías (una fila por serial) en vez de sumar nro_imp_g.
- Se puede filtrar por órdenes. El legado las pide pero no las usa al buscar.

No lee columnas personales: no descifra nada ni se registra en audit.accesos.
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.config import settings
from app.services import escritura_guias, numeracion
from app.services.ingreso_ordenes import ahora


class SectorLleva(BaseModel):
    cod_sec: str
    sector_digitado: str
    guias: int
    ordenes: list[str]


class HomologoSector(BaseModel):
    cod_sec: str
    definicion: str


class DetalleSector(BaseModel):
    """Lo que el SCO muestra de un sector digitado: sus homólogos de sec_uni con su nombre, y por qué
    puede no haber guías (las que están en cajonera ya escaneadas no se llevan, como en plan_fis)."""
    sector: str
    alias: str
    localidad: str
    homologos: list[HomologoSector]
    guias_cajonera: int        # retorno j y ret_esc i: las que se llevan
    guias_j_escaneadas: int    # retorno j con otro ret_esc (E, D…): el SCO tampoco las lleva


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
    detalle_sectores: list[DetalleSector] = []
    otras_guias: int = 0  # de estos sectores, las que van en la otra clase de planilla (directa o por el SCO)


class SinTabla(Exception):
    """Una tabla de legacy que se necesita (sec_uni, sec_gru) no está replicada en esta base."""


_SQL_HOMOLOGOS = text("""
    SELECT left(btrim(sec_hom), 3) AS sector, btrim(cod_sec) AS cod_sec,
           btrim(coalesce(alias, '')) AS alias, btrim(coalesce(localidad, '')) AS localidad,
           btrim(coalesce(definicion, '')) AS definicion
      FROM legacy.sec_uni
     WHERE NOT _borrado AND left(btrim(sec_hom), 3) = ANY(:s) AND btrim(cod_sec) <> ''
""")

# Guías que ya van en otro envío y que operacion.guias todavía puede mostrar en cajonera:
# - el envío no tiene resultado (va en cola o espera al aplicador del SCO), o
# - tiene resultado (OK o ERROR: el SCO escribió), pero el ETL todavía no ha cargado cambios
#   del replicador vistos después de ese resultado. Sin esto, en los ~10 min entre el resultado
#   y el ETL las guías aplicadas seguían en j/i y otro envío las volvía a tomar (envío #7 del
#   2026-12-11: 179 de 511 guías omitidas en el SCO porque ya estaban en la planilla 111722).
# `_visto_en` lleva el reloj del PC del replicador y `leido_en` el de Postgres: 2 min de margen.
# Un RECHAZADO no escribió nada en el SCO: sus guías se liberan apenas llega.
# Una planilla directa ya cambió la guía al crearse: no hay nada que esperar.
_EN_OTRO_ENVIO = """
       EXISTS (
           SELECT 1 FROM operacion.lleva_envio_guias eg
             JOIN operacion.lleva_envios e ON e.id = eg.envio_id AND e.anulado_en IS NULL AND NOT e.directo
             LEFT JOIN puente.lleva_resultado r ON r.id = e.id
            WHERE eg.serial = btrim(g.serial)
              AND (r.id IS NULL
                   OR (r.linea NOT LIKE 'RECHAZ%'
                       AND r.leido_en + interval '2 minutes' >= coalesce(
                           (SELECT x.visto_hasta FROM operacion._etl x WHERE x.tabla = g.tabla_legacy),
                           '-infinity'))))
"""

_SQL_GUIAS = text(f"""
    SELECT btrim(g.cod_sec) AS cod_sec, btrim(g.orden) AS orden, g.origen, count(*) AS n
      FROM operacion.guias g
     WHERE btrim(g.retorno) = 'j' AND btrim(g.ret_esc) = 'i'
       AND btrim(g.cod_sec) LIKE ANY(:patrones)
       AND (cardinality(CAST(:ordenes AS text[])) = 0 OR btrim(g.orden) = ANY(:ordenes))
       AND NOT {_EN_OTRO_ENVIO}
     GROUP BY 1, 2, 3
""")

_SQL_J_ESCANEADAS = text("""
    SELECT btrim(cod_sec) AS cod_sec, count(*) AS n
      FROM operacion.guias
     WHERE btrim(retorno) = 'j' AND btrim(ret_esc) <> 'i'
       AND btrim(cod_sec) LIKE ANY(:patrones)
     GROUP BY 1
""")

_SQL_SEC_GRU = text("""
    SELECT btrim(cod_sec) AS cod_sec FROM legacy.sec_gru
     WHERE NOT _borrado AND ltrim(btrim(cod_men), '0') = ltrim(:c, '0') AND btrim(cod_sec) <> ''
     ORDER BY _recno
""")

_SQL_OPERADOR = text("SELECT nombre_completo FROM personal WHERE codigo = :c LIMIT 1")


MAX_RANGO = 200  # sectores que puede abrir un rango "103-107"
_RANGO_RE = re.compile(r"^(\d+)\s*-\s*(\d+)$")


def expandir_rangos(digitados: list[str]) -> list[str]:
    """['103-107', '12'] → ['103', '104', '105', '106', '107', '12']. Un rango al revés se voltea;
    uno de más de MAX_RANGO sectores se deja tal cual (y queda descartado por no ser numérico)."""
    out: list[str] = []
    for s in digitados:
        m = _RANGO_RE.match((s or "").strip())
        if m:
            a, b = sorted((int(m.group(1)), int(m.group(2))))
            if b - a < MAX_RANGO:
                out.extend(str(n) for n in range(a, b + 1))
                continue
        out.append(s)
    return out


def normalizar_sectores(digitados: list[str]) -> tuple[list[str], list[str]]:
    """('12', ' 7 ', '20-22', 'A1', '0') → (['012', '007', '020', '021', '022'], ['A1', '0']), sin
    repetidos y en orden. Lo no numérico sale aparte: puede ser un sector por nombre (`_SANTAN`)."""
    validos: list[str] = []
    descartados: list[str] = []
    for s in expandir_rangos(digitados):
        s = (s or "").strip().upper()
        if not s:
            continue
        if s.isdigit() and int(s) > 0:
            v = str(int(s)).zfill(3)[-3:]
            if v not in validos:
                validos.append(v)
        elif s not in descartados:
            descartados.append(s)
    return validos, descartados


# Sectores con letras que hoy tienen guías en cajonera (j/i): _SANTAN, _NORTE, A_SOACHA_1…
_SQL_SECTORES_LETRAS = text("""
    SELECT DISTINCT btrim(cod_sec) AS cod_sec
      FROM operacion.guias
     WHERE btrim(retorno) = 'j' AND btrim(ret_esc) = 'i'
       AND btrim(cod_sec) ~ '^[^0-9 ]' AND btrim(cod_sec) ~ '[A-Za-z]'
""")


def _canon(x: str) -> str:
    """'_SANTAN' → 'SANTAN', 'V15, 12' → 'V15,12', 'a 1, 2' → 'A1,2': sin espacios ni '_'/'*' inicial."""
    return re.sub(r"\s+", "", x.upper()).lstrip("_*")


def es_nombre_sector(digitado: str) -> bool:
    """Con letras: un sector de Bogotá (V15, A 1, 2) o un nombre (_SANTAN, NORTE). 'AB' no alcanza."""
    k = _canon(digitado)
    return any(ch.isalpha() for ch in k) and (any(ch.isdigit() for ch in k) or len(k) >= 3)


def resolver_nombres(nombres: list[str], disponibles: list[str]) -> dict[str, list[str]]:
    """Cada sector con letras digitado → los cod_sec en cajonera que le corresponden, comparando sin
    espacios ni '_' inicial:
    - 'V15' da todos sus subsectores (V15, 12 · V15, 1M1…) pero no V151; 'V15, 12' da solo ese.
    - 'A_SOACHA' da A_SOACHA_1 y A_SOACHA_2; 'SANTAN', '_SANTAN' o 'SANTANDER' dan _SANTAN."""
    out: dict[str, list[str]] = {}
    for n in nombres:
        b = _canon(n)
        elegidos = []
        for c in disponibles:
            k = _canon(c)
            if not k:
                continue
            if k == b or (k.startswith(b) and not k[len(b)].isdigit()):
                elegidos.append(c)
            elif len(k) >= 3 and not any(ch.isdigit() for ch in k) and b.startswith(k):
                elegidos.append(c)   # nombre largo digitado (SANTANDER) para el corto guardado (_SANTAN)
        out[n] = sorted(elegidos)
    return out


# Un sector digitado: ANT · rango 103-107 · Bogotá (letra + número y su subsector: V15, 12 · A 1, 2)
# · nombre (_SANTAN, A_SOACHA_1) · número suelto. Lo demás (comas, espacios, ';') separa.
_TOKEN_RE = re.compile(r"""
      (?P<ant>\bANT\b)
    | (?P<rango>\d+\s*-\s*\d+)
    | (?P<bogota>[A-Z]\s?\d+(?:\s*,\s*\d[0-9A-Z]*)?)(?![0-9A-Z_])
    | (?P<nombre>[A-Z_*][A-Z0-9_*]*)
    | (?P<num>\d+)
""", re.VERBOSE)


def separar_sectores(digitados: list[str]) -> list[str]:
    """['12, 103-105 V15, 12; A 1, 2 _santan'] → ['12', '103-105', 'V15, 12', 'A 1, 2', '_SANTAN'].
    Un sector de Bogotá se lleva el subsector que le sigue: para traer todo V15 y además el 20,
    se escribe '20, V15' o 'V15; 20'."""
    out: list[str] = []
    for texto in digitados:
        for parte in re.split(r"[;\n]+", (texto or "").upper()):
            for m in _TOKEN_RE.finditer(parte):
                t = re.sub(r"\s*,\s*", ", ", m.group(0).strip())
                if t and t not in out:
                    out.append(t)
    return out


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


def es_directa(pedida: bool) -> bool:
    """Si la planilla la escribe el ERP. En el piloto se pide; desde el corte, todas."""
    modo = settings.escritura_directa
    if pedida and modo == "no":
        raise escritura_guias.EscrituraApagada("La planilla directa en el ERP no está encendida")
    return modo == "si" or pedida


async def vista_previa(
    conn: AsyncConnection, cod_men: str, sectores: list[str], ordenes: list[str] | None = None,
    directa: bool = False,
) -> VistaPreviaLleva:
    origenes = escritura_guias.origenes() if es_directa(directa) else ["sco"]
    cod = (cod_men or "").strip()
    sectores = separar_sectores(sectores)
    ant: list[str] = []
    if any((s or "").strip().upper() == "ANT" for s in sectores):
        ant = [f.cod_sec for f in await _leer(conn, _SQL_SEC_GRU, {"c": cod}, "sec_gru")]
    pedidos = [s for s in sectores if (s or "").strip().upper() != "ANT"] + ant
    validos, descartados = normalizar_sectores(pedidos)
    ords = sorted({o.strip() for o in (ordenes or []) if o and o.strip()})

    # Lo que tiene letras se busca como nombre de sector; lo que no aparece sigue descartado.
    por_nombre: dict[str, list[str]] = {}
    nombres = [d for d in descartados if es_nombre_sector(d)]
    if nombres:
        disponibles = [f.cod_sec for f in await conn.execute(_SQL_SECTORES_LETRAS)]
        por_nombre = {n: cs for n, cs in resolver_nombres(nombres, disponibles).items() if cs}
        descartados = [d for d in descartados if d not in por_nombre]

    homologos: dict[str, list[str]] = {s: [] for s in validos}
    info: dict[str, dict] = {s: {"alias": "", "localidad": "", "defs": {}} for s in validos}
    if validos:
        filas = await _leer(conn, _SQL_HOMOLOGOS, {"s": validos}, "sec_uni")
        for f in filas:
            if f.cod_sec not in homologos[f.sector]:
                homologos[f.sector].append(f.cod_sec)
            i = info[f.sector]
            i["alias"] = i["alias"] or f.alias
            i["localidad"] = i["localidad"] or f.localidad
            i["defs"].setdefault(f.cod_sec, f.definicion)
    for lista in homologos.values():
        lista.sort()
    sin_homologos = [s for s, h in homologos.items() if not h]

    # Cada homólogo con el sector digitado del que salió (el primero, si se repite).
    origen: dict[str, str] = {}
    for s, hs in homologos.items():
        for h in hs:
            origen.setdefault(h, s)
    # Los sectores por nombre van exactos (no por los 6 primeros caracteres como los homólogos)
    exactos: dict[str, str] = {}
    for n, cs in por_nombre.items():
        homologos[n] = cs
        info[n] = {"alias": "", "localidad": "", "defs": {}}
        for c in cs:
            exactos.setdefault(c, n)

    otras = 0
    por_sec: dict[str, dict] = defaultdict(lambda: {"guias": 0, "ordenes": set()})
    patrones = sorted({_like(h) for h in origen} | {re.sub(r"([\\%_])", r"\\\1", c) for c in exactos})
    if patrones:
        for f in await conn.execute(_SQL_GUIAS, {"patrones": patrones, "ordenes": ords}):
            if f.origen not in origenes:
                otras += f.n
                continue
            d = por_sec[f.cod_sec]
            d["guias"] += f.n
            d["ordenes"].add(f.orden)

    def sector_de(cod_sec: str) -> str:
        if cod_sec in exactos:
            return exactos[cod_sec]
        # El homólogo más largo que sea prefijo (comparando los primeros 6 caracteres).
        candidatos = [h for h in origen if cod_sec.startswith(h[:6])]
        return origen[max(candidatos, key=len)] if candidatos else ""

    filas_sec = [
        SectorLleva(cod_sec=c, sector_digitado=sector_de(c), guias=d["guias"],
                    ordenes=sorted(d["ordenes"]))
        for c, d in sorted(por_sec.items())
    ]
    j_esc: dict[str, int] = defaultdict(int)
    if patrones:
        for f in await conn.execute(_SQL_J_ESCANEADAS, {"patrones": patrones}):
            j_esc[sector_de(f.cod_sec)] += f.n
    en_caj: dict[str, int] = defaultdict(int)
    for fs in filas_sec:
        en_caj[fs.sector_digitado] += fs.guias
    detalle = [
        DetalleSector(
            sector=s, alias=info[s]["alias"], localidad=info[s]["localidad"],
            homologos=[HomologoSector(cod_sec=h, definicion=info[s]["defs"].get(h, "")) for h in homologos[s]],
            guias_cajonera=en_caj.get(s, 0), guias_j_escaneadas=j_esc.get(s, 0),
        )
        for s in [*validos, *por_nombre]
    ]
    operador = (await conn.execute(_SQL_OPERADOR, {"c": cod})).scalar() if cod else None
    return VistaPreviaLleva(
        cod_men=cod, operador=operador, sectores_ant=ant, sectores_digitados=[*validos, *por_nombre], descartados=descartados,
        sin_homologos=sin_homologos, homologos=homologos, sectores=filas_sec,
        total_guias=sum(s.guias for s in filas_sec), detalle_sectores=detalle, otras_guias=otras,
    )


# ── Puente automático al SCO (Ola 2, mientras el SCO sea el maestro de la cajonera) ──────────────
#
# El ERP no escribe en el SCO. crear_envio guarda el envío y deja el archivo en puente.lleva_salida;
# el replicador (en la LAN del SCO) lo sube a /datos/guias/erp_lleva/ por el recurso [erp_lleva].
# Allá plan_erp.prg vuelve a verificar cada guía (retorno j, ret_esc i, con el registro
# bloqueado), numera con compania.cs_plani y escribe guía, lote_apl y planilla.his igual que
# plan_fis.prg. Su resultado (llNNNNNN.res) y su latido (vivo.txt) vuelven por el replicador a
# puente.lleva_resultado y puente.latido. Ver actualizacion_programa/docs/puente_planilla_lleva.md.

ANCHO_COD_MEN = 4
ANCHO_PERIODO = 4
ANCHO_SERIAL = 30
LATIDO_MAX_SEGUNDOS = 120   # el aplicador late cada ~20 s y el replicador lo lee cada ~30 s


class EnvioLleva(BaseModel):
    id: int
    cod_men: str
    operador: str | None = None
    sectores: list[str]
    quitados: list[str]
    guias: int
    creado_en: str
    # en_cola: el replicador aún no lo sube · en_sco: está en el SCO, falta que el aplicador lo
    # tome · aplicado · rechazado (no se escribió nada) · error (puede haber quedado a medias) · anulado
    estado: str
    planilla: str | None = None
    aplicadas: int | None = None
    omitidas: int | None = None
    mensaje: str | None = None
    entregado_en: str | None = None
    resuelto_en: str | None = None
    directo: bool = False     # la escribió el ERP


class EstadoAplicador(BaseModel):
    activo: bool
    visto_en: str | None      # última vez que cambió el latido
    valor: str | None         # fecha y hora que escribió el SCO
    directa: Literal["no", "piloto", "si"] = "no"  # ESCRITURA_DIRECTA


class EnvioVacio(Exception):
    """No quedó ninguna guía para enviar."""


class EnvioYaEnSco(Exception):
    """El envío ya se subió al SCO: no se puede anular desde el ERP."""


class NoSePuede(ValueError):
    """El mensaje se muestra tal cual en pantalla."""


_SQL_GUIAS_ENVIO = text(f"""
    SELECT DISTINCT ON (btrim(g.serial)) btrim(g.serial) AS serial,
           substr(g.tabla_legacy, 5) AS periodo, btrim(g.cod_sec) AS cod_sec, btrim(g.orden) AS orden
      FROM operacion.guias g
     WHERE btrim(g.retorno) = 'j' AND btrim(g.ret_esc) = 'i'
       AND g.tabla_legacy LIKE 'guia%' AND btrim(g.serial) <> ''
       AND btrim(g.cod_sec) = ANY(:secs)
       AND (cardinality(CAST(:ordenes AS text[])) = 0 OR btrim(g.orden) = ANY(:ordenes))
       -- ni las que ya van en otro envío (ver _EN_OTRO_ENVIO)
       AND NOT {_EN_OTRO_ENVIO}
     ORDER BY btrim(g.serial), g.tabla_legacy DESC
""")


def contenido_archivo(cod_men: str, filas: list[tuple[str, str]]) -> str:
    """Ancho fijo (SDF de FoxPro): cod_men(4) periodo(4) serial(30), una guía por línea, CRLF.
    filas = [(periodo, serial)]. El CR queda después del último campo: FoxPro lo ignora."""
    cod = cod_men[:ANCHO_COD_MEN].ljust(ANCHO_COD_MEN)
    lineas = [cod + p.ljust(ANCHO_PERIODO) + s.ljust(ANCHO_SERIAL) for p, s in sorted(filas)]
    return "\r\n".join(lineas) + "\r\n"


async def crear_envio(
    conn: AsyncConnection, cod_men: str, sectores: list[str], ordenes: list[str] | None,
    quitar: list[str] | None, usuario_id: int | None,
) -> EnvioLleva:
    sectores = separar_sectores(sectores)
    vp = await vista_previa(conn, cod_men, sectores, ordenes)
    quitados = sorted({(q or "").strip() for q in (quitar or []) if (q or "").strip()})
    secs = [s.cod_sec for s in vp.sectores if s.cod_sec not in quitados]
    ords = sorted({o.strip() for o in (ordenes or []) if o and o.strip()})
    filas = (await conn.execute(_SQL_GUIAS_ENVIO, {"secs": secs, "ordenes": ords})).all() if secs else []
    filas = [f for f in filas if len(f.serial) <= ANCHO_SERIAL and len(f.periodo) == ANCHO_PERIODO
             and f.serial.isascii()]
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
    await conn.execute(text("INSERT INTO puente.lleva_salida (id, archivo) VALUES (:i, :a)"),
                       {"i": eid, "a": contenido_archivo(vp.cod_men, [(f.periodo, f.serial) for f in filas])})
    return (await listar_envios(conn, envio_id=eid))[0]


# FOR UPDATE antes de pedir el número: si otra persona se llevó las guías mientras tanto, no se gasta
_SQL_GUIAS_DIRECTA = text(f"""
    SELECT btrim(g.serial) AS serial, coalesce(substr(g.tabla_legacy, 5), '') AS periodo,
           btrim(g.cod_sec) AS cod_sec, btrim(g.orden) AS orden
      FROM operacion.guias g
     WHERE btrim(g.retorno) = 'j' AND btrim(g.ret_esc) = 'i' AND g.origen = ANY(CAST(:origenes AS text[]))
       AND btrim(g.cod_sec) = ANY(:secs)
       AND (cardinality(CAST(:ordenes AS text[])) = 0 OR btrim(g.orden) = ANY(:ordenes))
       AND NOT {_EN_OTRO_ENVIO}
     ORDER BY g.id FOR UPDATE
""")


async def validar_operador(conn: AsyncConnection, cod_men: str) -> str:
    """El código como se guarda en la guía. Lanza NoSePuede si no está en personal ni en el SCO."""
    cod = (cod_men or "").strip().upper()
    cod = cod.zfill(ANCHO_COD_MEN) if cod.isdigit() else cod
    if not await _operador(conn, cod):
        raise NoSePuede(f"El operador {cod} no existe")
    return cod


async def _operador(conn: AsyncConnection, cod: str) -> bool:
    if (await conn.execute(_SQL_OPERADOR, {"c": cod})).first():
        return True
    return bool(await conn.scalar(text("SELECT to_regclass('legacy.cod_men') IS NOT NULL"))) and bool(
        await conn.scalar(text("""SELECT EXISTS (SELECT 1 FROM legacy.cod_men
                                   WHERE NOT _borrado AND btrim(cod_men) = :c)"""), {"c": cod}))


async def crear_directa(
    conn: AsyncConnection, cod_men: str, sectores: list[str], ordenes: list[str] | None,
    quitar: list[str] | None, usuario_id: int | None,
) -> tuple[EnvioLleva, list[str]]:
    """La planilla-lleva escrita por el ERP, como plan_erp.prg: 'j' → 'l', motivo 75, con el número de su propia
    serie. Devuelve también los seriales, para gestion_guias."""
    cod = await validar_operador(conn, cod_men)
    sectores = separar_sectores(sectores)
    vp = await vista_previa(conn, cod, sectores, ordenes, directa=True)
    quitados = sorted({(q or "").strip() for q in (quitar or []) if (q or "").strip()})
    secs = [s.cod_sec for s in vp.sectores if s.cod_sec not in quitados]
    ords = sorted({o.strip() for o in (ordenes or []) if o and o.strip()})
    filas = (await conn.execute(_SQL_GUIAS_DIRECTA, {
        "secs": secs, "ordenes": ords, "origenes": escritura_guias.origenes()})).all() if secs else []
    if not filas:
        raise EnvioVacio
    planilla = str(await numeracion.tomar_planilla(conn))
    r = await escritura_guias.cambiar(
        conn, [f.serial for f in filas],
        {"retorno": "l", "cod_mot": "75", "motivo": "Lleva Mensajero", "planilla": planilla, "cod_men": cod,
         "f_lleva": ahora().date()},
        tipo="lleva", espera={"retorno": ["j"], "ret_esc": ["i"]}, usuario_id=usuario_id, planilla=planilla)
    eid = await conn.scalar(text("""
        INSERT INTO operacion.lleva_envios (cod_men, sectores, quitados, ordenes, guias, creado_por, directo, planilla,
                                            aplicadas, omitidas, grupo)
        VALUES (:c, :s, :q, :o, :n, :u, true, :p, :a, :om, :g) RETURNING id
    """), {"c": cod, "s": sectores, "q": quitados, "o": ords, "n": len(filas), "u": usuario_id, "p": planilla,
           "a": len(r.aplicadas), "om": len(r.omitidas), "g": r.grupo})
    await conn.execute(text("""
        INSERT INTO operacion.lleva_envio_guias (envio_id, serial, periodo, cod_sec, orden)
        SELECT :e, * FROM unnest(CAST(:se AS text[]), CAST(:pe AS text[]), CAST(:cs AS text[]), CAST(:od AS text[]))
    """), {"e": eid, "se": [f.serial for f in filas], "pe": [f.periodo for f in filas],
           "cs": [f.cod_sec for f in filas], "od": [f.orden for f in filas]})
    return (await listar_envios(conn, envio_id=eid))[0], r.aplicadas


async def _deshacer_directa(conn: AsyncConnection, envio_id: int, grupo: int, usuario_id: int | None) -> list[str]:
    """Devuelve la planilla completa a cajonera. Si alguna guía ya se escaneó o cambió, no devuelve ninguna."""
    movidas = await conn.scalar(text("""
        SELECT count(*) FROM operacion.lleva_envio_guias eg JOIN operacion.guias g ON g.serial = eg.serial
         WHERE eg.envio_id = :i AND btrim(coalesce(g.ret_esc, '')) <> 'i'"""), {"i": envio_id})
    r = await escritura_guias.deshacer(conn, grupo, usuario_id=usuario_id)
    if movidas or r.omitidas:  # quien llama hace rollback
        raise NoSePuede("La planilla ya tiene guías escaneadas o cambiadas: no se puede deshacer")
    return r.aplicadas


_SQL_ENVIOS = text("""
    SELECT e.id, e.cod_men, e.sectores, e.quitados, e.guias, e.creado_en, e.anulado_en,
           (SELECT nombre_completo FROM personal p WHERE p.codigo = e.cod_men LIMIT 1) AS operador,
           s.entregado_en, r.linea, r.leido_en, e.directo, e.planilla, e.aplicadas, e.omitidas
      FROM operacion.lleva_envios e
      LEFT JOIN puente.lleva_salida s ON s.id = e.id
      LEFT JOIN puente.lleva_resultado r ON r.id = e.id
     WHERE (CAST(:id AS integer) IS NULL OR e.id = :id)
     ORDER BY e.id DESC
     LIMIT :lim
""")


def leer_resultado(linea: str) -> tuple[str, str | None, int | None, int | None, str]:
    """'OK|412345|230|3|Planilla aplicada' → ('aplicado', '412345', 230, 3, 'Planilla aplicada')."""
    partes = (linea or "").strip().split("|", 4) + [""] * 5
    est, plan, apl, omi, msg = (p.strip() for p in partes[:5])
    estado = {"OK": "aplicado", "RECHAZADO": "rechazado"}.get(est.upper(), "error")

    def num(x: str) -> int | None:
        return int(x) if x.isdigit() else None

    planilla = plan if plan.isdigit() and int(plan) > 0 else None
    return estado, planilla, num(apl), num(omi), msg or est


async def listar_envios(conn: AsyncConnection, envio_id: int | None = None, limite: int = 20) -> list[EnvioLleva]:
    out = []
    for f in await conn.execute(_SQL_ENVIOS, {"id": envio_id, "lim": limite}):
        planilla = aplicadas = omitidas = mensaje = None
        if f.anulado_en is not None:
            estado = "anulado"
        elif f.directo:
            estado, planilla, aplicadas, omitidas = "aplicado", f.planilla, f.aplicadas, f.omitidas
        elif f.linea is not None:
            estado, planilla, aplicadas, omitidas, mensaje = leer_resultado(f.linea)
        elif f.entregado_en is not None:
            estado = "en_sco"
        else:
            estado = "en_cola"
        out.append(EnvioLleva(
            id=f.id, cod_men=f.cod_men, operador=f.operador, sectores=list(f.sectores),
            quitados=list(f.quitados), guias=f.guias, creado_en=f.creado_en.isoformat(), estado=estado,
            planilla=planilla, aplicadas=aplicadas, omitidas=omitidas, mensaje=mensaje,
            entregado_en=f.entregado_en.isoformat() if f.entregado_en else None,
            resuelto_en=f.leido_en.isoformat() if f.leido_en else None, directo=f.directo,
        ))
    return out


async def anular_envio(conn: AsyncConnection, envio_id: int, usuario_id: int | None = None) -> list[str] | None:
    """Por el puente, solo si el replicador todavía no lo subió al SCO (si ya está allá, el aplicador lo toma). Una
    planilla directa se deshace. Devuelve las guías que cambiaron, o None si no existe o ya estaba anulado."""
    e = (await conn.execute(text("""
        SELECT e.anulado_en, e.directo, e.grupo, s.entregado_en FROM operacion.lleva_envios e
          LEFT JOIN puente.lleva_salida s ON s.id = e.id WHERE e.id = :i FOR UPDATE OF e
    """), {"i": envio_id})).first()
    if e is None or e.anulado_en is not None:
        return None
    if e.directo:
        seriales = await _deshacer_directa(conn, envio_id, e.grupo, usuario_id)
        await conn.execute(text("UPDATE operacion.lleva_envios SET anulado_en = now() WHERE id = :i"), {"i": envio_id})
        return seriales
    borrado = (await conn.execute(text(
        "DELETE FROM puente.lleva_salida WHERE id = :i AND entregado_en IS NULL"), {"i": envio_id})).rowcount
    if not borrado:
        raise EnvioYaEnSco
    await conn.execute(text("UPDATE operacion.lleva_envios SET anulado_en = now() WHERE id = :i"),
                       {"i": envio_id})
    return []


async def estado_aplicador(conn: AsyncConnection) -> EstadoAplicador:
    f = (await conn.execute(text("""
        SELECT valor, visto_en, now() - visto_en < make_interval(secs => :max) AS activo
          FROM puente.latido WHERE clave = 'aplicador_lleva'
    """), {"max": LATIDO_MAX_SEGUNDOS})).first()
    if f is None:
        return EstadoAplicador(activo=False, visto_en=None, valor=None, directa=settings.escritura_directa)
    return EstadoAplicador(activo=bool(f.activo), visto_en=f.visto_en.isoformat(), valor=f.valor,
                           directa=settings.escritura_directa)
