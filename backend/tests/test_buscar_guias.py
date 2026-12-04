"""Paso 7 de la Ola 1: la pantalla de buscar lee operacion.guias y registra cada consulta (S4).

Usa las tablas sintéticas y los ayudantes de test_etl_guias.py.
"""
import pytest

from app.config import settings
from app.database import engine
from app.main import app
from app.routers import buscar as buscar_router
from app.services import cifrado_s6, guias_consulta
from tests.test_etl_guias import A25, B25, C26, LLAVES, _sql, correr, fila, limpio  # noqa: F401

pytestmark = pytest.mark.skipif(settings.environment != "test", reason="borra tablas: solo en bases de prueba")

USUARIO = {"id": None, "username": "test-buscar", "rol": "administrador"}
URL = "/api/buscar/paquete"


@pytest.fixture(autouse=True)
async def preparar(limpio, monkeypatch):  # noqa: F811
    await _sql("ALTER TABLE legacy.guia9901 ADD COLUMN identdes text, ADD COLUMN teled1 text, "
               "ADD COLUMN dirdes1 text, ADD COLUMN ciudad1 text, ADD COLUMN cod_esc text")
    await fila("guia9901", 1, "9003860413", A25, nombred="MARÍA PÉREZ", identdes="1.023.456-7",
               teled1="+57 310 555 1234", dirdes1="CL 63 # 27-12", ciudad1="BOGOTA", cod_esc="E")
    await fila("guia9901", 2, "9003860999", C26, nombred="LUIS ROJAS", identdes="1023456-7", teled1="3105551234")
    await fila("guia9901", 3, "X_1%", B25, nombred="RARO")
    await correr()
    await _sql("DELETE FROM audit.accesos WHERE username = :u", u=USUARIO["username"])
    monkeypatch.setattr(cifrado_s6, "cargar", lambda *a: LLAVES)
    monkeypatch.setattr(settings, "buscar_fuente", "guias")
    app.dependency_overrides[buscar_router._auth.dependency] = lambda: USUARIO
    yield
    app.dependency_overrides.pop(buscar_router._auth.dependency, None)
    await _sql("DELETE FROM audit.accesos WHERE username = :u", u=USUARIO["username"])


async def _buscar(q: str, modo: str):
    async with engine.connect() as c:
        return await guias_consulta.buscar(c, LLAVES, q, modo)


async def _accesos() -> list[dict]:
    filas = await _sql("SELECT * FROM audit.accesos WHERE username = :u ORDER BY id", u=USUARIO["username"])
    return [dict(f._mapping) for f in filas]


# ── Servicio ─────────────────────────────────────────────────────────────────────

async def test_serial_exacto_y_parcial_descifra_lo_que_devuelve():
    [g] = await _buscar("9003860413", "serial")
    assert (g.nombre, g.direccion, g.ciudad, g.estado) == ("MARÍA PÉREZ", "CL 63 # 27-12", "BOGOTA", "E")
    assert [x.serial for x in await _buscar("900386", "serial")] == ["9003860999", "9003860413"]  # recientes primero


async def test_serial_con_comodines_no_los_usa_como_patron():
    assert [x.serial for x in await _buscar("X_1%", "serial")] == ["X_1%"]
    assert [x.serial for x in await _buscar("_", "serial")] == ["X_1%"]
    assert [x.serial for x in await _buscar("%", "serial")] == ["X_1%"]


async def test_cedula_y_telefono_con_cualquier_formato():
    assert {x.serial for x in await _buscar("10.234.567", "cedula")} == {"9003860413", "9003860999"}
    assert [x.serial for x in await _buscar("(310) 555-1234", "telefono")][0] == "9003860999"
    assert await _buscar("999", "cedula") == []
    assert await _buscar("C.C.", "cedula") == []


async def test_cedula_y_telefono_de_relleno_no_se_buscan():
    await fila("guia9901", 4, "R1", A25, nombred="UNO", identdes="0000000000000", teled1="0000000000")
    await fila("guia9901", 5, "R2", A25, nombred="DOS", identdes="0000000000000", teled1="0000000000")
    await correr()
    assert await _buscar("0000000000000", "cedula") == []
    assert await _buscar("000-000-0000", "telefono") == []
    assert await _buscar("11111", "cedula") == []


async def test_otra_version_de_llave_no_rompe_la_busqueda():
    await _sql("UPDATE operacion.guias SET llave_version = 's6v0' WHERE serial = '9003860413'")
    [g] = await _buscar("9003860413", "serial")
    assert g.nombre is None and g.ciudad == "BOGOTA"


def test_enmascarar():
    assert guias_consulta.enmascarar("1.023.456-7") == "****4567"
    assert guias_consulta.enmascarar("+57 310 555 1234") == "********1234"


# ── API ──────────────────────────────────────────────────────────────────────────

async def test_api_serial_registra_la_consulta(client):
    r = await client.get(URL, params={"q": "9003860413", "modo": "serial"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["historico"] == 1 and d["items"][0]["nombre"] == "María Pérez"
    [a] = await _accesos()
    assert a["recurso"] == "buscar_guias" and a["canal"] == "web" and a["resultados"] == 1
    assert a["detalle"] == {"modo": "serial", "termino": "9003860413", "seriales": ["9003860413"]}


async def test_api_cedula_registra_enmascarada(client):
    r = await client.get(URL, params={"q": "1.023.456-7", "modo": "cedula"})
    assert r.status_code == 200 and r.json()["total"] == 2
    [a] = await _accesos()
    assert a["detalle"]["termino"] == "****4567"
    assert "1023456" not in str(a)


async def test_api_telefono(client):
    r = await client.get(URL, params={"q": "3105551234", "modo": "telefono"})
    assert r.status_code == 200 and r.json()["total"] == 2


async def test_api_sin_resultados_tambien_se_registra(client):
    r = await client.get(URL, params={"q": "NO-EXISTE", "modo": "serial"})
    assert r.status_code == 200 and r.json()["total"] == 0
    [a] = await _accesos()
    assert a["resultados"] == 0 and a["detalle"]["seriales"] == []


async def test_api_sin_llaves_responde_503_y_no_registra(client, monkeypatch):
    def sin_llaves(*a):
        raise cifrado_s6.SinLlaves("no hay")
    monkeypatch.setattr(cifrado_s6, "cargar", sin_llaves)
    r = await client.get(URL, params={"q": "9003860413", "modo": "serial"})
    assert r.status_code == 503
    assert await _accesos() == []


async def test_api_respuesta_sin_bytes_cifrados(client):
    r = await client.get(URL, params={"q": "900386", "modo": "serial"})
    assert "\\\\x" not in r.text and "PGP" not in r.text


async def test_api_con_bases_web_no_toca_operacion(client, monkeypatch):
    monkeypatch.setattr(settings, "buscar_fuente", "bases_web")
    r = await client.get(URL, params={"q": "9003860413", "modo": "serial"})
    assert r.status_code == 200 and r.json()["historico"] == 0  # bases_web vacío en pruebas
    r = await client.get(URL, params={"q": "1023456", "modo": "cedula"})
    assert r.json()["total"] == 0
    assert await _accesos() == []


# ── Listado de seriales (POST /api/buscar/paquetes) ─────────────────────────────

async def test_lote_lee_operacion_guias_y_completa_con_histo(client, monkeypatch):
    pedidos_histo: list[list[str]] = []

    async def histo_falso(seriales):
        pedidos_histo.append(list(seriales))
        return [{"serial": "VIEJA-2019", "nombred": "ana", "f_emi": "2019.01.01", "cod_esc": "E"}]
    monkeypatch.setattr(buscar_router, "buscar_histo_seriales", histo_falso)

    r = await client.post("/api/buscar/paquetes", json={"seriales": ["9003860413 9003860999 VIEJA-2019 NO-EXISTE"]})
    assert r.status_code == 200, r.text
    d = {i["serial_buscado"]: i for i in r.json()["items"]}
    assert d["9003860413"]["fuente"] == "Histórico" and d["9003860413"]["nombre"] == "María Pérez"
    assert d["9003860999"]["encontrado"] and d["VIEJA-2019"]["encontrado"]
    assert d["NO-EXISTE"]["encontrado"] is False
    # A bases_web solo se le pregunta lo que no está en operacion.guias
    assert pedidos_histo == [["VIEJA-2019", "NO-EXISTE"]]
    [a] = await _accesos()
    assert a["detalle"]["modo"] == "lote" and a["resultados"] == 2
    assert sorted(a["detalle"]["seriales"]) == ["9003860413", "9003860999"]


async def test_lote_excel_tambien_se_registra(client, monkeypatch):
    async def histo_vacio(seriales):
        return []
    monkeypatch.setattr(buscar_router, "buscar_histo_seriales", histo_vacio)
    r = await client.post("/api/buscar/paquetes/excel", json={"seriales": ["9003860413"]})
    assert r.status_code == 200
    [a] = await _accesos()
    assert a["detalle"]["modo"] == "lote_excel"


async def test_lote_sin_llaves_responde_503(client, monkeypatch):
    def sin_llaves(*a):
        raise cifrado_s6.SinLlaves("no hay")
    monkeypatch.setattr(cifrado_s6, "cargar", sin_llaves)
    r = await client.post("/api/buscar/paquetes", json={"seriales": ["9003860413"]})
    assert r.status_code == 503
