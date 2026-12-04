import re

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require_page
from app.auth.sesiones import ip_de
from app.config import settings
from app.database import get_db
from app.models.gestiones import SerialGestion
from app.schemas.buscar import (
    BuscarLoteRequest,
    BuscarLoteResultado,
    BuscarResultado,
    PaqueteItem,
    PaqueteLoteItem,
)
from app.services import cifrado_s6, estado_paquetes, guias_consulta
from app.services.bases_web import buscar_histo, buscar_histo_seriales
from app.services.excel_utils import construir_excel

router = APIRouter(prefix="/api/buscar", tags=["buscar"])
_auth = Depends(require_page("buscar"))

LIMIT = 100


def _fmt_date(d) -> str | None:
    if d is None:
        return None
    return d.isoformat() if hasattr(d, "isoformat") else str(d)


def _histo_row_to_item(row: dict) -> PaqueteItem:
    f_emi = row.get("f_emi")
    fecha = _fmt_date(f_emi) if f_emi else None
    return PaqueteItem(
        clave=str(row.get("serial") or ""),
        fuente="Histórico",
        nombre=str(row.get("nombred") or "").strip().title() or None,
        direccion=str(row.get("dirdes1") or "").strip() or None,
        ciudad=str(row.get("ciudad1") or "").strip().title() or None,
        fecha=fecha,
        cod_men=str(row.get("cod_men") or "").strip() or None,
        estado=str(row.get("cod_esc") or "").strip() or None,
    )


def _guia_to_item(g: guias_consulta.GuiaEncontrada) -> PaqueteItem:
    return _histo_row_to_item({
        "serial": g.serial, "nombred": g.nombre, "dirdes1": g.direccion, "ciudad1": g.ciudad,
        "f_emi": g.f_emi, "cod_men": g.cod_men, "cod_esc": g.estado,
    })


def _sg_to_item(sg: SerialGestion) -> PaqueteItem:
    cliente_nombre = sg.cliente.nombre_empresa if sg.cliente else None
    mensajero = (
        sg.mensajero.nombre_completo if sg.mensajero else sg.cod_men or None
    )
    return PaqueteItem(
        clave=sg.serial,
        fuente="ERP",
        nombre=None,
        direccion=None,
        ciudad=sg.ciudad,
        fecha=_fmt_date(sg.f_emi),
        cod_men=mensajero,
        estado=sg.estado,
        cliente=cliente_nombre,
        planilla=sg.planilla,
        tipo_gestion=sg.tipo_gestion,
        entregado=_fmt_date(sg.fecha_entrega),
    )


def _despacho_to_item(d: estado_paquetes.Despacho) -> PaqueteItem:
    return PaqueteItem(
        clave=d.serial,
        fuente="ERP",
        nombre=(d.nombre or "").strip().title() or None,
        direccion=(d.direccion or "").strip() or None,
        ciudad=(d.localidad or "").strip().title() or None,
        fecha=_fmt_date(d.f_emi),
        estado=d.estado,
        zona=d.zona,
    )


async def _erp_actual(db: AsyncSession, seriales: list[str]) -> list[PaqueteItem]:
    """Lo cargado hoy en /escaneo-tulas: base de despacho y lecturas en tulas."""
    desp = await estado_paquetes.despachos(db, seriales)
    recs = await estado_paquetes.recepciones(db, seriales)
    items = [_despacho_to_item(d) for d in desp.values()]
    items += [PaqueteItem(clave=s, fuente="ERP") for s in recs if s not in desp]
    return items


def _combinar(*listas: list[PaqueteItem]) -> list[PaqueteItem]:
    """Una fila por serial. Manda la primera fuente (gestión > tulas > histórico) y los campos
    que le falten se completan con las siguientes (p. ej. el nombre del histórico)."""
    por_serial: dict[str, PaqueteItem] = {}
    for lista in listas:
        for item in lista:
            actual = por_serial.get(item.clave)
            if actual is None:
                por_serial[item.clave] = item.model_copy()
                continue
            for campo, valor in item.model_dump(exclude={"clave", "fuente"}).items():
                if getattr(actual, campo, None) is None and valor is not None:
                    setattr(actual, campo, valor)
    return list(por_serial.values())


async def _completar_estado(db: AsyncSession, items: list[PaqueteItem]) -> None:
    """Recepción en tula y situación (Entregado / Devuelto / Recibido) de cada fila."""
    recs = await estado_paquetes.recepciones(db, [i.clave for i in items])
    for item in items:
        rec = recs.get(item.clave)
        if rec is not None:
            item.recibido = rec.fecha.isoformat()
            item.tula = rec.tula
            item.zona = item.zona or rec.zona
        item.situacion = estado_paquetes.situacion(item.tipo_gestion, rec is not None)


async def _historico_guias(db: AsyncSession, request: Request, usuario: dict, q: str, modo: str) -> list[PaqueteItem]:
    """operacion.guias (paso 7): busca, descifra lo que devuelve y lo registra en audit.accesos (S4)."""
    try:
        llaves = cifrado_s6.cargar()
    except cifrado_s6.SinLlaves:
        raise HTTPException(status_code=503, detail="La búsqueda en el histórico no está disponible (faltan las llaves)")
    c = await db.connection()
    guias = await guias_consulta.buscar(c, llaves, q, modo)
    await guias_consulta.registrar(c, usuario=usuario, ip=ip_de(request),
                                   equipo=request.headers.get("user-agent"), modo=modo, termino=q, guias=guias)
    await db.commit()
    return [_guia_to_item(g) for g in guias]


@router.get("/paquete", response_model=BuscarResultado)
async def buscar_paquete(
    request: Request,
    q: str = Query(min_length=2, max_length=200),
    modo: str = Query(default="serial", pattern="^(serial|nombre|cedula|telefono)$"),
    db: AsyncSession = Depends(get_db),
    usuario: dict = _auth,
):
    q = q.strip()
    items: list[PaqueteItem] = []
    desde_guias = settings.buscar_fuente == "guias"

    if modo == "serial":
        erp_stmt = (
            select(SerialGestion)
            .where(SerialGestion.serial.ilike(f"%{q}%"))
            .order_by(SerialGestion.f_emi.desc())
            .limit(LIMIT)
        )
        erp_result = await db.execute(erp_stmt)
        erp_items = [_sg_to_item(r) for r in erp_result.scalars().all()]
        actuales = await _erp_actual(db, await estado_paquetes.seriales_parecidos(db, q, LIMIT))
        if desde_guias:
            # operacion.guias tiene los 2 últimos años; histo completa lo más viejo
            histo_items = await _historico_guias(db, request, usuario, q, modo)
            histo_items += [_histo_row_to_item(r) for r in await buscar_histo(q, "serial")]
        else:
            histo_items = [_histo_row_to_item(r) for r in await buscar_histo(q, "serial")]

        items = _combinar(erp_items, actuales, histo_items)
        await _completar_estado(db, items)

    elif modo == "nombre":
        # nombred está cifrado y sin índice en operacion.guias: sigue en bases_web
        histo_rows = await buscar_histo(q, "nombre")
        items = [_histo_row_to_item(r) for r in histo_rows]

    elif modo in ("cedula", "telefono"):
        # Solo operacion.guias tiene cédula y teléfono (por índice ciego); bases_web no
        items = await _historico_guias(db, request, usuario, q, modo) if desde_guias else []

    n_historico = sum(1 for i in items if i.fuente == "Histórico")
    n_erp = sum(1 for i in items if i.fuente == "ERP")

    return BuscarResultado(
        total=len(items),
        historico=n_historico,
        erp=n_erp,
        items=items,
    )


# ── Búsqueda por lote ─────────────────────────────────────────────────────────

def _normalizar_seriales(seriales: list[str]) -> list[str]:
    """Separa por espacios/comas/; , quita vacíos y duplicados conservando el orden."""
    vistos: dict[str, None] = {}
    for s in seriales:
        for parte in re.split(r"[\s,;]+", s or ""):
            if parte:
                vistos.setdefault(parte, None)
    return list(vistos)


async def _buscar_lote(seriales: list[str], db: AsyncSession, request: Request, usuario: dict,
                       modo: str = "lote") -> list[PaqueteLoteItem]:
    """Gestión (carga masiva) y recepción (tulas) del ERP; luego operacion.guias (al día cada
    10 min, 2 últimos años) para completar datos; y bases_web.histo (4:00) solo para lo que no
    esté en ninguna parte (lo más viejo)."""
    erp_rows = (
        await db.execute(select(SerialGestion).where(SerialGestion.serial.in_(seriales)))
    ).scalars().all()
    listas = [[_sg_to_item(sg) for sg in erp_rows], await _erp_actual(db, seriales)]

    if settings.buscar_fuente == "guias":
        try:
            llaves = cifrado_s6.cargar()
        except cifrado_s6.SinLlaves:
            raise HTTPException(status_code=503, detail="La búsqueda en el histórico no está disponible (faltan las llaves)")
        c = await db.connection()
        encontradas = await guias_consulta.buscar_seriales(c, llaves, seriales)
        await guias_consulta.registrar(c, usuario=usuario, ip=ip_de(request),
                                       equipo=request.headers.get("user-agent"), modo=modo,
                                       termino=f"listado de {len(seriales)}", guias=list(encontradas.values()))
        await db.commit()
        listas.append([_guia_to_item(g) for g in encontradas.values()])

    vistos = {i.clave for lista in listas for i in lista}
    faltantes = [s for s in seriales if s not in vistos]
    if faltantes:
        # Histo puede repetir serial: quedarse con la fila de f_emi más reciente
        filas = sorted(
            await buscar_histo_seriales(faltantes),
            key=lambda r: str(r.get("f_emi") or ""),
        )
        pedidos = set(faltantes)
        ultimas: dict[str, PaqueteItem] = {}
        for fila in filas:  # orden ascendente: la última asignación es la más reciente
            clave = str(fila.get("serial") or "").strip()
            if clave in pedidos:
                ultimas[clave] = _histo_row_to_item(fila).model_copy(update={"clave": clave})
        listas.append(list(ultimas.values()))

    combinados = _combinar(*listas)
    await _completar_estado(db, combinados)
    por_serial = {i.clave: i for i in combinados}

    items: list[PaqueteLoteItem] = []
    for s in seriales:
        item = por_serial.get(s)
        if item is None:
            items.append(PaqueteLoteItem(clave=s, fuente="—", serial_buscado=s, encontrado=False))
        else:
            items.append(PaqueteLoteItem(**item.model_dump(), serial_buscado=s, encontrado=True))
    return items


async def _lote_desde_request(body: BuscarLoteRequest, db: AsyncSession, request: Request, usuario: dict,
                              modo: str = "lote") -> list[PaqueteLoteItem]:
    seriales = _normalizar_seriales(body.seriales)
    if not seriales:
        raise HTTPException(status_code=422, detail="No hay seriales para buscar.")
    if len(seriales) > 1000:
        raise HTTPException(status_code=422, detail="Máximo 1000 seriales por búsqueda.")
    return await _buscar_lote(seriales, db, request, usuario, modo)


@router.post("/paquetes", response_model=BuscarLoteResultado)
async def buscar_paquetes_lote(
    request: Request,
    body: BuscarLoteRequest,
    db: AsyncSession = Depends(get_db),
    usuario: dict = _auth,
):
    items = await _lote_desde_request(body, db, request, usuario, "lote")
    encontrados = sum(1 for i in items if i.encontrado)
    return BuscarLoteResultado(
        total=len(items),
        encontrados=encontrados,
        no_encontrados=len(items) - encontrados,
        items=items,
    )


_COLUMNAS_LOTE = [
    "Serial", "Encontrado", "Situación", "Recibido", "Tula", "Zona", "Entregado", "Fuente", "Estado",
    "Tipo gestión", "Mensajero", "Planilla", "Cliente", "Fecha", "Ciudad", "Nombre", "Dirección",
]


@router.post("/paquetes/excel")
async def buscar_paquetes_lote_excel(
    request: Request,
    body: BuscarLoteRequest,
    db: AsyncSession = Depends(get_db),
    usuario: dict = _auth,
):
    items = await _lote_desde_request(body, db, request, usuario, "lote_excel")
    filas = [
        {
            "Serial": i.serial_buscado,
            "Encontrado": "Sí" if i.encontrado else "No",
            "Situación": i.situacion or "",
            "Recibido": (i.recibido or "")[:16].replace("T", " "),
            "Tula": i.tula or "",
            "Zona": i.zona or "",
            "Entregado": (i.entregado or "")[:16].replace("T", " "),
            "Fuente": i.fuente if i.encontrado else "",
            "Estado": i.estado or "",
            "Tipo gestión": i.tipo_gestion or "",
            "Mensajero": i.cod_men or "",
            "Planilla": i.planilla or "",
            "Cliente": i.cliente or "",
            "Fecha": i.fecha or "",
            "Ciudad": i.ciudad or "",
            "Nombre": i.nombre or "",
            "Dirección": i.direccion or "",
        }
        for i in items
    ]
    contenido = construir_excel(
        "Gestión actual de seriales", _COLUMNAS_LOTE, filas,
        [22, 11, 12, 17, 18, 10, 17, 11, 14, 13, 26, 14, 22, 12, 18, 26, 30],
    )
    return Response(
        content=contenido,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="gestion_seriales.xlsx"'},
    )
