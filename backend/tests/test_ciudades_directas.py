"""Planillas de ciudades escritas por el ERP. Datos inventados."""
import asyncio
import io

import pytest
from openpyxl import load_workbook
from sqlalchemy import text

from app.config import settings
from app.database import engine
from app.services import cajonera, cifrado_s6, numeracion
from app.services import planilla_ciudad_directa as cd
from app.services.ingreso_ordenes import ahora
from app.services.planilla_lleva import EnvioVacio
from tests.test_etl_guias import LLAVES

pytestmark = pytest.mark.skipif(settings.environment != "test", reason="borra tablas: solo en bases de prueba")

U = "/api/gestiones/planillas/ciudades"
CUERPO = {"cod_men": "9981", "transporta": "servien", "num_guia": "123456789"}


async def _sql(q: str, **p):
    async with engine.begin() as c:
        r = await c.execute(text(q), p)
        return r.all() if r.returns_rows else None


async def _limpiar():
    await _sql("TRUNCATE operacion.guias, operacion.movimientos_guia, operacion.contadores, operacion.ingreso_ordenes, "
               "operacion.ciudad_envios, operacion.planilla_ciudad_correos, puente.ciudad_salida, "
               "puente.ciudad_resultado RESTART IDENTITY CASCADE")
    await _sql("DELETE FROM personal WHERE codigo IN ('9981', '9982')")
    await _sql("DROP TABLE IF EXISTS legacy.planilla, legacy.cajon")


@pytest.fixture
async def h(client, monkeypatch):
    monkeypatch.setattr(settings, "escritura_directa", "si")
    monkeypatch.setattr(settings, "planilla_ciudad_crear", True)
    await _limpiar()
    await _sql("""INSERT INTO personal (codigo, nombre_completo, identificacion, tipo_personal, activo) VALUES
        ('9981', 'Courier Santander', 'T-CD-1', 'courier_externo', true),
        ('9982', 'Courier Boyaca', 'T-CD-2', 'courier_externo', true)""")
    await _sql("""CREATE TABLE legacy.planilla (_borrado boolean DEFAULT false, planilla text, cod_men text, orden text,
                  f_lleva date, q_tot numeric)""")
    await _sql("CREATE TABLE legacy.cajon (_recno int, _borrado boolean, serial text, orden text, cod_sec text)")
    await _sql("""INSERT INTO legacy.planilla (planilla, cod_men, orden, f_lleva, q_tot) VALUES
        ('350001', '9981', '899001', current_date - 20, 1), ('350002', '9982', '899001', current_date - 20, 1)""")
    # 1 y 2: Santander, la 2 ya en cajonera. 3: Boyacá. 4: devolución. 5: Santander, del SCO. 8 y 9: la historia
    await _sql("""
        INSERT INTO operacion.guias (serial, origen, tabla_legacy, recno_legacy, hash_legacy, orden, cod_sec, retorno,
            ret_esc, cod_mot, cod_esc, dpto1, ciudad1, planilla, cod_men, no_entidad, f_emi)
        SELECT s, o, CASE o WHEN 'sco' THEN 'guia9901' END, CASE o WHEN 'sco' THEN right(s, 2)::int END,
               CASE o WHEN 'sco' THEN 0 END, ord, sec, ret, 'i', '97', '97', d, c, p, m, 'CLIENTE X', current_date
          FROM (VALUES ('9100000001', 'erp', '900101', '_SANTAN', 'i', 'SANTANDER', 'BUCARAMANGA', NULL, NULL),
                       ('9100000002', 'erp', '900101', '_SANTAN', 'j', 'SANTANDER', 'BUCARAMANGA', NULL, NULL),
                       ('9100000003', 'erp', '900101', '_BOYACA', 'i', 'BOYACA', 'TUNJA', NULL, NULL),
                       ('9100000004', 'erp', '900101', '*DEV_ 1', 'i', 'SANTANDER', 'BUCARAMANGA', NULL, NULL),
                       ('9200000005', 'sco', '900102', '_SANTAN', 'i', 'SANTANDER', 'BUCARAMANGA', NULL, NULL),
                       ('9200000008', 'sco', '899001', '_SANTAN', 'l', 'SANTANDER', 'BUCARAMANGA', '350001', '9981'),
                       ('9200000009', 'sco', '899001', '_BOYACA', 'l', 'BOYACA', 'TUNJA', '350002', '9982')
               ) x(s, o, ord, sec, ret, d, c, p, m)""")
    async with engine.begin() as c:
        await numeracion.iniciar_planilla_ciudad(c, 351899)
    r = await client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    yield {"Authorization": f"Bearer {r.json()['access_token']}"}
    await _limpiar()


async def _g(serial):
    return (await _sql("SELECT * FROM operacion.guias WHERE serial = :s", s=serial))[0]


async def _numero():
    return (await _sql("SELECT ultimo FROM operacion.contadores WHERE nombre = 'planilla_ciudad'"))[0][0]


def _sec(*x):
    return {"sectores": [{"orden": o, "cod_sec": s} for o, s in x]}


async def test_por_orden_sin_fis(h, client):
    r = await client.post(f"{U}/por-orden", headers=h, json={"cod_men": "9981", "ordenes": ["900101", "900102"]})
    assert r.status_code == 200, r.text
    d = r.json()
    f = {(x["orden"], x["cod_sec"]): x for x in d["fis"]}
    assert set(f) == {("900101", "_SANTAN"), ("900101", "*DEV_ 1"), ("900102", "_SANTAN")}
    x = f["900101", "_SANTAN"]
    assert (x["marcada"], x["sobres"], x["fis"], x["entidad"]) == (True, 2, "", "CLIENTE X")
    assert not f["900101", "*DEV_ 1"]["marcada"] and "devoluciones" in f["900101", "*DEV_ 1"]["aviso"]
    assert [(o["cod_men"], o["fis"], o["sobres"]) for o in d["otros"]] == [("9982", 1, 1)] and d["sin_ficha"] == 0


async def test_crear_listar_y_deshacer(h, client):
    antes = {s: await _g(s) for s in ("9100000001", "9100000002", "9100000003")}
    r = await client.get(f"{U}/ajuste/9100000003", headers=h)
    assert (r.json()["ciudad"], r.json()["aviso"]) == ("TUNJA", None)
    r = await client.post(f"{U}/directas", headers=h, json=CUERPO | _sec(("900101", "_SANTAN")) | {"ajustes": ["9100000003"]})
    assert r.status_code == 201, r.text
    e = r.json()
    assert (e["estado"], e["directo"], e["planilla"], e["sobres_fis"], e["sobres_aj"], e["omitidas"], e["fis"], e["sobres"],
            e["transporta"]) == ("aplicado", True, "351900", 2, 1, 0, 1, 3, "SERVIEN")
    g = await _g("9100000002")
    hoy = ahora().date()
    assert (g.retorno, g.cod_mot, g.motivo, g.planilla, g.cod_men, g.lote, g.f_lleva, g.f_ret, g.ret_esc) == (
        "l", "74", "Lleva Ciudad", "351900", "9981", "351900", hoy, hoy, "i")
    g = await _g("9100000003")
    assert (g.retorno, g.cod_mot, g.motivo, g.planilla, g.lote) == ("l", "69", "Lleva Ajuste", "351900", None)
    assert not await _sql("SELECT 1 FROM puente.ciudad_salida")

    # Sale de una vez en la lista para enviar al courier, junto a las del SCO
    ps = (await client.get(U, headers=h, params={"fecha": str(hoy)})).json()["planillas"]
    assert [(p["planilla"], p["cod_men"], p["ordenes"], p["guias"], p["guias_sco"]) for p in ps] == [
        ("351900", "9981", ["900101"], 3, 3)]
    # y ya cuenta como historia del courier
    cob = (await client.get(f"{U}/cobertura/9981", headers=h)).json()
    assert {c["departamento"] for c in cob} == {"SANTANDER", "BOYACA"}

    assert (await client.post(f"{U}/envios/{e['id']}/anular", headers=h)).status_code == 204
    for s, a in antes.items():
        g = await _g(s)
        for campo in ("retorno", "cod_mot", "motivo", "planilla", "cod_men", "lote", "f_lleva", "f_ret"):
            assert getattr(g, campo) == getattr(a, campo), (s, campo)
    assert (await client.get(U, headers=h, params={"fecha": str(hoy)})).json()["planillas"] == []
    assert (await client.get(f"{U}/envios", headers=h)).json()["envios"][0]["estado"] == "anulado"
    assert (await client.post(f"{U}/envios/{e['id']}/anular", headers=h)).status_code == 409


async def test_no_se_deshace_escaneada_ni_enviada(h, client):
    e = (await client.post(f"{U}/directas", headers=h, json=CUERPO | _sec(("900101", "_SANTAN")))).json()
    await _sql("INSERT INTO operacion.planilla_ciudad_correos (planilla, destinatarios, guias, estado) "
               "VALUES ('351900', 'x@ejemplo.com', 2, 'enviado')")
    r = await client.post(f"{U}/envios/{e['id']}/anular", headers=h)
    assert r.status_code == 409 and "por correo" in r.json()["detail"]
    await _sql("TRUNCATE operacion.planilla_ciudad_correos")
    r = await client.post("/api/escaneo-guias/leer", headers=h, json={
        "codigo": "9100000001", "clase": "E", "cod_mot": "50", "fecha": str(ahora().date())})
    assert r.status_code == 200 and r.json()["lote"] == "351900", r.text
    r = await client.post(f"{U}/envios/{e['id']}/anular", headers=h)
    assert r.status_code == 409 and "escaneadas" in r.json()["detail"]
    assert (await _g("9100000002")).retorno == "l"  # ninguna se devolvió


async def test_ajustes(h, client):
    await client.post(f"{U}/directas", headers=h, json=CUERPO | _sec(("900101", "_SANTAN")))
    r = await client.get(f"{U}/ajuste/9100000001", headers=h)
    assert r.json()["aviso"] == "Sale de la planilla 351900, del 9981"
    # una de un lote k que dejó el SCO: el escaneo vuelve a quedar pendiente
    await _sql("UPDATE operacion.guias SET retorno = 'k', ret_esc = 'k', planilla = '500100' WHERE serial = '9200000005'")
    r = await client.post(f"{U}/directas", headers=h, json=CUERPO | {"cod_men": "9982", "ajustes": ["9100000001", "9200000005"]})
    assert (r.json()["planilla"], r.json()["sobres_aj"]) == ("351901", 2)
    g = await _g("9200000005")
    assert (g.retorno, g.ret_esc, g.cod_esc, g.planilla, g.origen) == ("l", "i", "97", "351901", "erp")
    assert (await _g("9100000001")).cod_men == "9982"
    # la primera no queda como incompleta
    ps = (await client.get(U, headers=h, params={"fecha": str(ahora().date())})).json()["planillas"]
    assert [(p["planilla"], p["guias"], p["guias_sco"]) for p in ps] == [("351900", 1, 1), ("351901", 2, 2)]
    await client.post(f"{U}/envios/{r.json()['id']}/anular", headers=h)
    assert ((await _g("9100000001")).planilla, (await _g("9200000005")).ret_esc) == ("351900", "k")  # se deshacen juntas
    await _sql("UPDATE operacion.guias SET ret_esc = 'E' WHERE serial = '9100000003'")
    for r in (await client.get(f"{U}/ajuste/9100000003", headers=h),
              await client.post(f"{U}/directas", headers=h, json=CUERPO | {"ajustes": ["9100000003"]})):
        assert r.status_code == 422 and "entregada" in r.json()["detail"]


async def test_leer_sector_con_una_guia(h, client):
    r = await client.get(f"{U}/sector/09100000001", headers=h)
    assert r.status_code == 200, r.text
    assert (r.json()["orden"], r.json()["cod_sec"], r.json()["sobres"]) == ("900101", "_SANTAN", 2)
    await client.post(f"{U}/directas", headers=h, json=CUERPO | _sec(("900101", "_SANTAN")))
    r = await client.get(f"{U}/sector/9100000001", headers=h)
    assert r.status_code == 422 and "ya no tiene guías" in r.json()["detail"]


async def test_excel_de_una_directa(h, client, monkeypatch):
    monkeypatch.setattr(cifrado_s6, "cargar", lambda *a: LLAVES)
    await _sql("UPDATE operacion.guias SET servicio = 'SOBRES', llave_version = :v, "
               "nombred_c = pgp_sym_encrypt('ANA RUIZ', :k) WHERE serial = '9100000001'", v=LLAVES.version, k=LLAVES.cifrado)
    await client.post(f"{U}/directas", headers=h, json=CUERPO | _sec(("900101", "_SANTAN")))
    r = await client.get(f"{U}/351900/excel", headers=h)
    assert r.status_code == 200 and f'9981_351900_({ahora():%Y%m%d}).xlsx' in r.headers["content-disposition"]
    filas = list(load_workbook(io.BytesIO(r.content)).active.values)
    f = dict(zip(filas[0], filas[1]))
    assert (len(filas), f["lote"], f["serial"], f["nombred"], f["n_servicio"]) == (
        3, "351900", "9100000001", "ANA RUIZ", "SOBRES")


async def test_no_manda_devoluciones(h, client):
    for r in (await client.get(f"{U}/sector/9100000004", headers=h),
              await client.post(f"{U}/directas", headers=h, json=CUERPO | _sec(("900101", "_SANTAN"), ("900101", "*DEV_ 1")))):
        assert r.status_code == 422 and "es de devoluciones" in r.json()["detail"]
    assert await _numero() == 351899


async def test_no_gasta_numero(h, client):
    for cambio, codigo in ((_sec(("900999", "X")), 422), ({}, 422), (_sec(("900101", "_SANTAN")) | {"cod_men": "9999"}, 422),
                           ({"ajustes": ["777"]}, 422), (_sec(("900101", "_SANTAN")) | {"transporta": ""}, 422)):
        assert (await client.post(f"{U}/directas", headers=h, json=CUERPO | cambio)).status_code == codigo
    assert await _numero() == 351899
    await _sql("UPDATE operacion.contadores SET tope = 351899")
    r = await client.post(f"{U}/directas", headers=h, json=CUERPO | _sec(("900101", "_SANTAN")))
    assert r.status_code == 409 and "rango reservado" in r.json()["detail"]
    await _sql("UPDATE operacion.contadores SET tope = NULL, ultimo = 360000")
    r = await client.post(f"{U}/directas", headers=h, json=CUERPO | _sec(("900101", "_SANTAN")))
    assert r.status_code == 422 and "no es de ciudades" in r.json()["detail"]
    assert await _numero() == 360000 and (await _g("9100000001")).retorno == "i"
    await _sql("TRUNCATE operacion.contadores")
    assert (await client.post(f"{U}/directas", headers=h, json=CUERPO | _sec(("900101", "_SANTAN")))).status_code == 409


async def test_con_devoluciones_por_revisar(h, client, monkeypatch):
    async def revisar(_):
        return {"900101"}
    monkeypatch.setattr(cajonera, "por_revisar", revisar)
    r = await client.post(f"{U}/directas", headers=h, json=CUERPO | _sec(("900101", "_SANTAN")))
    assert r.status_code == 422 and "devoluciones por revisar" in r.json()["detail"]
    fis = (await client.post(f"{U}/por-orden", headers=h, json={"cod_men": "9981", "ordenes": ["900101"]})).json()["fis"]
    assert not any(f["marcada"] for f in fis)


async def test_piloto_no_mezcla_y_apagada(h, client, monkeypatch):
    monkeypatch.setattr(settings, "escritura_directa", "piloto")
    await _sql("ALTER TABLE legacy.cajon ADD no_entidad text, ADD nro_imp_g numeric, ADD retorno text")
    await _sql("INSERT INTO legacy.cajon VALUES (1, false, '777', '900102', '_SANTAN', 'CLIENTE X', 1, 'i')")
    pedir = {"cod_men": "9981", "ordenes": ["900101", "900102"]}
    d = (await client.post(f"{U}/por-orden", headers=h, json=pedir | {"directa": True})).json()
    assert {f["orden"] for f in d["fis"]} == {"900101"} and d["sin_pendientes"] == ["900102"]
    d = (await client.post(f"{U}/por-orden", headers=h, json=pedir)).json()  # por el puente, solo las del SCO
    assert [f["fis"] for f in d["fis"]] == ["777"] and (d["sin_ficha"], d["sin_pendientes"]) == (0, ["900101"])
    r = await client.post(f"{U}/directas", headers=h, json=CUERPO | _sec(("900102", "_SANTAN")))
    assert r.status_code == 422
    r = await client.post(f"{U}/directas", headers=h, json=CUERPO | {"ajustes": ["9200000005"]})
    assert r.status_code == 422 and "es del SCO" in r.json()["detail"]
    assert (await _g("9200000005")).origen == "sco"
    assert (await client.post(f"{U}/directas", headers=h, json=CUERPO | _sec(("900101", "_SANTAN")))).status_code == 201
    monkeypatch.setattr(settings, "escritura_directa", "no")
    r = await client.post(f"{U}/directas", headers=h, json=CUERPO | _sec(("900101", "_BOYACA")))
    assert r.status_code == 409
    assert (await client.post(f"{U}/por-orden", headers=h, json=pedir | {"directa": True})).status_code == 409
    assert (await client.get(f"{U}/envios", headers=h)).json()["directa"] == "no"


async def test_desde_el_corte_no_hay_puente(h, client):
    r = await client.post(f"{U}/envios", headers=h, json=CUERPO | {"lote_aj": "500100", "fis": ["1"]})
    assert r.status_code == 409 and "directo en el ERP" in r.json()["detail"]


async def test_dos_a_la_vez(h):
    async def una(cod):
        async with engine.connect() as c:
            try:
                e, s = await cd.crear(c, cod, "T", "1", [cajonera.Grupo(orden="900101", cod_sec="_SANTAN")], [], None)
            except EnvioVacio:
                return 0
            await asyncio.sleep(0.1)
            await c.commit()
            return len(s)
    assert sorted(await asyncio.gather(una("9981"), una("9982"))) == [0, 2]
    assert await _numero() == 351900
