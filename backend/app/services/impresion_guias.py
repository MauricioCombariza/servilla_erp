"""Guías impresas de una orden: la prueba de entrega (8 por hoja) y la guía chica (21 por hoja).

Reemplaza grupos.prg + pila_pro.prg + prueba_2020 / guia_chica_2023 del SCO y sus etiquetas .lbx
(docs/modulos/04 del repositorio del legado). Las medidas son las de prueba_2020.LBX, guia_chica2.LBX y
guia_chica16.LBX, en pulgadas sobre hoja carta.

Lee legacy.guiaNNNN, la copia del SCO: secuencia, dpto2, dirdes2 y otros campos que se imprimen no están en
operacion.guias. Las órdenes ingresadas directo en el ERP se arman con operacion.guias e ingreso_guias.
Trae datos personales: quien llama registra la consulta en audit.accesos (S4).

Se imprime después de `arrastre`, que corrige dirección y sector. Si la orden se pidió por sector, aquí se
ordena y se numera con el sector definitivo: la secuencia del SCO es de antes de arrastre.
"""
from __future__ import annotations

import io
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from textwrap import wrap
from typing import Any, Literal

from reportlab.graphics.barcode.code128 import Code128
from reportlab.graphics.barcode.common import I2of5
from reportlab.lib.units import inch
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.services import cifrado_s6
from app.services.ingreso_preparar import OrdenGuias, clave_sector

Formato = Literal["prueba", "chica"]
RECURSO = "impresion_guias"
PAQUETE = 6000  # como grupos.prg: 750 hojas de pruebas o 286 de guías chicas
_MESES = ("Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic")
_MESES_LARGOS = ("ENERO", "FEBRERO", "MARZO", "ABRIL", "MAYO", "JUNIO", "JULIO", "AGOSTO", "SEPTIEMBRE", "OCTUBRE",
                 "NOVIEMBRE", "DICIEMBRE")
_TABLA = re.compile(r"^guia\d{4}$")
ALIADAS = {"PRINDEL", "LECTA"}  # Banco: solo se les manda la base, sus guías no se imprimen aquí


# ── Datos ────────────────────────────────────────────────────────────────────────

class SoloAliadas(Exception):
    """La orden no tiene ninguna guía para imprimir."""


@dataclass(frozen=True)
class Impresion:
    orden: int
    periodo: str  # 2601, 8853, 8851
    guias: list[dict[str, Any]] = field(repr=False)
    encabezado: dict[str, Any]
    empresa: dict[str, Any]
    sectores: dict[str, dict[str, Any]] = field(repr=False)
    postales: dict[tuple[str, str], str] = field(default_factory=dict, repr=False)
    aliadas: int = 0  # guías que no se imprimen: van por PRINDEL o LECTA
    ordenar_por: OrdenGuias = "archivo"
    pendiente: str | None = None  # por qué todavía no se puede imprimir
    por_revisar: int = 0  # devoluciones sin decidir de una orden directa
    directa: bool = False  # ingresada en el ERP: el arrastre se calculó al crearla

    @property
    def formatos(self) -> list[Formato]:
        """Pronticourrier manda su prueba de entrega ya impresa: solo lleva la guía chica."""
        return ["chica"] if t(self.guias[0], "no_entidad").upper().startswith("PRONTI") else ["prueba", "chica"]

    @property
    def sin_sector(self) -> int:
        """De una orden directa. Las del SCO se corrigen allá."""
        return sum(not t(g, "cod_sec") for g in self.guias) if self.directa else 0

    @property
    def sin_arrastre(self) -> int:
        """Las que arrastre.prg todavía tomaría: sin números en dir_num, sin E50 y que no sean *DEV."""
        if self.directa:
            return 0
        return sum(not re.search(r"\d", t(g, "dir_num")) and "E50" not in t(g, "est_his")
                   and not t(g, "cod_sec").startswith("*") for g in self.guias)


def t(fila: Mapping[str, Any], campo: str) -> str:
    return str(fila.get(campo) or "").strip()


def _proper(texto: str) -> str:
    """PROPER() de FoxPro: 'KRA 1A' → 'Kra 1a' (title() dejaría '1A')."""
    return " ".join(p.capitalize() for p in texto.split())


def es_aliada(guia: Mapping[str, Any]) -> bool:
    return t(guia, "courrier").upper() in ALIADAS


def _numero(texto: str) -> int:
    m = re.match(r"\s*(\d+)", texto)
    return int(m[1]) if m else 0


def numerar_por_sector(guias: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Por sector y, dentro de cada uno, como venían. El número impreso es el puesto en ese orden."""
    orden = sorted(guias, key=lambda g: (t(g, "ent_aux"), clave_sector(t(g, "cod_sec"))))
    return [{**g, "secuencia": str(n)} for n, g in enumerate(orden, start=1)]


async def _pedido(c: AsyncConnection, orden: int, tablas: Sequence[str]) -> tuple[OrdenGuias, str | None]:
    """Cómo se pidió ordenar y, si es por sector, qué falta para que el sector sea el definitivo.

    La copia del SCO está al día si se leyó después de recibir el resultado del arrastre. A los 30 minutos no
    se espera más: pudo leerse justo antes de recibirlo y no volver a cambiar."""
    f = (await c.execute(text("""
        SELECT o.ordenar_por, a.id IS NOT NULL AS con_arrastre, a.linea,
               a.leido_en > now() - interval '30 minutes'
                 AND EXISTS (SELECT 1 FROM legacy._archivos x WHERE x.tabla = ANY(CAST(:t AS text[]))
                                AND (x.ultima_buena IS NULL OR x.ultima_buena < a.leido_en)) AS sin_copiar
          FROM operacion.ingreso_ordenes o
          LEFT JOIN LATERAL (SELECT s.id, r.linea, r.leido_en FROM puente.arrastre_salida s
                               LEFT JOIN puente.arrastre_resultado r ON r.id = s.id
                              WHERE s.ingreso_id = o.id ORDER BY s.id DESC LIMIT 1) a ON true
         WHERE o.orden = :n AND o.anulado_en IS NULL AND NOT o.rechazada AND NOT o.prueba
         ORDER BY o.id DESC LIMIT 1
    """), {"n": orden, "t": list(tablas)})).first()
    if f is None or f.ordenar_por != "sector":
        return "archivo", None
    if f.con_arrastre and f.linea is None:
        return "sector", "El arrastre de esta orden no ha terminado: todavía puede cambiar sectores"
    if f.sin_copiar:
        return "sector", "El arrastre ya terminó, pero los sectores corregidos todavía no llegan del SCO"
    return "sector", None


@dataclass(frozen=True)
class _Directa:
    periodo: str
    encabezado: dict[str, Any]
    guias: list[dict[str, Any]] = field(repr=False)
    por_revisar: int


async def _directa(c: AsyncConnection, orden: int) -> _Directa | None:
    """La orden que se ingresó sin pasar por el SCO, con los mismos nombres de campo de guiaNNNN y ordenes."""
    o = (await c.execute(text("""
        SELECT id, historico, destino, servicio, nro_guia, llego_en, f_radica, f_vence, configuracion
          FROM operacion.ingreso_ordenes WHERE orden = :n AND directa AND anulado_en IS NULL
    """), {"n": orden})).first()
    if o is None:
        return None
    llaves = cifrado_s6.cargar()
    filas = (await c.execute(text(f"""
        SELECT g.secuencia::text AS secuencia, g.serial, g.orden, g.no_entidad, g.entidad, g.empresa, g.oficina,
               g.comentario, g.barrd1, g.ciudad1, g.dpto1, g.cod_sec, g.ruta, g.est_his, g.dir_num, g.valor,
               g.datos_cliente->>'courrier' AS courrier, i.mot_esp, i.barrd2,
               {', '.join(f'pgp_sym_decrypt(g.{x}_c, :llave) AS {x}' for x in cifrado_s6.CIFRADAS)},
               pgp_sym_decrypt(i.dirdes2_c, :llave) AS dirdes2, pgp_sym_decrypt(i.celular_c, :llave) AS teled2,
               i.propuesta IS NOT NULL AND i.devolver IS NULL AS por_revisar
          FROM operacion.ingreso_guias i JOIN operacion.guias g ON g.serial = i.serial
         WHERE i.ingreso_id = :i ORDER BY i.secuencia
    """), {"i": o.id, "llave": llaves.cifrado})).mappings().all()
    # Banco: la etiqueta no lleva número de guía del cliente. Los demás, el de la orden si no trae otro
    comun = {"n_servicio": o.servicio.upper(), "nro_guia": "" if o.destino == "bcs" else str(o.nro_guia or orden)}
    encabezado = {**(o.configuracion or {}), "f_llego": o.llego_en.date().isoformat(), "h_llego": f"{o.llego_en:%H:%M}",
                  "f_radica": o.f_radica.isoformat(), "f_ven": o.f_vence.isoformat()}
    return _Directa(o.historico, encabezado, [{**dict(f), **comun} for f in filas], sum(f["por_revisar"] for f in filas))


async def leer(c: AsyncConnection, orden: int) -> Impresion | None:
    """None si la orden no existe o no ha llegado del SCO. to_jsonb: las tablas del legado no tienen todas los
    mismos campos."""
    directa = await _directa(c, orden)
    tablas = [] if directa else [x for x in await c.scalars(text("""
        SELECT DISTINCT tabla_legacy FROM operacion.guias
         WHERE tabla_legacy IS NOT NULL AND (substring(btrim(orden) from '^-?[0-9]+')::bigint) = :n"""), {"n": orden}) if _TABLA.match(x)]
    if not tablas and not directa:
        return None
    guias: list[dict[str, Any]] = directa.guias if directa else []
    for tabla in sorted(tablas):  # el nombre ya pasó por _TABLA
        guias += await c.scalars(text(f"""
            SELECT to_jsonb(l) || CASE WHEN g.origen = 'erp'
                       THEN jsonb_build_object('cod_sec', g.cod_sec, 'ruta', g.ruta) ELSE '{{}}'::jsonb END
              FROM operacion.guias g JOIN legacy.{tabla} l ON l._recno = g.recno_legacy
             WHERE (substring(btrim(g.orden) from '^-?[0-9]+')::bigint) = :n AND g.tabla_legacy = :t
               AND NOT l._borrado"""), {"n": orden, "t": tabla})
    if not guias:
        return None
    total = len(guias)
    guias = [g for g in guias if not es_aliada(g)]
    if not guias:
        raise SoloAliadas(f"Las {total} guías de la orden {orden} son de PRINDEL o LECTA: no se imprimen aquí")
    # grupos.prg: por ent_aux (los VIP aparte) y secuencia
    guias.sort(key=lambda g: (t(g, "ent_aux"), _numero(t(g, "secuencia")), t(g, "serial")))
    ordenar_por, pendiente = await _pedido(c, orden, tablas)
    if ordenar_por == "sector":
        guias = numerar_por_sector(guias)
    if directa and directa.por_revisar:
        pendiente = f"Faltan {directa.por_revisar} devoluciones por revisar en esta orden"
    encabezado = directa.encabezado if directa else await c.scalar(text("""SELECT to_jsonb(o) FROM legacy.ordenes o
        WHERE nro_orden = :n AND NOT _borrado ORDER BY _recno LIMIT 1"""), {"n": orden}) or {}
    entidad = t(guias[0], "no_entidad")
    empresa = await c.scalar(text("""SELECT to_jsonb(e) FROM legacy.empresas e
        WHERE NOT _borrado AND btrim(coalesce(to_jsonb(e)->>'no_entidad', to_jsonb(e)->>'entidad')) = :e
        ORDER BY _recno LIMIT 1"""), {"e": entidad}) or {}
    # sec_uni trae sectores repetidos: vale el primero, como en el SCO
    sectores = {t(s, "cod_sec"): s for s in await c.scalars(text("""
        SELECT DISTINCT ON (btrim(cod_sec)) to_jsonb(s) FROM legacy.sec_uni s
         WHERE NOT _borrado AND btrim(cod_sec) <> '' ORDER BY btrim(cod_sec), _recno"""))}
    return Impresion(orden, directa.periodo if directa else min(tablas)[4:], guias, encabezado, empresa, sectores, await _postales(c),
                     total - len(guias), ordenar_por, pendiente, directa.por_revisar if directa else 0,
                     directa is not None)


async def _postales(c: AsyncConnection) -> dict[tuple[str, str], str]:
    """Código postal por ciudad y sector (cod_pos). Vacío si el replicador todavía no trae la tabla."""
    if not await c.scalar(text("SELECT to_regclass('legacy.cod_pos')")):
        return {}
    postales: dict[tuple[str, str], str] = {}
    for f in (await c.execute(text("""SELECT ciudad1, cod_sec, btrim(zona) AS zona FROM legacy.cod_pos
             WHERE NOT _borrado ORDER BY ciudad1 COLLATE "C", cod_sec COLLATE "C", _recno"""))).mappings():
        postales.setdefault(_llave_postal(f["ciudad1"], f["cod_sec"]), f["zona"] or "")
    return postales


def _llave_postal(ciudad: str | None, sector: str | None) -> tuple[str, str]:
    """ciudad1+subs(cod_sec,1,6), como la relación de prueba_2020.prg."""
    return (ciudad or "")[:15].rstrip(), (sector or "")[:6].rstrip()


# ── Orden de impresión ───────────────────────────────────────────────────────────

def apilar(guias: Sequence[Any], por_hoja: int) -> list[Any]:
    """pila_pro.prg: al cortar la resma, cada montón queda seguido. La posición p de la hoja s lleva la guía
    s + p * hojas. Las que no llenan una hoja van al final, en su orden."""
    hojas = len(guias) // por_hoja
    completas = hojas * por_hoja
    return [guias[s + p * hojas] for s in range(hojas) for p in range(por_hoja)] + list(guias[completas:])


# ── Diseño ───────────────────────────────────────────────────────────────────────

def _fecha(v: Any) -> date | None:
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def _dma(d: date | None) -> str:
    return f"{d.day} {_MESES[d.month - 1]} {d:%y}" if d else ""


@dataclass(frozen=True)
class _Guia:
    """Lo que ven las expresiones de la etiqueta: g (guía), o (orden), e (empresa), s (sector)."""
    g: Mapping[str, Any]
    o: Mapping[str, Any]
    e: Mapping[str, Any]
    s: Mapping[str, Any]
    periodo: str
    impresa: datetime
    zona: str = ""

    def __call__(self, campo: str) -> str:
        return t(self.g, campo)

    def dias(self) -> str:
        """wdia_imp(): 17 días desde la radicación, para marcar la visita."""
        d = _fecha(self.o.get("f_radica"))
        return "".join(f"-{d + timedelta(days=k):%d}" for k in range(17)) if d else ""

    def meses(self) -> str:
        """El campo `otros` se escribe a mano en la ficha de la orden; si está vacío, los meses de dias()."""
        d = _fecha(self.o.get("f_radica"))
        if t(self.o, "otros") or not d:
            return t(self.o, "otros")
        hasta = d + timedelta(days=16)
        if d.month == hasta.month:
            return _MESES_LARGOS[d.month - 1]
        return f"{_MESES[d.month - 1]} {_MESES[hasta.month - 1]}".upper()

    def valor(self, de: Mapping[str, Any]) -> str:
        """str(valor, 6, 2) de FoxPro: en 6 espacios, 1449.0 y 801.08."""
        try:
            valor = f"{float(de.get('valor') or 0):.2f}"
            return f"{int(float(self.o.get('pes_vol') or 0))}gr.${valor if len(valor) <= 6 else valor[:-1]}"
        except ValueError:
            return ""

    def llego(self) -> str:
        return f"{_dma(_fecha(self.o.get('f_llego')))} {t(self.o, 'h_llego')}".strip()

    def corregida(self) -> str:
        """Sale aunque no haya dirección corregida: barrd2 trae la caja y el ciclo ('/-CJ: C')."""
        n = "1" if self.periodo == "8853" else "2"
        return f"{_proper(self('dirdes2'))}/{_proper(self('ciudad' + n))}-{self('barrd' + n)}"

    def estados(self) -> str:
        """Los dos meses anteriores, en bloques como los imprime la etiqueta."""
        e = str(self.g.get("est_his") or "")
        return " ".join(e[i:i + n] for i, n in ((0, 2), (2, 3), (5, 4), (9, 2), (11, 3), (14, 4)))

    def postal(self) -> str:
        return f"C.P:{self.zona}" if self.zona else ""

    def ruta_dir(self) -> str:
        """wruta_.PRG: dir_num de 18 como costado/calle/carrera/placa."""
        d = self("dir_num")
        if len(d) != 18 or " " in d:
            return ""
        a, b = (d[2:5], d[5:8]), (d[9:12], d[12:15])
        x = a if d[1] == "1" else b
        y = a if d[1] == "3" else b
        return f"{d[1]}/{'.'.join(x)}/{'.'.join(y)}/{d[16:18]}"

    def alias(self) -> str:
        return t(self.s, "alias") if _numero(t(self.s, "alias")) else t(self.s, "sec_hom")

    def direccion(self) -> str:
        return " ".join((self("dirdes2") or self("dir_ori")).split())

    def sector(self) -> str:
        homologo = t(self.s, "sec_hom") if self("cod_sec").startswith("_") else ""
        return f"{homologo} {self('cod_sec')}{' **VIP**' if self('mot_esp').startswith('VI') else ''}".strip()


@dataclass(frozen=True)
class _Texto:
    """Un campo de la etiqueta. Si no cabe, se angosta hasta 70 % y después se corta."""
    x: float
    y: float
    ancho: float
    letra: float
    valor: Callable[[_Guia], str]
    fuente: str = "Helvetica"
    escala: float = 100  # Arial Narrow es Helvetica al 82 %
    subrayado: bool = False


_N, _C, _CN = "Helvetica-Bold", "Courier", "Courier-Bold"


def _corte(campo: str, desde: int, hasta: int) -> Callable[[_Guia], str]:
    return lambda g: g(campo)[desde:hasta].strip()


def _renglon(campo: str | Callable[[_Guia], str], n: int, ancho: int, renglones: int) -> Callable[[_Guia], str]:
    """El renglón n sin partir palabras. Si así no cabe, se parte donde caiga, como en la etiqueta del SCO, y
    el último lleva todo lo que falta (_linea lo angosta)."""
    def valor(g: _Guia) -> str:
        texto = " ".join((g(campo) if isinstance(campo, str) else campo(g)).split())
        filas = wrap(texto, ancho)
        if len(filas) > renglones:
            corte = ancho * (renglones - 1)
            filas = [*(texto[i:i + ancho] for i in range(0, corte, ancho)), texto[corte:]]
        return filas[n] if n < len(filas) else ""
    return valor


# guia_chica2.LBX
_CHICA = (
    _Texto(0.25, 0.56, 2.51, 10, lambda g: g("empresa"), escala=82),
    _Texto(0.26, 0.73, 1.35, 10, lambda g: f"{g('secuencia')} - {t(g.s, 'alias')}", _CN),
    _Texto(1.62, 0.70, 1.15, 11, lambda g: g("orden"), _CN),
    _Texto(0.26, 0.88, 0.52, 11, lambda g: g("dpto2"), _CN),
    _Texto(0.80, 0.85, 0.45, 13, lambda g: t(g.s, "sec_hom"), _CN),
    _Texto(1.28, 0.85, 1.48, 14, lambda g: g("cod_sec"), _C),
    _Texto(0.26, 1.04, 2.50, 8, lambda g: g("nombred"), _CN),
    _Texto(0.25, 1.17, 2.51, 8, _renglon("dirdes1", 0, 35, 2), _CN),
    _Texto(0.25, 1.28, 2.51, 8, _renglon("dirdes1", 1, 35, 2), _CN),
    _Texto(0.25, 1.40, 2.03, 8, lambda g: g("ciudad1"), _CN),
    _Texto(0.25, 1.60, 0.35, 8, lambda g: "area", _C),
    _Texto(0.64, 1.57, 0.20, 12, lambda g: t(g.s, "area"), _CN),
    _Texto(1.00, 1.80, 1.60, 9, lambda g: g("serial"), _CN),
)

# guia_chica16.LBX: seriales de más de 10 (Pronticourrier)
_CHICA16 = (
    _Texto(1.89, 0.46, 0.85, 8, lambda g: f"({g('serial')[12:16]})", _C),
    _Texto(0.29, 0.54, 1.30, 9, lambda g: g("serial"), _CN),
    _Texto(1.89, 0.57, 0.85, 10, lambda g: g("oficina"), _C),
    _Texto(1.89, 0.72, 0.88, 12, lambda g: f"#{g('secuencia')}", _CN),
    _Texto(1.89, 0.89, 0.88, 12, lambda g: t(g.s, "sec_hom"), _CN),
    _Texto(0.30, 1.01, 0.75, 11, lambda g: g("orden"), _CN),
    _Texto(1.08, 1.04, 0.55, 12, lambda g: g.alias(), _CN),
    _Texto(1.66, 1.04, 1.12, 14, lambda g: g("cod_sec"), _C),
    _Texto(0.23, 1.15, 0.62, 8, lambda g: g("dpto2"), _CN),
    _Texto(0.24, 1.25, 2.52, 8, lambda g: g("nombred"), _CN),
    _Texto(0.23, 1.35, 2.54, 10, _renglon(_Guia.direccion, 0, 25, 2), _CN),
    _Texto(0.23, 1.47, 2.54, 10, _renglon(_Guia.direccion, 1, 25, 2), _CN),
    _Texto(0.22, 1.59, 2.03, 8, lambda g: g("ciudad1"), _CN),
    _Texto(0.88, 1.69, 1.14, 8, lambda g: g("est_his"), escala=82),
    _Texto(2.11, 1.67, 0.64, 12, lambda g: g("ruta") if _numero(g("ruta")) else "", _N, 82),
    _Texto(0.38, 1.78, 0.25, 12, lambda g: t(g.s, "area"), _CN),
    _Texto(0.74, 1.80, 1.74, 10, lambda g: g.ruta_dir(), _N, 82),
)

# prueba_2020.LBX, sobre el papel preimpreso (medido en hojas escaneadas el 2026-12-16): a la izquierda de 0,82 va
# el desprendible y a la derecha de 3,37, las casillas de inmueble, puerta y fachada
_PRUEBA = (
    _Texto(0.10, 1.23, 0.71, 5, _corte("no_entidad", 0, 22)),
    _Texto(0.10, 1.33, 0.71, 5, lambda g: f"{t(g.e, 'nit')} {g('n_servicio')}"),
    _Texto(0.10, 1.44, 0.71, 5, lambda g: g.llego()),
    _Texto(0.10, 1.52, 0.71, 5, lambda g: t(g.e, "direccion")),
    _Texto(0.10, 1.62, 0.71, 5, lambda g: f"Rad.{g('orden')}-{g('nro_guia')}"),
    _Texto(0.39, 1.74, 0.42, 8, lambda g: g("secuencia")),
    _Texto(0.10, 1.89, 0.71, 7, lambda g: f"#{g('serial')}", _CN),
    _Texto(0.10, 2.02, 0.71, 5, _corte("nombred", 0, 20)),
    _Texto(0.10, 2.11, 0.71, 5, _corte("nombred", 20, 40)),
    _Texto(0.10, 2.21, 0.71, 7, _renglon("dirdes1", 0, 17, 3), _N, 82),
    _Texto(0.10, 2.31, 0.71, 7, _renglon("dirdes1", 1, 17, 3), _N, 82),
    _Texto(0.10, 2.41, 0.71, 7, _renglon("dirdes1", 2, 17, 3), _N, 82),
    _Texto(0.10, 2.54, 0.71, 5, lambda g: f"{g('ciudad1')} {g('dpto1')}"),
    _Texto(0.10, 2.65, 0.33, 5, lambda g: _dma(_fecha(g.o.get("f_ven")))),
    _Texto(0.45, 2.65, 0.36, 5, lambda g: g.valor(g.o)),
    _Texto(2.84, 0.64, 1.05, 12, lambda g: t(g.s, "alias") or g("dpto2"), _N),
    _Texto(1.11, 0.95, 1.45, 6, lambda g: f"{g('no_entidad')} , {t(g.e, 'nit')}"),
    _Texto(2.61, 0.93, 1.15, 8, lambda g: f"{g('oficina')} # {g('secuencia')}"),
    _Texto(1.11, 1.06, 1.83, 6, lambda g: f"{g('n_servicio')} /{g('comentario')}"),
    _Texto(3.07, 1.02, 0.74, 10, lambda g: g("orden")),
    _Texto(1.11, 1.17, 1.30, 11, lambda g: g("serial")),
    _Texto(2.45, 1.17, 1.42, 11, lambda g: g.sector()),
    _Texto(2.17, 1.33, 0.28, 9, lambda g: f"{g('mot_esp')}P" if g("mot_esp") else "", _N),
    _Texto(2.48, 1.34, 0.87, 6, lambda g: f"R: {g.llego()}", _N),
    _Texto(2.48, 1.44, 0.87, 6, lambda g: f"E: {_dma(g.impresa.date())} {g.impresa:%H:%M}", _N),
    _Texto(1.12, 1.39, 1.03, 6, lambda g: g("empresa") + (f" {g('identdes')}" if t(g.o, "imp_iden") == "S" else ""), _N),
    _Texto(1.12, 1.48, 1.34, 7,
           lambda g: f"{g('mot_esp').upper()} ({g('nombred')})" if g("mot_esp") else _proper(g("nombred")), _N),
    _Texto(1.12, 1.58, 2.23, 9, lambda g: _proper(_renglon("dir_ori", 0, 42, 2)(g)), _N),
    _Texto(1.23, 1.69, 1.50, 9, lambda g: _proper(f"{_renglon('dir_ori', 1, 42, 2)(g)} / {g('ciudad1')}"), _N),
    _Texto(2.75, 1.73, 0.60, 8, lambda g: f"{g('teled1')} {g('teled2')}" if t(g.o, "imp_tel") == "S" else "", _N, 82),
    _Texto(1.12, 1.84, 0.32, 8, lambda g: g("dpto2"), _N, 82, True),
    _Texto(1.46, 1.85, 1.05, 6, lambda g: g.estados()),
    _Texto(2.53, 1.84, 0.82, 8, lambda g: g("barrd1"), _N, 82),
    _Texto(1.12, 1.97, 2.23, 8, lambda g: g.corregida(), _N, 82, True),
    _Texto(1.08, 2.12, 2.27, 7, lambda g: g.dias(), _N, subrayado=True),
    _Texto(0.21, 2.73, 0.60, 7, lambda g: g.postal(), escala=82),
    _Texto(2.75, 2.30, 0.61, 8, lambda g: g.postal(), _N, 82),
    _Texto(2.07, 2.25, 0.65, 9, lambda g: g.meses(), _N, 82, True),
    _Texto(1.10, 2.52, 0.23, 11, lambda g: t(g.s, "area")),
    _Texto(3.07, 2.45, 0.29, 10, lambda g: t(g.s, "sec_hom") if t(g.s, "alias") else "", _N),
    _Texto(3.07, 2.59, 0.80, 5, lambda g: g.valor(g.g)),
    _Texto(3.07, 2.67, 0.80, 6, lambda g: g("serial"), _N),
)


@dataclass(frozen=True)
class _Hoja:
    columnas: int
    filas: int
    izquierda: float
    paso_x: float
    paso_y: float
    textos: tuple[_Texto, ...]
    barra: tuple[float, float, float, float]  # x, y, ancho, alto
    raya: float | None  # borde derecho, para cortar
    arriba: float = 0.4167  # el diseñador cuenta desde antes de la banda de detalle

    @property
    def por_hoja(self) -> int:
        return self.columnas * self.filas


HOJAS: dict[Formato, _Hoja] = {
    "chica": _Hoja(3, 7, 0, 2.8333, 1.5625, _CHICA, (0.89, 1.55, 1.39, 0.23), 2.81),
    "prueba": _Hoja(2, 4, 0.17, 4.17, 2.75, _PRUEBA, (1.44, 0.60, 1.24, 0.25), None, arriba=0.38),
}
CHICA16 = replace(HOJAS["chica"], textos=_CHICA16, barra=(0.30, 0.70, 1.40, 0.28))
_ALTO = 11.0


def _linea(cv: Canvas, x0: float, y0: float, campo: _Texto, guia: _Guia) -> None:
    valor = " ".join(campo.valor(guia).split())
    if not valor:
        return
    disponible = campo.ancho * inch
    escala = campo.escala
    natural = stringWidth(valor, campo.fuente, campo.letra)
    if natural * escala / 100 > disponible:
        escala = max(disponible / natural * 100, campo.escala * 0.7)
        while valor and stringWidth(valor, campo.fuente, campo.letra) * escala / 100 > disponible + 0.01:
            valor = valor[:-1]
    x, y = (x0 + campo.x) * inch, (y0 - campo.y) * inch - campo.letra * 0.9
    o = cv.beginText(x, y)
    o.setFont(campo.fuente, campo.letra)
    o.setHorizScale(escala)
    o.textOut(valor)
    cv.drawText(o)
    if campo.subrayado:
        cv.setLineWidth(0.5)
        cv.line(x, y - 1.2, x + stringWidth(valor, campo.fuente, campo.letra) * escala / 100, y - 1.2)


def _barras(serial: str, alto: float, ancho: float = 1.24 * inch):
    """Serial de 10: intercalado 2 de 5. Los más largos: Code 128C, que necesita un largo par y por eso
    el SCO les antepone un 0 (_strto128c)."""
    if len(serial) <= 10:
        # El décimo ya es el verificador: no se agrega otro
        return I2of5(serial.zfill(10), barWidth=min(ancho / 88.5, 0.014 * inch), ratio=2.5, barHeight=alto, checksum=0, bearers=0,
                     quiet=0)
    return Code128(serial if len(serial) % 2 == 0 else f"0{serial}", barWidth=0.0115 * inch, barHeight=alto, quiet=0)


def pdf(imp: Impresion, formato: Formato, parte: int = 1, impresa: datetime | None = None) -> bytes:
    hoja = HOJAS[formato]
    guias = apilar(imp.guias[(parte - 1) * PAQUETE:parte * PAQUETE], hoja.por_hoja)
    impresa = impresa or datetime.now()
    salida = io.BytesIO()
    cv = Canvas(salida, pagesize=(8.5 * inch, _ALTO * inch), pageCompression=1)
    cv.setViewerPreference("PrintScaling", "None")  # al 100 %: encogida no cuadra con el papel
    cv.setTitle(f"Guias {imp.orden}")
    for i, g in enumerate(guias):
        puesto = i % hoja.por_hoja
        if i and not puesto:
            cv.showPage()
        x0 = hoja.izquierda + puesto % hoja.columnas * hoja.paso_x
        y0 = _ALTO - puesto // hoja.columnas * hoja.paso_y  # borde de arriba de la guía
        guia = _Guia(g, imp.encabezado, imp.empresa, imp.sectores.get(t(g, "cod_sec"), {}), imp.periodo, impresa,
                     imp.postales.get(_llave_postal(g.get("ciudad1"), g.get("cod_sec")), ""))
        diseno = CHICA16 if formato == "chica" and len(t(g, "serial")) > 10 else hoja
        for campo in diseno.textos:
            _linea(cv, x0, y0 + hoja.arriba, campo, guia)
        x, y, ancho, alto = diseno.barra
        barra = _barras(t(g, "serial"), alto * inch, ancho * inch)
        barra.drawOn(cv, (x0 + x) * inch + (ancho * inch - barra.width) / 2, (y0 + hoja.arriba - y - alto) * inch)
        if hoja.raya:
            cv.setLineWidth(0.3)
            cv.line((x0 + hoja.raya) * inch, y0 * inch, (x0 + hoja.raya) * inch, (y0 - hoja.paso_y) * inch)
            cv.line((x0 + 0.1) * inch, (y0 - hoja.paso_y) * inch, (x0 + hoja.raya - 0.1) * inch,
                    (y0 - hoja.paso_y) * inch)
    cv.save()
    return salida.getvalue()


def partes(imp: Impresion) -> int:
    return max(1, -(-len(imp.guias) // PAQUETE))
