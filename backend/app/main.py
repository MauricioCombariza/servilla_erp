import asyncio
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.auth.router import router as auth_router
from app.routers.clientes import router as clientes_router
from app.routers.facturacion import router as facturacion_router
from app.routers.buscar import router as buscar_router
from app.routers.flujo import router as flujo_router
from app.routers.gastos import router as gastos_router
from app.routers.liquidaciones import router as liquidaciones_router
from app.routers.transporte import router as transporte_router
from app.routers.pagos_ciudades import router as pagos_ciudades_router
from app.routers.gestiones import router as gestiones_router
from app.routers.labores import router as labores_router
from app.routers.nomina import router as nomina_router
from app.routers.ordenes import router as ordenes_router
from app.routers.reportes import router as reportes_router
from app.routers.personal import router as personal_router
from app.routers.direcciones import router as direcciones_router
from app.routers.pendientes_entrega import router as pendientes_entrega_router
from app.routers.escaneos_carryt import router as escaneos_carryt_router
from app.routers.escaneos_imile_offload import router as escaneos_imile_offload_router
from app.routers.usuarios_admin import router as usuarios_admin_router
from app.routers.claves_externas import router as claves_externas_router
from app.routers.devoluciones import router as devoluciones_router
from app.routers.geocercas import router as geocercas_router
from app.routers.paquetes_despacho import router as paquetes_despacho_router
from app.routers.imile_sesion import router as imile_sesion_router
from app.routers.tulas import router as tulas_router
from app.routers.vista_zonas import router as vista_zonas_router
from app.routers.asignacion_zonas import router as asignacion_zonas_router
from app.routers.asignacion_zonas import router_qr as asignacion_qr_router
from app.routers.imagenes import router as imagenes_router
from app.routers.generar_dat import router as generar_dat_router
from app.routers.paquetes_estancados import router as paquetes_estancados_router
from app.routers.seguimiento import router as seguimiento_router
from app.routers.tiempo_entrega import router as tiempo_entrega_router
from app.routers.consulta_ordenes import router as consulta_ordenes_router
from app.routers.cajonera import router as cajonera_router
from app.routers.escaneo_guias import router as escaneo_guias_router
from app.routers.ingreso_ordenes import router as ingreso_ordenes_router
from app.config import settings
from app.database import AsyncSessionLocal, engine
from app.services.imile_automation import imile_automation
from app.services.imile_sesion import imile_sesion
from app.services import etl_guias, gestion_guias

# Sin configurar, Python solo muestra WARNING o más: el avance del tracking de iMile (INFO)
# no se veía en `docker logs` y no había cómo saber si estaba corriendo (2026-11-20).
# Lo mismo para el ETL de operacion.guias.
for _nombre in ("app.services.imile_tracking", "app.services.etl_guias", "app.services.gestion_guias"):
    _log = logging.getLogger(_nombre)
    if not _log.handlers:
        _manejador = logging.StreamHandler()
        _manejador.setFormatter(logging.Formatter("%(levelname)s:     %(name)s: %(message)s"))
        _log.addHandler(_manejador)
        _log.setLevel(logging.INFO)
        _log.propagate = False


@asynccontextmanager
async def lifespan(app: FastAPI):
    tareas = []
    if settings.etl_guias_activo and settings.environment != "test":
        tareas.append(asyncio.create_task(etl_guias.ciclo(engine, al_terminar=gestion_guias.despues_del_etl)))
        # Gestión de seriales desde operacion.guias: solo actúa con GESTION_FUENTE=guias
        tareas.append(asyncio.create_task(gestion_guias.ciclo(AsyncSessionLocal)))
    yield
    for tarea in tareas:
        tarea.cancel()
        with suppress(asyncio.CancelledError):
            await tarea
    await imile_automation.shutdown()
    await imile_sesion.cerrar()
    await engine.dispose()


app = FastAPI(
    title="Servilla ERP",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(clientes_router)
app.include_router(personal_router)
app.include_router(ordenes_router)
app.include_router(facturacion_router)
app.include_router(gestiones_router)
app.include_router(reportes_router)
app.include_router(gastos_router)
app.include_router(liquidaciones_router)
app.include_router(transporte_router)
app.include_router(pagos_ciudades_router)
app.include_router(nomina_router)
app.include_router(labores_router)
app.include_router(buscar_router)
app.include_router(flujo_router)
app.include_router(direcciones_router)
app.include_router(pendientes_entrega_router)
app.include_router(escaneos_carryt_router)
app.include_router(escaneos_imile_offload_router)
app.include_router(usuarios_admin_router)
app.include_router(claves_externas_router)
app.include_router(devoluciones_router)
app.include_router(geocercas_router)
app.include_router(paquetes_despacho_router)
app.include_router(imile_sesion_router)
app.include_router(tulas_router)
app.include_router(vista_zonas_router)
app.include_router(asignacion_zonas_router)
app.include_router(asignacion_qr_router)
app.include_router(imagenes_router)
app.include_router(generar_dat_router)
app.include_router(paquetes_estancados_router)
app.include_router(seguimiento_router)
app.include_router(tiempo_entrega_router)
app.include_router(consulta_ordenes_router)
app.include_router(ingreso_ordenes_router)
app.include_router(cajonera_router)
app.include_router(escaneo_guias_router)


@app.get("/health")
async def health():
    return {"status": "ok", "environment": settings.environment}
