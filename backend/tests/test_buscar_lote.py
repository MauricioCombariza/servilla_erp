"""Búsqueda por lote en /buscar: POST /api/buscar/paquetes (+ Excel)."""
import io
from datetime import date, datetime, timezone

import pytest
from openpyxl import load_workbook
from sqlalchemy import delete

import app.routers.buscar as buscar_router
from app.config import settings
from app.database import AsyncSessionLocal
from app.models.gestiones import SerialGestion

PREFIJO = "LOTE-T-"


@pytest.fixture(scope="module")
async def headers(client):
    r = await client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(autouse=True)
async def datos(monkeypatch):
    async def _limpiar():
        async with AsyncSessionLocal() as db:
            await db.execute(delete(SerialGestion).where(SerialGestion.serial.like(f"{PREFIJO}%")))
            await db.commit()

    await _limpiar()
    async with AsyncSessionLocal() as db:
        for i, estado in ((1, "pendiente"), (2, "liquidado")):
            db.add(SerialGestion(serial=f"{PREFIJO}{i}", f_emi=date(2026, 11, i), f_esc=date(2026, 11, i),
                                 planilla=f"PL{i}", cod_men="9999", tipo_gestion="Entrega", estado=estado,
                                 fecha_creacion=datetime.now(timezone.utc),
                                 fecha_modificacion=datetime.now(timezone.utc)))
        await db.commit()

    histo_pedidos: list[list[str]] = []

    async def histo_falso(seriales):
        histo_pedidos.append(list(seriales))
        return [
            {"serial": f"{PREFIJO}H", "nombred": "ana", "dirdes1": "CL 1", "ciudad1": "bogota",
             "f_emi": "2026.01.01", "cod_men": "10", "cod_esc": "viejo"},
            {"serial": f"{PREFIJO}H", "nombred": "ana", "dirdes1": "CL 1", "ciudad1": "bogota",
             "f_emi": "2026.10.01", "cod_men": "10", "cod_esc": "reciente"},
        ]

    monkeypatch.setattr(buscar_router, "buscar_histo_seriales", histo_falso)
    # Estas pruebas cubren ERP + bases_web; ERP + operacion.guias está en test_buscar_guias.py
    monkeypatch.setattr(settings, "buscar_fuente", "bases_web")
    yield histo_pedidos
    await _limpiar()


async def test_lote_orden_dedupe_y_fuentes(client, headers, datos):
    texto = f"{PREFIJO}2\n{PREFIJO}X, {PREFIJO}1\t{PREFIJO}H {PREFIJO}2"
    r = await client.post("/api/buscar/paquetes", json={"seriales": [texto]}, headers=headers)
    assert r.status_code == 200
    data = r.json()
    assert [i["serial_buscado"] for i in data["items"]] == [
        f"{PREFIJO}2", f"{PREFIJO}X", f"{PREFIJO}1", f"{PREFIJO}H",
    ]
    assert (data["total"], data["encontrados"], data["no_encontrados"]) == (4, 3, 1)
    por_serial = {i["serial_buscado"]: i for i in data["items"]}
    assert por_serial[f"{PREFIJO}2"]["estado"] == "liquidado"
    assert por_serial[f"{PREFIJO}2"]["fuente"] == "ERP"
    assert por_serial[f"{PREFIJO}X"]["encontrado"] is False
    # Del histórico se toma la fila de f_emi más reciente
    assert por_serial[f"{PREFIJO}H"]["estado"] == "reciente"
    assert por_serial[f"{PREFIJO}H"]["fuente"] == "Histórico"
    # Al histórico solo se le preguntan los que no están en el ERP
    assert datos == [[f"{PREFIJO}X", f"{PREFIJO}H"]]


async def test_lote_vacio_y_limite(client, headers):
    r = await client.post("/api/buscar/paquetes", json={"seriales": [" ", ""]}, headers=headers)
    assert r.status_code == 422
    r = await client.post("/api/buscar/paquetes", json={"seriales": [" ".join(f"S{i}" for i in range(1001))]},
                          headers=headers)
    assert r.status_code == 422


async def test_lote_excel(client, headers):
    r = await client.post("/api/buscar/paquetes/excel", json={"seriales": [f"{PREFIJO}1", f"{PREFIJO}X"]},
                          headers=headers)
    assert r.status_code == 200
    ws = load_workbook(io.BytesIO(r.content)).active
    valores = [c.value for fila in ws.iter_rows() for c in fila]
    assert f"{PREFIJO}1" in valores and f"{PREFIJO}X" in valores and "No" in valores
