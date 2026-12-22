import logging
import os
import tempfile
import zlib

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require_page
from app.config import settings
from app.database import get_db
from app.models.ordenes import Orden
from app.schemas.ordenes import CargaMasivaResult, OrdenCreate, OrdenRead, OrdenUpdate
from app.services.imile_tracking import completar_tracking_pendiente
from app.services.gestion_guias import actualizar_desde_guias
from app.services.ordenes_service import procesar_csv

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/ordenes", tags=["ordenes"])
_auth = Depends(require_page("ordenes"))

# El procesamiento es por chunks, así que la memoria no depende del tamaño del
# archivo; el tope existe por tiempo: más de esto no alcanza a terminar dentro del
# proxy_read_timeout de nginx (600s).
MAX_UPLOAD_BYTES = 150 * 1024 * 1024
BLOQUE_LECTURA = 1024 * 1024


async def _bloques(file: UploadFile, gz: bool):
    """Contenido del archivo en bloques de hasta BLOQUE_LECTURA, descomprimido si es .gz. Nunca
    expande más de un bloque a la vez: quien lo lee corta al pasar el tope, así que un .gz
    pequeño que se infla a varios GB no llena ni la memoria ni el disco."""
    if not gz:
        while bloque := await file.read(BLOQUE_LECTURA):
            yield bloque
        return
    d = zlib.decompressobj(wbits=31)  # 31 = gzip
    try:
        while comprimido := await file.read(BLOQUE_LECTURA):
            while comprimido and not d.eof:
                if bloque := d.decompress(comprimido, BLOQUE_LECTURA):
                    yield bloque
                comprimido = d.unconsumed_tail
        while not d.eof and (bloque := d.decompress(b"", BLOQUE_LECTURA)):
            yield bloque
    except zlib.error as exc:
        raise HTTPException(status_code=400, detail="El archivo comprimido está dañado") from exc
    if not d.eof:
        raise HTTPException(status_code=400, detail="El archivo comprimido llegó incompleto")


@router.get("/", response_model=list[OrdenRead])
async def list_ordenes(
    cliente_id: int | None = None,
    estado: str | None = None,
    facturado: bool | None = None,
    fecha_desde: str | None = None,
    fecha_hasta: str | None = None,
    limit: int = Query(default=100, le=500),
    offset: int = 0,
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    q = select(Orden).order_by(Orden.fecha_recepcion.desc()).limit(limit).offset(offset)
    if cliente_id is not None:
        q = q.where(Orden.cliente_id == cliente_id)
    if estado is not None:
        q = q.where(Orden.estado == estado)
    if facturado is not None:
        q = q.where(Orden.facturado == facturado)
    if fecha_desde:
        q = q.where(Orden.fecha_recepcion >= fecha_desde)
    if fecha_hasta:
        q = q.where(Orden.fecha_recepcion <= fecha_hasta)
    result = await db.execute(q)
    return result.scalars().all()


@router.post("/", response_model=OrdenRead, status_code=status.HTTP_201_CREATED)
async def create_orden(body: OrdenCreate, db: AsyncSession = Depends(get_db), _=_auth):
    orden = Orden(**body.model_dump())
    orden.cantidad_recibido = body.cantidad_total
    db.add(orden)
    await db.commit()
    await db.refresh(orden)
    return orden


@router.get("/{orden_id}", response_model=OrdenRead)
async def get_orden(orden_id: int, db: AsyncSession = Depends(get_db), _=_auth):
    result = await db.execute(select(Orden).where(Orden.id == orden_id))
    orden = result.scalar_one_or_none()
    if orden is None:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    return orden


@router.put("/{orden_id}", response_model=OrdenRead)
async def update_orden(
    orden_id: int, body: OrdenUpdate, db: AsyncSession = Depends(get_db), _=_auth
):
    result = await db.execute(select(Orden).where(Orden.id == orden_id))
    orden = result.scalar_one_or_none()
    if orden is None:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(orden, field, value)
    await db.commit()
    await db.refresh(orden)
    return orden


@router.delete("/{orden_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_orden(orden_id: int, db: AsyncSession = Depends(get_db), _=_auth):
    result = await db.execute(select(Orden).where(Orden.id == orden_id))
    orden = result.scalar_one_or_none()
    if orden is None:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    orden.estado = "anulada"
    await db.commit()


@router.post("/carga-masiva", response_model=CargaMasivaResult)
async def carga_masiva(
    file: UploadFile,
    background: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    fname = (file.filename or "").lower()
    # La página manda los CSV grandes en gzip (frontend/src/utils/comprimir.ts)
    gz = fname.endswith(".csv.gz")
    if gz:
        fname = fname.removesuffix(".gz")
    if not fname.endswith((".csv", ".xlsx")):
        raise HTTPException(status_code=400, detail="Solo se aceptan archivos CSV o Excel (.xlsx)")

    # El archivo se vuelca a disco en bloques en lugar de a memoria: un dashboard
    # completo (300 MB) leído con file.read() tumbaba el contenedor por OOM antes
    # de llegar a validar el tamaño.
    ext = ".xlsx" if fname.endswith(".xlsx") else ".csv"
    tmp = tempfile.NamedTemporaryFile(suffix=ext, delete=False)
    subido = 0
    try:
        async for bloque in _bloques(file, gz):
            subido += len(bloque)
            if subido > MAX_UPLOAD_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=(
                        f"Archivo demasiado grande (máximo {MAX_UPLOAD_BYTES // (1024 * 1024)} MB). "
                        "Genera el dashboard con una ventana de fechas más corta "
                        "(updateDashboard.py --dias 60)."
                    ),
                )
            tmp.write(bloque)
        tmp.close()
        resultado = await procesar_csv(tmp.name, db, filename=fname)
        # Las guías entregadas que trajo el informe Delivered quedan sin tracking: se
        # consulta en iMile después de responder (llegada a la estación y novedades)
        if settings.imile_tracking_activo:
            background.add_task(_completar_tracking)
        return resultado
    finally:
        tmp.close()
        os.unlink(tmp.name)



@router.post("/actualizar-desde-guias", response_model=CargaMasivaResult)
async def actualizar_gestion_desde_guias(
    dias: int = Query(60, ge=1, le=180),
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    """La carga del dashboard sin archivo: arma las filas desde operacion.guias con los
    mismos ajustes de updateDashboard.py y las procesa igual que /carga-masiva.

    Solo con GESTION_FUENTE=guias: mientras la fuente sea el CSV, nada escribe en
    seriales_gestion desde operacion.guias (la bandera cubre todo el cambio, lección del #114).
    """
    if settings.gestion_fuente != "guias":
        raise HTTPException(
            status_code=409,
            detail="La gestión todavía se carga con dashboard.csv (GESTION_FUENTE=csv).",
        )
    return await actualizar_desde_guias(db, dias)


async def _completar_tracking() -> None:
    try:
        await completar_tracking_pendiente()
    except Exception:  # en segundo plano: que no tumbe nada, solo queda en el log
        logger.exception("No se pudo completar el tracking de iMile")
