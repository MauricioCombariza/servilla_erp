"""Arrastre calculado en el ERP: estado histórico, sector, ruta y devoluciones de una orden (corte del SCO, fase 3).

Mismas reglas y mismo orden que arr_erp.prg (actualizacion_programa/legacy_puente). Solo calcula: no escribe en
la base. Mientras el SCO siga siendo el maestro lo usa únicamente scripts/comparar_arrastre.py.

La historia de cada guía son dos guías anteriores del mismo cliente, documento y nombre:
- modo "sco": la primera de cada uno de dos períodos FIJOS, como hoy (PERIODOS_FIJOS), en legacy. Sirve para
  probar que las reglas quedaron bien pasadas.
- modo "meses": la última guía de cada uno de los dos meses más recientes en que recibió, anteriores al mes
  de la orden. Es el que se usará desde el corte (decidido el 2026-12-22). Sale de operacion.guias, que tiene
  también las guías del ERP, buscando por la clave ciega (cifrado_s6.clave_arrastre).

FoxPro compara con `exact off`: `a = b` es verdadero si `a` empieza por `b`. Los textos llegan del replicador sin
espacios a los lados, así que aquí se vuelven a rellenar donde el ancho importa.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.services import cifrado_s6

Modo = Literal["sco", "meses"]
Llave = tuple[str, str, str]  # no_entidad, identdes, nombred

CODIGOS_DEV = (" 1", " 2", " 5", "17", "21", "22")
_TABLA = re.compile(r"^guia[0-9]{4}$")

# Modo "sco": los tramos del antepenúltimo y del penúltimo período, (tabla, primer mes, mes siguiente al último), en
# el orden en que están en el archivo del SCO: `seek` toma la primera guía de la persona.
# 8853: guia8863 (sep-dic de 2025, con nov-dic adelante) y guia8873 (ene-abr de 2026), copias de guia8853 llenadas
# el 2026-06-03. Contado en el SCO el 2026-12-22; si los vuelven a llenar, hay que cambiar esto.
# 8851: gen_6171.prg (abril y mayo de 2023, que no están en la nube: no encuentra nada).
# 2601: los dos períodos anteriores de `serial`.
Tramo = tuple[str, date | None, date | None]
PERIODOS_FIJOS: dict[str, tuple[tuple[Tramo, ...], tuple[Tramo, ...]]] = {
    "8853": ((("guia8853", date(2025, 11, 1), date(2026, 1, 1)), ("guia8853", date(2025, 9, 1), date(2025, 11, 1))),
             (("guia8853", date(2026, 1, 1), date(2026, 5, 1)),)),
    "8851": ((("guia8851", date(2023, 4, 1), date(2023, 5, 1)),), (("guia8851", date(2023, 5, 1), date(2023, 6, 1)),)),
    "2601": ((("guia2511", None, None),), (("guia2512", None, None),)),
}


class MacroDesconocida(ValueError):
    """tab_est trae una instrucción que no se sabe traducir: no se adivina ni se ejecuta."""


class SinClaves(RuntimeError):
    """Hay guías sin clave_arrastre: su historia no se vería y faltarían devoluciones."""


# ── Datos ────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Anterior:
    """Lo que se mira de una guía anterior. Vacía = no hay (EOF en FoxPro)."""
    f_emi: date | None = None
    retorno: str = ""
    cod_mot: str = ""
    ret_esc: str = ""
    cod_esc: str = ""
    dirdes1: str = ""
    dir_ori: str = ""
    cod_sec: str = ""


NADA = Anterior()


@dataclass
class Guia:
    secuencia: str
    no_entidad: str
    identdes: str
    nombred: str
    dirdes1: str
    dir_ori: str
    ciudad1: str
    cod_sec: str
    dir_num: str = ""  # la que calcula el ERP (ingreso_arrastre.dir_num)
    ruta: str = ""
    retorno: str = "i"
    ret_esc: str = "i"
    entidad: str = ""
    mot_esp: str = ""
    dirdes2: str = ""
    barrd2: str = ""
    dpto2: str = ""
    est_his: str = ""
    # Qué reglas la cambiaron: ESP, COR, AJU, HIS (tab_est) y DEV (*DEV_n)
    marcas: list[str] = field(default_factory=list)

    @property
    def llave(self) -> Llave:
        return self.no_entidad, self.identdes, self.nombred


@dataclass(frozen=True)
class Correccion:
    a_dirdes1: str
    dirdes2: str
    cod_sec: str


@dataclass(frozen=True)
class Reglas:
    """Tablas del SCO que usa el arrastre."""
    especiales: Sequence[tuple[str, str]] = ()  # dir_esp: (dirección, sector), en orden
    correcciones: Mapping[Llave, Correccion] = field(default_factory=dict)  # vacío si la orden no las usa
    # tab_est: llave_historia → (instrucción, tipo). Con el tipo vacío la fila no hace nada
    por_historia: Mapping[str, tuple[str, str]] = field(default_factory=dict)
    con_arrastre: frozenset[str] = frozenset()  # sectores con def_sect.arrastre
    rutas: Mapping[tuple[str, str], Sequence[tuple[str, str]]] | None = None  # None: no está bas_eje
    devoluciones: bool = True  # False: calcula el sector sin poner ninguna devolución (`proponer`)


# ── FoxPro ───────────────────────────────────────────────────────────────────────

def igual(a: str, b: str) -> bool:
    """`a = b` con exact off."""
    return a.startswith(b)


def _codigo(v: str) -> str:
    """Motivo de dos letras: ' 1' llega del replicador como '1'."""
    return v[:2].rjust(2)


def tramo(actual: str, a: Anterior) -> str:
    """9 letras de est_his: mes, retorno, motivo, retorno y motivo del escaneo, y si la dirección es la misma."""
    if actual == a.dirdes1:
        dir_igual = "="
    else:
        dir_igual = "#" if a.dirdes1 else " "
    return (f"{a.f_emi:%m}" if a.f_emi else "  ") + a.retorno[:1].ljust(1) + _codigo(a.cod_mot) \
        + a.ret_esc[:1].ljust(1) + _codigo(a.cod_esc) + dir_igual


def tres_palabras(direccion: str) -> str:
    """subs(dir,1,at(" ",dir,3)): hasta el tercer espacio, con el espacio."""
    d = direccion.ljust(65)
    pos = -1
    for _ in range(3):
        pos = d.find(" ", pos + 1)
        if pos < 0:
            return ""
    return d[:pos + 1]


def llave_historia(est_his: str) -> str:
    """El índice de tab_est, subs(est_his,3,7)+subs(est_his,12,7): los estados de las dos guías, sin los meses."""
    e = est_his.ljust(18)
    return e[2:9] + e[11:18]


_ASIGNA = r"""(?:a\.)?(cod_sec|barrd2|entidad|dpto2|mot_esp|ruta)\s+with\s+(wtipo\b|"[^"]*"|'[^']*'|\[[^\]]*\])"""
_MACRO = re.compile(rf"^\s*repl(?:a|ac|ace)?\s+{_ASIGNA}(?:\s*,\s*{_ASIGNA})*(?:\s+next\s+1)?\s*$", re.I)


def leer_macro(instruccion: str, tipo: str = "") -> dict[str, str]:
    """`repl a.cod_Sec with wtipo next 1` → {'cod_sec': tipo}. También un texto entre comillas; lo demás se rechaza."""
    if not _MACRO.match(instruccion):
        raise MacroDesconocida(f"tab_est: instrucción que no se sabe traducir: {instruccion!r}")
    return {campo.lower(): tipo if valor.lower() == "wtipo" else valor[1:-1]
            for campo, valor in re.findall(_ASIGNA, instruccion, re.I)}


# ── Reglas ───────────────────────────────────────────────────────────────────────

def ruta_de(rutas: Mapping[tuple[str, str], Sequence[tuple[str, str]]], ciudad: str, sector: str,
            direccion: str) -> str:
    """bas_eje: ciudad, 6 letras del sector y principio de la dirección. Si no está, queda vacía."""
    prefijo = tres_palabras(direccion)
    for eje, ruta in rutas.get((ciudad, sector[:6].rstrip()), ()):
        if eje.ljust(65).startswith(prefijo):
            return ruta
    return ""


def _poner_ruta(g: Guia, r: Reglas, direccion: str) -> None:
    if r.rutas is not None:
        g.ruta = ruta_de(r.rutas, g.ciudad1, g.cod_sec, direccion)


def _local(g: Guia) -> bool:
    return igual(g.ciudad1, "BOGOT") or igual(g.ciudad1, "SOACHA") or g.retorno == "i"


def _ajustar(g: Guia, a: Anterior, r: Reglas) -> bool:
    """Misma dirección con otro sector en la guía anterior: toma aquel sector."""
    if g.cod_sec == a.cod_sec or igual(g.cod_sec, "*"):
        return False
    if a.cod_sec.startswith("*") and not r.devoluciones:
        return False
    misma = g.dir_ori == a.dir_ori if g.dir_ori else g.dirdes1 == a.dirdes1
    if not misma or igual(a.cod_sec, "_VIP") or igual(a.cod_sec, "_EXCLUIR"):
        return False
    g.cod_sec = a.cod_sec
    g.marcas.append("AJU")
    return True


def _trabajo(g: Guia, viejo: Anterior, reciente: Anterior, r: Reglas) -> None:
    """PROCEDURE TRABAJO: b = `viejo` (antepenúltimo), c = `reciente` (penúltimo)."""
    g.est_his = tramo(g.dirdes1, viejo) + tramo(g.dirdes1, reciente)
    if g.cod_sec.startswith(("_EXCLUIR", "_VIP", "*DEV_INI")):
        return

    arriba = g.dirdes1.upper()
    for direccion, sector in r.especiales:
        if len(direccion) > 8 and direccion.upper() in arriba:
            g.barrd2, g.cod_sec, g.entidad = g.cod_sec, sector, "*VIP"
            g.marcas.append("ESP")
            return
    if igual(g.mot_esp, "VI"):
        g.entidad = "*VIP"

    if r.correcciones and _local(g):
        c = r.correcciones.get((g.no_entidad[:20].rstrip(), g.identdes, g.nombred[:15].rstrip()))
        if c is not None and g.dirdes1 == c.a_dirdes1:
            g.dirdes2, g.cod_sec = c.dirdes2, c.cod_sec
            _poner_ruta(g, r, g.dirdes2)
            g.marcas.append("COR")
            return

    if g.retorno == "i" and not g.dpto2:
        instruccion, tipo = r.por_historia.get(llave_historia(g.est_his), ("", ""))
        if tipo and (r.devoluciones or not tipo.startswith("*")):
            if instruccion:
                for campo, valor in leer_macro(instruccion, tipo).items():
                    setattr(g, campo, valor.rstrip())
            g.marcas.append("HIS")

    if g.cod_sec in r.con_arrastre and _local(g):
        ajustada = _ajustar(g, reciente, r)
        _poner_ruta(g, r, g.dirdes1)
        if not ajustada:
            _ajustar(g, viejo, r)
            _poner_ruta(g, r, g.dirdes1)


def _devolver(g: Guia) -> None:
    """PROCEDURE REGLAS: la misma devolución las dos veces y sin E50."""
    if not (g.retorno == "i" or (g.ret_esc == "i" and g.retorno == "l")):
        return
    if igual(g.cod_sec, "*") or "E50" in g.est_his:
        return
    for cod in CODIGOS_DEV:
        if "D" + cod in g.est_his[2:8] and "D" + cod in g.est_his[11:17]:
            g.cod_sec = "*DEV_" + cod
            g.marcas.append("DEV")
            return


def aplicar(guia: Guia, viejo: Anterior, reciente: Anterior, reglas: Reglas) -> Guia:
    """La guía como queda después del arrastre. No cambia la que recibe."""
    g = replace(guia, dir_num="", marcas=[])
    _trabajo(g, viejo, reciente, reglas)
    if not igual(g.cod_sec, "*"):
        g.dir_num = guia.dir_num
    if reglas.devoluciones:
        _devolver(g)
    return g


def recien_ingresada(g: Guia, destino: str, reglas: Reglas) -> Guia:
    """La guía como la dejaba ord_erp.prg antes del arrastre: con ruta y direcciones especiales."""
    g = replace(g)
    _poner_ruta(g, reglas, g.dirdes1)
    if any(len(d) > 8 and d.upper() in g.dirdes1.upper() for d, _ in reglas.especiales):
        g.mot_esp = "SP"
        if destino == "bcs":
            g.cod_sec, g.entidad = "_VIP", "*VIP"
    return g


def proponer(guia: Guia, viejo: Anterior, reciente: Anterior, reglas: Reglas) -> tuple[Guia, str]:
    """(la guía sin devolución, la devolución que sugiere la historia o vacío). Desde el corte, la decide una persona."""
    con = aplicar(guia, viejo, reciente, reglas)
    if not con.cod_sec.startswith("*") or guia.cod_sec.startswith("*"):
        return con, ""
    sin = aplicar(guia, viejo, reciente, replace(reglas, devoluciones=False))
    if sin.cod_sec.startswith("*"):  # una corrección guardada también puede traerla
        sin.cod_sec, sin.dir_num = guia.cod_sec, guia.dir_num
    return sin, con.cod_sec


def orden_completa(guias: Iterable[Guia], historia: Mapping[Llave, tuple[Anterior, Anterior]],
                   reglas: Reglas) -> list[Guia]:
    return [aplicar(g, *historia.get(g.llave, (NADA, NADA)), reglas) for g in guias]


# ── Lectura ──────────────────────────────────────────────────────────────────────

Conexion = AsyncConnection | AsyncSession

_CAMPOS = ", ".join(f"coalesce(h.{c}, '') AS {c}" for c in (
    "retorno", "cod_mot", "ret_esc", "cod_esc", "dirdes1", "dir_ori", "cod_sec"))


def _sql_llaves() -> str:
    """Las llaves de la orden, una sola vez cada una. Van como parámetros: nunca quedan en el SQL."""
    return """k AS MATERIALIZED (SELECT DISTINCT e, i, n FROM unnest(CAST(:e AS text[]), CAST(:i AS text[]),
                                                      CAST(:n AS text[])) AS x(e, i, n))"""


_UNE = "coalesce(h.no_entidad, '') = k.e AND coalesce(h.identdes, '') = k.i AND coalesce(h.nombred, '') = k.n"


def _llaves(guias: Sequence[Guia]) -> dict[str, list[str]]:
    unicas = sorted({g.llave for g in guias})
    return {"e": [x[0] for x in unicas], "i": [x[1] for x in unicas], "n": [x[2] for x in unicas]}


def _anterior(f: Any) -> Anterior:
    return Anterior(f.f_emi, f.retorno, f.cod_mot, f.ret_esc, f.cod_esc, f.dirdes1, f.dir_ori, f.cod_sec)


async def existe(c: Conexion, tabla: str) -> bool:
    return bool(await c.scalar(text("SELECT to_regclass(:t) IS NOT NULL"), {"t": f"legacy.{tabla}"}))


async def _primeras(c: Conexion, guias: Sequence[Guia], tramo_fijo: Tramo) -> dict[Llave, Anterior]:
    tabla, desde, hasta = tramo_fijo
    if not _TABLA.match(tabla):
        raise ValueError(f"tabla no válida: {tabla!r}")
    if not await existe(c, tabla):
        raise LookupError(f"falta legacy.{tabla}")
    # seek: la primera fila vigente de la llave
    filas = await c.execute(text(f"""
        WITH {_sql_llaves()}
        SELECT DISTINCT ON (k.e, k.i, k.n) k.e, k.i, k.n, h.f_emi, {_CAMPOS}
          FROM k JOIN legacy.{tabla} h ON {_UNE}
         WHERE NOT h._borrado
           AND (CAST(:desde AS date) IS NULL OR (h.f_emi >= :desde AND h.f_emi < :hasta))
         ORDER BY k.e, k.i, k.n, h._recno
    """), {**_llaves(guias), "desde": desde, "hasta": hasta})
    return {(f.e, f.i, f.n): _anterior(f) for f in filas}


async def _historia_sco(c: Conexion, guias: Sequence[Guia], periodos) -> dict[Llave, tuple[Anterior, Anterior]]:
    viejo, reciente = {}, {}
    for encontradas, tramos in zip((viejo, reciente), periodos):
        for t in tramos:
            for k, a in (await _primeras(c, guias, t)).items():
                encontradas.setdefault(k, a)
    return {k: (viejo.get(k, NADA), reciente.get(k, NADA)) for k in viejo.keys() | reciente.keys()}


async def _historia_meses(c: Conexion, guias: Sequence[Guia], f_emi: date,
                          llaves: cifrado_s6.Llaves) -> dict[Llave, tuple[Anterior, Anterior]]:
    if await c.scalar(text("SELECT EXISTS (SELECT 1 FROM operacion.guias WHERE clave_arrastre IS NULL)")):
        raise SinClaves("Hay guías sin la clave del arrastre: falta correr scripts/llenar_clave_arrastre.py")
    por_clave = {cifrado_s6.clave_arrastre(llaves, *k): k for k in {g.llave for g in guias}}
    # Se escogen las dos guías por persona y solo esas se descifran. LATERAL: una búsqueda en el índice por persona.
    # En un empate va primero la del ERP y después el orden del legado
    filas = await c.execute(text("""
        SELECT k.clave, u.puesto, g.f_emi, coalesce(g.retorno, '') AS retorno, coalesce(g.cod_mot, '') AS cod_mot,
               coalesce(g.ret_esc, '') AS ret_esc, coalesce(g.cod_esc, '') AS cod_esc, coalesce(g.cod_sec, '') AS cod_sec,
               coalesce(pgp_sym_decrypt(g.dirdes1_c, :llave), '') AS dirdes1,
               coalesce(pgp_sym_decrypt(g.dir_ori_c, :llave), '') AS dir_ori
          FROM unnest(CAST(:claves AS bytea[])) AS k(clave)
          CROSS JOIN LATERAL (
               SELECT id, row_number() OVER (ORDER BY mes DESC) AS puesto FROM (
                   SELECT DISTINCT ON (date_trunc('month', h.f_emi)) h.id, date_trunc('month', h.f_emi) AS mes
                     FROM operacion.guias h
                    WHERE h.clave_arrastre = k.clave AND h.f_emi < :mes AND h.llave_version = :version
                    ORDER BY date_trunc('month', h.f_emi) DESC, h.f_emi DESC, h.origen = 'erp' DESC,
                             h.recno_legacy DESC, h.tabla_legacy DESC, h.id DESC) x
                ORDER BY mes DESC LIMIT 2) u
          JOIN operacion.guias g ON g.id = u.id
    """), {"claves": list(por_clave), "mes": f_emi.replace(day=1), "llave": llaves.cifrado, "version": llaves.version})
    salida: dict[Llave, tuple[Anterior, Anterior]] = {}
    for f in filas:
        k = por_clave[bytes(f.clave)]
        viejo, reciente = salida.get(k, (NADA, NADA))
        salida[k] = (viejo, _anterior(f)) if f.puesto == 1 else (_anterior(f), reciente)
    return salida


async def historia(c: Conexion, guias: Sequence[Guia], *, modo: Modo, historico: str, f_emi: date,
                   llaves: cifrado_s6.Llaves | None = None) -> dict[Llave, tuple[Anterior, Anterior]]:
    """(vieja, reciente) por llave: una consulta por período, no una por guía. `llaves`: solo en modo "meses"."""
    if modo == "meses":
        if llaves is None:
            raise cifrado_s6.SinLlaves("la historia por meses necesita las llaves S6")
        return await _historia_meses(c, guias, f_emi, llaves)
    if historico not in PERIODOS_FIJOS:
        raise LookupError(f"no se sabe con qué períodos compara el SCO el histórico {historico}")
    return await _historia_sco(c, guias, PERIODOS_FIJOS[historico])


async def _filas(c: Conexion, tabla: str) -> list[dict[str, Any]] | None:
    if not re.fullmatch(r"[a-z_]+", tabla):
        raise ValueError(f"tabla no válida: {tabla!r}")
    if not await existe(c, tabla):
        return None
    return list(await c.scalars(text(f"SELECT to_jsonb(x) FROM legacy.{tabla} x WHERE NOT _borrado ORDER BY _recno")))


def _t(f: Mapping[str, Any], campo: str) -> str:
    v = f.get(campo)
    return "" if v is None else str(v).rstrip()


async def _correcciones(c: Conexion, guias: Sequence[Guia]) -> dict[Llave, Correccion]:
    """lote_apl con retorno 'c'. Solo para órdenes con t_dir_cor = 'T'."""
    ll = {(g.no_entidad[:20].rstrip(), g.identdes, g.nombred[:15].rstrip()) for g in guias}
    unicas = sorted(ll)
    filas = await c.execute(text(f"""
        WITH {_sql_llaves()}
        SELECT DISTINCT ON (k.e, k.i, k.n) k.e, k.i, k.n, coalesce(h.a_dirdes1, '') AS a_dirdes1,
               coalesce(h.dirdes2, '') AS dirdes2, coalesce(h.cod_sec, '') AS cod_sec
          FROM k JOIN legacy.lote_apl h ON rtrim(left(coalesce(h.no_entidad, ''), 20)) = k.e
               AND coalesce(h.identdes, '') = k.i AND rtrim(left(coalesce(h.nombred, ''), 15)) = k.n
         WHERE NOT h._borrado AND h.retorno = 'c' ORDER BY k.e, k.i, k.n, h._recno
    """), {"e": [x[0] for x in unicas], "i": [x[1] for x in unicas], "n": [x[2] for x in unicas]})
    return {(f.e, f.i, f.n): Correccion(f.a_dirdes1, f.dirdes2, f.cod_sec) for f in filas}


async def cargar_rutas(c: Conexion) -> dict[tuple[str, str], list[tuple[str, str]]] | None:
    """bas_eje para `ruta_de`. None si todavía no ha llegado del SCO."""
    ejes = await _filas(c, "bas_eje")
    if ejes is None:
        return None
    rutas: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for f in sorted(ejes, key=lambda f: _t(f, "eje")):  # el índice va por eje; empate, por registro
        rutas.setdefault((_t(f, "ciudad1"), _t(f, "cod_sec")[:6].rstrip()), []).append((_t(f, "eje"), _t(f, "ruta")))
    return rutas


async def cargar_reglas(c: Conexion, guias: Sequence[Guia], *, corregir: bool) -> tuple[Reglas, list[str]]:
    """Las tablas y lo que falta. Con algo en la lista, el resultado NO es el del arrastre completo."""
    faltan: list[str] = []
    esp = await _filas(c, "dir_esp")
    if esp is None:
        faltan.append("dir_esp: sin direcciones especiales")
    sectores = await _filas(c, "def_sect")
    if sectores is None or (sectores and "arrastre" not in sectores[0]):
        faltan.append("def_sect: sin ajustes de sector ni su ruta")
        sectores = []
    estados = await _filas(c, "tab_est")
    if estados is None or (estados and "est_his" not in estados[0]):
        columnas = sorted(k for k in estados[0] if not k.startswith("_")) if estados else "no está"
        faltan.append(f"tab_est: sin devoluciones por historia (columnas: {columnas})")
        estados = []
    rutas = await cargar_rutas(c)
    if rutas is None:
        faltan.append("bas_eje: la ruta no se compara")
    por_historia: dict[str, tuple[str, str]] = {}
    dudosas = 0
    for f in estados:
        est_his, tipo = _t(f, "est_his"), _t(f, "tipo")
        if len(est_his) <= 9:
            # Una sola guía: el replicador quita los espacios y no se sabe si es la vieja o la reciente.
            # Hoy ninguna de estas trae tipo (2026-12-22), así que no hacen nada
            dudosas += bool(tipo)
            continue
        # seek: la primera fila de la llave, tenga tipo o no
        por_historia.setdefault(llave_historia(est_his), (_t(f, "codigo1").strip(), tipo))
    if dudosas:
        faltan.append(f"tab_est: {dudosas} estados con una sola guía y con tipo, que no se aplican")
    # En def_sect vale la primera fila del sector
    primero: dict[str, bool] = {}
    for f in sectores:
        primero.setdefault(_t(f, "cod_sec"), f.get("arrastre") is True)
    return Reglas(especiales=[(_t(f, "dirdes1").strip(), _t(f, "cod_sec")) for f in esp or ()],
                  correcciones=await _correcciones(c, guias) if corregir else {},
                  por_historia=por_historia, con_arrastre=frozenset(s for s, v in primero.items() if v),
                  rutas=rutas), faltan
