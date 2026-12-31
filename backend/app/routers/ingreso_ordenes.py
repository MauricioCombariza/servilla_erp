"""Ingreso de órdenes desde el ERP: leer el archivo del cliente, revisar, enviar al SCO e historial.

Ver app/services/ingreso_ordenes.py. La pantalla solo muestra lo que la persona acaba de subir o
digitar: no se descifra nada de la base. La impresión de guías sí trae datos personales y queda en
audit.accesos (S4).
"""
import json
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, File, Form, HTTPException, Path, Query, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession
from starlette.concurrency import run_in_threadpool

from app.auth.dependencies import require_page
from app.auth.sesiones import ip_de
from app.config import settings
from app.database import get_db
from app.schemas.ingreso_ordenes import (
    CrearEntrada,
    DecidirEntrada,
    Devolucion,
    GuiaRevisada,
    Ingreso,
    LayoutCliente,
    LayoutGuardar,
    ListaSectores,
    Opciones,
    OrdenImprimir,
    RevisarEntrada,
    Revision,
    SectorEntrada,
)
from app.services import cifrado_s6, guias_consulta, impresion_guias, ingreso_arrastre, ingreso_directo, ingreso_sectores
from app.services import ingreso_ordenes as svc
from app.services.arrastre import SinClaves
from app.services.escritura_guias import EscrituraApagada
from app.services.ingreso_importador import ArchivoInvalido, Fila, layout_de, leer, revisar
from app.services.ingreso_reglas import fecha_radicacion
from app.services.numeracion import SerieAgotada, SinContador
from app.services.planilla_lleva import estado_aplicador

router = APIRouter(prefix="/api/ingreso-ordenes", tags=["ingreso-ordenes"])
_auth = Depends(require_page("ingreso_ordenes"))

MAX_ARCHIVO = 20 * 1024 * 1024


async def _layouts(c: AsyncConnection) -> list[LayoutCliente]:
    filas = await c.execute(text(
        "SELECT id, nombre, destino, definicion FROM operacion.layouts_cliente ORDER BY nombre"))
    return [LayoutCliente(**f._mapping) for f in filas]


@router.get("/opciones", response_model=Opciones)
async def opciones(db: AsyncSession = Depends(get_db), _=_auth):
    c = await db.connection()
    return Opciones(prueba=settings.ingreso_ordenes_prueba, siguiente=await svc.siguiente_numero(c),
                    f_radica=fecha_radicacion(svc.ahora()), clientes=await svc.clientes(c),
                    layouts=await _layouts(c), sectores=sorted(await svc.sectores_validos(c)),
                    aplicador_activo=(await estado_aplicador(c)).activo,
                    directa=settings.escritura_directa)


@router.put("/layouts", response_model=LayoutCliente)
async def guardar_layout(body: LayoutGuardar, db: AsyncSession = Depends(get_db), usuario: dict = _auth):
    """Crea el formato o reemplaza el que tenga ese nombre."""
    fila = (await db.execute(text("""
        INSERT INTO operacion.layouts_cliente (nombre, destino, definicion, actualizado_por)
        VALUES (:n, :d, CAST(:j AS jsonb), :u)
        ON CONFLICT (nombre) DO UPDATE SET destino = excluded.destino, definicion = excluded.definicion,
               actualizado_por = excluded.actualizado_por, actualizado_en = now()
        RETURNING id, nombre, destino, definicion
    """), {"n": body.nombre, "d": body.destino, "j": json.dumps(body.definicion.model_dump()),
           "u": usuario.get("id")})).one()
    await db.commit()
    return LayoutCliente(**fila._mapping)


async def _revision(c: AsyncConnection, filas: list[Fila], destino, entidad: str, servicio: str,
                    sectores: dict[int, str], del_archivo: dict[int, list[str]]) -> Revision:
    try:
        llaves = cifrado_s6.cargar()
    except cifrado_s6.SinLlaves:
        raise HTTPException(status_code=503, detail="El ingreso no está disponible (faltan las llaves de cifrado)")
    guias = await svc.revisar(c, filas, destino=destino, entidad=entidad, servicio=servicio, sectores=sectores,
                              llaves=llaves)
    return Revision(
        guias=[GuiaRevisada(numero=g.numero, datos=f.datos, sector=sectores.get(g.numero), cod_sec=g.cod_sec,
                            peso=g.peso, valor=float(g.valor), errores=g.errores, avisos=g.avisos,
                            errores_archivo=del_archivo.get(g.numero, []))
               for f, g in zip(filas, guias, strict=True)],
        total=len(guias), con_errores=sum(bool(g.errores) for g in guias),
        con_avisos=sum(bool(g.avisos) and not g.errores for g in guias),
        valor_total=round(sum(float(g.valor) for g in guias), 2))


def _entrada(body: RevisarEntrada) -> tuple[list[Fila], dict[int, str], dict[int, list[str]]]:
    filas = revisar([Fila(f.numero, dict(f.datos), errores=list(f.errores_archivo)) for f in body.filas])
    return (filas, {f.numero: f.sector for f in body.filas if f.sector},
            {f.numero: f.errores_archivo for f in body.filas if f.errores_archivo})


@router.post("/leer", response_model=Revision)
async def leer_archivo(
    archivo: UploadFile = File(...),
    layout_id: int = Form(...),
    entidad: str = Form("", max_length=25),
    servicio: str = Form("", max_length=15),
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    contenido = await archivo.read(MAX_ARCHIVO + 1)
    if len(contenido) > MAX_ARCHIVO:
        raise HTTPException(status_code=413, detail="El archivo pesa más de 20 MB")
    c = await db.connection()
    elegido = next((x for x in await _layouts(c) if x.id == layout_id), None)
    if elegido is None:
        raise HTTPException(status_code=404, detail="Ese formato ya no existe")
    try:
        layout = layout_de(elegido.definicion.model_dump())
        filas = await run_in_threadpool(leer, contenido, layout)
    except ArchivoInvalido as e:
        raise HTTPException(status_code=422, detail=f"No se pudo leer con «{elegido.nombre}»: {e}")
    del_archivo = {f.numero: [x for x in f.errores if x.startswith("la línea mide")] for f in filas}
    r = await _revision(c, filas, elegido.destino, entidad.strip(), servicio.strip(), {},
                        {n: e for n, e in del_archivo.items() if e})
    r.archivo_nombre = (archivo.filename or "")[:200] or None
    r.archivo_sha256 = svc.huella(contenido)
    r.ya_ingresado_en = await svc.orden_del_archivo(c, r.archivo_sha256)
    return r


@router.post("/revisar", response_model=Revision)
async def revisar_filas(body: RevisarEntrada, db: AsyncSession = Depends(get_db), _=_auth):
    """Lo digitado a mano, o lo del archivo después de corregir filas."""
    filas, sectores, del_archivo = _entrada(body)
    return await _revision(await db.connection(), filas, body.destino, body.entidad, body.servicio,
                           sectores, del_archivo)


@router.get("/numero/{numero}", status_code=204)
async def numero_libre(numero: int, db: AsyncSession = Depends(get_db), _=_auth):
    if settings.ingreso_ordenes_prueba:
        return  # en prueba se puede repetir una orden real, para compararla
    try:
        await svc.comprobar_numero(await db.connection(), numero)
    except svc.OrdenRepetida as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.post("", response_model=Ingreso, status_code=201)
async def crear(body: CrearEntrada, db: AsyncSession = Depends(get_db), usuario: dict = _auth):
    try:
        directa = ingreso_directo.corresponde(body.destino, body.directa)
    except ingreso_directo.NoSePuede as err:
        raise HTTPException(status_code=422, detail=str(err))
    try:
        llaves, llave_salida = cifrado_s6.cargar(), None if directa else svc.llave_puente()
    except (cifrado_s6.SinLlaves, svc.SinLlavePuente):
        raise HTTPException(status_code=503, detail="El ingreso no está disponible (faltan las llaves de cifrado)")
    filas, sectores, _del_archivo = _entrada(body)
    c = await db.connection()
    e = svc.Encabezado(**{k: getattr(body, k) for k in svc.Encabezado.__dataclass_fields__})
    try:
        ingreso = await svc.crear(c, e, filas, sectores=sectores, llaves=llaves, llave_salida=llave_salida,
                                  usuario_id=usuario.get("id"), archivo_nombre=body.archivo_nombre,
                                  archivo_sha256=body.archivo_sha256, directa=directa)
    except (SinContador, SerieAgotada, SinClaves) as err:
        raise HTTPException(status_code=409, detail=str(err))
    except svc.OrdenRepetida as err:
        raise HTTPException(status_code=409, detail=str(err))
    except svc.OrdenInvalida as err:
        raise HTTPException(status_code=422, detail=str(err))
    except IntegrityError as err:
        if "ux_guias_serial" in str(err.orig):
            raise HTTPException(status_code=409, detail="Un serial de la orden ya existe: no se ingresó nada")
        if "uq_ingreso_ordenes_orden" not in str(err.orig):
            raise
        raise HTTPException(status_code=409, detail=f"La orden {body.numero} ya se ingresó en el ERP")
    out = (await svc.listar(c, 1, ingreso))[0]
    await db.commit()
    return out


@router.get("", response_model=list[Ingreso])
async def historial(db: AsyncSession = Depends(get_db), _=_auth):
    out = await svc.listar(await db.connection())
    await db.commit()  # listar() asienta los resultados que llegaron del SCO
    return out


@router.post("/{ingreso}/anular", status_code=204)
async def anular(ingreso: int, db: AsyncSession = Depends(get_db), _=_auth):
    try:
        anulada = await svc.anular(await db.connection(), ingreso)
    except svc.YaEnSco:
        raise HTTPException(status_code=409, detail="La orden ya está en el SCO: no se puede anular desde el ERP")
    except ingreso_directo.NoSePuede as err:
        raise HTTPException(status_code=409, detail=str(err))
    if not anulada:
        raise HTTPException(status_code=404, detail="La orden no existe o ya estaba anulada")
    await db.commit()


@router.post("/{ingreso}/arrastre", status_code=204)
async def pedir_arrastre(ingreso: int, db: AsyncSession = Depends(get_db), usuario: dict = _auth):
    if not settings.ingreso_arrastre:
        raise HTTPException(status_code=409, detail="El arrastre desde el ERP no está encendido: córrelo en el SCO")
    try:
        llaves, llave_salida = cifrado_s6.cargar(), svc.llave_puente()
    except (cifrado_s6.SinLlaves, svc.SinLlavePuente):
        raise HTTPException(status_code=503, detail="El arrastre no está disponible (faltan las llaves de cifrado)")
    c = await db.connection()
    await svc.asentar(c)
    try:
        await ingreso_arrastre.pedir(c, ingreso, conocidas=svc.conocidas, llaves=llaves, llave_salida=llave_salida,
                                     usuario_id=usuario.get("id"))
    except ingreso_arrastre.NoSePuede as err:
        raise HTTPException(status_code=409, detail=str(err))
    await db.commit()


@router.get("/{ingreso}/devoluciones", response_model=list[Devolucion])
async def devoluciones(ingreso: int, db: AsyncSession = Depends(get_db), _=_auth):
    return await ingreso_directo.devoluciones(await db.connection(), ingreso)


@router.post("/{ingreso}/devoluciones", status_code=204)
async def decidir_devoluciones(ingreso: int, body: DecidirEntrada, db: AsyncSession = Depends(get_db),
                               usuario: dict = _auth):
    try:
        await ingreso_directo.decidir(await db.connection(), ingreso, body.secuencias, devolver=body.devolver,
                                      usuario_id=usuario.get("id"))
    except (ingreso_directo.NoSePuede, EscrituraApagada) as err:
        await db.rollback()
        raise HTTPException(status_code=409, detail=str(err))
    await db.commit()


@router.get("/{ingreso}/sectores", response_model=ListaSectores)
async def sectores(request: Request, ingreso: int, buscar: str = Query("", max_length=30),
                   db: AsyncSession = Depends(get_db), usuario: dict = _auth):
    """Las guías sin sector, o la que se busque. Trae direcciones: queda en audit.accesos."""
    c = await db.connection()
    try:
        r = await ingreso_sectores.listar(c, ingreso, buscar.strip())
    except ingreso_directo.NoSePuede as err:
        raise HTTPException(status_code=409, detail=str(err))
    except cifrado_s6.SinLlaves:
        raise HTTPException(status_code=503, detail="No se pueden mostrar las direcciones (faltan las llaves de cifrado)")
    if r.guias:
        await guias_consulta.registrar_acceso(
            c, usuario=usuario, ip=ip_de(request), equipo=request.headers.get("user-agent"),
            recurso=ingreso_sectores.RECURSO, modo="buscar" if buscar.strip() else "sin_sector", termino=str(r.orden),
            seriales=[g["serial"] for g in r.guias])
        await db.commit()
    return ListaSectores(orden=r.orden, sin_sector=r.sin_sector, impresa=r.impresa, guias=r.guias)


@router.post("/{ingreso}/sectores", status_code=204)
async def cambiar_sector(ingreso: int, body: SectorEntrada, db: AsyncSession = Depends(get_db), usuario: dict = _auth):
    try:
        await ingreso_sectores.cambiar(await db.connection(), ingreso, body.secuencias, body.sector,
                                       usuario_id=usuario.get("id"))
    except (ingreso_directo.NoSePuede, EscrituraApagada) as err:
        await db.rollback()
        raise HTTPException(status_code=409, detail=str(err))
    except cifrado_s6.SinLlaves:
        raise HTTPException(status_code=503, detail="No se puede cambiar el sector (faltan las llaves de cifrado)")
    await db.commit()


# ── Impresión de guías ───────────────────────────────────────────────────────────

async def _impresion(c: AsyncConnection, orden: int) -> impresion_guias.Impresion:
    try:
        imp = await impresion_guias.leer(c, orden)
    except impresion_guias.SoloAliadas as err:
        raise HTTPException(status_code=422, detail=str(err))
    except cifrado_s6.SinLlaves:
        raise HTTPException(status_code=503, detail="No se puede imprimir (faltan las llaves de cifrado)")
    if imp is None:
        raise HTTPException(status_code=404, detail=f"La orden {orden} no existe o todavía no ha llegado del SCO")
    return imp


@router.get("/impresion/{orden}", response_model=OrdenImprimir)
async def orden_para_imprimir(orden: int = Path(ge=1, le=999_999), db: AsyncSession = Depends(get_db),
                              _: dict = _auth):
    imp = await _impresion(await db.connection(), orden)
    g = imp.guias[0]
    return OrdenImprimir(orden=orden, entidad=impresion_guias.t(g, "no_entidad"),
                         servicio=impresion_guias.t(g, "n_servicio"), guias=len(imp.guias), aliadas=imp.aliadas,
                         sin_arrastre=imp.sin_arrastre, ordenar_por=imp.ordenar_por,
                         pendiente=imp.pendiente, por_revisar=imp.por_revisar, sin_sector=imp.sin_sector, formatos=imp.formatos,
                         partes=impresion_guias.partes(imp))


@router.get("/impresion/{orden}/pdf")
async def imprimir(request: Request, orden: int = Path(ge=1, le=999_999),
                   formato: impresion_guias.Formato = Query(), parte: int = Query(1, ge=1),
                   db: AsyncSession = Depends(get_db), usuario: dict = _auth):
    c = await db.connection()
    imp = await _impresion(c, orden)
    if formato not in imp.formatos:
        raise HTTPException(status_code=422, detail="Esa orden no lleva prueba de entrega: el cliente la manda impresa")
    if imp.pendiente:
        raise HTTPException(status_code=409, detail=imp.pendiente)
    if parte > impresion_guias.partes(imp):
        raise HTTPException(status_code=404, detail="Esa parte no existe")
    n = impresion_guias.PAQUETE
    await guias_consulta.registrar_acceso(
        c, usuario=usuario, ip=ip_de(request), equipo=request.headers.get("user-agent"),
        recurso=impresion_guias.RECURSO, modo=formato, termino=str(orden),
        seriales=[impresion_guias.t(g, "serial") for g in imp.guias[(parte - 1) * n:parte * n]])
    await db.commit()
    contenido = await run_in_threadpool(impresion_guias.pdf, imp, formato, parte,
                                        datetime.now(ZoneInfo("America/Bogota")))
    return Response(content=contenido, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="guias_{orden}_{formato}_{parte}.pdf"', "Cache-Control": "no-store"})
