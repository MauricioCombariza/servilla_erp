"""Cajonera y planilla-lleva escritas por el ERP. Datos inventados."""
import asyncio

import pytest
from sqlalchemy import text

from app.config import settings
from app.database import AsyncSessionLocal, engine
from app.services import cajonera as cj
from app.services import numeracion
from app.services import planilla_lleva as pl

pytestmark = pytest.mark.skipif(settings.environment != "test", reason="borra tablas: solo en bases de prueba")

CAJ, LLEVA = "/api/cajonera", "/api/gestiones/planillas/lleva"
TABLAS = ("operacion.guias, operacion.movimientos_guia, operacion.contadores, operacion.ingreso_ordenes, "
          "operacion.lleva_envios, puente.lleva_salida, puente.lleva_resultado")


async def _sql(q: str, **p):
    async with engine.begin() as c:
        r = await c.execute(text(q), p)
        return r.all() if r.returns_rows else None


async def _limpiar():
    await _sql(f"TRUNCATE {TABLAS} CASCADE")
    await _sql("DROP TABLE IF EXISTS legacy.sec_uni, legacy.cajon, legacy.cod_men")


@pytest.fixture
async def h(client, monkeypatch):
    monkeypatch.setattr(settings, "escritura_directa", "si")
    await _limpiar()
    # 900101: tres guías del ERP en dos sectores. 900102: una del SCO, en otro sector
    await _sql("""
        INSERT INTO operacion.guias (serial, origen, tabla_legacy, recno_legacy, hash_legacy, orden, cod_sec, retorno,
                                     ret_esc, cod_mot, no_entidad, f_emi)
        VALUES ('9100000001', 'erp', NULL, NULL, NULL, '900101', '012A', 'i', 'i', '97', 'CLIENTE X', current_date),
               ('9100000002', 'erp', NULL, NULL, NULL, '900101', '012A', 'i', 'i', '97', 'CLIENTE X', current_date),
               ('9100000003', 'erp', NULL, NULL, NULL, '900101', '020', 'i', 'i', '97', 'CLIENTE X', current_date),
               ('9200000001', 'sco', 'guia9901', 1, 0, ' 900102', '012A', 'i ', 'i', '97', 'CLIENTE Y', current_date)""")
    await _sql("""CREATE TABLE legacy.sec_uni (_recno integer, _borrado boolean DEFAULT false, cod_sec text, sec_hom text,
                  alias text, localidad text, definicion text)""")
    await _sql("INSERT INTO legacy.sec_uni VALUES (1, false, '012A', '012', '', '', ''), (2, false, '020', '020', '', '', '')")
    await _sql("CREATE TABLE legacy.cod_men (_recno integer, _borrado boolean DEFAULT false, cod_men text)")
    await _sql("INSERT INTO legacy.cod_men VALUES (1, false, '9123'), (2, false, '0077')")
    await _sql("CREATE TABLE legacy.cajon (_recno integer, _borrado boolean, serial text, orden text, cod_sec text)")
    await _sql("INSERT INTO legacy.cajon VALUES (1, false, '555', ' 900102', '012A ')")
    async with engine.begin() as c:
        await numeracion.iniciar_planilla(c, 111740)
    r = await client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    yield {"Authorization": f"Bearer {r.json()['access_token']}"}
    await _limpiar()


async def _estado(serial):
    return (await _sql("SELECT * FROM operacion.guias WHERE serial = :s", s=serial))[0]


async def _numero():
    return (await _sql("SELECT ultimo FROM operacion.contadores WHERE nombre = 'planilla'"))[0][0]


async def _todo_a_cajonera():
    await _sql("UPDATE operacion.guias SET retorno = 'j', cod_mot = '71'")


# ── Cajonera ─────────────────────────────────────────────────────────────────────

async def test_leer_una_guia_pasa_todo_el_sector(h, client):
    r = await client.post(f"{CAJ}/leer", headers=h, json={"codigo": " 9100000002 "})
    assert r.status_code == 200, r.text
    assert (r.json()["orden"], r.json()["cod_sec"], r.json()["guias"]) == ("900101", "012A", 2)
    g = await _estado("9100000001")
    assert (g.retorno, g.cod_mot, g.motivo, g.ret_esc) == ("j", "71", "cajonera inicial", "i") and g.f_ret
    assert (await _estado("9100000003")).retorno == "i"  # otro sector
    r = await client.post(f"{CAJ}/leer", headers=h, json={"codigo": "9100000001"})
    assert r.status_code == 409 and "ya está en cajonera" in r.json()["detail"]


async def test_leer_ficha_y_cero_del_codigo_de_barras(h, client):
    r = await client.post(f"{CAJ}/leer", headers=h, json={"codigo": "0555"})
    assert r.status_code == 200, r.text
    assert r.json()["orden"] == "900102"
    g = await _estado("9200000001")
    assert (g.retorno, g.origen) == ("j", "erp")  # desde el corte la guía es del ERP
    r = await client.post(f"{CAJ}/leer", headers=h, json={"codigo": "777"})
    assert r.status_code == 409 and "no es de una guía" in r.json()["detail"]


async def test_lista_pasar_y_deshacer(h, client):
    r = (await client.get(CAJ, headers=h)).json()
    assert [(g["orden"], g["cod_sec"], g["por_pasar"]) for g in r["grupos"]] == [
        ("900102", "012A", 1), ("900101", "012A", 2), ("900101", "020", 1)]
    grupos = [{"orden": "900101", "cod_sec": s} for s in ("012A", "020")]
    p = (await client.post(f"{CAJ}/pasar", headers=h, json={"grupos": grupos})).json()
    assert p["guias"] == 3 and p["orden"] == ""
    assert (await client.get(CAJ, headers=h, params={"orden": 900101})).json()["grupos"] == []
    m = (await client.get(f"{CAJ}/movimientos", headers=h)).json()[0]
    assert (m["guias"], m["sectores"], m["usuario"], m["deshecho"]) == (3, ["012A", "020"], "admin", False)
    ruta = f"{CAJ}/movimientos/{m['grupo']}/deshacer"
    assert (await client.post(ruta, headers=h)).json() == {"guias": 3, "omitidas": 0}
    g = await _estado("9100000001")
    assert (g.retorno, g.cod_mot, g.motivo, g.f_ret) == ("i", "97", None, None)
    assert (await client.post(ruta, headers=h)).status_code == 409
    assert (await client.get(f"{CAJ}/movimientos", headers=h)).json()[0]["deshecho"]


async def test_piloto_y_apagada(h, client, monkeypatch):
    monkeypatch.setattr(settings, "escritura_directa", "piloto")
    r = (await client.get(CAJ, headers=h)).json()
    assert r["modo"] == "piloto" and {g["orden"] for g in r["grupos"]} == {"900101"}
    r = await client.post(f"{CAJ}/leer", headers=h, json={"codigo": "9200000001"})
    assert r.status_code == 409 and "es del SCO" in r.json()["detail"]
    r = await client.post(f"{CAJ}/pasar", headers=h, json={"grupos": [{"orden": "900102", "cod_sec": "012A"}]})
    assert r.status_code == 409 and (await _estado("9200000001")).retorno == "i "
    monkeypatch.setattr(settings, "escritura_directa", "no")
    assert (await client.get(CAJ, headers=h)).json() == {"modo": "no", "grupos": []}
    assert (await client.post(f"{CAJ}/leer", headers=h, json={"codigo": "9100000001"})).status_code == 409


async def test_con_devoluciones_por_revisar_no_pasa(h, client):
    await _sql("""WITH o AS (INSERT INTO operacion.ingreso_ordenes (destino, historico, prueba, entidad, servicio,
            cod_ser, comentario, llego_en, f_radica, f_vence, guias, orden, nro_guia, directa)
        VALUES ('general', '9901', false, 'X', 'S', '', '', now(), current_date, current_date, 1, 900101, 0, true)
        RETURNING id)
        INSERT INTO operacion.ingreso_guias (ingreso_id, secuencia, serial, nombre_c, direccion_c, llave_version, barrio,
            ciudad, departamento, referencia, producto, cod_sec, peso, valor, propuesta)
        SELECT id, 1, '9100000001', '', '', 'x', '', '', '', '', '', '012A', 0, 0, '*DEV_ 1' FROM o""")
    assert all(g["por_revisar"] == (g["orden"] == "900101") for g in (await client.get(CAJ, headers=h)).json()["grupos"])
    r = await client.post(f"{CAJ}/leer", headers=h, json={"codigo": "9100000001"})
    assert r.status_code == 409 and "devoluciones por revisar" in r.json()["detail"]


async def test_dos_lecturas_a_la_vez_pasan_una_sola_vez(h):
    async def una():
        async with engine.begin() as c:
            try:
                return (await cj.pasar(c, [cj.Grupo(orden="900101", cod_sec="012A")], usuario_id=None))[0].guias
            except cj.NoSePuede:
                return 0
    assert sorted(await asyncio.gather(una(), una())) == [0, 2]


# ── Planilla-lleva directa ───────────────────────────────────────────────────────

async def test_planilla_directa_y_deshacer(h, client):
    await _todo_a_cajonera()
    r = await client.post(f"{LLEVA}/envios", headers=h, json={"cod_men": "9123", "sectores": ["12"]})
    assert r.status_code == 201, r.text
    e = r.json()
    assert (e["estado"], e["planilla"], e["guias"], e["aplicadas"], e["omitidas"], e["directo"]) == (
        "aplicado", "111741", 3, 3, 0, True)
    g = await _estado("9200000001")
    assert (g.retorno, g.cod_mot, g.motivo, g.planilla, g.cod_men, g.origen) == (
        "l", "75", "Lleva Mensajero", "111741", "9123", "erp") and g.f_lleva
    assert (await _estado("9100000003")).retorno == "j"  # el 020 no se pidió
    assert not await _sql("SELECT 1 FROM puente.lleva_salida")
    anular = f"{LLEVA}/envios/{e['id']}/anular"
    assert (await client.post(anular, headers=h)).status_code == 204
    g = await _estado("9100000001")
    assert (g.retorno, g.planilla, g.cod_men, g.f_lleva) == ("j", None, None, None)
    assert (await client.get(f"{LLEVA}/envios", headers=h)).json()[0]["estado"] == "anulado"
    assert (await client.post(anular, headers=h)).status_code == 404
    # vuelven a estar disponibles, y el número no se repite
    r = await client.post(f"{LLEVA}/envios", headers=h, json={"cod_men": "77", "sectores": ["12"]})
    assert (r.json()["planilla"], r.json()["cod_men"]) == ("111742", "0077")


async def test_escaneada_no_se_deshace(h, client):
    await _todo_a_cajonera()
    e = (await client.post(f"{LLEVA}/envios", headers=h, json={"cod_men": "9123", "sectores": ["12"]})).json()
    await _sql("UPDATE operacion.guias SET ret_esc = 'E' WHERE serial = '9100000001'")
    r = await client.post(f"{LLEVA}/envios/{e['id']}/anular", headers=h)
    assert r.status_code == 409 and "escaneadas" in r.json()["detail"]
    assert (await _estado("9100000002")).retorno == "l"  # ninguna se devolvió


async def test_no_gasta_numero_si_no_hay_guias_u_operador(h, client):
    r = await client.post(f"{LLEVA}/envios", headers=h, json={"cod_men": "9123", "sectores": ["12"]})
    assert r.status_code == 422  # nada en cajonera
    await _todo_a_cajonera()
    r = await client.post(f"{LLEVA}/envios", headers=h, json={"cod_men": "9999", "sectores": ["12"]})
    assert r.status_code == 422 and "9999 no existe" in r.json()["detail"]
    assert await _numero() == 111740
    await _sql("UPDATE operacion.contadores SET tope = 111740")
    r = await client.post(f"{LLEVA}/envios", headers=h, json={"cod_men": "9123", "sectores": ["12"]})
    assert r.status_code == 409 and "rango reservado" in r.json()["detail"]
    assert (await _estado("9100000001")).retorno == "j"


async def test_piloto_no_mezcla(h, client, monkeypatch):
    await _todo_a_cajonera()
    monkeypatch.setattr(settings, "escritura_directa", "piloto")
    pedir = {"cod_men": "9123", "sectores": ["12"]}
    v = (await client.post(f"{LLEVA}/vista-previa", headers=h, json=pedir)).json()
    assert (v["total_guias"], v["otras_guias"]) == (1, 2)  # por el SCO, solo la suya
    v = (await client.post(f"{LLEVA}/vista-previa", headers=h, json={**pedir, "directa": True})).json()
    assert (v["total_guias"], v["otras_guias"]) == (2, 1)
    d = (await client.post(f"{LLEVA}/envios", headers=h, json={**pedir, "directa": True})).json()
    p = (await client.post(f"{LLEVA}/envios", headers=h, json=pedir)).json()
    assert (d["guias"], d["estado"], p["guias"], p["estado"], p["directo"]) == (2, "aplicado", 1, "en_cola", False)
    assert "9200000001" in (await _sql("SELECT archivo FROM puente.lleva_salida"))[0][0]
    assert (await _estado("9200000001")).origen == "sco"
    assert (await client.get(f"{LLEVA}/aplicador", headers=h)).json()["directa"] == "piloto"


async def test_apagada_no_acepta_directas(h, client, monkeypatch):
    monkeypatch.setattr(settings, "escritura_directa", "no")
    r = await client.post(f"{LLEVA}/envios", headers=h, json={"cod_men": "9123", "sectores": ["12"], "directa": True})
    assert r.status_code == 409 and "no está encendida" in r.json()["detail"]


async def test_dos_planillas_a_la_vez(h):
    await _todo_a_cajonera()

    async def una(cod):
        async with AsyncSessionLocal() as db:
            try:
                e, _ = await pl.crear_directa(await db.connection(), cod, ["12"], None, None, None)
            except pl.EnvioVacio:
                await db.rollback()
                return 0
            await asyncio.sleep(0.1)
            await db.commit()
            return e.aplicadas
    assert sorted(await asyncio.gather(una("9123"), una("0077"))) == [0, 3]
    assert await _numero() == 111741  # el que llegó tarde no gastó número
