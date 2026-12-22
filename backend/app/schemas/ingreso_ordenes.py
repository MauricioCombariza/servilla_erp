"""Ingreso de órdenes desde el ERP (app/routers/ingreso_ordenes.py)."""
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, field_validator

from app.services.ingreso_importador import CAMPOS, MAX_FILAS, layout_de

Destino = Literal["general", "bcs", "serial_cliente"]


def _texto(largo: int, minimo: int = 0):
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=minimo, max_length=largo)]


class Definicion(BaseModel):
    tipo: Literal["excel", "delimitado", "ancho_fijo"]
    columnas: dict[str, int | str | list[int]]
    separador: str = "|"
    encabezado: bool = True
    largo: int | None = Field(None, ge=1, le=5000)


class LayoutCliente(BaseModel):
    id: int
    nombre: str
    destino: Destino
    definicion: Definicion


class LayoutGuardar(BaseModel):
    nombre: _texto(80, 1)  # type: ignore[valid-type]
    destino: Destino
    definicion: Definicion

    @field_validator("definicion")
    @classmethod
    def _sirve(cls, d: Definicion) -> Definicion:
        layout_de(d.model_dump())
        return d


class ClienteServicio(BaseModel):
    entidad: str
    servicio: str
    cod_ser: str
    ordenes: int


class Opciones(BaseModel):
    prueba: bool
    siguiente: int | None
    f_radica: date
    clientes: list[ClienteServicio]
    layouts: list[LayoutCliente]
    sectores: list[str]
    aplicador_activo: bool


class FilaEntrada(BaseModel):
    numero: int = Field(ge=1, le=10_000_000)
    datos: dict[str, Annotated[str, StringConstraints(max_length=300)]]
    sector: _texto(10) | None = None  # type: ignore[valid-type]  # puesto a mano
    errores_archivo: list[str] = []  # los que solo se saben al leer el archivo (largo de la línea)

    @field_validator("datos")
    @classmethod
    def _campos(cls, d: dict[str, str]) -> dict[str, str]:
        if sobran := set(d) - set(CAMPOS):
            raise ValueError(f"campos desconocidos: {', '.join(sorted(sobran))}")
        return {k: " ".join(v.split()) for k, v in d.items()}


class RevisarEntrada(BaseModel):
    destino: Destino
    entidad: _texto(25) = ""  # type: ignore[valid-type]
    servicio: _texto(15) = ""  # type: ignore[valid-type]
    filas: list[FilaEntrada] = Field(min_length=1, max_length=MAX_FILAS)

    @field_validator("filas")
    @classmethod
    def _numeros(cls, filas: list[FilaEntrada]) -> list[FilaEntrada]:
        if len({f.numero for f in filas}) != len(filas):
            raise ValueError("hay números de fila repetidos")
        return filas


class CrearEntrada(RevisarEntrada):
    numero: int = Field(ge=1, le=999_999)
    entidad: _texto(25, 1)  # type: ignore[valid-type]
    servicio: _texto(15, 1)  # type: ignore[valid-type]
    cod_ser: _texto(4) = ""  # type: ignore[valid-type]
    comentario: _texto(20) = ""  # type: ignore[valid-type]
    f_radica: date
    f_vence: date
    nro_guia: int = Field(0, ge=0, le=999_999)
    ordenar_por: Literal["archivo", "sector"]  # sin valor por defecto: cambia en cada orden
    archivo_nombre: _texto(200) | None = None  # type: ignore[valid-type]
    archivo_sha256: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")


class GuiaRevisada(BaseModel):
    numero: int
    datos: dict[str, str]
    sector: str | None  # el puesto a mano
    cod_sec: str
    peso: int
    valor: float
    errores: list[str]
    avisos: list[str]
    errores_archivo: list[str]


class Revision(BaseModel):
    guias: list[GuiaRevisada]
    total: int
    con_errores: int
    con_avisos: int
    valor_total: float
    archivo_nombre: str | None = None
    archivo_sha256: str | None = None
    ya_ingresado_en: int | None = None  # orden con la que ya se ingresó este archivo


class OrdenImprimir(BaseModel):
    orden: int
    entidad: str
    servicio: str
    guias: int
    aliadas: int  # de PRINDEL o LECTA: no se imprimen
    sin_arrastre: int  # todavía sin la dirección y el sector corregidos
    formatos: list[Literal["prueba", "chica"]]
    ordenar_por: Literal["archivo", "sector"]
    pendiente: str | None  # por sector: no se imprime hasta que el sector sea el definitivo
    partes: int  # una orden grande sale en varios archivos


class Ingreso(BaseModel):
    id: int
    orden: int
    destino: Destino
    prueba: bool
    entidad: str
    servicio: str
    comentario: str
    guias: int
    f_radica: date
    f_vence: date
    archivo_nombre: str | None
    creado_en: datetime
    serial_primero: str | None
    serial_ultimo: str | None
    estado: Literal["en_cola", "en_sco", "ingresada", "rechazada", "error", "anulada"]
    mensaje: str | None
    arrastre: Literal["en_cola", "en_sco", "hecho", "error"] | None
    arrastre_mensaje: str | None
    puede_arrastre: bool
