from dataclasses import asdict
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require_page
from app.config import settings
from app.database import get_db
from app.schemas.paquetes_despacho import (
    CargaDespachoResult,
    CorregirDireccionRequest,
    DestinoPaquete,
    PaqueteDespachoRead,
    TareaCargaDespacho,
)
from app.services import carga_despacho_imile
from app.services.excel_utils import XLSX_MEDIA_TYPE
from app.services.paquetes_despacho_service import (
    ColumnasFaltantesError,
    buscar_destino,
    corregir_direccion,
    exportar_csv,
    exportar_devoluciones,
    exportar_excel,
    guardar_paquetes,
    leer_excel_despacho,
    leer_seriales_despacho,
    listar_paquetes,
)

router = APIRouter(prefix="/api/paquetes-despacho", tags=["paquetes-despacho"])
_auth = Depends(require_page("paquetes_despacho"))
# Quien escanea tulas (rol mensajero) o asigna zonas también necesita ver el destino de
# cada paquete; la pantalla /consultar-paquete la ve quien tenga cualquiera de los 3 pasos
_auth_destino = Depends(require_page("paquetes_despacho", "escaneo_tulas", "asignacion_zonas"))

# Una base de despacho diaria pesa unos cientos de KB; el límite solo evita abusos
MAX_UPLOAD_BYTES = 20 * 1024 * 1024


@router.post("/cargar", response_model=CargaDespachoResult)
async def cargar(
    file: UploadFile,
    f_emi: date = Form(...),
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    nombre = file.filename or ""
    if not nombre.lower().endswith(".xlsx"):
        raise HTTPException(status_code=400, detail="Solo se aceptan archivos Excel (.xlsx)")

    contenido = await file.read()
    if len(contenido) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Archivo demasiado grande (máximo {MAX_UPLOAD_BYTES // (1024 * 1024)} MB).",
        )

    try:
        paquetes = leer_excel_despacho(contenido)
    except ColumnasFaltantesError as e:
        # Base que solo trae "Waybill No.": el resto se trae de iMile en segundo plano (202)
        seriales = leer_seriales_despacho(contenido)
        if seriales:
            if not settings.imile_consulta_central_activa:
                raise HTTPException(
                    status_code=400,
                    detail="Este archivo solo trae las guías y la consulta en iMile está apagada. "
                    + carga_despacho_imile.AVISO_SUBIR_INFORME,
                )
            tarea = carga_despacho_imile.iniciar(nombre, f_emi, seriales)
            return JSONResponse(status_code=202, content=tarea.model_dump(mode="json"))
        raise HTTPException(
            status_code=400,
            detail={
                "mensaje": str(e),
                "faltantes": e.faltantes,
                "columnas_archivo": e.columnas_archivo,
            },
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    resultado = await guardar_paquetes(db, paquetes, f_emi)
    return carga_despacho_imile.armar_resultado(nombre, f_emi, paquetes, resultado)


@router.get("/cargar/{tarea_id}", response_model=TareaCargaDespacho)
async def estado_carga(tarea_id: str, _=_auth):
    """Estado de una carga que se está completando con iMile (POST /cargar respondió 202)."""
    tarea = carga_despacho_imile.obtener(tarea_id)
    if tarea is None:
        raise HTTPException(
            status_code=404,
            detail="Esa carga ya no está (el servidor se reinició). Vuelve a subir la base.",
        )
    return tarea


@router.get("/", response_model=list[PaqueteDespachoRead])
async def listar(
    f_emi: date,
    zona: str | None = None,
    solo_sin_sector: bool = False,
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    return await listar_paquetes(db, f_emi, zona=zona, solo_sin_sector=solo_sin_sector)


@router.get("/destino/{serial}", response_model=DestinoPaquete)
async def destino(serial: str, db: AsyncSession = Depends(get_db), _=_auth_destino):
    """Al escanear un paquete: últimos 4 dígitos, dirección, localidad y zona (Paso 2.6)."""
    return asdict(await buscar_destino(db, serial))


@router.patch("/{serial}/direccion", response_model=PaqueteDespachoRead)
async def corregir(
    serial: str,
    body: CorregirDireccionRequest,
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    paquete = await corregir_direccion(db, serial, body.direccion)
    if paquete is None:
        raise HTTPException(status_code=404, detail="Serial no encontrado")
    return paquete


@router.get("/devoluciones")
async def devoluciones(f_emi: date, db: AsyncSession = Depends(get_db), _=_auth):
    """Excel de las devoluciones del día (paquetes fuera de zona), para descargar en el celular."""
    paquetes = await listar_paquetes(db, f_emi, solo_devoluciones=True)
    return Response(
        content=exportar_devoluciones(paquetes),
        media_type=XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="devoluciones_{f_emi.isoformat()}.xlsx"'},
    )


@router.get("/exportar")
async def exportar(
    f_emi: date,
    formato: Literal["xlsx", "csv"] = "xlsx",
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    paquetes = await listar_paquetes(db, f_emi)
    nombre = f"paquetes_sectorizados_{f_emi.isoformat()}.{formato}"
    if formato == "csv":
        contenido, media_type = exportar_csv(paquetes), "text/csv"
    else:
        contenido, media_type = exportar_excel(paquetes, f_emi), XLSX_MEDIA_TYPE
    return Response(
        content=contenido,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{nombre}"'},
    )
