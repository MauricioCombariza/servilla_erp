"""Opción 9 del menú `plan`: estadísticas de una planilla-lleva desde operacion.guias."""
from datetime import date
from itertools import count

import pytest
from sqlalchemy import text

from app.config import settings
from app.database import AsyncSessionLocal
from app.services import planilla_estadisticas as pe

pytestmark = pytest.mark.skipif(settings.environment != "test", reason="borra tablas: solo en bases de prueba")

_recno = count(1)
D = date


async def _sql(q: str, **p):
    async with AsyncSessionLocal() as db:
        r = await db.execute(text(q), p)
        await db.commit()
        return r


async def _guia(serial, orden="125001", cod_men="0123", retorno="l", ret_esc="i",
                f_lleva=D(2026, 12, 7), f_esc=None, f_ret=None, f_rad=D(2026, 12, 1)):
    await _sql("""
        INSERT INTO operacion.guias (serial, tabla_legacy, recno_legacy, hash_legacy, orden, no_entidad,
                                     planilla, cod_men, retorno, ret_esc, f_emi, f_rad, f_lleva, f_esc, f_ret)
        VALUES (:s, 'guia9901', :r, 0, :o, 'BANCO PRUEBA', ' pl900 ', :cm, :ret, :esc, :fr, :fr, :fl, :fe, :ft)
    """, s=serial, r=next(_recno), o=orden, cm=cod_men, ret=retorno, esc=ret_esc,
         fr=f_rad, fl=f_lleva, fe=f_esc, ft=f_ret)


@pytest.fixture
async def planilla():
    await _sql("TRUNCATE operacion.guias")
    await _guia("EST01", retorno="l", ret_esc="E", f_esc=D(2026, 12, 10))       # entrega: 7→10, festivo el 8
    await _guia("EST02", retorno="D", ret_esc="i")                              # devolución
    await _guia("EST03", retorno="o", ret_esc="i")                              # dirección errada
    await _guia("EST04", retorno="l", ret_esc="i")                              # pendiente
    await _guia("EST05", retorno="j", ret_esc="i")                              # sigue en cajonera
    await _guia("EST06", orden="125002", retorno="E", ret_esc="", f_lleva=None,
                f_ret=D(2026, 12, 9))                                           # entrega por retorno: 0 días
    await _guia("EST07", orden="125002", cod_men="0999", retorno="l", ret_esc="i")
    yield
    await _sql("TRUNCATE operacion.guias")
    await _sql("DROP TABLE IF EXISTS legacy.fechas")


async def _stats(planilla="PL900", cod_men=None):
    async with AsyncSessionLocal() as db:
        return await pe.estadisticas(await db.connection(), planilla, cod_men)


async def test_conteos_por_orden_y_total(planilla):
    r = await _stats()
    assert r.excluidas_cajonera == 1
    assert r.mensajeros == ["0123", "0999"]
    o1, o2 = r.ordenes
    assert (o1.orden, o1.guias, o1.entregas, o1.devoluciones, o1.pendientes) == ("125001", 4, 1, 2, 1)
    assert (o2.orden, o2.guias, o2.entregas, o2.pendientes) == ("125002", 2, 1, 1)
    assert (r.total.guias, r.total.entregas, r.total.devoluciones, r.total.pendientes) == (6, 2, 2, 2)
    assert r.pct_entrega == 33.33 and r.pct_devolucion == 33.33 and r.pct_pendiente == 33.33


async def test_dias_habiles_con_calendario_si_no_hay_legacy_fechas(planilla):
    await _sql("DROP TABLE IF EXISTS legacy.fechas")
    r = await _stats()
    assert r.festivos_fuente == "calendario"
    assert r.ordenes[0].dias_entrega_prom == 2.0   # 7→10 dic = 3, menos el festivo del 8
    assert r.ordenes[1].dias_entrega_prom == 0.0
    assert r.total.dias_entrega_prom == 1.0


async def test_dias_habiles_con_legacy_fechas(planilla):
    await _sql("""CREATE TABLE legacy.fechas (_recno integer PRIMARY KEY, _hash bigint NOT NULL DEFAULT 0,
                  _borrado boolean NOT NULL DEFAULT false, fecha date, f_h text)""")
    await _sql("""INSERT INTO legacy.fechas (_recno, fecha, f_h)
                  VALUES (1, '2026-12-08', 'F'), (2, '2026-12-09', 'H'), (3, '2026-12-10', 'F')""")
    r = await _stats()
    assert r.festivos_fuente == "legacy.fechas"
    assert r.ordenes[0].dias_entrega_prom == 1.0   # 3 días menos dos marcados 'F' (8 y 10)


async def test_filtro_por_mensajero(planilla):
    r = await _stats(cod_men="0999")
    assert r.total.guias == 1 and r.ordenes[0].orden == "125002"


async def test_planilla_inexistente_y_endpoint(planilla, client):
    assert await _stats("NO-EXISTE") is None
    login = await client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    h = {"Authorization": f"Bearer {login.json()['access_token']}"}
    r = await client.get("/api/gestiones/planillas/pl900/estadisticas", headers=h)
    assert r.status_code == 200 and r.json()["total"]["guias"] == 6
    r = await client.get("/api/gestiones/planillas/NO-EXISTE/estadisticas", headers=h)
    assert r.status_code == 404
