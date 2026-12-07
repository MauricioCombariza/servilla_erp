import logging
import smtplib
from datetime import date, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require_page
from app.auth.sesiones import ip_de
from app.database import get_db
from app.models.personal import Personal, PersonalContactoSeguimiento
from app.schemas.pendientes_entrega import (
    ContactosCourier,
    ContactoSeguimientoCreate,
    ContactoSeguimientoRead,
    EnvioPreview,
    EnvioRequest,
    EnvioResultado,
    PendientesEntregaResumen,
    ResumenMensualResponse,
)
from app.services import cifrado_s6, pendientes_envio_service
from app.services.correo_envio import CorreoNoConfigurado
from app.services.pendientes_entrega_service import (
    Acceso,
    completar_datos_personales,
    construir_excel_courier,
    construir_excel_mensual,
    dias_corte_tipo,
    get_pendientes_courier_individual,
    get_pendientes_mes,
    get_pendientes_por_personal,
    get_resumen_mensual,
    mes_label_desde_anomes,
    nombre_archivo_excel,
)

router = APIRouter(prefix="/api/pendientes-entrega", tags=["pendientes-entrega"])
_auth = Depends(require_page("pendientes_entrega"))
_envio = require_page("pendientes_entrega_envio")
logger = logging.getLogger(__name__)

_SIN_LLAVES = "Los pendientes con nombre y dirección no están disponibles (faltan las llaves)."


def _acceso(request: Request, usuario: dict, modo: str, termino: str) -> Acceso:
    return Acceso(usuario=usuario, ip=ip_de(request), equipo=request.headers.get("user-agent"),
                  modo=modo, termino=termino)

TipoPersonalPendientes = Literal["courier_externo", "mensajero"]


@router.get("/resumen", response_model=PendientesEntregaResumen)
async def get_resumen(
    tipo: TipoPersonalPendientes = Query(...),
    dias_corte: int | None = Query(default=None, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    personas = await get_pendientes_por_personal(db, tipo, dias_corte)
    corte_desde = (date.today() - timedelta(days=dias_corte_tipo(tipo, dias_corte))).isoformat()
    return PendientesEntregaResumen(tipo_personal=tipo, corte_desde=corte_desde, personas=personas)


@router.get("/resumen-mensual", response_model=ResumenMensualResponse)
async def get_resumen_mensual_endpoint(
    dias_corte: int | None = Query(default=None, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    meses = await get_resumen_mensual(db, dias_corte)
    # Corte más largo (courier externo); los mensajeros se recortan a su propio corte
    dias = max(dias_corte_tipo(t, dias_corte) for t in ("courier_externo", "mensajero"))
    corte_desde = (date.today() - timedelta(days=dias)).isoformat()
    return ResumenMensualResponse(corte_desde=corte_desde, meses=meses)


@router.get("/excel-mensual")
async def descargar_excel_mensual(
    request: Request,
    anomes: str = Query(..., pattern=r"^\d{4}\.\d{2}$"),
    dias_corte: int | None = Query(default=None, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
    usuario: dict = _auth,
):
    filas = await get_pendientes_mes(db, anomes, dias_corte)
    if not filas:
        raise HTTPException(status_code=404, detail="No hay pendientes para ese mes.")
    try:
        await completar_datos_personales(db, filas, _acceso(request, usuario, "excel_mensual", f"mes {anomes}"))
    except cifrado_s6.SinLlaves:
        raise HTTPException(status_code=503, detail=_SIN_LLAVES)
    mes_label = mes_label_desde_anomes(anomes) or anomes
    contenido = construir_excel_mensual(mes_label, filas)
    filename = f"pendientes_{anomes.replace('.', '_')}.xlsx"
    return Response(
        content=contenido,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ── Contactos de seguimiento y envío de correos ───────────────────────────────

@router.get("/contactos", response_model=list[ContactosCourier])
async def listar_contactos(
    tipo: TipoPersonalPendientes = Query(default="courier_externo"),
    db: AsyncSession = Depends(get_db),
    _=Depends(_envio),
):
    return await pendientes_envio_service.listar_contactos(db, tipo)


@router.post("/personal/{personal_id}/contactos", response_model=ContactoSeguimientoRead, status_code=201)
async def crear_contacto(
    personal_id: int,
    body: ContactoSeguimientoCreate,
    db: AsyncSession = Depends(get_db),
    _=Depends(_envio),
):
    if await db.get(Personal, personal_id) is None:
        raise HTTPException(status_code=404, detail="No existe esa persona.")
    email = body.email.strip()
    repetido = await db.scalar(
        select(PersonalContactoSeguimiento.id).where(
            PersonalContactoSeguimiento.personal_id == personal_id,
            func.lower(PersonalContactoSeguimiento.email) == email.lower(),
        )
    )
    if repetido is not None:
        raise HTTPException(status_code=409, detail="Ese correo ya está registrado para este courier.")
    contacto = PersonalContactoSeguimiento(
        personal_id=personal_id, nombre=(body.nombre or "").strip() or None, email=email,
    )
    db.add(contacto)
    await db.commit()
    await db.refresh(contacto)
    return ContactoSeguimientoRead(id=contacto.id, nombre=contacto.nombre, email=contacto.email)


@router.delete("/contactos/{contacto_id}", status_code=204)
async def borrar_contacto(
    contacto_id: int,
    db: AsyncSession = Depends(get_db),
    _=Depends(_envio),
):
    contacto = await db.get(PersonalContactoSeguimiento, contacto_id)
    if contacto is None:
        raise HTTPException(status_code=404, detail="No existe ese contacto.")
    await db.delete(contacto)
    await db.commit()
    return Response(status_code=204)


@router.get("/envio/preview", response_model=EnvioPreview)
async def preview_envio(
    tipo: TipoPersonalPendientes = Query(default="courier_externo"),
    dias_corte: int | None = Query(default=None, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
    _=Depends(_envio),
):
    return await pendientes_envio_service.preview(db, tipo, dias_corte)


@router.post("/envio", response_model=EnvioResultado)
async def enviar_correos(
    body: EnvioRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(_envio),
):
    try:
        return await pendientes_envio_service.enviar(
            db, body.tipo, body.dias_corte, body.codigos, user["id"],
            acceso=_acceso(request, user, "envio_correo", body.tipo),
        )
    except cifrado_s6.SinLlaves:
        raise HTTPException(status_code=503, detail=_SIN_LLAVES)
    except CorreoNoConfigurado as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except smtplib.SMTPAuthenticationError:
        logger.exception("SMTP rechazó el inicio de sesión")
        raise HTTPException(
            status_code=502,
            detail="Google rechazó la contraseña de aplicación del correo remitente. No se envió ningún correo.",
        )
    except (smtplib.SMTPException, OSError) as exc:
        logger.exception("No se pudo conectar al servidor de correo")
        raise HTTPException(
            status_code=502, detail=f"No se pudo conectar al servidor de correo: {exc}. No se envió ningún correo.",
        )


@router.get("/{codigo}/excel")
async def descargar_excel(
    codigo: str,
    request: Request,
    tipo: TipoPersonalPendientes = Query(...),
    dias_corte: int | None = Query(default=None, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
    usuario: dict = _auth,
):
    resultado = await get_pendientes_courier_individual(db, codigo, tipo, dias_corte)
    if resultado is None:
        raise HTTPException(
            status_code=404,
            detail="No se encontró personal activo con ese código y tipo.",
        )
    persona, filas = resultado
    try:
        await completar_datos_personales(db, filas, _acceso(request, usuario, "excel_courier", f"{tipo} {codigo}"))
    except cifrado_s6.SinLlaves:
        raise HTTPException(status_code=503, detail=_SIN_LLAVES)
    contenido = construir_excel_courier(persona.nombre_completo, filas)
    return Response(
        content=contenido,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{nombre_archivo_excel(persona)}"'},
    )
