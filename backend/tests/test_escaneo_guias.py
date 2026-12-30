"""Entregas y devoluciones escritas por el ERP. Datos inventados."""
import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import text

from app.config import settings
from app.database import engine
from app.services import escaneo_guias as es
from app.services.ingreso_ordenes import ahora

pytestmark = pytest.mark.skipif(settings.environment != "test", reason="borra tablas: solo en bases de prueba")

R = "/api/escaneo-guias"
HOY = ahora().date()
CLIENTE = "CLIENTE ESCANEO PRUEBA"


async def _sql(q: str, **p):
    async with engine.begin() as c:
        r = await c.execute(text(q), p)
        return r.all() if r.returns_rows else None


async def _limpiar():
    await _sql("TRUNCATE operacion.guias, operacion.movimientos_guia CASCADE")
    await _sql("DELETE FROM seriales_gestion WHERE serial LIKE '91000000%' OR serial LIKE '92000000%'")
    await _sql("DELETE FROM clientes WHERE nombre_empresa = :n", n=CLIENTE)
    await _sql("DROP TABLE IF EXISTS legacy.cod_men")


@pytest.fixture
async def h(client, monkeypatch):
    monkeypatch.setattr(settings, "escritura_directa", "si")
    monkeypatch.setattr(settings, "gestion_fuente", "guias")
    monkeypatch.setattr(settings, "gestion_incremental", True)
    await _limpiar()
    await _sql("INSERT INTO clientes (nombre_empresa, nit, activo) VALUES (:n, '999000111', true)", n=CLIENTE)
    # 1 y 2 salieron en la planilla 111741; la 3 sigue en cajonera; la del SCO, en la 222000
    await _sql("""
        INSERT INTO operacion.guias (serial, origen, tabla_legacy, recno_legacy, hash_legacy, orden, cod_sec, retorno,
            ret_esc, cod_mot, cod_esc, motivo, planilla, cod_men, no_entidad, f_emi)
        VALUES ('9100000001', 'erp', NULL, NULL, NULL, '900101', '012A', 'l', 'i', '75', '97', 'Lleva Mensajero', '111741', '9123', :n, current_date),
               ('9100000002', 'erp', NULL, NULL, NULL, '900101', '012A', 'l', 'i', '75', '97', 'Lleva Mensajero', '111741', '9123', :n, current_date),
               ('9100000003', 'erp', NULL, NULL, NULL, '900101', '020', 'j', 'i', '71', '97', 'cajonera inicial', NULL, NULL, :n, current_date),
               ('9200000001', 'sco', 'guia9901', 1, 0, ' 900102', '012A', 'l ', 'i', '75', '97', 'Lleva Mensajero', '222000', '0077', :n, current_date)
    """, n=CLIENTE)
    await _sql("CREATE TABLE legacy.cod_men (_recno integer, _borrado boolean DEFAULT false, cod_men text)")
    await _sql("INSERT INTO legacy.cod_men VALUES (1, false, '9123'), (2, false, '0077')")
    r = await client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    yield {"Authorization": f"Bearer {r.json()['access_token']}"}
    await _limpiar()


async def _g(serial):
    return (await _sql("SELECT * FROM operacion.guias WHERE serial = :s", s=serial))[0]


async def _gestion(serial):
    f = await _sql("SELECT planilla, tipo_gestion, cod_men, f_esc FROM seriales_gestion WHERE serial = :s", s=serial)
    return tuple(f[0]) if f else None


def _e(codigo, **x):
    return {"codigo": codigo, "clase": "E", "cod_mot": "50", "fecha": str(HOY), **x}


async def test_entrega_y_deshacer(h, client):
    antes = await _g("9100000001")
    r = await client.post(f"{R}/leer", headers=h, json=_e(" 9100000001 "))
    assert r.status_code == 200, r.text
    x = r.json()
    assert (x["estado"], x["lote"], x["cod_men"], x["avisos"]) == ("entregada", "111741", "9123", [])
    g = await _g("9100000001")
    assert (g.retorno, g.cod_mot, g.motivo, g.f_ret, g.lote) == ("E", "50", "Entrega", HOY, "111741")
    assert (g.ret_esc, g.cod_esc, g.mot_esc, g.f_esc, g.lot_esc) == ("E", "50", "Entrega", HOY, "111741")
    assert await _gestion("9100000001") == ("111741", "Entrega", "9123", HOY)  # la planilla con que se liquida
    m = (await client.get(f"{R}/movimientos", headers=h)).json()[0]
    assert (m["guias"], m["serial"], m["estado"], m["usuario"], m["deshecho"]) == (1, "9100000001", "entregada", "admin", False)
    ruta = f"{R}/movimientos/{x['grupo']}/deshacer"
    assert (await client.post(ruta, headers=h)).json() == {"guias": 1, "omitidas": 0, "liquidadas": 0}
    g = await _g("9100000001")
    for campo in ("retorno", "cod_mot", "motivo", "f_ret", "lote", "ret_esc", "cod_esc", "f_esc", "lot_esc", "cod_men", "planilla"):
        assert getattr(g, campo) == getattr(antes, campo), campo
    assert (await _gestion("9100000001"))[0] == ""  # sale de la planilla en /planillas
    assert (await client.post(ruta, headers=h)).status_code == 409


async def test_devolucion_llega_a_gestion_con_su_motivo(h, client):
    r = await client.post(f"{R}/leer", headers=h, json=_e("9100000002", clase="D", cod_mot="22"))
    assert r.status_code == 200, r.text
    g = await _g("9100000002")
    assert (g.retorno, g.ret_esc, g.cod_mot, g.cod_esc, g.motivo, g.mot_esc) == ("D", "D", "22", "22", "Rehusada", "Rehusada")
    assert (await _gestion("9100000002"))[:2] == ("111741", "Devolucion")
    r = await client.post(f"{R}/leer", headers=h, json=_e("9100000001", clase="E", cod_mot="22"))
    assert r.status_code == 409 and "motivo" in r.json()["detail"]


async def test_ya_cerrada_solo_se_corrige_a_proposito(h, client):
    await client.post(f"{R}/leer", headers=h, json=_e("9100000001", lote="507100"))
    r = await client.post(f"{R}/leer", headers=h, json=_e("9100000001", clase="D", cod_mot="1"))
    assert r.status_code == 409 and "ya estaba entregada" in r.json()["detail"] and r.headers["x-ya-cerrada"] == "1"
    r = await client.post(f"{R}/leer", headers=h, json=_e("9100000001", clase="D", cod_mot="1", corregir=True))
    assert r.json()["lote"] == "507100" and r.json()["avisos"] == ["Antes estaba entregada"]
    assert (await _gestion("9100000001"))[1] == "Devolucion"
    # ya liquidada: la guía cambia, pero se avisa que en Gestiones no
    await _sql("UPDATE seriales_gestion SET estado = 'liquidado' WHERE serial = '9100000001'")
    r = await client.post(f"{R}/leer", headers=h, json=_e("9100000001", corregir=True))
    assert any("liquidada" in a for a in r.json()["avisos"])
    assert (await _gestion("9100000001"))[1] == "Devolucion"


async def test_sin_planilla_pide_lote_y_mensajero(h, client):
    r = await client.post(f"{R}/leer", headers=h, json=_e("9100000003"))
    assert r.status_code == 409 and "escribe el lote y el mensajero" in r.json()["detail"]
    r = await client.post(f"{R}/leer", headers=h, json=_e("9100000003", lote="507100", cod_men="9999"))
    assert r.status_code == 409 and "9999 no existe" in r.json()["detail"]
    assert (await _g("9100000003")).retorno == "j"
    r = await client.post(f"{R}/leer", headers=h, json=_e("9100000003", lote="0507100"[1:], cod_men="77"))
    assert r.status_code == 200, r.text
    g = await _g("9100000003")
    assert (g.lot_esc, g.cod_men, g.planilla) == ("507100", "0077", None)
    r = await client.post(f"{R}/leer", headers=h, json=_e("9100000001", cod_men="77"))
    assert r.json()["avisos"] == ["La llevaba el 9123"]


async def test_fecha_y_codigo(h, client):
    for dias in (-1, es.DIAS_ATRAS + 1):
        r = await client.post(f"{R}/leer", headers=h, json=_e("9100000001", fecha=str(HOY - timedelta(days=dias))))
        assert r.status_code == 409 and "últimos 25 días" in r.json()["detail"]
    r = await client.post(f"{R}/leer", headers=h, json=_e("777"))
    assert r.status_code == 409 and "no existe" in r.json()["detail"]


async def test_piloto_y_apagada(h, client, monkeypatch):
    monkeypatch.setattr(settings, "escritura_directa", "piloto")
    r = await client.post(f"{R}/leer", headers=h, json=_e("9200000001"))
    assert r.status_code == 409 and "es del SCO" in r.json()["detail"]
    assert (await client.post(f"{R}/leer", headers=h, json=_e("9100000001"))).status_code == 200
    monkeypatch.setattr(settings, "escritura_directa", "no")
    assert (await client.get(R, headers=h)).json()["modo"] == "no"
    assert (await client.post(f"{R}/leer", headers=h, json=_e("9100000002"))).status_code == 409
    assert (await _g("9200000001")).origen == "sco"


async def test_dos_lecturas_a_la_vez(h):
    d = es.Datos(clase="E", cod_mot="50", fecha=HOY)

    async def una():
        async with engine.begin() as c:
            try:
                await es.leer(c, "9100000001", d, usuario_id=None)
                await asyncio.sleep(0.1)
                return 1
            except es.YaCerrada:
                return 0
    assert sorted(await asyncio.gather(una(), una())) == [0, 1]


# ── Escáner de imágenes ──────────────────────────────────────────────────────────

KODAK_3500 = b"""Start: 30/12/2026
Full Path: V:\\trab\\20261230\\507100\\00000001.TIF
Bar Code Cnt: 1
1: Bar Code: 9100000001
Full Path: V:\\trab\\20261230\\507100\\00000002.TIF
Bar Code Cnt: 0
Full Path: V:\\trab\\20261230\\507100\\00000003.TIF
Bar Code Cnt: 1
1: Bar Code: 9100000003
Full Path: V:\\trab\\20261230\\507100\\00000004.TIF
Bar Code Cnt: 1
1: Bar Code: 9200000001
Full Path: V:\\trab\\20261230\\507100\\00000005.TIF
Bar Code Cnt: 0
"""


def test_formatos_del_escaner():
    leidos, sin_codigo = es.leer_archivo(KODAK_3500)
    assert leidos == [("9100000001", "00000001"), ("9100000003", "00000003"), ("9200000001", "00000004")]
    assert sin_codigo == 2
    kodak_i = b'"V:\\trab\\20261230\\507100\\00000001.TIF",1,"9100000001"\r\n"V:\\trab\\20261230\\507100\\00000002.TIF",0,""\r\n'
    assert es.leer_archivo(kodak_i) == ([("9100000001", "00000001")], 1)
    assert es.leer_archivo(b"serial\n9100000001\n\n09100000003\n") == ([("9100000001", ""), ("09100000003", "")], 0)
    with pytest.raises(es.NoSePuede):
        es.leer_archivo(b"PK\x03\x04")


def test_prefijos_de_la_pistola():
    assert "1464123456" in es.codigos("9464123456")
    assert es.codigos("0100123456")[1] == "100123456"
    assert es.codigos("301234567")[-1] == "3012345671"  # 3·3+0+1·3+2+3·3+4+5·3+6+7·3 = 69


async def test_archivo_muestra_y_despues_registra(h, client, monkeypatch):
    monkeypatch.setattr(settings, "escritura_directa", "piloto")
    datos = {"clase": "E", "cod_mot": "50", "fecha": str(HOY), "lote": "507100"}

    async def subir(contenido=KODAK_3500, **x):
        return await client.post(f"{R}/archivo", headers=h, data=datos | x, files={"file": ("VCDEMO.LOG", contenido)})
    r = await subir()
    assert r.status_code == 200, r.text
    x = r.json()
    assert (x["aplicado"], x["guias"], x["sin_codigo"], x["del_sco"], x["sin_mensajero"]) == (
        False, 1, 2, ["9200000001"], ["9100000003"])
    assert (await _g("9100000001")).retorno == "l"  # solo mostró
    x = (await subir(aplicar="true", cod_men="77")).json()
    assert (x["aplicado"], x["guias"]) == (True, 2)
    g = await _g("9100000003")
    assert (g.retorno, g.lot_esc, g.imagen, g.cod_men) == ("E", "507100", "00000003", "0077")
    assert (await _gestion("9100000003"))[0] == "507100"
    r = await subir(aplicar="true", cod_men="77")
    assert r.status_code == 409 and "No hay guías" in r.json()["detail"]
    assert (await client.post(f"{R}/movimientos/{x['grupo']}/deshacer", headers=h)).json()["guias"] == 2
    g = await _g("9100000003")
    assert (g.retorno, g.imagen, g.cod_men) == ("j", None, None)
    assert (await subir(lote="")).status_code in (409, 422)
    assert (await subir(b"PK\x03\x04")).status_code == 409


async def test_permiso_propio(h, client):
    assert (await client.get(R)).status_code == 401
