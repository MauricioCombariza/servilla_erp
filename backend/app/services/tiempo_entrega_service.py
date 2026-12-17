"""Informe de tiempo de entrega de los paquetes iMile (mejora continua).

- Fecha inicial: llegada a la estación según el tracking de iMile (`fecha_llegada_ds`).
- Fecha de entrega: "Delivered time" del informe Delivered (`fecha_entrega`).
- Devoluciones: novedades del tracking (`novedades_imile`); cada una descuenta 24 h.
  Una reprogramación ("Need after N days") también es devolución, pero descuenta 5 días
  (decisión del 2026-11-20).
- Tiempo real: horas seguidas entre la fecha inicial y la entrega.
- Tiempo ajustado: tiempo real − descuentos, nunca menos de 0 (una novedad el mismo día
  de la entrega dejaba la guía en negativo).
- Dos ANS sobre el mismo tiempo ajustado: 48 h, y 24 h con meta del 90 % de las guías
  (2026-12-17).
- Solo entran guías entregadas: las devoluciones totales nunca tienen fecha de entrega.
- El rango de fechas filtra por el día de entrega, en hora de Bogotá.
- El tracking solo se consulta si la guía pasa de 24 h desde el escaneo en bodega
  (`tula_seriales.fecha_escaneo`; si no está en ninguna tula, `f_esc` a las 00:00). Una guía
  de 24 h o menos cumple los dos ANS con o sin descuento: se mide desde la bodega, con 0
  devoluciones (fuente "bodega"). Si ya tiene tracking, se usa el tracking (es más exacto).
- Una guía de 24 a 48 h desde la bodega sin tracking cumple el ANS de 48 h (medida desde la
  bodega), pero queda pendiente en el de 24 h: una devolución puede hacerla cumplir. Mientras
  haya pendientes el % de 24 h es provisional (tiende a salir alto).
- Si el tracking no trae la llegada a la estación y la guía es de 48 h o menos desde la
  bodega, se mide desde la bodega con las devoluciones del tracking.
- Una guía de más de 2 días sin tracking todavía sale en el listado, pero no cuenta para el %
  ni los promedios.
- Zona: la del despacho sectorizado (`paquetes_despacho.zona`) o, si el serial no está ahí, la
  de su primer escaneo en tula (`tula_seriales.zona`). `por_zona` resume el indicador por zona.
- Calidad de datos (DMAIC 2.5): cada guía lleva alertas. `negativo` (la llegada a la
  estación es posterior a la entrega) es un dato imposible y sale del % y de los promedios;
  `mas_7_dias` (tiempo ajustado > 7 días) y `ajuste_al_piso` (los descuentos superan el
  tiempo real) solo se marcan para revisarlas: sacarlas inflaría el cumplimiento.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.excel_utils import construir_excel_multi

TZ = ZoneInfo("America/Bogota")
ANS_HORAS = 48
ANS_24_HORAS = 24
META_24_PORCENTAJE = 90  # % de guías que deben cumplir el ANS de 24 h
DESCUENTO_HORAS = 24
DESCUENTO_REPROGRAMACION_HORAS = 5 * 24
MAX_HORAS_AJUSTADAS = 7 * 24

ALERTA_SIN_TRACKING = "sin_tracking"
ALERTA_NEGATIVO = "negativo"
ALERTA_MAS_7_DIAS = "mas_7_dias"
ALERTA_PISO = "ajuste_al_piso"
ALERTAS = {
    ALERTA_SIN_TRACKING: "Sin tracking",
    ALERTA_NEGATIVO: "Llegada posterior a la entrega",
    ALERTA_MAS_7_DIAS: "Más de 7 días ajustados",
    ALERTA_PISO: "Descuentos mayores al tiempo real",
}
ALERTAS_QUE_EXCLUYEN = {ALERTA_SIN_TRACKING, ALERTA_NEGATIVO}

FUENTE_TRACKING = "tracking"
SIN_ZONA = "Sin zona"
FUENTE_BODEGA = "bodega"

# Inicio aproximado sin consultar el tracking: primer escaneo de la guía en una tula o, si
# no está en ninguna, el día de escaneo (f_esc) a las 00:00 de Bogotá. Decide qué guías
# necesitan el tracking (más de ANS_24_HORAS hasta la entrega). Usa el alias `sg`.
SQL_INICIO_BODEGA = """COALESCE(
        (SELECT min(ts.fecha_escaneo) FROM tula_seriales ts WHERE ts.serial = sg.serial),
        sg.f_esc::timestamp AT TIME ZONE 'America/Bogota')"""

_SQL = text(f"""
    SELECT sg.serial, sg.cod_men, p.nombre_completo AS mensajero,
           sg.fecha_llegada_ds, sg.fecha_entrega,
           {SQL_INICIO_BODEGA} AS inicio_bodega,
           COALESCE(NULLIF(trim(pd.zona), ''),
                    (SELECT NULLIF(trim(ts.zona), '') FROM tula_seriales ts
                     WHERE ts.serial = sg.serial ORDER BY ts.fecha_escaneo LIMIT 1)) AS zona,
           CASE WHEN sg.novedades_imile IS NULL THEN NULL
                ELSE jsonb_array_length(sg.novedades_imile) END AS devoluciones,
           CASE WHEN sg.novedades_imile IS NULL THEN NULL
                ELSE (SELECT count(*) FROM jsonb_array_elements(sg.novedades_imile) n
                      WHERE n->>'motivo' ILIKE 'Need after%') END AS reprogramaciones
    FROM seriales_gestion sg
    LEFT JOIN personal p ON p.id = sg.mensajero_id
    LEFT JOIN paquetes_despacho pd ON pd.serial = sg.serial
    -- Rango sobre la columna sin transformar para usar idx_sg_fecha_entrega
    WHERE sg.fecha_entrega >= (CAST(:desde AS date)::timestamp AT TIME ZONE 'America/Bogota')
      AND sg.fecha_entrega < ((CAST(:hasta AS date) + 1)::timestamp AT TIME ZONE 'America/Bogota')
    ORDER BY sg.fecha_entrega, sg.serial
""")


@dataclass(frozen=True)
class GuiaTiempoEntrega:
    serial: str
    cod_men: str | None
    mensajero: str | None
    devoluciones: int | None
    reprogramaciones: int | None  # de las devoluciones, cuántas son reprogramaciones
    fecha_inicial: datetime | None
    fecha_entrega: datetime
    horas_reales: float | None
    horas_ajustadas: float | None
    cumple: bool | None
    alertas: tuple[str, ...] = ()
    # De dónde sale la fecha inicial: "tracking" (llegada a la estación) o "bodega"
    # (≤ 2 días, sin tracking o sin llegada en el tracking). None si falta el tracking.
    fuente_inicio: str | None = None
    zona: str | None = None
    cumple_24h: bool | None = None  # None = pendiente: falta el tracking para saberlo
    tracking_consultado: bool = False

    @property
    def medida(self) -> bool:
        """Cuenta para el % y los promedios: tiene tracking y el dato es posible."""
        return self.cumple is not None and not ALERTAS_QUE_EXCLUYEN.intersection(self.alertas)

    @property
    def medida_24h(self) -> bool:
        return self.medida and self.cumple_24h is not None


@dataclass(frozen=True)
class Resumen:
    total: int
    con_tracking: int
    sin_tracking: int
    medidas: int  # con tracking y sin datos imposibles: la base del %
    cumplen: int
    porcentaje_cumple: float | None
    promedio_horas_reales: float | None
    promedio_horas_ajustadas: float | None
    mediana_horas_reales: float | None
    mediana_horas_ajustadas: float | None
    p90_horas_reales: float | None
    p90_horas_ajustadas: float | None
    con_devoluciones: int
    porcentaje_con_devoluciones: float | None
    cumplen_sin_descuento: int  # tiempo real ≤ 48 h, sin descontar devoluciones
    sin_revisar_tracking: int  # ≤ 2 días desde la bodega: cumplen sin consultar el tracking
    porcentaje_cumple_sin_descuento: float | None
    alertas: dict[str, int]  # guías por alerta (una guía puede tener varias)
    medidas_24h: int  # base del % de 24 h: las medidas menos las pendientes de tracking
    cumplen_24h: int
    porcentaje_cumple_24h: float | None
    porcentaje_cumple_24h_sin_descuento: float | None
    pendientes_24h: int  # falta el tracking para saber si cumplen 24 h


@dataclass(frozen=True)
class ResumenZona:
    zona: str
    total: int
    medidas: int
    cumplen: int
    porcentaje_cumple: float | None
    promedio_horas_reales: float | None
    promedio_horas_ajustadas: float | None
    p90_horas_ajustadas: float | None
    con_devoluciones: int
    sin_tracking: int
    medidas_24h: int
    cumplen_24h: int
    porcentaje_cumple_24h: float | None
    pendientes_24h: int


def _descuento(devoluciones: int, reprogramaciones: int) -> int:
    return (DESCUENTO_HORAS * (devoluciones - reprogramaciones)
            + DESCUENTO_REPROGRAMACION_HORAS * reprogramaciones)


def calcular(fecha_inicial: datetime | None, fecha_entrega: datetime,
             devoluciones: int | None, reprogramaciones: int = 0,
             ) -> tuple[float | None, float | None, bool | None]:
    """→ (horas reales, horas ajustadas, cumple el ANS). None si falta el tracking.
    `reprogramaciones` está incluido en `devoluciones` y descuenta 5 días en vez de 24 h."""
    if fecha_inicial is None or devoluciones is None:
        return None, None, None
    reales = round((fecha_entrega - fecha_inicial).total_seconds() / 3600, 2)
    ajustadas = max(0.0, round(reales - _descuento(devoluciones, reprogramaciones), 2))
    return reales, ajustadas, ajustadas <= ANS_HORAS


def detectar_alertas(horas_reales: float | None, horas_ajustadas: float | None,
                     devoluciones: int | None, reprogramaciones: int = 0) -> tuple[str, ...]:
    """Reglas automáticas de calidad de datos (DMAIC 2.5)."""
    if horas_reales is None or horas_ajustadas is None or devoluciones is None:
        return (ALERTA_SIN_TRACKING,)
    if horas_reales < 0:
        return (ALERTA_NEGATIVO,)
    alertas = []
    if horas_ajustadas > MAX_HORAS_AJUSTADAS:
        alertas.append(ALERTA_MAS_7_DIAS)
    if horas_reales - _descuento(devoluciones, reprogramaciones) < 0:
        alertas.append(ALERTA_PISO)
    return tuple(alertas)


async def listar(db: AsyncSession, desde: date, hasta: date) -> list[GuiaTiempoEntrega]:
    filas = (await db.execute(_SQL, {"desde": desde, "hasta": hasta})).all()
    return [medir(r, cod_men=r.cod_men, mensajero=r.mensajero, zona=r.zona) for r in filas]


def medir(r, *, cod_men: str | None = None, mensajero: str | None = None,
          zona: str | None = None) -> GuiaTiempoEntrega:
    """Tiempo de entrega de una fila con serial, fecha_llegada_ds, fecha_entrega (no nula),
    inicio_bodega, devoluciones y reprogramaciones (las columnas de `_SQL`). También lo usa
    la consulta de órdenes (consulta_ordenes.py)."""
    inicio, devoluciones, reprog_fila = r.fecha_llegada_ds, r.devoluciones, r.reprogramaciones
    consultado = devoluciones is not None
    fuente = FUENTE_TRACKING if consultado else None
    if ((not consultado or inicio is None)
            and necesita_tracking(r.inicio_bodega, r.fecha_entrega) is False):
        inicio, fuente = r.inicio_bodega, FUENTE_BODEGA
        if not consultado:
            devoluciones, reprog_fila = 0, 0
    reprog = reprog_fila or 0
    reales, ajustadas, cumple = calcular(inicio, r.fecha_entrega, devoluciones, reprog)
    if cumple is None:
        fuente = None  # tracking guardado sin llegada a la estación
    return GuiaTiempoEntrega(
        serial=r.serial, cod_men=(cod_men or "").strip() or None, mensajero=mensajero,
        devoluciones=devoluciones, reprogramaciones=reprog_fila,
        fecha_inicial=inicio,
        fecha_entrega=r.fecha_entrega, horas_reales=reales, horas_ajustadas=ajustadas,
        cumple=cumple,
        alertas=detectar_alertas(reales, ajustadas, devoluciones, reprog),
        fuente_inicio=fuente,
        zona=zona,
        cumple_24h=cumple_en_24h(ajustadas, consultado),
        tracking_consultado=consultado,
    )


def cumple_en_24h(horas_ajustadas: float | None, tracking_consultado: bool) -> bool | None:
    """Sin tracking, más de 24 h no es un incumplimiento todavía: una devolución sin
    descontar puede hacerla cumplir. Queda pendiente (None)."""
    if horas_ajustadas is None:
        return None
    if horas_ajustadas <= ANS_24_HORAS:
        return True
    return False if tracking_consultado else None


def necesita_tracking(inicio_bodega: datetime | None, fecha_entrega: datetime,
                      horas: int = ANS_HORAS) -> bool | None:
    """True si pasan más de `horas` (el ANS) entre la bodega y la entrega: solo entonces el
    descuento por devoluciones puede cambiar el resultado. None si no hay inicio en bodega."""
    if inicio_bodega is None:
        return None
    return (fecha_entrega - inicio_bodega).total_seconds() > horas * 3600


def _promedio(valores: list[float]) -> float | None:
    return round(sum(valores) / len(valores), 2) if valores else None


def _percentil(valores: list[float], p: float) -> float | None:
    """Percentil con interpolación lineal (igual que PERCENTIL.INCLUIR de Excel)."""
    if not valores:
        return None
    v = sorted(valores)
    k = (len(v) - 1) * p
    i = int(k)
    siguiente = v[min(i + 1, len(v) - 1)]
    return round(v[i] + (siguiente - v[i]) * (k - i), 2)


def _porcentaje(parte: int, total: int) -> float | None:
    return round(100 * parte / total, 1) if total else None


def resumir(guias: list[GuiaTiempoEntrega]) -> Resumen:
    con_tracking = sum(1 for g in guias if g.cumple is not None)
    medidas = [g for g in guias if g.medida]
    cumplen = sum(1 for g in medidas if g.cumple)
    reales = [g.horas_reales for g in medidas]
    ajustadas = [g.horas_ajustadas for g in medidas]
    con_devoluciones = sum(1 for g in medidas if g.devoluciones)
    sin_descuento = sum(1 for h in reales if h <= ANS_HORAS)
    medidas_24h = [g for g in medidas if g.medida_24h]
    cumplen_24h = sum(1 for g in medidas_24h if g.cumple_24h)
    sin_descuento_24h = sum(1 for g in medidas_24h if g.horas_reales <= ANS_24_HORAS)
    return Resumen(
        total=len(guias),
        con_tracking=con_tracking,
        sin_tracking=len(guias) - con_tracking,
        medidas=len(medidas),
        cumplen=cumplen,
        porcentaje_cumple=_porcentaje(cumplen, len(medidas)),
        promedio_horas_reales=_promedio(reales),
        promedio_horas_ajustadas=_promedio(ajustadas),
        mediana_horas_reales=_percentil(reales, 0.5),
        mediana_horas_ajustadas=_percentil(ajustadas, 0.5),
        p90_horas_reales=_percentil(reales, 0.9),
        p90_horas_ajustadas=_percentil(ajustadas, 0.9),
        con_devoluciones=con_devoluciones,
        porcentaje_con_devoluciones=_porcentaje(con_devoluciones, len(medidas)),
        cumplen_sin_descuento=sin_descuento,
        sin_revisar_tracking=sum(1 for g in medidas if not g.tracking_consultado),
        porcentaje_cumple_sin_descuento=_porcentaje(sin_descuento, len(medidas)),
        alertas={a: sum(1 for g in guias if a in g.alertas) for a in ALERTAS},
        medidas_24h=len(medidas_24h),
        cumplen_24h=cumplen_24h,
        porcentaje_cumple_24h=_porcentaje(cumplen_24h, len(medidas_24h)),
        porcentaje_cumple_24h_sin_descuento=_porcentaje(sin_descuento_24h, len(medidas_24h)),
        pendientes_24h=sum(1 for g in guias if g.cumple_24h is None),
    )


def resumir_por_zona(guias: list[GuiaTiempoEntrega]) -> list[ResumenZona]:
    """Indicador por zona, de la peor a la mejor (% que cumple); "Sin zona" al final."""
    grupos: dict[str, list[GuiaTiempoEntrega]] = {}
    for g in guias:
        grupos.setdefault(g.zona or SIN_ZONA, []).append(g)
    filas = []
    for zona, gs in grupos.items():
        r = resumir(gs)
        filas.append(ResumenZona(
            zona=zona, total=r.total, medidas=r.medidas, cumplen=r.cumplen,
            porcentaje_cumple=r.porcentaje_cumple,
            promedio_horas_reales=r.promedio_horas_reales,
            promedio_horas_ajustadas=r.promedio_horas_ajustadas,
            p90_horas_ajustadas=r.p90_horas_ajustadas,
            con_devoluciones=r.con_devoluciones, sin_tracking=r.sin_tracking,
            medidas_24h=r.medidas_24h, cumplen_24h=r.cumplen_24h,
            porcentaje_cumple_24h=r.porcentaje_cumple_24h, pendientes_24h=r.pendientes_24h,
        ))
    sin_dato = 101.0  # zonas sin medidas van después de las medidas
    return sorted(filas, key=lambda z: (z.zona == SIN_ZONA,
                                        z.porcentaje_cumple if z.porcentaje_cumple is not None else sin_dato,
                                        z.zona))


def _fecha(v: datetime | None) -> str | None:
    return v.astimezone(TZ).strftime("%Y-%m-%d %H:%M") if v else None


_COLUMNAS = ["Guía", "Zona", "Código", "Mensajero", "Devoluciones", "Reprogramaciones",
             "Fecha inicial (llegada DS)", "Fecha de entrega", "Tiempo real (h)",
             "Tiempo ajustado (h)", "Cumple ANS 48 h", "Cumple ANS 24 h", "Inicio medido desde", "Alertas"]
_WIDTHS = [20, 18, 8, 30, 13, 17, 22, 18, 15, 18, 16, 16, 20, 34]
_FUENTES = {FUENTE_TRACKING: "Tracking (llegada DS)", FUENTE_BODEGA: "Escaneo bodega"}


def construir_excel(guias: list[GuiaTiempoEntrega], desde: date, hasta: date) -> bytes:
    def cumple(g: GuiaTiempoEntrega) -> str:
        return "Sin tracking" if g.cumple is None else ("Sí" if g.cumple else "No")

    def cumple_24h(g: GuiaTiempoEntrega) -> str:
        return "Pendiente" if g.cumple_24h is None else ("Sí" if g.cumple_24h else "No")

    filas = [{
        "Guía": g.serial,
        "Zona": g.zona or SIN_ZONA,
        "Código": g.cod_men,
        "Mensajero": g.mensajero,
        "Devoluciones": g.devoluciones,
        "Reprogramaciones": g.reprogramaciones,
        "Fecha inicial (llegada DS)": _fecha(g.fecha_inicial),
        "Fecha de entrega": _fecha(g.fecha_entrega),
        "Tiempo real (h)": g.horas_reales,
        "Tiempo ajustado (h)": g.horas_ajustadas,
        "Cumple ANS 48 h": cumple(g),
        "Cumple ANS 24 h": cumple_24h(g),
        "Inicio medido desde": _FUENTES.get(g.fuente_inicio),
        "Alertas": ", ".join(ALERTAS[a] for a in g.alertas if a != ALERTA_SIN_TRACKING),
    } for g in guias]
    r = resumir(guias)
    if r.porcentaje_cumple_24h is None:
        meta_24h = None
    else:
        meta_24h = "Sí" if r.porcentaje_cumple_24h >= META_24_PORCENTAJE else "No"
        if r.pendientes_24h:
            meta_24h += " (provisional)"
    resumen = [
        {"Indicador": "Guías entregadas", "Valor": r.total},
        {"Indicador": "Con tracking", "Valor": r.con_tracking},
        {"Indicador": "Sin tracking todavía", "Valor": r.sin_tracking},
        {"Indicador": "Medidas (con tracking y datos posibles)", "Valor": r.medidas},
        {"Indicador": "Cumplen el ANS de 48 h", "Valor": r.cumplen},
        {"Indicador": "% que cumple 48 h", "Valor": r.porcentaje_cumple},
        {"Indicador": "% que cumple sin descuento (real ≤ 48 h)", "Valor": r.porcentaje_cumple_sin_descuento},
        {"Indicador": "Medidas para el ANS de 24 h", "Valor": r.medidas_24h},
        {"Indicador": "Cumplen el ANS de 24 h", "Valor": r.cumplen_24h},
        {"Indicador": "% que cumple 24 h", "Valor": r.porcentaje_cumple_24h},
        {"Indicador": "% que cumple 24 h sin descuento", "Valor": r.porcentaje_cumple_24h_sin_descuento},
        {"Indicador": "Meta del ANS de 24 h (%)", "Valor": META_24_PORCENTAJE},
        {"Indicador": "Alcanza la meta de 24 h", "Valor": meta_24h},
        {"Indicador": "Pendientes de tracking para el ANS de 24 h", "Valor": r.pendientes_24h},
        {"Indicador": "Cumplen en ≤ 2 días sin revisar tracking", "Valor": r.sin_revisar_tracking},
        {"Indicador": "Promedio tiempo real (h)", "Valor": r.promedio_horas_reales},
        {"Indicador": "Mediana tiempo real (h)", "Valor": r.mediana_horas_reales},
        {"Indicador": "Percentil 90 tiempo real (h)", "Valor": r.p90_horas_reales},
        {"Indicador": "Promedio tiempo ajustado (h)", "Valor": r.promedio_horas_ajustadas},
        {"Indicador": "Mediana tiempo ajustado (h)", "Valor": r.mediana_horas_ajustadas},
        {"Indicador": "Percentil 90 tiempo ajustado (h)", "Valor": r.p90_horas_ajustadas},
        {"Indicador": "Guías con devoluciones", "Valor": r.con_devoluciones},
        {"Indicador": "% con devoluciones", "Valor": r.porcentaje_con_devoluciones},
        *({"Indicador": f"Alerta: {ALERTAS[a]}", "Valor": n} for a, n in r.alertas.items()
          if a != ALERTA_SIN_TRACKING),
    ]
    titulo = (f"Tiempo de entrega iMile — entregas del {desde.isoformat()} al {hasta.isoformat()} "
              f"(ANS {ANS_HORAS} h y {META_24_PORCENTAJE} % en {ANS_24_HORAS} h, −{DESCUENTO_HORAS} h por devolución, "
              f"−{DESCUENTO_REPROGRAMACION_HORAS // 24} días por reprogramación)")
    por_zona = [{
        "Zona": z.zona,
        "Guías": z.total,
        "Medidas": z.medidas,
        "Cumplen 48 h": z.cumplen,
        "% que cumple 48 h": z.porcentaje_cumple,
        "Medidas 24 h": z.medidas_24h,
        "Cumplen 24 h": z.cumplen_24h,
        "% que cumple 24 h": z.porcentaje_cumple_24h,
        "Pendientes 24 h": z.pendientes_24h,
        "Promedio real (h)": z.promedio_horas_reales,
        "Promedio ajustado (h)": z.promedio_horas_ajustadas,
        "P90 ajustado (h)": z.p90_horas_ajustadas,
        "Con devoluciones": z.con_devoluciones,
        "Sin tracking": z.sin_tracking,
    } for z in resumir_por_zona(guias)]
    columnas_zona = list(por_zona[0]) if por_zona else ["Zona"]
    return construir_excel_multi(
        [
            ("Detalle", titulo, _COLUMNAS, filas, _WIDTHS),
            ("Resumen", titulo, ["Indicador", "Valor"], resumen, [42, 18]),
            ("Por zona", titulo, columnas_zona, por_zona, [20, 9, 10, 13, 18, 13, 13, 18, 16, 17, 21, 16, 16, 13]),
        ],
        formatos={"Tiempo real (h)": "0.00", "Tiempo ajustado (h)": "0.00",
                  "Promedio real (h)": "0.00", "Promedio ajustado (h)": "0.00",
                  "P90 ajustado (h)": "0.00"},
    )
