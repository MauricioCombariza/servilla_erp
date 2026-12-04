from typing import Literal

from pydantic import BaseModel, Field


class DesgloseMesRow(BaseModel):
    mes: str
    pendientes: int


class PendientesEntregaRow(BaseModel):
    cod_men: str
    nombre: str
    email: str | None
    tiene_email: bool
    pendientes: int
    desglose_mensual: list[DesgloseMesRow]


class PendientesEntregaResumen(BaseModel):
    tipo_personal: str
    corte_desde: str
    personas: list[PendientesEntregaRow]


class PlanillaMesRow(BaseModel):
    planilla: str
    pendientes: int


class ResumenMensualRow(BaseModel):
    anomes: str
    mes: str
    courier_externo: int
    mensajero: int
    total: int
    planillas: list[PlanillaMesRow]


class ResumenMensualResponse(BaseModel):
    corte_desde: str
    meses: list[ResumenMensualRow]


# ── Contactos de seguimiento y envío de correos (migración 068) ───────────────

_EMAIL_RE = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class ContactoSeguimientoCreate(BaseModel):
    nombre: str | None = Field(default=None, max_length=120)
    email: str = Field(min_length=5, max_length=150, pattern=_EMAIL_RE)


class ContactoSeguimientoRead(BaseModel):
    id: int
    nombre: str | None
    email: str


class ContactosCourier(BaseModel):
    personal_id: int
    cod_men: str
    nombre: str
    contactos: list[ContactoSeguimientoRead]


class EnvioPreviewRow(BaseModel):
    cod_men: str
    nombre: str
    pendientes: int
    destinatarios: list[str]
    accion: Literal["enviar", "sin_contactos", "sin_pendientes"]


class EnvioPreview(BaseModel):
    configurado: bool
    remitente: str
    correos: int  # correos que saldrían (los courier con los mismos contactos van juntos)
    filas: list[EnvioPreviewRow]


class EnvioRequest(BaseModel):
    tipo: Literal["courier_externo", "mensajero"] = "courier_externo"
    codigos: list[str] | None = Field(default=None, max_length=500)
    dias_corte: int | None = Field(default=None, ge=1, le=365)  # None = el del tipo (courier 180, mensajero 60)


class EnvioError(BaseModel):
    cod_men: str
    nombre: str
    error: str


class EnvioResultado(BaseModel):
    enviados: int  # correos enviados
    couriers_enviados: int
    omitidos_sin_contactos: int
    omitidos_sin_pendientes: int
    errores: list[EnvioError]
