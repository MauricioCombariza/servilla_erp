"""La página de carga masiva manda los CSV grandes en gzip (.csv.gz)."""
import gzip

import pytest

from app.routers import ordenes as mod
from app.schemas.ordenes import CargaMasivaResult

URL = "/api/ordenes/carga-masiva"
CSV = b"orden,serial,fecha_recepcion\n" + b"1,ABC,2026-12-17\n" * 5000


@pytest.fixture
async def headers(client):
    r = await client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
def recibido(monkeypatch):
    """Lo que le llega a procesar_csv: [(nombre, contenido)]."""
    llamadas = []

    async def falsa(ruta, db, filename=""):
        with open(ruta, "rb") as f:
            llamadas.append((filename, f.read()))
        return CargaMasivaResult(
            total_filas=0, filas_ignoradas=0, seriales_nuevos=0, seriales_actualizados=0,
            ordenes_nuevas=0, ordenes_actualizadas=0, errores=[])
    monkeypatch.setattr(mod, "procesar_csv", falsa)
    monkeypatch.setattr(mod.settings, "imile_tracking_activo", False)
    return llamadas


async def _subir(client, headers, nombre, contenido):
    return await client.post(URL, headers=headers, files={"file": (nombre, contenido)})


@pytest.mark.parametrize("bloque", [64, 1024 * 1024])
async def test_gz_llega_igual_que_el_csv(client, headers, recibido, monkeypatch, bloque):
    monkeypatch.setattr(mod, "BLOQUE_LECTURA", bloque)
    for nombre, contenido in (("Dashboard.csv", CSV), ("Dashboard.csv.gz", gzip.compress(CSV))):
        r = await _subir(client, headers, nombre, contenido)
        assert r.status_code == 200, r.text
    assert recibido == [("dashboard.csv", CSV)] * 2


async def test_tope_se_mide_descomprimido(client, headers, recibido, monkeypatch):
    monkeypatch.setattr(mod, "MAX_UPLOAD_BYTES", len(CSV) - 1)
    comprimido = gzip.compress(CSV)
    assert len(comprimido) < len(CSV) // 10
    assert (await _subir(client, headers, "d.csv.gz", comprimido)).status_code == 413
    assert recibido == []


@pytest.mark.parametrize("contenido", [b"esto no es gzip", gzip.compress(CSV)[:-20], b""])
async def test_gz_danado_o_incompleto(client, headers, recibido, contenido):
    assert (await _subir(client, headers, "d.csv.gz", contenido)).status_code == 400
    assert recibido == []


async def test_otros_gz_no_se_aceptan(client, headers, recibido):
    assert (await _subir(client, headers, "d.xlsx.gz", gzip.compress(b"x"))).status_code == 400
