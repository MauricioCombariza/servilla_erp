from datetime import date, datetime

from pydantic import BaseModel, ConfigDict


class PersonalMin(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    codigo: str
    nombre_completo: str
    tipo_personal: str | None = None
    precio_local: float | None = None
    precio_nacional: float | None = None


class ClienteMin(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    nombre_empresa: str


class SerialGestionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    serial: str
    orden: str | None
    f_emi: date | None
    f_esc: date
    planilla: str
    cod_men: str
    mensajero_id: int | None
    mensajero: PersonalMin | None
    cliente_id: int | None
    cliente: ClienteMin | None
    tipo_gestion: str
    tipo_envio: str
    ambito: str
    precio_cliente: float
    precio_mensajero: float
    estado: str
    liquidacion_id: int | None
    factura_id: int | None
    ciudad: str | None = None
    editado_manualmente: bool
    observaciones: str | None
    fecha_creacion: datetime | None
    fecha_modificacion: datetime | None


class SerialGestionUpdate(BaseModel):
    mensajero_id: int | None = None
    cod_men: str | None = None
    precio_cliente: float | None = None
    precio_mensajero: float | None = None
    estado: str | None = None
    tipo_gestion: str | None = None
    tipo_envio: str | None = None
    ambito: str | None = None
    editado_manualmente: bool | None = None
    observaciones: str | None = None


class PlanillaResumen(BaseModel):
    """Agrupación de seriales por (planilla, cod_men)."""
    planilla: str
    cod_men: str
    mensajero_nombre: str | None
    mensajero_id: int | None
    tipo_personal: str | None = None
    fecha_escaner: date | None
    entregas: int
    devoluciones: int
    total_seriales: int
    total_cliente: float
    total_mensajero: float
    precio_promedio_mensajero: float
    precio_promedio_cliente: float
    estados: dict[str, int]
    bloqueada: bool          # todos los seriales tienen editado_manualmente = True
    con_precio_cero: int
    revisada: bool = False
    precio_local_mensajero: float | None = None
    precio_nacional_mensajero: float | None = None


class PlanillaSco(BaseModel):
    """Lo que tiene el SCO de una planilla y qué parte ya está en la gestión del ERP."""
    planilla: str
    guias: int
    entregas: int
    devoluciones: int
    pendientes: int
    en_gestion: int               # ya están en el ERP con esta planilla
    otra_planilla: int            # están en el ERP con otra planilla
    sin_cliente: int              # el cliente no existe ni está mapeado en el ERP
    clientes_sin_mapear: list[str]
    courier_excluido: int         # Lecta/Prindel: la carga no las toma
    fuera_de_fecha: int           # anteriores a la ventana de la carga
    en_espera: int                # entran en la próxima actualización
    dato_sco: datetime | None     # última lectura buena del SCO


class CambiarMensajeroRequest(BaseModel):
    cod_men: str
    mensajero_id: int | None = None


class CambiarPrecioRequest(BaseModel):
    precio_mensajero: float


class PlanillaActionResult(BaseModel):
    planilla: str
    seriales_actualizados: int


class RecalcularRequest(BaseModel):
    fecha_desde: date | None = None
    fecha_hasta: date | None = None
    cliente_id: int | None = None
    cod_men: str | None = None
    solo_precio_cero: bool = False


class RecalcularResult(BaseModel):
    seriales_actualizados: int
    seriales_sin_precio: int
    errores: list[str]


class BloquearRangoRequest(BaseModel):
    fecha_desde: date
    fecha_hasta: date
    cod_men: str | None = None


class BloquearRangoResult(BaseModel):
    seriales_actualizados: int
    planillas_afectadas: int


class MarcarRevisadaResult(BaseModel):
    planilla: str
    revisada: bool


class BulkPatchItem(BaseModel):
    id: int
    precio_mensajero: float | None = None
    precio_cliente: float | None = None
    cod_men: str | None = None
    mensajero_id: int | None = None


class BulkPatchRequest(BaseModel):
    items: list[BulkPatchItem]


class BulkPatchResult(BaseModel):
    actualizados: int


class PrecioCourierRequest(BaseModel):
    precio_local: float
    precio_nacional: float


class PrecioCourierResult(BaseModel):
    planilla: str
    seriales_actualizados: int
    bogota: int
    nacional: int


class CiudadGrupo(BaseModel):
    ciudad: str
    ambito: str  # 'bogota' | 'nacional'
    seriales: int


class PrecioCiudadesRequest(BaseModel):
    precio_local: float
    precio_nacional: float
    ciudades_local: list[str]
    ciudades_nacional: list[str]


class PrecioCiudadesResult(BaseModel):
    planilla: str
    seriales_actualizados: int
    local: int
    nacional: int
    sin_ciudad: int
