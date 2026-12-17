from datetime import date

import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require_page
from app.config import settings
from app.database import get_db
from app.schemas.tiempo_entrega import TiempoEntregaResponse, TrackingCorrida, TrackingPendientes
from app.services import imile_tracking
from app.services import tiempo_entrega_service as svc
from app.services.excel_utils import XLSX_MEDIA_TYPE

router = APIRouter(prefix="/api/tiempo-entrega", tags=["tiempo-entrega"])
_auth = Depends(require_page("tiempo_entrega"))

_MAX_DIAS = 366
# Tope de guías por corrida del botón (~2,5 s c/u en iMile: 3000 ≈ 2 horas)
_MAX_GUIAS_BOTON = 3000
logger = logging.getLogger(__name__)
_tarea: asyncio.Task | None = None  # referencia para que el GC no corte la corrida


def _validar(desde: date, hasta: date) -> None:
    if hasta < desde:
        raise HTTPException(status_code=400, detail="La fecha final es anterior a la inicial")
    if (hasta - desde).days > _MAX_DIAS:
        raise HTTPException(status_code=400, detail="El rango no puede pasar de un año")


@router.get("", response_model=TiempoEntregaResponse)
async def listar(
    desde: date = Query(...),
    hasta: date = Query(...),
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    _validar(desde, hasta)
    guias = await svc.listar(db, desde, hasta)
    return TiempoEntregaResponse(
        desde=desde, hasta=hasta, ans_horas=svc.ANS_HORAS,
        ans_24_horas=svc.ANS_24_HORAS, meta_24_porcentaje=svc.META_24_PORCENTAJE,
        descuento_horas=svc.DESCUENTO_HORAS,
        descuento_reprogramacion_horas=svc.DESCUENTO_REPROGRAMACION_HORAS,
        resumen=svc.resumir(guias), por_zona=svc.resumir_por_zona(guias), guias=guias,
    )


@router.get("/excel")
async def excel(
    desde: date = Query(...),
    hasta: date = Query(...),
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    _validar(desde, hasta)
    guias = await svc.listar(db, desde, hasta)
    contenido = svc.construir_excel(guias, desde, hasta)
    return Response(
        content=contenido,
        media_type=XLSX_MEDIA_TYPE,
        headers={"Content-Disposition":
                 f'attachment; filename="tiempo_entrega_{desde.isoformat()}_{hasta.isoformat()}.xlsx"'},
    )


# ── Botón "Consultar tracking pendiente" ─────────────────────────────────────

@router.get("/tracking/pendientes", response_model=TrackingPendientes)
async def tracking_pendientes(
    desde: date = Query(...),
    hasta: date = Query(...),
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    _validar(desde, hasta)
    return {"pendientes": await imile_tracking.contar_pendientes(db, desde, hasta),
            "activo": settings.imile_tracking_activo}


@router.post("/tracking", response_model=TrackingCorrida, status_code=status.HTTP_202_ACCEPTED)
async def consultar_tracking(
    desde: date = Query(...),
    hasta: date = Query(...),
    _=_auth,
):
    """Consulta en iMile (solo lectura) el tracking de las guías del rango que aún no lo
    tienen, con las mismas reglas que la corrida automática. Corre en segundo plano; el
    avance se ve en GET /tracking/estado."""
    global _tarea
    _validar(desde, hasta)
    if not settings.imile_tracking_activo:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="La consulta de tracking en iMile está apagada (IMILE_TRACKING_ACTIVO)")
    if imile_tracking.corrida_en_curso():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="Ya hay una consulta de tracking en curso; espera a que termine")
    _tarea = asyncio.create_task(_correr_tracking(desde, hasta))
    await asyncio.sleep(0)  # que la corrida tome el candado antes de responder
    return imile_tracking.ultima_corrida


async def _correr_tracking(desde: date, hasta: date) -> None:
    try:
        await imile_tracking.completar_tracking_pendiente(limite=_MAX_GUIAS_BOTON, desde=desde, hasta=hasta)
    except Exception:  # en segundo plano: que no tumbe nada, solo queda en el log
        logger.exception("No se pudo completar el tracking de iMile (botón)")


@router.get("/tracking/estado", response_model=TrackingCorrida)
async def tracking_estado(_=_auth):
    return imile_tracking.ultima_corrida
