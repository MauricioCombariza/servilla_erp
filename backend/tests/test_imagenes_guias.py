"""Paso 7 de la Ola 1, consumidor 4: el detalle de /imagenes sale de operacion.guias
(IMAGENES_FUENTE=guias), descifra nombre y dirección solo de esa guía y lo registra en audit.accesos (S4)."""
from datetime import date, datetime, timezone
from itertools import count

import pytest
from sqlalchemy import text

from app.config import settings
from app.database import AsyncSessionLocal
from app.routers import imagenes as router_imagenes
from app.models.gestiones import SerialGestion
from app.services import cifrado_s6, imagenes_guias
from tests.test_etl_guias import LLAVES, _sql, limpio  # noqa: F401

pytestmark = pytest.mark.skipif(settings.environment != "test", reason="borra tablas: solo en bases de prueba")

URL = "/api/imagenes"
_recno = count(1)


async def guia(serial: str, **campos):
    valores = {"orden": "123000", "ciudad1": "BOGOTA", "planilla": "PL1", "cod_men": "9981", "ret_esc": "E",
               "dir_num": "12", "f_emi": date(2026, 12, 1), "f_lleva": date(2026, 12, 2), **campos}
    await _sql("""
        INSERT INTO operacion.guias (serial, tabla_legacy, recno_legacy, hash_legacy, orden, ciudad1, planilla,
                                     cod_men, ret_esc, dir_num, f_emi, f_lleva, nombred_c, dirdes1_c, llave_version)
        VALUES (:serial, 'guia9901', :recno, 0, :orden, :ciudad1, :planilla, :cod_men, :ret_esc, :dir_num, :f_emi,
                :f_lleva, pgp_sym_encrypt('NOMBRE PRUEBA', :llave), pgp_sym_encrypt('CL 1 # 2-3', :llave), :version)
    """, serial=serial, recno=next(_recno), llave=LLAVES.cifrado, version=LLAVES.version, **valores)


async def accesos() -> list:
    async with AsyncSessionLocal() as db:
        return (await db.execute(text(
            "SELECT username, resultados, detalle FROM audit.accesos WHERE recurso = 'imagenes' ORDER BY id"))).all()


@pytest.fixture(scope="module")
async def headers(client):
    r = await client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope="module", autouse=True)
async def pagina_imagenes():
    """Ninguna migración le da la página `imagenes` al rol administrador: se pone solo para estas pruebas."""
    await _sql("""INSERT INTO rol_paginas (rol, page_key) SELECT 'administrador', 'imagenes'
                  WHERE NOT EXISTS (SELECT 1 FROM rol_paginas WHERE rol = 'administrador' AND page_key = 'imagenes')""")
    yield
    await _sql("DELETE FROM rol_paginas WHERE rol = 'administrador' AND page_key = 'imagenes'")


@pytest.fixture(autouse=True)
async def preparar(limpio, monkeypatch):  # noqa: F811
    await _sql("DELETE FROM audit.accesos WHERE recurso = 'imagenes'")
    monkeypatch.setattr(settings, "imagenes_fuente", "guias")
    monkeypatch.setattr(cifrado_s6, "cargar", lambda *a, **k: LLAVES)
    yield
    await _sql("DELETE FROM audit.accesos WHERE recurso = 'imagenes'")


async def test_detalle_desde_guias_y_registra(client, headers):
    await guia("IM-1")
    r = await client.get(f"{URL}/IM-1", headers=headers)
    assert r.status_code == 200
    d = r.json()
    assert d["encontrado"] is True
    assert (d["nombred"], d["dirdes1"], d["ciudad1"], d["dir_num"]) == ("NOMBRE PRUEBA", "CL 1 # 2-3", "BOGOTA", "12")
    assert (d["f_emi"], d["f_lleva"]) == ("2026.12.01", "2026.12.02")  # como en histo
    assert d["image_url"] == "/api/imagenes/IM-1/foto"
    [(username, n, detalle)] = await accesos()
    assert (username, n, detalle["modo"], detalle["seriales"]) == ("admin", 1, "serial", ["IM-1"])


async def test_no_encontrado_tambien_registra(client, headers):
    r = await client.get(f"{URL}/NO-EXISTE", headers=headers)
    assert r.status_code == 200 and r.json()["encontrado"] is False
    [(_, n, detalle)] = await accesos()
    assert (n, detalle["termino"]) == (0, "NO-EXISTE")


async def test_sin_llaves_no_entrega(client, headers, monkeypatch):
    def sin(*a, **k):
        raise cifrado_s6.SinLlaves("no hay")
    monkeypatch.setattr(cifrado_s6, "cargar", sin)
    await guia("IM-2")
    r = await client.get(f"{URL}/IM-2", headers=headers)
    assert r.status_code == 503
    assert await accesos() == []


async def test_bases_web_no_toca_guias(client, headers, monkeypatch):
    """Con IMAGENES_FUENTE=bases_web (el valor por defecto) se sigue leyendo histo y no se registra."""
    monkeypatch.setattr(settings, "imagenes_fuente", "bases_web")

    async def histo(serial):
        return {"serial": serial, "ciudad1": "TUNJA"}

    async def no_usar(*_):
        raise AssertionError("no debe leer operacion.guias")

    monkeypatch.setattr(router_imagenes, "buscar_histo_serial_exacto", histo)
    monkeypatch.setattr(imagenes_guias, "detalle", no_usar)
    r = await client.get(f"{URL}/IM-3", headers=headers)
    assert r.json()["ciudad1"] == "TUNJA"
    assert await accesos() == []


async def test_script_comparar_corre(capsys):
    """scripts.comparar_imagenes corre de punta a punta (sin BASES_WEB_URL histo no trae nada) y
    deja la corrida en audit.accesos sin imprimir nombre ni dirección."""
    from scripts import comparar_imagenes
    await guia("IM-4")
    async with AsyncSessionLocal() as db:
        ahora = datetime.now(timezone.utc)
        db.add(SerialGestion(serial="IM-4", f_esc=date.today(), planilla="PG-IMG", cod_men="9981",
                             tipo_gestion="Entrega", fecha_creacion=ahora, fecha_modificacion=ahora))
        await db.commit()
    try:
        await comparar_imagenes.main(dias=7, n=50, muestra=5)
    finally:
        await _sql("DELETE FROM seriales_gestion WHERE planilla = 'PG-IMG'")
    salida = capsys.readouterr().out
    assert "solo en guias: 1" in salida
    assert "NOMBRE PRUEBA" not in salida and "CL 1" not in salida
    [(username, n, detalle)] = await accesos()
    assert (username, n, detalle["modo"]) == ("script:comparar_imagenes", 1, "comparacion")
