from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Response, UploadFile, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require_page
from app.database import get_db
from app.models.devoluciones import Devolucion
from app.schemas.devoluciones import (
    CanceladoItem,
    CanceladosRequest,
    CanceladosResult,
    CargaMasivaDevolucionesResult,
    DevolucionCreate,
    DevolucionDocumentoItem,
    DevolucionDocumentoRequest,
    DevolucionEscaneoRead,
    DevolucionEstadoUpdate,
    DevolucionRead,
    DevolucionUpdate,
    VerificarSerialesRequest,
    VerificarSerialesResult,
)
from app.services.devoluciones_docx import DOCX_MEDIA_TYPE, construir_docx_devolucion
from app.services.devoluciones_pdf import PDF_MEDIA_TYPE, construir_pdf_devolucion
from app.services.devoluciones_service import (
    construir_excel_reporte_devolucion,
    get_devoluciones_del_dia,
    procesar_excel_devoluciones,
    registrar_cancelados,
)
from app.services.excel_utils import XLSX_MEDIA_TYPE
from app.services.verificacion_seriales_service import (
    EXCEL_MEDIA_TYPE,
    clasificar_seriales,
    procesar_excel_verificacion,
)

router = APIRouter(prefix="/api/devoluciones", tags=["devoluciones"])
_auth = Depends(require_page("devoluciones"))
_auth_scan = Depends(require_page("devoluciones_scan"))

# Los archivos de devoluciones son cargues manuales chicos (decenas de filas), no
# dashboards completos: se leen enteros en memoria (sin streaming a disco).
MAX_UPLOAD_BYTES = 20 * 1024 * 1024


@router.get("/", response_model=list[DevolucionRead])
async def list_devoluciones(
    estado: str | None = None,
    q: str | None = None,
    limit: int = Query(default=100, le=500),
    offset: int = 0,
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    query = select(Devolucion).order_by(Devolucion.fecha_actualizacion.desc())
    if estado is not None:
        query = query.where(Devolucion.estado == estado)
    if q:
        patron = f"%{q}%"
        query = query.where(or_(Devolucion.serial.ilike(patron), Devolucion.nombre.ilike(patron)))
    query = query.limit(limit).offset(offset)
    result = await db.execute(query)
    return result.scalars().all()


@router.post("/verificar-seriales", response_model=VerificarSerialesResult)
async def verificar_seriales(
    body: VerificarSerialesRequest, db: AsyncSession = Depends(get_db), _=_auth
):
    # Dedup preservando el orden de entrada.
    seriales: list[str] = []
    vistos: set[str] = set()
    for s in body.seriales:
        s = s.strip()
        if s and s not in vistos:
            vistos.add(s)
            seriales.append(s)
    if not seriales:
        raise HTTPException(status_code=400, detail="No se recibió ningún serial válido")

    items = await clasificar_seriales(seriales, db)

    return VerificarSerialesResult(
        items=items,
        total_devoluciones=sum(1 for i in items if i.clasificacion == "devolucion"),
        total_entregas=sum(1 for i in items if i.clasificacion == "entrega"),
        total_ninguna=sum(1 for i in items if i.clasificacion == "ninguna"),
    )


@router.post("/verificar-seriales-excel")
async def verificar_seriales_excel(
    file: UploadFile, db: AsyncSession = Depends(get_db), _=_auth
):
    fname = (file.filename or "").lower()
    if not fname.endswith(".xlsx"):
        raise HTTPException(status_code=400, detail="Solo se aceptan archivos Excel (.xlsx)")

    contenido = await file.read()
    if len(contenido) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Archivo demasiado grande (máximo {MAX_UPLOAD_BYTES // (1024 * 1024)} MB).",
        )

    try:
        resultado = await procesar_excel_verificacion(contenido, db)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    nombre_archivo = f"seriales_verificados_{date.today().isoformat()}.xlsx"
    return Response(
        content=resultado,
        media_type=EXCEL_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{nombre_archivo}"'},
    )


@router.post("/", response_model=DevolucionRead, status_code=status.HTTP_201_CREATED)
async def crear_devolucion(body: DevolucionCreate, db: AsyncSession = Depends(get_db), _=_auth):
    devolucion = Devolucion(
        serial=body.serial.strip(),
        nombre=body.nombre or None,
        telefono=body.telefono or None,
        direccion=body.direccion or None,
        localidad=body.localidad or None,
        estado=body.estado,
    )
    db.add(devolucion)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=400, detail=f"Ya existe una devolución con el serial '{body.serial}'"
        )
    await db.refresh(devolucion)
    return devolucion


@router.post("/carga-masiva", response_model=CargaMasivaDevolucionesResult)
async def carga_masiva(file: UploadFile, db: AsyncSession = Depends(get_db), _=_auth):
    fname = (file.filename or "").lower()
    if not fname.endswith(".xlsx"):
        raise HTTPException(status_code=400, detail="Solo se aceptan archivos Excel (.xlsx)")

    contenido = await file.read()
    if len(contenido) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Archivo demasiado grande (máximo {MAX_UPLOAD_BYTES // (1024 * 1024)} MB).",
        )

    try:
        return await procesar_excel_devoluciones(contenido, db)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/cancelados", response_model=CanceladosResult)
async def marcar_cancelados(body: CanceladosRequest, db: AsyncSession = Depends(get_db), _=_auth):
    """Paquetes cancelados por la aplicación y retornados al cliente."""
    items = [CanceladoItem(**i) for i in await registrar_cancelados(db, body.seriales)]
    if not items:
        raise HTTPException(status_code=400, detail="No se recibió ningún serial")
    contar = lambda r: sum(1 for i in items if i.resultado == r)  # noqa: E731
    return CanceladosResult(
        items=items,
        nuevos=contar("nuevo"),
        actualizados=contar("actualizado"),
        ya_cancelados=contar("ya_cancelado"),
        invalidos=contar("invalido"),
    )


@router.patch("/{devolucion_id}", response_model=DevolucionRead)
async def actualizar_devolucion(
    devolucion_id: int,
    body: DevolucionUpdate,
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    result = await db.execute(select(Devolucion).where(Devolucion.id == devolucion_id))
    devolucion = result.scalar_one_or_none()
    if devolucion is None:
        raise HTTPException(status_code=404, detail="Devolución no encontrada")

    datos = body.model_dump(exclude_unset=True)
    for campo, valor in datos.items():
        setattr(devolucion, campo, valor)
    # Solo al marcar el estado: corregir un dato de contacto no debe mover la
    # devolución al acta de otro día.
    if datos.get("estado") == "devolucion":
        devolucion.fecha_escaneo = datetime.now(UTC)
    await db.commit()
    await db.refresh(devolucion)
    return devolucion


@router.patch("/serial/{serial}", response_model=DevolucionEscaneoRead)
async def actualizar_estado_por_serial(
    serial: str,
    body: DevolucionEstadoUpdate,
    db: AsyncSession = Depends(get_db),
    _=_auth_scan,
):
    result = await db.execute(select(Devolucion).where(Devolucion.serial == serial))
    devolucion = result.scalar_one_or_none()
    if devolucion is None:
        raise HTTPException(status_code=404, detail="Serial no encontrado en devoluciones")

    estado_anterior = devolucion.estado
    fecha_escaneo_anterior = devolucion.fecha_escaneo
    ya_escaneado = body.estado == "devolucion" and estado_anterior == "devolucion"

    devolucion.estado = body.estado
    if body.estado == "devolucion":
        devolucion.fecha_escaneo = datetime.now(UTC)
    await db.commit()
    await db.refresh(devolucion)

    return DevolucionEscaneoRead(
        **DevolucionRead.model_validate(devolucion).model_dump(),
        ya_escaneado=ya_escaneado,
        escaneado_previamente_en=fecha_escaneo_anterior if ya_escaneado else None,
    )


@router.get("/escaneados-dia", response_model=list[DevolucionRead])
async def escaneados_dia(
    fecha: date = Query(default_factory=date.today),
    db: AsyncSession = Depends(get_db),
    _=_auth_scan,
):
    return await get_devoluciones_del_dia(db, fecha, orden_desc=True)


@router.post("/documento")
async def generar_documento(body: DevolucionDocumentoRequest, _=_auth_scan):
    contenido = construir_docx_devolucion(body.items)
    nombre_archivo = f"acta_devolucion_{date.today().isoformat()}.docx"
    return Response(
        content=contenido,
        media_type=DOCX_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{nombre_archivo}"'},
    )


@router.get("/reporte-dia")
async def reporte_dia(
    fecha: date = Query(default_factory=date.today),
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    devoluciones = await get_devoluciones_del_dia(db, fecha)
    if not devoluciones:
        raise HTTPException(
            status_code=404,
            detail=f"No hay devoluciones marcadas como 'devolucion' el {fecha.isoformat()}.",
        )

    items = [
        DevolucionDocumentoItem(
            serial=d.serial, nombre=d.nombre, direccion=d.direccion, localidad=d.localidad
        )
        for d in devoluciones
    ]
    contenido = construir_pdf_devolucion(items, fecha)
    nombre_archivo = f"acta_devolucion_{fecha.isoformat()}.pdf"
    return Response(
        content=contenido,
        media_type=PDF_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{nombre_archivo}"'},
    )


@router.get("/reporte-dia/word")
async def reporte_dia_word(
    fecha: date = Query(default_factory=date.today),
    db: AsyncSession = Depends(get_db),
    _=_auth_scan,
):
    devoluciones = await get_devoluciones_del_dia(db, fecha)
    if not devoluciones:
        raise HTTPException(
            status_code=404,
            detail=f"No hay devoluciones marcadas como 'devolucion' el {fecha.isoformat()}.",
        )

    items = [
        DevolucionDocumentoItem(
            serial=d.serial, nombre=d.nombre, direccion=d.direccion, localidad=d.localidad
        )
        for d in devoluciones
    ]
    contenido = construir_docx_devolucion(items, fecha=fecha)
    nombre_archivo = f"acta_devolucion_{fecha.isoformat()}.docx"
    return Response(
        content=contenido,
        media_type=DOCX_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{nombre_archivo}"'},
    )


@router.get("/reporte-dia/excel")
async def reporte_dia_excel(
    fecha: date = Query(default_factory=date.today),
    db: AsyncSession = Depends(get_db),
    _=_auth_scan,
):
    devoluciones = await get_devoluciones_del_dia(db, fecha)
    if not devoluciones:
        raise HTTPException(
            status_code=404,
            detail=f"No hay devoluciones marcadas como 'devolucion' el {fecha.isoformat()}.",
        )

    contenido = construir_excel_reporte_devolucion(fecha, devoluciones)
    nombre_archivo = f"acta_devolucion_{fecha.isoformat()}.xlsx"
    return Response(
        content=contenido,
        media_type=XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{nombre_archivo}"'},
    )
