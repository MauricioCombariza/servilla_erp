"""Carga de una base de despacho que solo trae seriales (Waybill No.), en segundo plano.

Se consultan en iMile el nombre, el teléfono y la dirección de cada guía
(imile_consulta_central.py) y luego se guardan y sectorizan igual que una base completa.
Desde el celular, la página va preguntando el estado con GET /cargar/{tarea_id}.

El estado vive en memoria (el backend corre con un solo proceso uvicorn). Si el backend se
reinicia a mitad de una carga, la tarea se pierde y hay que volver a subir la base: la carga
reemplaza por serial, así que repetirla deja la base igual.
"""
import asyncio
import logging
import uuid
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from app.database import AsyncSessionLocal
from app.schemas.paquetes_despacho import CargaDespachoResult, PaqueteSinSector, TareaCargaDespacho
from app.services.paquetes_despacho_service import PaqueteEntrada, ResultadoGuardado, guardar_paquetes

logger = logging.getLogger(__name__)

AVISO_SUBIR_INFORME = (
    "Sube el archivo 'Consulta de la Carta central de porte' exportado de iMile "
    "(Exportar todo → Crear archivo de exportación)."
)
_MAX_TAREAS = 20
# Si suben la misma base otra vez (señal mala, doble toque) se devuelve la tarea que ya hay
_REUSAR_TERMINADA = timedelta(minutes=10)
# Tope de toda la consulta en iMile: el navegador es uno solo y lo comparten otros pasos
_TIMEOUT_IMILE_S = 300

Consultar = Callable[[list[str], Callable[[int], None]], Awaitable[list[PaqueteEntrada]]]


@dataclass
class _Tarea:
    tarea_id: str
    archivo: str
    f_emi: date
    seriales: tuple[str, ...]
    estado: str = "consultando_imile"
    consultados: int = 0
    mensaje: str | None = None
    resultado: CargaDespachoResult | None = None
    creada: datetime = field(default_factory=lambda: datetime.now(UTC))
    terminada: datetime | None = None

    def leer(self) -> TareaCargaDespacho:
        return TareaCargaDespacho(
            tarea_id=self.tarea_id, archivo=self.archivo, f_emi=self.f_emi, estado=self.estado,
            total_seriales=len(self.seriales), consultados=self.consultados,
            mensaje=self.mensaje, resultado=self.resultado,
        )


_tareas: "OrderedDict[str, _Tarea]" = OrderedDict()
_en_segundo_plano: set[asyncio.Task] = set()


def armar_resultado(
    archivo: str, f_emi: date, paquetes: list[PaqueteEntrada], resultado: ResultadoGuardado,
    no_encontrados_imile: list[str] | None = None,
) -> CargaDespachoResult:
    direccion_por_serial = {(p.serial or "").strip(): p.direccion for p in paquetes}
    return CargaDespachoResult(
        archivo=archivo,
        f_emi=f_emi,
        total=resultado.total,
        creados=resultado.creados,
        reemplazados=resultado.reemplazados,
        sin_sector=[
            PaqueteSinSector(serial=s, direccion=direccion_por_serial.get(s))
            for s in resultado.seriales_sin_sector
        ],
        devoluciones=len(resultado.seriales_devolucion),
        no_encontrados_imile=no_encontrados_imile or [],
    )


def obtener(tarea_id: str) -> TareaCargaDespacho | None:
    t = _tareas.get(tarea_id)
    return t.leer() if t else None


def _reusable(archivo: str, f_emi: date, seriales: tuple[str, ...]) -> _Tarea | None:
    ahora = datetime.now(UTC)
    for t in reversed(_tareas.values()):
        if t.f_emi != f_emi or set(t.seriales) != set(seriales):
            continue
        if t.terminada is None:
            return t
        if t.estado == "listo" and ahora - t.terminada < _REUSAR_TERMINADA:
            return t
    return None


def iniciar(
    archivo: str, f_emi: date, seriales: list[str], consultar: Consultar | None = None
) -> TareaCargaDespacho:
    seriales_t = tuple(dict.fromkeys(seriales))
    existente = _reusable(archivo, f_emi, seriales_t)
    if existente:
        return existente.leer()

    t = _Tarea(tarea_id=uuid.uuid4().hex, archivo=archivo, f_emi=f_emi, seriales=seriales_t)
    _tareas[t.tarea_id] = t
    while len(_tareas) > _MAX_TAREAS:
        _tareas.popitem(last=False)

    if consultar is None:
        from app.services.imile_consulta_central import imile_consulta_central
        consultar = imile_consulta_central.consultar
    tarea = asyncio.create_task(_correr(t, consultar))
    _en_segundo_plano.add(tarea)  # que el recolector no la borre a mitad
    tarea.add_done_callback(_en_segundo_plano.discard)
    return t.leer()


def _fallar(t: _Tarea, mensaje: str) -> None:
    t.estado = "error"
    t.mensaje = mensaje
    t.terminada = datetime.now(UTC)


async def _correr(t: _Tarea, consultar: Consultar) -> None:
    def avance(n: int) -> None:
        t.consultados = min(n, len(t.seriales))

    try:
        paquetes = await asyncio.wait_for(consultar(list(t.seriales), avance), _TIMEOUT_IMILE_S)
    except TimeoutError:
        logger.warning("Consulta central iMile: sin respuesta en %d s (%s)", _TIMEOUT_IMILE_S, t.archivo)
        return _fallar(t, f"iMile no respondió a tiempo. {AVISO_SUBIR_INFORME}")
    except Exception as exc:  # noqa: BLE001 - en segundo plano: queda en la tarea y en el log
        logger.exception("Consulta central iMile falló (%s)", t.archivo)
        return _fallar(t, f"No se pudo consultar en iMile: {exc}. {AVISO_SUBIR_INFORME}")

    pedidos = set(t.seriales)
    paquetes = [p for p in paquetes if p.serial in pedidos]
    if not paquetes:
        return _fallar(t, f"iMile no encontró ninguna de las {len(t.seriales)} guías. {AVISO_SUBIR_INFORME}")
    encontrados = {p.serial for p in paquetes}
    no_encontrados = [s for s in t.seriales if s not in encontrados]

    t.estado = "sectorizando"
    t.consultados = len(t.seriales)
    try:
        async with AsyncSessionLocal() as db:
            resultado = await guardar_paquetes(db, paquetes, t.f_emi)
    except Exception as exc:  # noqa: BLE001
        logger.exception("No se pudo guardar la base consultada en iMile (%s)", t.archivo)
        return _fallar(t, f"Se consultó iMile pero no se pudo guardar la base: {exc}")

    t.resultado = armar_resultado(t.archivo, t.f_emi, paquetes, resultado, no_encontrados)
    t.estado = "listo"
    t.terminada = datetime.now(UTC)
