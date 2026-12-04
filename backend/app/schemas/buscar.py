from pydantic import BaseModel, Field


class PaqueteItem(BaseModel):
    clave: str
    fuente: str
    nombre: str | None = None
    direccion: str | None = None
    ciudad: str | None = None
    fecha: str | None = None
    cod_men: str | None = None
    estado: str | None = None
    # campos ERP
    cliente: str | None = None
    planilla: str | None = None
    tipo_gestion: str | None = None


class BuscarResultado(BaseModel):
    total: int
    historico: int
    erp: int
    items: list[PaqueteItem]


class BuscarLoteRequest(BaseModel):
    seriales: list[str] = Field(min_length=1, max_length=1000)


class PaqueteLoteItem(PaqueteItem):
    serial_buscado: str
    encontrado: bool = True


class BuscarLoteResultado(BaseModel):
    total: int
    encontrados: int
    no_encontrados: int
    items: list[PaqueteLoteItem]
