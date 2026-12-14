"""Paso 7 de la Ola 1, consumidor 6: las filas de una orden para Generar DAT BCS salen de
operacion.guias (GENERAR_DAT_FUENTE=guias), con las mismas columnas y formato que bases_web.histo,
y cada consulta queda en audit.accesos (S4)."""
import json
from datetime import date
from itertools import count

import pytest
from sqlalchemy import text

from app.config import settings
from app.database import AsyncSessionLocal
from app.routers import generar_dat as router_generar_dat
from app.services import cifrado_s6, generar_dat_guias
from tests.test_etl_guias import LLAVES, _sql, limpio  # noqa: F401

pytestmark = pytest.mark.skipif(settings.environment != "test", reason="borra tablas: solo en bases de prueba")

_recno = count(1)


async def guia(serial: str, tabla: str = "guia9901", **campos):
    v = {"orden": "125001", "oficina": "123", "dir_pred": "CL 1 2 3", "barrd1": "CENTRO", "ciudad1": "BOGOTA",
         "dpto1": "CUNDINAMARCA", "retorno": "D", "ret_esc": "D", "motivo": "Traslado", "cod_sec": "*DEV_ 1",
         "f_emi": date(2026, 12, 1), "courrier": "SERVILLA", "cedula": "79123456", "nombre": "NOMBRE PRUEBA",
         **campos}
    await _sql("""
        INSERT INTO operacion.guias (serial, tabla_legacy, recno_legacy, hash_legacy, orden, oficina, dir_pred,
                                     barrd1, ciudad1, dpto1, retorno, ret_esc, motivo, cod_sec, f_emi, datos_cliente,
                                     identdes_c, nombred_c, llave_version)
        VALUES (:serial, :tabla, :recno, 0, :orden, :oficina, :dir_pred, :barrd1, :ciudad1, :dpto1, :retorno,
                :ret_esc, :motivo, :cod_sec, :f_emi, CAST(:dc AS jsonb),
                pgp_sym_encrypt(:cedula, :llave), pgp_sym_encrypt(:nombre, :llave), :version)
    """, serial=serial, tabla=tabla, recno=next(_recno), llave=LLAVES.cifrado, version=LLAVES.version,
        dc=json.dumps({"courrier": v.pop("courrier")}), **v)


async def accesos() -> list:
    async with AsyncSessionLocal() as db:
        return (await db.execute(text(
            "SELECT username, resultados, detalle FROM audit.accesos WHERE recurso = 'generar_dat' ORDER BY id"))).all()


@pytest.fixture(scope="module")
async def headers(client):
    r = await client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(autouse=True)
async def preparar(limpio, monkeypatch):  # noqa: F811
    await _sql("DELETE FROM audit.accesos WHERE recurso = 'generar_dat'")
    monkeypatch.setattr(cifrado_s6, "cargar", lambda *a, **k: LLAVES)
    yield
    await _sql("DELETE FROM audit.accesos WHERE recurso = 'generar_dat'")


async def test_filas_de_la_orden_como_histo():
    await guia("8853000001", tabla="guia8853", dpto1="NORTE DE SANTANDER")
    await guia("8853000002", tabla="guia8853", orden=" 125001", retorno="l", ret_esc="E", motivo="Lleva Mensajero",
               cod_sec="012A", f_emi=None, courrier=None)
    await guia("8853000003", tabla="guia8853", orden="125002")  # otra orden
    async with AsyncSessionLocal() as db:
        filas = await generar_dat_guias.filas_orden(await db.connection(), LLAVES, "125001")
    assert [f["serial"] for f in filas] == ["8853000001", "8853000002"]
    assert all(tuple(f) == generar_dat_guias.COLUMNAS for f in filas)  # mismas columnas, mismo orden
    f = filas[0]
    assert (f["identdes"], f["nombred"], f["dir_pred"], f["courrier"]) == (
        "79123456", "NOMBRE PRUEBA", "CL 1 2 3", "SERVILLA")
    assert f["f_emi"] == "2026.12.01"  # como en histo
    assert f["dpto1"] == "NORTE DE SANTAN"  # histo lo corta a 15
    assert filas[1]["dpto1"] == "CUNDINAMARCA"
    assert (filas[1]["f_emi"], filas[1]["courrier"]) == (None, None)


async def test_orden_invalida_no_consulta():
    async with AsyncSessionLocal() as db:
        assert await generar_dat_guias.filas_orden(await db.connection(), LLAVES, "12A") == []


async def test_endpoint_con_guias_registra_el_acceso(client, headers, monkeypatch):
    monkeypatch.setattr(settings, "generar_dat_fuente", "guias")
    await guia("8853000001", tabla="guia8853")
    await guia("8853000002", tabla="guia8853")
    r = await client.post("/api/generar-dat/formato-servilla", headers=headers, data={"orden": "125001"})
    assert r.status_code == 200, r.text
    assert r.json()["filas"] == 2
    [(username, n, detalle)] = await accesos()
    assert (username, n, detalle["modo"], detalle["termino"]) == ("admin", 2, "orden", "125001")
    assert detalle["seriales"] == ["8853000001", "8853000002"]


async def test_endpoint_con_bases_web_no_toca_guias(client, headers, monkeypatch):
    monkeypatch.setattr(settings, "generar_dat_fuente", "bases_web")
    llamadas = []

    async def histo_falso(orden):
        llamadas.append(orden)
        return []

    monkeypatch.setattr(router_generar_dat, "fetch_histo_orden", histo_falso)
    await guia("8853000001", tabla="guia8853")
    r = await client.post("/api/generar-dat/formato-servilla", headers=headers, data={"orden": "125001"})
    assert llamadas == ["125001"]
    assert r.status_code == 400  # la orden no está en histo (falso)
    assert await accesos() == []
