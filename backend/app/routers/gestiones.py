import logging
import smtplib
from contextlib import contextmanager
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response, status
from pydantic import BaseModel, Field, StringConstraints, field_validator
from sqlalchemy import select
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user, require_page
from app.auth.sesiones import ip_de
from app.config import settings
from app.database import get_db
from app.models.gestiones import SerialGestion
from app.schemas.gestiones import (
    BloquearRangoRequest,
    BloquearRangoResult,
    BulkPatchRequest,
    BulkPatchResult,
    CambiarMensajeroRequest,
    CambiarPrecioRequest,
    CiudadGrupo,
    MarcarRevisadaResult,
    PlanillaActionResult,
    PlanillaResumen,
    PlanillaSco,
    PrecioCiudadesRequest,
    PrecioCiudadesResult,
    PrecioCourierRequest,
    PrecioCourierResult,
    RecalcularRequest,
    RecalcularResult,
    SerialGestionRead,
    SerialGestionUpdate,
)
from app.services import (
    cajonera,
    cifrado_s6,
    planilla_ciudad_crear,
    planilla_ciudad_directa,
    planilla_ciudad_ordenes,
    planilla_ciudades,
)
from app.services.correo_envio import CorreoNoConfigurado
from app.services.escritura_guias import EscrituraApagada
from app.services.excel_utils import XLSX_MEDIA_TYPE
from app.services.gestion_guias import despues_de_escribir
from app.services.numeracion import SerieAgotada, SinContador
from app.services.pendientes_entrega_service import Acceso
from app.services.planilla_estadisticas import EstadisticasPlanilla, estadisticas
from app.services.planilla_lleva import (
    EnvioLleva,
    EnvioVacio,
    EnvioYaEnSco,
    EstadoAplicador,
    SinTabla,
    VistaPreviaLleva,
    anular_envio,
    crear_directa,
    crear_envio,
    es_directa,
    estado_aplicador,
    listar_envios,
    vista_previa,
)
from app.services.planilla_lleva import NoSePuede as LlevaNoSePuede
from app.services.planillas_guias import resumen_sco
from app.services.planillas_service import (
    bloquear_planilla,
    bloquear_por_rango,
    bulk_patch_seriales,
    cambiar_mensajero_planilla,
    cambiar_precio_courier,
    cambiar_precio_planilla,
    ciudades_planilla,
    desbloquear_planilla,
    desmarcar_revisada,
    excel_planillas,
    marcar_revisada,
    precio_por_ciudades,
    recalcular_bloqueados_sin_precio,
    recalcular_precios,
    resumen_planillas,
)

router = APIRouter(prefix="/api/gestiones", tags=["gestiones"])
_auth = Depends(require_page("gestiones", "planillas"))
_ciudades = Depends(require_page("planillas_ciudades_envio"))
logger = logging.getLogger(__name__)


# ── Planillas (rutas específicas antes de /{id}) ──────────────────────────────

@router.get("/planillas/resumen", response_model=list[PlanillaResumen])
async def get_planillas_resumen(
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
    cod_men: str | None = None,
    planilla: str | None = None,
    mensajero_id: int | None = None,
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    return await resumen_planillas(db, fecha_desde, fecha_hasta, cod_men, planilla, mensajero_id)


@router.get("/planillas/excel")
async def descargar_planillas_excel(
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
    cod_men: str | None = None,
    planilla: str | None = None,
    mensajero_id: int | None = None,
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    contenido = await excel_planillas(db, fecha_desde, fecha_hasta, cod_men, planilla, mensajero_id)
    if contenido is None:
        raise HTTPException(status_code=404, detail="No hay planillas para esos filtros.")
    if planilla:
        filename = f"planilla_{planilla}"
    else:
        filename = f"planillas_{fecha_desde or 'inicio'}_a_{fecha_hasta or 'hoy'}"
    if cod_men:
        filename += f"_{cod_men}"
    return Response(
        content=contenido,
        media_type=XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{filename}.xlsx"'},
    )


@router.patch("/planillas/{planilla}/mensajero", response_model=PlanillaActionResult)
async def patch_mensajero_planilla(
    planilla: str = Path(...),
    body: CambiarMensajeroRequest = ...,
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    return await cambiar_mensajero_planilla(planilla, body, db)


@router.patch("/planillas/{planilla}/precio", response_model=PlanillaActionResult)
async def patch_precio_planilla(
    planilla: str = Path(...),
    body: CambiarPrecioRequest = ...,
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    return await cambiar_precio_planilla(planilla, body.precio_mensajero, db)


@router.post("/planillas/{planilla}/bloquear", response_model=PlanillaActionResult)
async def post_bloquear_planilla(
    planilla: str = Path(...),
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    return await bloquear_planilla(planilla, db)


@router.delete("/planillas/{planilla}/bloquear", response_model=PlanillaActionResult)
async def delete_bloquear_planilla(
    planilla: str = Path(...),
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    return await desbloquear_planilla(planilla, db)


@router.post("/planillas/{planilla}/precio-courier", response_model=PrecioCourierResult)
async def post_precio_courier(
    planilla: str = Path(...),
    body: PrecioCourierRequest = ...,
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    return await cambiar_precio_courier(planilla, body, db)


@router.get("/planillas/{planilla}/ciudades", response_model=list[CiudadGrupo])
async def get_ciudades_planilla(
    planilla: str = Path(...),
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    return await ciudades_planilla(planilla, db)


class VistaPreviaLlevaRequest(BaseModel):
    cod_men: str = Field(..., min_length=1, max_length=4)
    sectores: list[str] = Field(..., min_length=1, max_length=200)
    ordenes: list[str] = Field(default_factory=list, max_length=200)
    directa: bool = False  # piloto: solo las guías que están en el ERP


@router.post("/planillas/lleva/vista-previa", response_model=VistaPreviaLleva)
async def post_vista_previa_lleva(
    body: VistaPreviaLlevaRequest,
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    """Opción 4 del menú `plan` del SCO, solo consulta: qué guías de cajonera se llevaría el
    operador con esos sectores (homólogos de sec_uni)."""
    try:
        return await vista_previa(await db.connection(), body.cod_men, body.sectores, body.ordenes, body.directa)
    except EscrituraApagada as e:
        raise HTTPException(status_code=409, detail=str(e))
    except SinTabla as e:
        raise HTTPException(status_code=503, detail=f"La tabla {e} del SCO no está replicada")


class EnvioLlevaRequest(VistaPreviaLlevaRequest):
    quitar: list[str] = Field(default_factory=list, max_length=500)


@router.post("/planillas/lleva/envios", response_model=EnvioLleva, status_code=201)
async def post_envio_lleva(
    body: EnvioLlevaRequest,
    db: AsyncSession = Depends(get_db),
    user=_auth,
):
    """Crea la planilla-lleva por el puente automático: guarda el envío; el replicador lo sube al SCO
    y plan_erp.prg lo aplica como la opción 4 (el SCO pone el número). El ERP no escribe en el SCO.

    Con ESCRITURA_DIRECTA la escribe el ERP y queda aplicada de una vez."""
    seriales: list[str] = []
    datos = (body.cod_men, body.sectores, body.ordenes, body.quitar, user.get("id"))
    try:
        if es_directa(body.directa):
            envio, seriales = await crear_directa(await db.connection(), *datos)
        else:
            envio = await crear_envio(await db.connection(), *datos)
    except (EscrituraApagada, SinContador, SerieAgotada) as e:
        raise HTTPException(status_code=409, detail=str(e))
    except LlevaNoSePuede as e:
        raise HTTPException(status_code=422, detail=str(e))
    except SinTabla as e:
        raise HTTPException(status_code=503, detail=f"La tabla {e} del SCO no está replicada")
    except EnvioVacio:
        raise HTTPException(status_code=422, detail="No hay guías en cajonera para enviar")
    await db.commit()
    await despues_de_escribir(seriales)
    return envio


@router.get("/planillas/lleva/envios", response_model=list[EnvioLleva])
async def get_envios_lleva(db: AsyncSession = Depends(get_db), _=_auth):
    return await listar_envios(await db.connection())


@router.get("/planillas/lleva/aplicador", response_model=EstadoAplicador)
async def get_aplicador_lleva(db: AsyncSession = Depends(get_db), _=_auth):
    """Si plan_erp.prg está corriendo en el SCO (su latido llega por el replicador)."""
    return await estado_aplicador(await db.connection())


@router.post("/planillas/lleva/envios/{envio_id}/anular", status_code=204)
async def post_anular_envio_lleva(envio_id: int, db: AsyncSession = Depends(get_db), user=_auth):
    try:
        seriales = await anular_envio(await db.connection(), envio_id, user.get("id"))
    except (LlevaNoSePuede, EscrituraApagada) as e:
        await db.rollback()
        raise HTTPException(status_code=409, detail=str(e))
    except EnvioYaEnSco:
        raise HTTPException(status_code=409, detail="El envío ya está en el SCO: lo aplica el SCO")
    if seriales is None:
        raise HTTPException(status_code=404, detail="Envío no encontrado o ya anulado")
    await db.commit()
    await despues_de_escribir(seriales)


# ── Planillas de ciudades: creación por el puente al SCO (menú `plan` → 1 → Lotes) ───

class EnvioCiudadRequest(BaseModel):
    cod_men: str = Field(pattern=r"^[0-9A-Za-z]{1,4}$")
    # Van en un archivo de ancho fijo para el SCO: solo ASCII, sin saltos de línea
    transporta: str = Field(pattern=rf"^[ -~]{{1,{planilla_ciudad_crear.ANCHO_TRANSPORTA}}}$")
    num_guia: str = Field(pattern=rf"^[ -~]{{1,{planilla_ciudad_crear.ANCHO_GUIA}}}$")
    lote_aj: str = Field(pattern=r"^[1-9][0-9]{0,5}$")
    fis: list[Annotated[str, StringConstraints(pattern=r"^[0-9]{1,10}$")]] = Field(
        max_length=planilla_ciudad_crear.MAX_FIS)

    @field_validator("cod_men", "transporta", "num_guia", "lote_aj", mode="before")
    @classmethod
    def _limpio(cls, v):
        return v.strip().upper() if isinstance(v, str) else v


@contextmanager
def _errores_ciudad():
    try:
        yield
    except planilla_ciudad_crear.NoSePuede as e:
        raise HTTPException(status_code=422, detail=str(e))
    except EnvioVacio:
        raise HTTPException(status_code=422, detail="No hay guías para planillar: ya salieron o alguien las movió")
    except (EscrituraApagada, SinContador, SerieAgotada) as e:
        raise HTTPException(status_code=409, detail=str(e))
    except EnvioYaEnSco:
        raise HTTPException(status_code=409, detail="La planilla ya está en el SCO: la aplica el SCO")
    except ProgrammingError as e:
        if getattr(e.orig, "sqlstate", "") == "42P01":
            raise HTTPException(status_code=503, detail="Faltan tablas del SCO en la réplica (cajon, planilla, lote_adm o lote_apl)")
        raise


@router.get("/planillas/ciudades/fis/{fis}", response_model=planilla_ciudad_crear.Fis)
async def get_fis_ciudad(fis: str, db: AsyncSession = Depends(get_db), _=_ciudades):
    with _errores_ciudad():
        return (await planilla_ciudad_crear.leer_fis(await db.connection(), [fis]))[0]


@router.get("/planillas/ciudades/lote-ajuste/{lote}", response_model=planilla_ciudad_crear.LoteAjuste)
async def get_lote_ajuste(lote: str, cod_men: str = Query(...), db: AsyncSession = Depends(get_db), _=_ciudades):
    with _errores_ciudad():
        return await planilla_ciudad_crear.lote_ajuste(await db.connection(), lote, cod_men.strip())


@router.get("/planillas/ciudades/cobertura/{cod_men}",
            response_model=list[planilla_ciudad_ordenes.DepartamentoCubierto])
async def get_cobertura_courier(cod_men: str, db: AsyncSession = Depends(get_db), _=_ciudades):
    """Departamentos y ciudades que se le han mandado al courier en los últimos meses."""
    with _errores_ciudad():
        return planilla_ciudad_ordenes.cobertura(
            await planilla_ciudad_ordenes.destinos(await db.connection()), cod_men.strip())


class PorOrdenRequest(BaseModel):
    cod_men: str = Field(pattern=r"^[0-9A-Za-z]{1,4}$")
    ordenes: list[Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,5}$")]] = Field(
        min_length=1, max_length=50)
    directa: bool = False   # en el piloto se pide; desde el corte, todas


@router.post("/planillas/ciudades/por-orden", response_model=planilla_ciudad_ordenes.PorOrden)
async def post_fis_por_orden(body: PorOrdenRequest, db: AsyncSession = Depends(get_db), _=_ciudades):
    """Las FIS de esas órdenes que van a las ciudades del courier. Solo consulta."""
    with _errores_ciudad():
        return await planilla_ciudad_ordenes.por_orden(
            await db.connection(), body.cod_men, body.ordenes, es_directa(body.directa))


class EnviosCiudad(BaseModel):
    encendido: bool
    directa: Literal["no", "piloto", "si"]   # ESCRITURA_DIRECTA
    envios: list[planilla_ciudad_crear.EnvioCiudad]


@router.get("/planillas/ciudades/envios", response_model=EnviosCiudad)
async def get_envios_ciudad(db: AsyncSession = Depends(get_db), _=_ciudades):
    return EnviosCiudad(encendido=settings.planilla_ciudad_crear, directa=settings.escritura_directa,
                        envios=await planilla_ciudad_crear.listar(await db.connection()))


@router.post("/planillas/ciudades/envios", response_model=planilla_ciudad_crear.EnvioCiudad, status_code=201)
async def post_envio_ciudad(body: EnvioCiudadRequest, db: AsyncSession = Depends(get_db), user=_ciudades):
    """Deja la planilla en el puente; plan_ciu.prg la aplica en el SCO y le pone el número."""
    if settings.escritura_directa == "si":
        raise HTTPException(status_code=409, detail="Las planillas de ciudades ya se crean directo en el ERP: recarga la página")
    if not settings.planilla_ciudad_crear:
        raise HTTPException(status_code=503, detail="La creación de planillas de ciudades está apagada")
    with _errores_ciudad():
        envio = await planilla_ciudad_crear.crear(
            await db.connection(), body.cod_men, body.transporta, body.num_guia, body.lote_aj, body.fis,
            user.get("id"))
    await db.commit()
    return envio


class SectorDeOrden(cajonera.Grupo):
    orden: str = Field(pattern=r"^[1-9][0-9]{0,5}$")
    cod_sec: str = Field(max_length=20)


class PlanillaCiudadDirecta(BaseModel):
    cod_men: str = Field(pattern=r"^[0-9A-Za-z]{1,4}$")
    transporta: str = Field(pattern=rf"^[ -~]{{1,{planilla_ciudad_crear.ANCHO_TRANSPORTA}}}$")
    num_guia: str = Field(pattern=rf"^[ -~]{{1,{planilla_ciudad_crear.ANCHO_GUIA}}}$")
    sectores: list[SectorDeOrden] = Field([], max_length=planilla_ciudad_crear.MAX_FIS)
    ajustes: list[Annotated[str, StringConstraints(max_length=40)]] = Field([], max_length=3000)

    @field_validator("cod_men", "transporta", "num_guia", mode="before")
    @classmethod
    def _limpio(cls, v):
        return v.strip().upper() if isinstance(v, str) else v


@router.get("/planillas/ciudades/sector/{codigo}", response_model=planilla_ciudad_crear.Fis)
async def get_sector_ciudad(codigo: str = Path(max_length=40), db: AsyncSession = Depends(get_db), _=_ciudades):
    """El sector de una FIS o de cualquiera de sus guías, para una planilla directa."""
    with _errores_ciudad():
        return await planilla_ciudad_directa.leer_sector(await db.connection(), codigo)


@router.get("/planillas/ciudades/ajuste/{codigo}", response_model=planilla_ciudad_directa.Ajuste)
async def get_ajuste_ciudad(codigo: str = Path(max_length=40), db: AsyncSession = Depends(get_db), _=_ciudades):
    """Una guía suelta, para una planilla directa."""
    with _errores_ciudad():
        return await planilla_ciudad_directa.leer_ajuste(await db.connection(), codigo)


@router.post("/planillas/ciudades/directas", response_model=planilla_ciudad_crear.EnvioCiudad, status_code=201)
async def post_planilla_ciudad_directa(
    body: PlanillaCiudadDirecta, db: AsyncSession = Depends(get_db), user=_ciudades,
):
    """La planilla escrita por el ERP: queda aplicada y con su número."""
    with _errores_ciudad():
        envio, seriales = await planilla_ciudad_directa.crear(
            await db.connection(), body.cod_men, body.transporta, body.num_guia, body.sectores, body.ajustes,
            user.get("id"))
    await db.commit()
    await despues_de_escribir(seriales)
    return envio


@router.post("/planillas/ciudades/envios/{envio_id}/anular", status_code=204)
async def post_anular_envio_ciudad(envio_id: int, db: AsyncSession = Depends(get_db), user=_ciudades):
    conn = await db.connection()
    if await planilla_ciudad_crear.es_directo(conn, envio_id):
        try:
            seriales = await planilla_ciudad_directa.deshacer(conn, envio_id, usuario_id=user.get("id"))
        except (planilla_ciudad_crear.NoSePuede, EscrituraApagada) as e:
            await db.rollback()
            raise HTTPException(status_code=409, detail=str(e))
        await db.commit()
        await despues_de_escribir(seriales)
        return
    with _errores_ciudad():
        anulado = await planilla_ciudad_crear.anular(conn, envio_id)
    if not anulado:
        raise HTTPException(status_code=404, detail="Envío no encontrado o ya anulado")
    await db.commit()


# ── Planillas de ciudades: Excel y correo al courier (planilla_ciudades.PRG) ───

_SIN_LLAVES = "Los datos de las guías no están disponibles (faltan las llaves)."


def _acceso_ciudades(request: Request, usuario: dict, modo: str, termino: str) -> Acceso:
    return Acceso(usuario=usuario, ip=ip_de(request), equipo=request.headers.get("user-agent"),
                  modo=modo, termino=termino)


@router.get("/planillas/ciudades", response_model=planilla_ciudades.PlanillasDelDia)
async def get_planillas_ciudades(fecha: date = Query(...), db: AsyncSession = Depends(get_db), _=_ciudades):
    return await planilla_ciudades.del_dia(db, fecha)


@router.get("/planillas/ciudades/{planilla}/excel")
async def get_excel_planilla_ciudad(
    planilla: str, request: Request, fecha_envio: date | None = Query(None),
    db: AsyncSession = Depends(get_db), user=_ciudades,
):
    try:
        nombre, contenido = await planilla_ciudades.excel(
            db, planilla, _acceso_ciudades(request, user, "excel", planilla), fecha_envio)
    except planilla_ciudades.SinPlanilla:
        raise HTTPException(status_code=404, detail="No es una planilla de ciudades")
    except cifrado_s6.SinLlaves:
        raise HTTPException(status_code=503, detail=_SIN_LLAVES)
    return Response(content=contenido, media_type=XLSX_MEDIA_TYPE,
                    headers={"Content-Disposition": f'attachment; filename="{nombre}"'})


class EnviarCiudadesRequest(BaseModel):
    planillas: list[str] = Field(..., min_length=1, max_length=100)
    reenviar: bool = False
    fecha_envio: date | None = None   # la que ve el courier; sin ella, la de creación de cada planilla


@router.post("/planillas/ciudades/enviar", response_model=planilla_ciudades.ResultadoEnvio)
async def post_enviar_planillas_ciudades(
    body: EnviarCiudadesRequest, request: Request, db: AsyncSession = Depends(get_db), user=_ciudades,
):
    try:
        return await planilla_ciudades.enviar(
            db, body.planillas, body.reenviar,
            _acceso_ciudades(request, user, "envio_correo", ", ".join(body.planillas)),
            body.fecha_envio)
    except cifrado_s6.SinLlaves:
        raise HTTPException(status_code=503, detail=_SIN_LLAVES)
    except CorreoNoConfigurado as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except smtplib.SMTPAuthenticationError:
        logger.exception("SMTP rechazó el inicio de sesión")
        raise HTTPException(status_code=502, detail="Google rechazó la contraseña de aplicación del correo "
                                                    "remitente. No se envió ningún correo.")
    except (smtplib.SMTPException, OSError) as exc:
        logger.exception("No se pudo conectar al servidor de correo")
        raise HTTPException(status_code=502, detail=f"No se pudo conectar al servidor de correo: {exc}. "
                                                    "No se envió ningún correo.")


@router.get("/planillas/{planilla}/estadisticas", response_model=EstadisticasPlanilla)
async def get_estadisticas_planilla(
    planilla: str = Path(...),
    cod_men: str | None = Query(None, max_length=4),
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    """Opción 9 del menú `plan` del SCO: guías, entregas, devoluciones y días hábiles por orden
    de una planilla-lleva, desde operacion.guias (ver services/planilla_estadisticas.py)."""
    r = await estadisticas(await db.connection(), planilla, cod_men)
    if r is None:
        raise HTTPException(status_code=404, detail="No hay guías con esa planilla")
    return r


@router.get("/planillas/{planilla}/sco", response_model=PlanillaSco)
async def get_planilla_sco(
    planilla: str = Path(...),
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    """Cuántas guías tiene la planilla en el SCO y por qué falta alguna en la gestión. Responde
    con guias=0 si el SCO no la tiene. No trae datos personales."""
    return await resumen_sco(db, planilla)


@router.post("/planillas/{planilla}/fix-precios-cero", response_model=RecalcularResult)
async def post_fix_precios_cero(
    planilla: str = Path(...),
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    return await recalcular_bloqueados_sin_precio(planilla, db)


@router.post("/planillas/{planilla}/precio-ciudades", response_model=PrecioCiudadesResult)
async def post_precio_ciudades(
    planilla: str = Path(...),
    body: PrecioCiudadesRequest = ...,
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    return await precio_por_ciudades(planilla, body, db)


# ── Bloqueo masivo por rango ──────────────────────────────────────────────────

@router.post("/planillas/bloquear-rango", response_model=BloquearRangoResult)
async def post_bloquear_rango(
    body: BloquearRangoRequest,
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    return await bloquear_por_rango(body, db)


# ── Revisión de planillas ─────────────────────────────────────────────────────

@router.post("/planillas/{planilla}/revisar", response_model=MarcarRevisadaResult)
async def post_revisar_planilla(
    planilla: str = Path(...),
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
    _=_auth,
):
    return await marcar_revisada(planilla, current_user.get("username"), db)


@router.delete("/planillas/{planilla}/revisar", response_model=MarcarRevisadaResult)
async def delete_revisar_planilla(
    planilla: str = Path(...),
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    return await desmarcar_revisada(planilla, db)


# ── Recalcular precios ────────────────────────────────────────────────────────

@router.post("/recalcular", response_model=RecalcularResult)
async def post_recalcular(
    body: RecalcularRequest,
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    return await recalcular_precios(body, db)


# ── Seriales individuales ─────────────────────────────────────────────────────

@router.patch("/bulk", response_model=BulkPatchResult)
async def patch_bulk(
    body: BulkPatchRequest,
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    return await bulk_patch_seriales(body, db)


@router.get("/", response_model=list[SerialGestionRead])
async def list_seriales(
    planilla: str | None = None,
    cod_men: str | None = None,
    estado: str | None = None,
    cliente_id: int | None = None,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
    limit: int = Query(default=200, le=1000),
    offset: int = 0,
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    q = select(SerialGestion).order_by(SerialGestion.f_esc.desc()).limit(limit).offset(offset)
    if planilla:
        q = q.where(SerialGestion.planilla == planilla)
    if cod_men:
        q = q.where(SerialGestion.cod_men == cod_men)
    if estado:
        q = q.where(SerialGestion.estado == estado)
    if cliente_id:
        q = q.where(SerialGestion.cliente_id == cliente_id)
    if fecha_desde:
        q = q.where(SerialGestion.f_esc >= fecha_desde)
    if fecha_hasta:
        q = q.where(SerialGestion.f_esc <= fecha_hasta)
    return (await db.execute(q)).scalars().all()


@router.get("/{serial_id}", response_model=SerialGestionRead)
async def get_serial(
    serial_id: int,
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    sg = (await db.execute(select(SerialGestion).where(SerialGestion.id == serial_id))).scalar_one_or_none()
    if sg is None:
        raise HTTPException(status_code=404, detail="Serial no encontrado")
    return sg


@router.patch("/{serial_id}", response_model=SerialGestionRead)
async def patch_serial(
    serial_id: int,
    body: SerialGestionUpdate,
    db: AsyncSession = Depends(get_db),
    _=_auth,
):
    sg = (await db.execute(select(SerialGestion).where(SerialGestion.id == serial_id))).scalar_one_or_none()
    if sg is None:
        raise HTTPException(status_code=404, detail="Serial no encontrado")
    changes = body.model_dump(exclude_none=True)
    if changes:
        # Cualquier edición manual marca el serial como bloqueado
        changes.setdefault("editado_manualmente", True)
        for field, value in changes.items():
            setattr(sg, field, value)
        await db.commit()
        await db.refresh(sg)
    return sg
