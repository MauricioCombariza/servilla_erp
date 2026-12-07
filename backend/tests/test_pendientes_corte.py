"""Corte de días de /pendientes-entrega por tipo: courier externo 180, mensajeros 60."""
from datetime import date, timedelta

import pytest
from sqlalchemy import delete

import app.services.pendientes_entrega_service as svc
from app.config import settings
from app.database import AsyncSessionLocal
from app.models.personal import Personal

URL = "/api/pendientes-entrega"
PERSONAS = {"9971": "courier_externo", "9972": "mensajero"}


def _f(dias: int) -> str:
    return (date.today() - timedelta(days=dias)).strftime("%Y.%m.%d")


def _fila(cod: str, serial: str, hace: int) -> dict:
    return {"serial": serial, "orden": "123000", "cod_men": cod, "f_emi": _f(hace), "planilla": "PL"}


@pytest.fixture(scope="module")
async def headers(client):
    r = await client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(autouse=True)
async def preparar(monkeypatch):
    async def _limpiar():
        async with AsyncSessionLocal() as db:
            await db.execute(delete(Personal).where(Personal.codigo.in_(list(PERSONAS))))
            await db.commit()

    await _limpiar()
    async with AsyncSessionLocal() as db:
        for i, (cod, tipo) in enumerate(PERSONAS.items()):
            db.add(Personal(codigo=cod, nombre_completo=f"Corte {tipo}", identificacion=f"TEST-CORTE-{i}",
                            tipo_personal=tipo, activo=True))
        await db.commit()

    pedidos: list[int] = []

    async def fetch_falso(codigos, dias_corte=60):
        pedidos.append(dias_corte)
        filas = [_fila("9971", "C-30", 30), _fila("9971", "C-120", 120),
                 _fila("9972", "M-30", 30), _fila("9972", "M-120", 120)]
        corte = _f(dias_corte)
        return [f for f in filas if int(f["cod_men"]) in codigos and f["f_emi"] >= corte]

    monkeypatch.setattr(svc, "fetch_pendientes_courier", fetch_falso)
    monkeypatch.setattr(settings, "pendientes_fuente", "bases_web")  # estas pruebas simulan histo
    yield pedidos
    await _limpiar()


def _mia(personas, cod):
    return next(p for p in personas if p["cod_men"] == cod)


async def test_resumen_por_tipo(client, headers, preparar):
    r = (await client.get(f"{URL}/resumen", params={"tipo": "courier_externo"}, headers=headers)).json()
    assert _mia(r["personas"], "9971")["pendientes"] == 2  # 30 y 120 días: dentro de 180
    assert r["corte_desde"] == (date.today() - timedelta(days=180)).isoformat()

    r = (await client.get(f"{URL}/resumen", params={"tipo": "mensajero"}, headers=headers)).json()
    assert _mia(r["personas"], "9972")["pendientes"] == 1  # solo el de 30 días
    assert r["corte_desde"] == (date.today() - timedelta(days=60)).isoformat()
    assert preparar == [180, 60]


async def test_dias_corte_explicito_manda(client, headers):
    r = (await client.get(f"{URL}/resumen", params={"tipo": "courier_externo", "dias_corte": 60},
                          headers=headers)).json()
    assert _mia(r["personas"], "9971")["pendientes"] == 1


async def test_resumen_mensual_recorta_cada_tipo(client, headers):
    r = (await client.get(f"{URL}/resumen-mensual", headers=headers)).json()
    mes_viejo = _f(120)[:7]
    fila = next((m for m in r["meses"] if m["anomes"] == mes_viejo), None)
    assert fila is not None
    # en el mes de hace 120 días cuenta el courier (180) pero no el mensajero (60)
    assert fila["courier_externo"] >= 1
    assert fila["mensajero"] == 0


async def test_excel_mensual_recorta_mensajeros(client, headers):
    from io import BytesIO

    from openpyxl import load_workbook
    r = await client.get(f"{URL}/excel-mensual", params={"anomes": _f(120)[:7]}, headers=headers)
    assert r.status_code == 200
    valores = {c.value for fila in load_workbook(BytesIO(r.content)).active.iter_rows() for c in fila}
    assert "C-120" in valores and "M-120" not in valores
