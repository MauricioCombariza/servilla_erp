import base64
import json
import logging
import re
from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require_page
from app.auth.sesiones import ip_de
from app.config import settings
from app.database import get_db
from app.schemas.generar_dat import (
    DatOrdenCompleta,
    FormatoServillaResult,
    GenerarDatResult,
    InformeGlobalResult,
    ItemInformeGlobal,
    OrdenCompletaResult,
    SerialError,
    SerialPorRevisar,
)
from app.services import cifrado_s6, generar_dat_guias, guias_consulta
from app.services.bases_web import fetch_histo_orden
from app.services.excel_utils import XLSX_MEDIA_TYPE
from app.services.formato_servilla_service import generar_formato_servilla
from app.services.generar_dat_service import (
    INFORME_DEFAULT,
    TIPO_CENTRALIZADO,
    TIPO_TERCEROS,
    TIPOS_INFORME,
    construir_excel_errores,
    construir_formato_excel,
    generar_dat,
)
from app.services.informe_global_service import TIPOS as TIPOS_INFORME_GLOBAL
from app.services.informe_global_service import ItemInforme, generar_informe_global
from app.services.orden_completa_service import (
    construir_excel_por_revisar,
    generar_dats_orden_completa,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/generar-dat", tags=["generar-dat"])
_auth = Depends(require_page("generar_dat"))

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_ARCHIVOS = 5
MAX_DAT = 10


def _validar_orden(orden: str) -> str:
    orden = orden.strip()
    if not re.fullmatch(r"\d{1,10}", orden):
        raise HTTPException(status_code=400, detail="Número de orden inválido")
    return orden


async def _consultar_orden(orden: str, db: AsyncSession, request: Request, usuario: dict) -> list[dict]:
    """Filas de la orden: de bases_web.histo o, con GENERAR_DAT_FUENTE=guias, de operacion.guias
    (paso 7). Con guias se descifran cédula y nombre de esa orden y la consulta queda en
    audit.accesos (S4) en la misma transacción: si no se puede registrar, no se devuelve nada."""
    if settings.generar_dat_fuente == "bases_web":
        try:
            return await fetch_histo_orden(orden)
        except Exception as exc:
            logger.error("Error consultando la orden %s en bases_web.histo: %s", orden, exc)
            raise HTTPException(status_code=502, detail="No se pudo consultar bases_web")
    try:
        llaves = cifrado_s6.cargar()
    except cifrado_s6.SinLlaves:
        raise HTTPException(status_code=503, detail="Generar DAT no está disponible (faltan las llaves)")
    c = await db.connection()
    filas = await generar_dat_guias.filas_orden(c, llaves, orden)
    await guias_consulta.registrar_acceso(
        c, usuario=usuario, ip=ip_de(request), equipo=request.headers.get("user-agent"),
        recurso=generar_dat_guias.RECURSO, modo="orden", termino=orden,
        seriales=sorted({str(f["serial"]).strip() for f in filas if f.get("serial")}),
    )
    await db.commit()
    return filas


def _normalizar_fecha(fecha: str) -> str:
    """Acepta AAAA-MM-DD (input date) o AAAAMMDD y devuelve AAAAMMDD."""
    fecha = fecha.strip()
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(fecha, fmt).strftime("%Y%m%d")
        except ValueError:
            continue
    raise HTTPException(status_code=400, detail="Fecha inicial inválida (use AAAA-MM-DD)")


def _validar_informe(informe: str) -> str:
    informe = informe.strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", informe):
        raise HTTPException(status_code=400, detail="El nombre del informe debe tener 3 letras (p. ej. CON, CLP)")
    return informe


async def _leer_xlsx(f: UploadFile) -> tuple[str, bytes]:
    nombre = f.filename or "archivo"
    if not nombre.lower().endswith(".xlsx"):
        raise HTTPException(status_code=400, detail=f"{nombre}: solo se aceptan archivos .xlsx")
    contenido = await f.read()
    if len(contenido) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"{nombre}: demasiado grande (máximo {MAX_UPLOAD_BYTES // (1024 * 1024)} MB)",
        )
    return nombre, contenido


@router.get("/formato")
async def descargar_formato(_=_auth):
    return Response(
        content=construir_formato_excel(),
        media_type=XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": 'attachment; filename="formato_generar_dat.xlsx"'},
    )


@router.post("/formato-servilla", response_model=FormatoServillaResult)
async def formato_servilla(
    request: Request,
    orden: str = Form(...),
    usuario: dict = _auth,
    db: AsyncSession = Depends(get_db),
):
    orden = _validar_orden(orden)
    filas_histo = await _consultar_orden(orden, db, request, usuario)
    try:
        resultado = generar_formato_servilla(orden, filas_histo)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return FormatoServillaResult(
        orden=orden,
        filas=resultado.filas,
        excluidos=resultado.excluidos,
        nombre=resultado.nombre,
        excel_base64=base64.b64encode(resultado.contenido).decode(),
        por_revisar=[SerialPorRevisar(**s) for s in resultado.por_revisar],
    )


@router.post("", response_model=GenerarDatResult)
async def generar(
    request: Request,
    orden: str = Form(...),
    fecha_ini: str = Form(...),
    tipo: str = Form("centralizado"),
    informe: str = Form(INFORME_DEFAULT),
    files: list[UploadFile] = File(...),
    usuario: dict = _auth,
    db: AsyncSession = Depends(get_db),
):
    orden = _validar_orden(orden)
    fecha = _normalizar_fecha(fecha_ini)
    tipo = tipo.strip().lower()
    if tipo not in TIPOS_INFORME:
        raise HTTPException(status_code=400, detail="Tipo de informe inválido (centralizado o terceros)")
    informe = _validar_informe(informe)

    if not files:
        raise HTTPException(status_code=400, detail="Sube al menos un archivo Excel")
    if len(files) > MAX_ARCHIVOS:
        raise HTTPException(status_code=400, detail=f"Máximo {MAX_ARCHIVOS} archivos")

    archivos = [await _leer_xlsx(f) for f in files]

    filas_histo = await _consultar_orden(orden, db, request, usuario)

    try:
        resultado = generar_dat(orden, fecha, archivos, filas_histo, tipo, informe)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    errores_b64 = None
    nombre_errores = None
    if resultado.errores:
        nombre_errores = f"errores_dat_{orden}_{fecha}.xlsx"
        errores_b64 = base64.b64encode(construir_excel_errores(orden, resultado.errores)).decode()

    return GenerarDatResult(
        orden=orden,
        fecha_ini=fecha,
        tipo=tipo,
        informe=informe,
        registros=resultado.registros,
        seriales_excel=resultado.seriales_excel,
        seriales_orden=resultado.seriales_orden,
        nombre_dat=resultado.nombre_dat,
        dat_base64=base64.b64encode(resultado.contenido_dat).decode(),
        errores=[SerialError(**e) for e in resultado.errores],
        nombre_errores=nombre_errores,
        errores_base64=errores_b64,
        no_encontrados_en_orden=resultado.no_encontrados_en_orden,
        duplicados_en_excel=resultado.duplicados_en_excel,
    )


@router.post("/orden-completa", response_model=OrdenCompletaResult)
async def orden_completa(
    fecha_ini: str = Form(...),
    informe_centralizado: str = Form("CON"),
    informe_terceros: str = Form("CON"),
    file: UploadFile = File(...),
    _=_auth,
):
    """Los .dat centralizado y terceros desde el Excel de la orden completa (sin bases_web)."""
    fecha = _normalizar_fecha(fecha_ini)
    informes = {
        TIPO_CENTRALIZADO: _validar_informe(informe_centralizado),
        TIPO_TERCEROS: _validar_informe(informe_terceros),
    }
    nombre, contenido = await _leer_xlsx(file)
    try:
        resultado = generar_dats_orden_completa(nombre, contenido, fecha, informes)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    revisar_b64 = None
    nombre_revisar = None
    if resultado.por_revisar:
        nombre_revisar = f"por_revisar_dat_{resultado.orden}_{fecha}.xlsx"
        revisar_b64 = base64.b64encode(
            construir_excel_por_revisar(resultado.orden, resultado.por_revisar)).decode()

    return OrdenCompletaResult(
        orden=resultado.orden,
        fecha_ini=fecha,
        seriales=resultado.seriales,
        dats=[
            DatOrdenCompleta(tipo=d.tipo, informe=d.informe, nombre=d.nombre, registros=d.registros,
                             base64=base64.b64encode(d.contenido).decode())
            for d in resultado.dats
        ],
        por_revisar=[SerialPorRevisar(**s) for s in resultado.por_revisar],
        nombre_por_revisar=nombre_revisar,
        por_revisar_base64=revisar_b64,
        duplicados=resultado.duplicados,
    )


@router.post("/informe-global", response_model=InformeGlobalResult)
async def informe_global(
    request: Request,
    items: str = Form(..., description='JSON: [{"orden", "nombre", "tipo"}], en el orden de files'),
    files: list[UploadFile] = File(...),
    usuario: dict = _auth,
    db: AsyncSession = Depends(get_db),
):
    try:
        meta = json.loads(items)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="items no es un JSON válido")
    if not isinstance(meta, list) or not meta:
        raise HTTPException(status_code=400, detail="Agrega al menos un archivo .dat")
    if len(meta) != len(files):
        raise HTTPException(status_code=400, detail="Cada archivo .dat debe tener su orden, nombre y tipo")
    if len(files) > MAX_DAT:
        raise HTTPException(status_code=400, detail=f"Máximo {MAX_DAT} archivos .dat")

    lista: list[ItemInforme] = []
    for m, f in zip(meta, files):
        nombre_archivo = f.filename or "archivo.dat"
        if not isinstance(m, dict):
            raise HTTPException(status_code=400, detail=f"{nombre_archivo}: datos inválidos")
        if not nombre_archivo.lower().endswith(".dat"):
            raise HTTPException(status_code=400, detail=f"{nombre_archivo}: solo se aceptan archivos .dat")
        orden = _validar_orden(str(m.get("orden", "")))
        nombre = str(m.get("nombre", "")).strip()
        if not nombre or len(nombre) > 40:
            raise HTTPException(status_code=400, detail=f"{nombre_archivo}: ingresa el nombre del informe (máx. 40 caracteres)")
        tipo = str(m.get("tipo", "")).strip().lower()
        if tipo not in TIPOS_INFORME_GLOBAL:
            raise HTTPException(status_code=400, detail=f"{nombre_archivo}: tipo inválido (centralizado o entregas)")
        contenido = await f.read()
        if len(contenido) > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"{nombre_archivo}: demasiado grande (máximo {MAX_UPLOAD_BYTES // (1024 * 1024)} MB)",
            )
        lista.append(ItemInforme(nombre_archivo, contenido, orden, nombre, tipo))

    histo_por_orden = {o: await _consultar_orden(o, db, request, usuario)
                       for o in dict.fromkeys(it.orden for it in lista)}

    try:
        resultado = generar_informe_global(lista, histo_por_orden)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return InformeGlobalResult(
        items=[
            ItemInformeGlobal(
                nombre_archivo=r.nombre_archivo, orden=r.orden, nombre=r.nombre, tipo=r.tipo,
                registros=r.registros, corte=r.corte, fecha_minima=r.fecha_minima,
                operadores=r.operadores, causales=r.causales, nombre_excel=r.nombre_excel,
                advertencias=r.advertencias,
            )
            for r in resultado.items
        ],
        nombre_zip=resultado.nombre_zip,
        zip_base64=base64.b64encode(resultado.contenido_zip).decode(),
    )
