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
    # Recepción en /escaneo-tulas (tula_seriales) y gestión de /ordenes/carga-masiva
    # (seriales_gestion): "Entregado", "Devuelto", "Recibido" o None si solo está en el histórico
    situacion: str | None = None
    recibido: str | None = None      # fecha y hora del último escaneo en una tula
    tula: str | None = None
    zona: str | None = None
    entregado: str | None = None     # fecha y hora de entrega (informe Delivered de iMile)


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
