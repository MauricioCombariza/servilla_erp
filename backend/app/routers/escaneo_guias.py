"""Entregas y devoluciones de las guías: con la pistola o con el archivo del escáner de imágenes."""
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require_page
from app.config import settings
from app.database import get_db
from app.services import escaneo_guias as svc
from app.services import gestion_guias
from app.services.escritura_guias import EscrituraApagada

router = APIRouter(prefix="/api/escaneo-guias", tags=["escaneo-guias"])
_auth = Depends(require_page("escaneo_guias"))


class Inicio(BaseModel):
    modo: Literal["no", "piloto", "si"]  # ESCRITURA_DIRECTA
    motivos: list[svc.Motivo]


class LeerEntrada(svc.Datos):
    codigo: str = Field(min_length=1, max_length=40)


class Deshecho(BaseModel):
    guias: int
    omitidas: int
    liquidadas: int


def _conflicto(err: Exception) -> HTTPException:
    if isinstance(err, svc.YaCerrada):
        return HTTPException(status_code=409, detail=str(err), headers={"X-Ya-Cerrada": "1"})
    return HTTPException(status_code=409, detail=str(err))


@router.get("", response_model=Inicio)
async def inicio(db: AsyncSession = Depends(get_db), _=_auth):
    return Inicio(modo=settings.escritura_directa, motivos=await svc.motivos(await db.connection()))


@router.post("/leer", response_model=svc.Leida)
async def leer(body: LeerEntrada, db: AsyncSession = Depends(get_db), usuario: dict = _auth):
    try:
        r = await svc.leer(await db.connection(), body.codigo, body, usuario_id=usuario.get("id"))
    except (svc.NoSePuede, EscrituraApagada) as err:
        await db.rollback()
        raise _conflicto(err)
    await db.commit()
    await gestion_guias.despues_de_escribir([r.serial])
    return r


@router.post("/archivo", response_model=svc.ResultadoArchivo)
async def archivo(clase: str = Form(), cod_mot: str = Form(), fecha: date = Form(), lote: str = Form(),
                  cod_men: str = Form(""), aplicar: bool = Form(False), file: UploadFile = File(),
                  db: AsyncSession = Depends(get_db), usuario: dict = _auth):
    """El lote del escáner. Con aplicar=false solo muestra qué pasaría."""
    try:
        datos = svc.Datos(clase=clase, cod_mot=cod_mot, fecha=fecha, lote=lote, cod_men=cod_men)
    except ValidationError:
        raise HTTPException(status_code=422, detail="Revisa la clase, el motivo, el lote y el mensajero")
    contenido = await file.read(svc.MAX_BYTES + 1)
    if len(contenido) > svc.MAX_BYTES:
        raise HTTPException(status_code=413, detail="El archivo es demasiado grande")
    try:
        r, seriales = await svc.archivo(await db.connection(), contenido, datos, aplicar=aplicar,
                                        usuario_id=usuario.get("id"))
    except (svc.NoSePuede, EscrituraApagada) as err:
        await db.rollback()
        raise _conflicto(err)
    await db.commit()  # sin aplicar no escribió nada: suelta los bloqueos
    await gestion_guias.despues_de_escribir(seriales)
    return r


@router.get("/movimientos", response_model=list[svc.Movimiento])
async def movimientos(db: AsyncSession = Depends(get_db), _=_auth):
    return await svc.movimientos(await db.connection())


@router.post("/movimientos/{grupo}/deshacer", response_model=Deshecho)
async def deshacer(grupo: int, db: AsyncSession = Depends(get_db), usuario: dict = _auth):
    try:
        r, liquidadas = await svc.deshacer(await db.connection(), grupo, usuario_id=usuario.get("id"))
    except (svc.NoSePuede, EscrituraApagada) as err:
        await db.rollback()
        raise _conflicto(err)
    await db.commit()
    await gestion_guias.despues_de_escribir(r.aplicadas)
    return Deshecho(guias=len(r.aplicadas), omitidas=len(r.omitidas), liquidadas=liquidadas)
