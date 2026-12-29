"""Consulta de órdenes (reemplazo de ordenesPorCliente.py / ordenesPorNumero.py) sobre operacion.guias.

Usa las tablas sintéticas y los ayudantes de test_etl_guias.py.
"""
from datetime import date
from io import BytesIO

import pytest
from openpyxl import load_workbook

from app.config import settings
from app.database import engine
from app.main import app
from app.routers import consulta_ordenes as router
from app.services import cifrado_s6, consulta_ordenes as svc
from tests.test_etl_guias import LLAVES, _sql, correr, fila, limpio  # noqa: F401

USUARIO = {"id": None, "username": "test-consulta-ordenes", "rol": "administrador"}
CARVAJAL = "1234567890123456"  # 16 dígitos → cliente Carvajal


# ── Sin base de datos ────────────────────────────────────────────────────────────

def test_parsear_ordenes_separadores_y_repetidas():
    assert svc.parsear_ordenes("123901, 123902\n123950;123901  7") == [123901, 123902, 123950, 7]
    assert svc.parsear_ordenes("  ") == []


def test_parsear_ordenes_rechaza_texto():
    with pytest.raises(ValueError, match="'12a'"):
        svc.parsear_ordenes("123, 12a")


def test_filtro_cliente_vacio_y_comodines():
    assert svc.filtro_cliente("  ") == ("TRUE", {})
    donde, params = svc.filtro_cliente("50%_x")
    assert "ILIKE :patron" in donde and params == {"patron": "%50\\%\\_x%"}


# ── Con base de datos (solo en bases de prueba) ──────────────────────────────────

db = pytest.mark.skipif(settings.environment != "test", reason="borra tablas: solo en bases de prueba")


@pytest.fixture
async def guias(limpio, monkeypatch):  # noqa: F811
    await _sql("ALTER TABLE legacy.guia9901 ADD COLUMN no_entidad text, ADD COLUMN dirdes1 text, "
               "ADD COLUMN cod_men text, ADD COLUMN retorno text, ADD COLUMN ret_esc text, "
               "ADD COLUMN motivo text, ADD COLUMN cod_sec text, ADD COLUMN planilla text, ADD COLUMN lot_esc text, "
               "ADD COLUMN servicio text, ADD COLUMN n_servicio text")
    f = date(2026, 11, 2)
    await fila("guia9901", 1, "9003860413", f, orden="123901", no_entidad="BANCO CAJA SOCIAL",
               nombred="MARÍA PÉREZ", dirdes1="CL 63 # 27-12", cod_men="0123", ret_esc="E",
               planilla="400100", lot_esc="500200", servicio="2", n_servicio="EXTRACTOS ")
    await fila("guia9901", 2, CARVAJAL, f, orden="123902", no_entidad="CARVAJAL TECNOLOGIA",
               nombred="LUIS ROJAS", cod_men="0300", retorno="D", motivo="Rehusado", servicio="32", n_servicio="CATALOGOS")
    await fila("guia9901", 3, "9003860999", f, orden="123950", no_entidad="BANCO CAJA SOCIAL",
               cod_men="0123", cod_sec="*DEV_ 22")
    await fila("guia9901", 4, "9003861000", f, orden="124500", no_entidad="BANCO CAJA SOCIAL")
    await correr()
    await _sql("DELETE FROM audit.accesos WHERE username = :u", u=USUARIO["username"])
    monkeypatch.setattr(cifrado_s6, "cargar", lambda *a: LLAVES)
    app.dependency_overrides[router._auth.dependency] = lambda: USUARIO
    yield
    app.dependency_overrides.pop(router._auth.dependency, None)
    await _sql("DELETE FROM audit.accesos WHERE username = :u", u=USUARIO["username"])


async def _por_cliente(desde, hasta, cliente=""):
    async with engine.connect() as c:
        return await svc.por_cliente(c, LLAVES, desde, hasta, cliente)


@db
async def test_por_cliente_rango_y_cliente_como_el_script(guias):
    filas = await _por_cliente(123900, 124000, "caja social")
    assert [f["orden"] for f in filas] == ["123901", "123950"]
    assert [f["serial"] for f in await _por_cliente(123900, 124000, "carvajal")] == [CARVAJAL]
    assert len(await _por_cliente(123900, 124999)) == 4


@db
async def test_columnas_derivadas_y_datos_descifrados(guias):
    por_serial = {f["serial"]: f for f in await _por_cliente(123900, 124000)}
    a = por_serial["9003860413"]
    assert (a["nombred"], a["dirdes1"], a["estado"], a["cliente"]) == \
        ("MARÍA PÉREZ", "CL 63 # 27-12", "Entrega", "BANCO CAJA SOCIAL")
    assert a["planilla"] == "500200" and a["planilla_guia"] == "400100"  # mensajero → lot_esc
    assert a["colum_ciudad"] == "local" and a["cod_men"] == "0123"  # cod_men queda como texto
    c = por_serial[CARVAJAL]
    assert (c["cliente"], c["estado"], c["colum_ciudad"]) == ("Carvajal", "Rehusado", "nacional")
    assert por_serial["9003860999"]["estado"] == "Rehusada"  # mapeo *DEV_ (modo corregido)
    assert list(a) == svc.COLUMNAS


@db
async def test_n_servicio_sale_de_legacy_en_lugar_del_codigo(guias):
    assert "servicio" not in svc.COLUMNAS and svc.COLUMNAS[1] == "n_servicio"
    por_serial = {f["serial"]: f["n_servicio"] for f in await _por_cliente(123900, 124000)}
    assert por_serial == {"9003860413": "EXTRACTOS", CARVAJAL: "CATALOGOS", "9003860999": None}


@db
async def test_n_servicio_vacio_sin_fila_confiable_en_legacy(guias):
    # guia9902 no tiene la columna n_servicio
    await fila("guia9902", 1, "9003862000", date(2026, 11, 2), orden="123960")
    await correr()
    # Guía creada por el ERP: sin fila en legacy
    await _sql("INSERT INTO operacion.guias (serial, orden, origen) VALUES ('9003863000', '123961', 'erp')")
    # El SCO compactó la tabla y el registro 1 ya es de otro serial
    await _sql("UPDATE legacy.guia9901 SET serial = 'OTRO' WHERE _recno = 1")
    por_serial = {f["serial"]: f["n_servicio"] for f in await _por_cliente(123900, 124000)}
    assert por_serial == {"9003860413": None, CARVAJAL: "CATALOGOS", "9003860999": None,
                          "9003862000": None, "9003863000": None}


@db
async def test_por_numero_y_registro_en_auditoria(client, guias):
    r = await client.post("/api/consulta-ordenes/por-numero", json={"ordenes": "123902\n124500, 999"})
    assert r.status_code == 200, r.text
    assert r.json()["total"] == 2
    [acceso] = (await _sql("SELECT recurso, resultados, detalle FROM audit.accesos WHERE username = :u",
                           u=USUARIO["username"])).all()
    assert acceso.recurso == "consulta_ordenes" and acceso.resultados == 2
    assert sorted(acceso.detalle["seriales"]) == sorted([CARVAJAL, "9003861000"])


@db
async def test_excel_y_errores(client, guias):
    r = await client.get("/api/consulta-ordenes/por-cliente/excel",
                         params={"orden_desde": 123900, "orden_hasta": 124000, "cliente": "caja"})
    assert r.status_code == 200 and r.content[:2] == b"PK"
    celdas = [v for f in load_workbook(BytesIO(r.content)).active.iter_rows(values_only=True) for v in f]
    assert "n_servicio" in celdas and "EXTRACTOS" in celdas and "servicio" not in celdas
    r = await client.get("/api/consulta-ordenes/por-cliente", params={"orden_desde": 5, "orden_hasta": 1})
    assert r.status_code == 400
    r = await client.post("/api/consulta-ordenes/por-numero", json={"ordenes": "12x"})
    assert r.status_code == 400 and "12x" in r.json()["detail"]


@db
async def test_tope_de_filas(guias, monkeypatch):
    monkeypatch.setattr(svc, "MAX_FILAS", 2)
    with pytest.raises(svc.DemasiadasFilas):
        await _por_cliente(123900, 124999)
