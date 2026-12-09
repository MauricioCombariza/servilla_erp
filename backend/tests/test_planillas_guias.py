"""Paso 7 de la Ola 1, consumidor 3: las ciudades de /planillas salen de operacion.guias
(PLANILLAS_FUENTE=guias) con la misma regla que bases_web.histo: planilla o lot_esc, sin distinguir
mayúsculas ni espacios, y ciudad vacía = sin ciudad."""
from datetime import date, datetime, timezone
from itertools import count

import pytest
from sqlalchemy import delete, select

from app.config import settings
from app.database import AsyncSessionLocal
from app.models.gestiones import SerialGestion
from app.services import bases_web, planillas_guias
from app.services.planillas_service import ciudades_planilla
from tests.test_etl_guias import LLAVES, _sql, limpio  # noqa: F401

pytestmark = pytest.mark.skipif(settings.environment != "test", reason="borra tablas: solo en bases de prueba")

PLANILLA = "PG-CIU"
_recno = count(1)


async def guia(serial: str, *, planilla: str | None = None, lot_esc: str | None = None, ciudad: str | None = None):
    await _sql("""
        INSERT INTO operacion.guias (serial, tabla_legacy, recno_legacy, hash_legacy, ciudad1, planilla, lot_esc,
                                     llave_version)
        VALUES (:serial, 'guia9901', :recno, 0, :ciudad, :planilla, :lot_esc, :version)
    """, serial=serial, recno=next(_recno), ciudad=ciudad, planilla=planilla, lot_esc=lot_esc,
               version=LLAVES.version)


async def escaneada(serial: str, ciudad: str | None = None):
    async with AsyncSessionLocal() as db:
        ahora = datetime.now(timezone.utc)
        db.add(SerialGestion(serial=serial, f_esc=date.today(), planilla=PLANILLA, cod_men="9981",
                             tipo_gestion="Entrega", ciudad=ciudad, fecha_creacion=ahora, fecha_modificacion=ahora))
        await db.commit()


async def ciudades_en_erp() -> dict[str, str | None]:
    async with AsyncSessionLocal() as db:
        filas = (await db.execute(select(SerialGestion.serial, SerialGestion.ciudad)
                                  .where(SerialGestion.planilla == PLANILLA))).all()
    return dict(filas)


@pytest.fixture(autouse=True)
async def preparar(limpio):  # noqa: F811
    async def borrar():
        async with AsyncSessionLocal() as db:
            await db.execute(delete(SerialGestion).where(SerialGestion.planilla == PLANILLA))
            await db.commit()
    await borrar()
    yield
    await borrar()


async def test_ciudades_desde_guias(monkeypatch):
    monkeypatch.setattr(settings, "planillas_fuente", "guias")
    await guia("PC-PLAN", planilla=" pg-ciu ", ciudad="MEDELLIN")   # minúsculas y espacios: cuenta
    await guia("PC-LOTE", lot_esc="PG-CIU", ciudad="   ")           # por lot_esc; ciudad vacía = NULL
    await guia("PC-OTRA", planilla="OTRA", ciudad="CALI")           # otra planilla: no se toca
    await escaneada("PC-PLAN")
    await escaneada("PC-LOTE", ciudad="VIEJA")
    await escaneada("PC-OTRA")

    async with AsyncSessionLocal() as db:
        grupos = await ciudades_planilla(PLANILLA, db)

    assert await ciudades_en_erp() == {"PC-PLAN": "MEDELLIN", "PC-LOTE": None, "PC-OTRA": None}
    assert {(g.ciudad, g.seriales) for g in grupos} == {("MEDELLIN", 1), ("(Sin ciudad)", 2)}


async def test_bases_web_no_toca_guias(monkeypatch):
    """Con PLANILLAS_FUENTE=bases_web (el valor por defecto) se sigue leyendo histo."""
    monkeypatch.setattr(settings, "planillas_fuente", "bases_web")
    llamadas = []

    async def histo(planilla):
        llamadas.append(planilla)
        return [("PC-PLAN", "TUNJA")]

    async def no_usar(*_):
        raise AssertionError("no debe leer operacion.guias")

    monkeypatch.setattr(bases_web, "fetch_ciudades_planilla", histo)
    monkeypatch.setattr(planillas_guias, "ciudades", no_usar)
    await escaneada("PC-PLAN")

    async with AsyncSessionLocal() as db:
        await ciudades_planilla(PLANILLA, db)

    assert llamadas == [PLANILLA]
    assert await ciudades_en_erp() == {"PC-PLAN": "TUNJA"}


async def test_planilla_vacia_no_consulta():
    async with AsyncSessionLocal() as db:
        assert await planillas_guias.ciudades(await db.connection(), "   ") == []
