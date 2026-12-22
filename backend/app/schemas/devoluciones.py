from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class DevolucionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    serial: str
    nombre: str | None = None
    telefono: str | None = None
    direccion: str | None = None
    localidad: str | None = None
    estado: str
    fecha_carga: datetime
    fecha_actualizacion: datetime
    fecha_escaneo: datetime | None = None


class DevolucionEscaneoRead(DevolucionRead):
    ya_escaneado: bool = False
    escaneado_previamente_en: datetime | None = None


class DevolucionCreate(BaseModel):
    serial: str = Field(min_length=1, max_length=50)
    nombre: str | None = Field(default=None, max_length=255)
    telefono: str | None = Field(default=None, max_length=20)
    direccion: str | None = None
    localidad: str | None = Field(default=None, max_length=100)
    estado: str = Field(default="transito", min_length=1, max_length=30)


class DevolucionEstadoUpdate(BaseModel):
    estado: str = Field(min_length=1, max_length=30)


class DevolucionUpdate(BaseModel):
    """Edición parcial desde la pantalla: solo se aplican los campos enviados. El serial
    no se edita: es la llave con la que se cruza con los demás módulos."""

    model_config = ConfigDict(str_strip_whitespace=True)

    nombre: str | None = Field(default=None, max_length=255)
    telefono: str | None = Field(default=None, max_length=20)
    direccion: str | None = None
    localidad: str | None = Field(default=None, max_length=100)
    # Se puede omitir, pero no enviar null: la columna es NOT NULL.
    estado: str = Field(default="", min_length=1, max_length=30)

    @field_validator("nombre", "telefono", "direccion", "localidad")
    @classmethod
    def _vacio_a_null(cls, v: str | None) -> str | None:
        return v or None


class CargaMasivaDevolucionesResult(BaseModel):
    total_filas: int
    nuevas: int
    actualizadas: int
    errores: list[str]


class DevolucionDocumentoItem(BaseModel):
    serial: str
    nombre: str | None = None
    direccion: str | None = None
    localidad: str | None = None


class DevolucionDocumentoRequest(BaseModel):
    items: list[DevolucionDocumentoItem] = Field(min_length=1)


class VerificarSerialesRequest(BaseModel):
    seriales: list[str] = Field(min_length=1, max_length=500)


class SerialVerificado(BaseModel):
    serial: str
    clasificacion: Literal["entrega", "devolucion", "ninguna"]
    fuente: Literal["seriales_gestion", "devoluciones"] | None = None
    estado_detalle: str | None = None
    cliente: str | None = None
    planilla: str | None = None
    cod_men: str | None = None
    fecha: date | None = None


class VerificarSerialesResult(BaseModel):
    items: list[SerialVerificado]
    total_devoluciones: int
    total_entregas: int
    total_ninguna: int


class CanceladosRequest(BaseModel):
    seriales: list[str] = Field(min_length=1, max_length=500)


class CanceladoItem(BaseModel):
    serial: str
    # nuevo: se creó la devolución · actualizado: ya existía con otro estado
    # ya_cancelado: no cambió nada · invalido: no tiene formato de paquete, no se guardó
    resultado: Literal["nuevo", "actualizado", "ya_cancelado", "invalido"]
    estado_anterior: str | None = None
    en_base: bool  # estaba en la base de despacho (de ahí salen nombre/dirección)


class CanceladosResult(BaseModel):
    items: list[CanceladoItem]
    nuevos: int
    actualizados: int
    ya_cancelados: int
    invalidos: int
