"""Consulta de órdenes (por cliente y rango, o por lista de números): vista previa y Excel.

Ver app/services/consulta_ordenes.py. Cada consulta descifra datos personales y queda en
audit.accesos (S4), también la descarga del Excel.
"""
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require_page
from app.auth.sesiones import ip_de
from app.database import get_db
from app.schemas.consulta_ordenes import ConsultaOrdenesResultado, PorNumeroRequest
from app.services import cifrado_s6
from app.services import consulta_ordenes as svc
from app.services.excel_utils import XLSX_MEDIA_TYPE

router = APIRouter(prefix="/api/consulta-ordenes", tags=["consulta-ordenes"])
_auth = Depends(require_page("consulta_ordenes"))

VISTA_PREVIA = 200


def _llaves() -> cifrado_s6.Llaves:
    try:
        return cifrado_s6.cargar()
    except cifrado_s6.SinLlaves:
        raise HTTPException(status_code=503, detail="La consulta no está disponible (faltan las llaves S6)")


def _validar_rango(orden_desde: int, orden_hasta: int) -> None:
    if orden_hasta < orden_desde:
        raise HTTPException(status_code=400, detail="La orden final es menor que la inicial")


def _ordenes(texto: str) -> list[int]:
    try:
        ordenes = svc.parsear_ordenes(texto)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not ordenes:
        raise HTTPException(status_code=400, detail="Escribe al menos una orden")
    if len(ordenes) > svc.MAX_ORDENES:
        raise HTTPException(status_code=400, detail=f"Máximo {svc.MAX_ORDENES} órdenes por consulta")
    return ordenes


async def _correr(db: AsyncSession, request: Request, usuario: dict, modo: str, termino: str, consulta):
    c = await db.connection()
    try:
        filas = await consulta(c, _llaves())
    except svc.DemasiadasFilas as e:
        raise HTTPException(status_code=400, detail=str(e))
    await svc.registrar(c, usuario=usuario, ip=ip_de(request), equipo=request.headers.get("user-agent"),
                        modo=modo, termino=termino, filas=filas)
    await db.commit()
    return filas


def _resultado(filas: list[dict]) -> ConsultaOrdenesResultado:
    return ConsultaOrdenesResultado(total=len(filas), columnas=svc.COLUMNAS, filas=filas[:VISTA_PREVIA])


def _xlsx(filas: list[dict], titulo: str, nombre: str) -> Response:
    return Response(content=svc.excel(filas, titulo), media_type=XLSX_MEDIA_TYPE,
                    headers={"Content-Disposition": f'attachment; filename="{nombre}"'})


async def _por_cliente(db, request, usuario, orden_desde, orden_hasta, cliente):
    _validar_rango(orden_desde, orden_hasta)
    return await _correr(db, request, usuario, "por_cliente", f"{orden_desde}-{orden_hasta} {cliente}".strip(),
                         lambda c, ll: svc.por_cliente(c, ll, orden_desde, orden_hasta, cliente))


async def _por_numero(db, request, usuario, texto):
    ordenes = _ordenes(texto)
    return await _correr(db, request, usuario, "por_numero", ",".join(map(str, ordenes)),
                         lambda c, ll: svc.por_numero(c, ll, ordenes))


@router.get("/por-cliente", response_model=ConsultaOrdenesResultado)
async def por_cliente(
    request: Request,
    orden_desde: int = Query(ge=0),
    orden_hasta: int = Query(ge=0),
    cliente: str = Query(default="", max_length=100),
    db: AsyncSession = Depends(get_db),
    usuario: dict = _auth,
):
    return _resultado(await _por_cliente(db, request, usuario, orden_desde, orden_hasta, cliente))


@router.get("/por-cliente/excel")
async def por_cliente_excel(
    request: Request,
    orden_desde: int = Query(ge=0),
    orden_hasta: int = Query(ge=0),
    cliente: str = Query(default="", max_length=100),
    db: AsyncSession = Depends(get_db),
    usuario: dict = _auth,
):
    filas = await _por_cliente(db, request, usuario, orden_desde, orden_hasta, cliente)
    titulo = f"Órdenes {orden_desde} a {orden_hasta}" + (f" — {cliente}" if cliente.strip() else "")
    return _xlsx(filas, titulo, f"ordenes_por_cliente_{orden_desde}_{orden_hasta}.xlsx")


@router.post("/por-numero", response_model=ConsultaOrdenesResultado)
async def por_numero(
    body: PorNumeroRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    usuario: dict = _auth,
):
    return _resultado(await _por_numero(db, request, usuario, body.ordenes))


@router.post("/por-numero/excel")
async def por_numero_excel(
    body: PorNumeroRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    usuario: dict = _auth,
):
    filas = await _por_numero(db, request, usuario, body.ordenes)
    return _xlsx(filas, "Órdenes por número", "ordenes_por_numero.xlsx")
