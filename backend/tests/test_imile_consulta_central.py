"""Consulta central de iMile (datos del destinatario de una lista de guías) con un navegador
real contra el iMile FALSO de tests/fake_imile.py. Solo consulta."""
import pytest

from app.config import settings
from app.services.imile_consulta_central import ImileConsultaCentral, ImileConsultaCentralError
from app.services.imile_sesion import ImileSesion
from tests.fake_imile import CLAVE, CONSULTA_CENTRAL, USUARIO, _FakeImile, servidor_fake_imile


@pytest.fixture(scope="module")
def fake_imile_url():
    with servidor_fake_imile() as url:
        yield url


@pytest.fixture
async def sesion(fake_imile_url, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "imile_user", USUARIO)
    monkeypatch.setattr(settings, "imile_pass", CLAVE)
    s = ImileSesion(base_url=fake_imile_url, state_path=tmp_path / "sesion.json",
                    login_timeout_ms=3_000, espera_carga_ms=200,
                    recorrido_quieto_ms=1_000, recorrido_max_ms=5_000)
    yield s
    await s.cerrar()


async def test_trae_nombre_telefono_y_direccion_de_cada_guia(sesion):
    _FakeImile.consultas_central.clear()
    paquetes = await ImileConsultaCentral(sesion=sesion).consultar([" FAKE-CC-1 ", "FAKE-CC-2", "NO-EXISTE"])

    por_serial = {p.serial: p for p in paquetes}
    assert set(por_serial) == {"FAKE-CC-1", "FAKE-CC-2"}  # la que iMile no conoce no sale
    fila = CONSULTA_CENTRAL["FAKE-CC-2"]
    p = por_serial["FAKE-CC-2"]
    assert (p.nombre, p.telefono, p.direccion) == (
        fila["consigneeContact"], fila["consigneePhone"], fila["consigneeAddress"])
    # Una sola consulta con todas las guías, sin filtro de fechas
    assert len(_FakeImile.consultas_central) == 1
    assert _FakeImile.consultas_central[0]["waybillNos"] == ["FAKE-CC-1", "FAKE-CC-2", "NO-EXISTE"]


async def test_varias_guias_se_consultan_por_lotes_y_avisa_el_avance(sesion):
    _FakeImile.consultas_central.clear()
    avances = []
    paquetes = await ImileConsultaCentral(sesion=sesion, tam_lote=2).consultar(
        ["FAKE-CC-1", "FAKE-CC-2", "FAKE-CC-3"], avances.append)

    assert {p.serial for p in paquetes} == {"FAKE-CC-1", "FAKE-CC-2", "FAKE-CC-3"}
    assert [c["waybillNos"] for c in _FakeImile.consultas_central] == [["FAKE-CC-1", "FAKE-CC-2"], ["FAKE-CC-3"]]
    assert avances == [2, 3]


async def test_sin_encabezados_de_la_pagina_imile_no_autoriza(sesion, monkeypatch):
    consulta = ImileConsultaCentral(sesion=sesion)

    async def sin_encabezados(page):
        return {"content-type": "application/json"}

    monkeypatch.setattr(consulta, "_encabezados", sin_encabezados)
    with pytest.raises(ImileConsultaCentralError, match="Unauthorized"):
        await consulta.consultar(["FAKE-CC-1"])
