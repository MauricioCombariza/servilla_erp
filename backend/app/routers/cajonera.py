"""Cajonera: pasa las guías de una orden y un sector a cajonera, con pistola o desde la lista."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require_page
from app.config import settings
from app.database import get_db
from app.services import cajonera as svc
from app.services import gestion_guias
from app.services.escritura_guias import EscrituraApagada

router = APIRouter(prefix="/api/cajonera", tags=["cajonera"])
_auth = Depends(require_page("cajonera"))


class Pendientes(BaseModel):
    modo: Literal["no", "piloto", "si"]  # ESCRITURA_DIRECTA
    grupos: list[svc.GrupoPendiente]


class LeerEntrada(BaseModel):
    codigo: str = Field(min_length=1, max_length=40)


class PasarEntrada(BaseModel):
    grupos: list[svc.Grupo] = Field(min_length=1, max_length=svc.MAX_GRUPOS)


class Deshecho(BaseModel):
    guias: int
    omitidas: int


@router.get("", response_model=Pendientes)
async def pendientes(orden: int | None = Query(None, ge=1, le=999_999), db: AsyncSession = Depends(get_db), _=_auth):
    modo = settings.escritura_directa
    return Pendientes(modo=modo, grupos=[] if modo == "no" else await svc.pendientes(await db.connection(), orden))


async def _pasar(db: AsyncSession, grupos: list[svc.Grupo] | str, usuario: dict) -> svc.Paso:
    c = await db.connection()
    try:
        if isinstance(grupos, str):
            grupos = [await svc.buscar(c, grupos)]
        paso, seriales = await svc.pasar(c, grupos, usuario_id=usuario.get("id"))
    except (svc.NoSePuede, EscrituraApagada) as err:
        await db.rollback()
        raise HTTPException(status_code=409, detail=str(err))
    await db.commit()
    await gestion_guias.despues_de_escribir(seriales)
    return paso


@router.post("/leer", response_model=svc.Paso)
async def leer(body: LeerEntrada, db: AsyncSession = Depends(get_db), usuario: dict = _auth):
    """Una lectura de la pistola: la FIS o cualquier guía del sector."""
    return await _pasar(db, body.codigo, usuario)


@router.post("/pasar", response_model=svc.Paso)
async def pasar(body: PasarEntrada, db: AsyncSession = Depends(get_db), usuario: dict = _auth):
    return await _pasar(db, body.grupos, usuario)


@router.get("/movimientos", response_model=list[svc.Movimiento])
async def movimientos(db: AsyncSession = Depends(get_db), _=_auth):
    return await svc.movimientos(await db.connection())


@router.post("/movimientos/{grupo}/deshacer", response_model=Deshecho)
async def deshacer(grupo: int, db: AsyncSession = Depends(get_db), usuario: dict = _auth):
    try:
        r = await svc.deshacer(await db.connection(), grupo, usuario_id=usuario.get("id"))
    except (svc.NoSePuede, EscrituraApagada) as err:
        await db.rollback()
        raise HTTPException(status_code=409, detail=str(err))
    await db.commit()
    await gestion_guias.despues_de_escribir(r.aplicadas)
    return Deshecho(guias=len(r.aplicadas), omitidas=len(r.omitidas))
