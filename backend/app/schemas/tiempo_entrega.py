from datetime import date, datetime

from pydantic import BaseModel, ConfigDict


class GuiaTiempoEntregaRow(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    serial: str
    cod_men: str | None
    mensajero: str | None
    devoluciones: int | None  # None = tracking sin consultar
    reprogramaciones: int | None  # incluidas en devoluciones; descuentan 5 días
    fecha_inicial: datetime | None  # llegada a la estación (tracking) o escaneo en bodega
    fecha_entrega: datetime
    horas_reales: float | None
    horas_ajustadas: float | None
    cumple: bool | None  # None = falta el tracking para calcularlo
    alertas: list[str]  # calidad de datos: sin_tracking, negativo, mas_7_dias, ajuste_al_piso
    fuente_inicio: str | None  # "tracking" | "bodega" (≤ 2 días, sin consultar el tracking) | None
    zona: str | None  # zona del despacho (o de la tula); None = sin zona


class ResumenTiempoEntrega(BaseModel):
    model_config = ConfigDict(from_attributes=True)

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
    cumplen_sin_descuento: int
    sin_revisar_tracking: int  # ≤ 2 días desde la bodega: cumplen sin consultar el tracking
    porcentaje_cumple_sin_descuento: float | None
    alertas: dict[str, int]


class ResumenZonaTiempoEntrega(BaseModel):
    model_config = ConfigDict(from_attributes=True)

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


class TiempoEntregaResponse(BaseModel):
    desde: date
    hasta: date
    ans_horas: int
    descuento_horas: int
    descuento_reprogramacion_horas: int
    resumen: ResumenTiempoEntrega
    por_zona: list[ResumenZonaTiempoEntrega]
    guias: list[GuiaTiempoEntregaRow]


class TrackingPendientes(BaseModel):
    pendientes: int  # sin tracking, de más de 2 días desde la bodega y con intentos disponibles
    activo: bool     # IMILE_TRACKING_ACTIVO


class TrackingCorrida(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    en_curso: bool
    desde: date | None
    hasta: date | None
    iniciada: datetime | None
    terminada: datetime | None
    total: int
    procesadas: int
    guardadas: int
    sin_tracking: int
    errores: int
    sin_consultar: int
    detenida: str | None
    primer_error: str | None
