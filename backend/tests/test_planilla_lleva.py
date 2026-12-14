"""Opción 4 del menú `plan`: vista previa de la planilla-lleva (solo consulta)."""
from itertools import count

import pytest
from sqlalchemy import text

from app.config import settings
from app.database import AsyncSessionLocal
from app.services import planilla_lleva as pl

_recno = count(1)


def test_normalizar_sectores_como_el_legado():
    assert pl.normalizar_sectores(["12", " 7 ", "A1", "0", "012", "", "1234"]) == (
        ["012", "007", "234"], ["A1", "0"])


def test_separar_rangos_y_sectores_de_bogota():
    assert pl.separar_sectores(["12, 103-105 V15, 12; A 1, 2M1 _santan ant", "20,V18"]) == [
        "12", "103-105", "V15, 12", "A 1, 2M1", "_SANTAN", "ANT", "20", "V18"]
    assert pl.normalizar_sectores(pl.separar_sectores(["107-105, 0, 1-999"])) == (
        ["105", "106", "107"], ["0", "1-999"])  # al revés se voltea; de más de 200 no se abre


def test_resolver_sectores_con_letras():
    disp = ["V15,12M1", "V15,12M2", "V15, 1M1", "V15,120M1", "V151, 2M1", "A 1, 2M1", "A 10, 1M1",
            "_SANTAN", "A_SOACHA_1", "A_SOACHA_2"]
    r = pl.resolver_nombres(["V15, 12", "V15", "A 1", "SANTANDER", "A_SOACHA", "_NADA"], disp)
    assert r["V15, 12"] == ["V15,12M1", "V15,12M2"]
    assert r["V15"] == ["V15, 1M1", "V15,120M1", "V15,12M1", "V15,12M2"]
    assert r["A 1"] == ["A 1, 2M1"]
    assert r["SANTANDER"] == ["_SANTAN"]
    assert r["A_SOACHA"] == ["A_SOACHA_1", "A_SOACHA_2"]
    assert r["_NADA"] == []


async def _sql(q: str, **p):
    async with AsyncSessionLocal() as db:
        r = await db.execute(text(q), p)
        await db.commit()
        return r


async def _guia(serial, cod_sec, retorno="j", ret_esc="i", orden="125001", tabla="guia9901"):
    await _sql("""
        INSERT INTO operacion.guias (serial, tabla_legacy, recno_legacy, hash_legacy, orden, cod_sec,
                                     retorno, ret_esc)
        VALUES (:s, :t, :r, 0, :o, :c, :ret, :esc)
    """, s=serial, t=tabla, r=next(_recno), o=orden, c=cod_sec, ret=retorno, esc=ret_esc)


@pytest.fixture
async def cajonera():
    await _sql("TRUNCATE operacion.guias")
    await _sql("TRUNCATE operacion.lleva_envios RESTART IDENTITY CASCADE")
    await _sql("TRUNCATE puente.lleva_salida, puente.lleva_resultado, puente.latido")
    await _sql("DROP TABLE IF EXISTS legacy.sec_uni")
    await _sql("DROP TABLE IF EXISTS legacy.sec_gru")
    await _sql("""CREATE TABLE legacy.sec_gru (_recno integer PRIMARY KEY, _hash bigint NOT NULL DEFAULT 0,
                  _borrado boolean NOT NULL DEFAULT false, cod_men text, cod_sec text)""")
    # el operador 123 (sin ceros a la izquierda, como en el SCO) tiene guardados 12, 20 y _VIP
    await _sql("""INSERT INTO legacy.sec_gru (_recno, cod_men, cod_sec) VALUES
                  (1, '123', '12'), (2, '123', '20'), (3, '123', '_VIP'), (4, '999', '30')""")
    await _sql("""CREATE TABLE legacy.sec_uni (_recno integer PRIMARY KEY, _hash bigint NOT NULL DEFAULT 0,
                  _borrado boolean NOT NULL DEFAULT false, cod_sec text, sec_hom text,
                  alias text, localidad text, definicion text)""")
    # 012 → homólogos 012A y 012B; 020 → 020; 099 no tiene; la fila borrada no cuenta
    await _sql("""INSERT INTO legacy.sec_uni (_recno, cod_sec, sec_hom, _borrado, alias, localidad, definicion)
                  VALUES (1, '012A', '012', false, '08.04', 'USAQUEN', 'CALLE 150-159'),
                         (2, '012B', '012', false, '08.04', 'USAQUEN', 'CALLE 140-149'),
                         (3, '020', '020', false, '', '', ''), (4, '099X', '099', true, '', '', '')""")
    await _guia("LL01", "012A")
    await _guia("LL02", "012A 01", orden="125002")
    await _guia("LL03", "012B")
    await _guia("LL04", "012B", retorno="l")             # ya se la lleva otro: no cuenta
    await _guia("LL05", "020")
    await _guia("LL06", "021")                           # otro sector
    await _guia("LL07", "012A", ret_esc="E")             # ya entregada por escáner
    yield
    await _sql("TRUNCATE operacion.guias")
    await _sql("DROP TABLE IF EXISTS legacy.sec_uni")
    await _sql("DROP TABLE IF EXISTS legacy.sec_gru")


async def _vp(sectores, ordenes=None):
    async with AsyncSessionLocal() as db:
        return await pl.vista_previa(await db.connection(), "0123", sectores, ordenes)


@pytest.mark.skipif(settings.environment != "test", reason="borra tablas: solo en bases de prueba")
async def test_sectores_homologos_y_conteo(cajonera):
    r = await _vp(["12", "20", "99", "AB"])
    assert r.sectores_digitados == ["012", "020", "099"]
    assert r.descartados == ["AB"]
    assert r.sin_homologos == ["099"]
    assert r.homologos["012"] == ["012A", "012B"]
    por = {s.cod_sec: (s.sector_digitado, s.guias, s.ordenes) for s in r.sectores}
    assert por == {
        "012A": ("012", 1, ["125001"]),
        "012A 01": ("012", 1, ["125002"]),
        "012B": ("012", 1, ["125001"]),
        "020": ("020", 1, ["125001"]),
    }
    assert r.total_guias == 4
    d = {x.sector: x for x in r.detalle_sectores}
    assert [h.cod_sec for h in d["012"].homologos] == ["012A", "012B"]
    # 012: 3 en cajonera (j/i) y 1 en j ya escaneada (LL07, ret_esc E): no se lleva, como en el SCO
    assert (d["012"].guias_cajonera, d["012"].guias_j_escaneadas) == (3, 1)
    assert d["099"].homologos == []


@pytest.mark.skipif(settings.environment != "test", reason="borra tablas: solo en bases de prueba")
async def test_filtro_por_orden_y_endpoint(cajonera, client):
    r = await _vp(["12"], ordenes=["125002"])
    assert r.total_guias == 1 and r.sectores[0].cod_sec == "012A 01"

    login = await client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    h = {"Authorization": f"Bearer {login.json()['access_token']}"}
    r = await client.post("/api/gestiones/planillas/lleva/vista-previa", headers=h,
                          json={"cod_men": "0123", "sectores": ["12", "20"]})
    assert r.status_code == 200 and r.json()["total_guias"] == 4

    await _sql("DROP TABLE legacy.sec_uni")
    r = await client.post("/api/gestiones/planillas/lleva/vista-previa", headers=h,
                          json={"cod_men": "0123", "sectores": ["12"]})
    assert r.status_code == 503


@pytest.mark.skipif(settings.environment != "test", reason="borra tablas: solo en bases de prueba")
async def test_ant_trae_los_sectores_del_operador(cajonera):
    r = await _vp(["ant"])
    assert r.sectores_ant == ["12", "20", "_VIP"]
    assert r.sectores_digitados == ["012", "020"]
    assert r.descartados == ["_VIP"]
    assert r.total_guias == 4


@pytest.mark.skipif(settings.environment != "test", reason="borra tablas: solo en bases de prueba")
async def test_rango_y_sectores_con_letras(cajonera):
    await _guia("LT01", "V15,12M1")
    await _guia("LT02", "V15,12M2", orden="125003")
    await _guia("LT03", "V15, 1M1")                      # otro subsector de V15
    await _guia("LT04", "_SANTAN")
    await _guia("LT05", "_SANTAN", ret_esc="E")          # ya escaneada: no se lleva
    r = await _vp(["11-12, V15, 12; SANTANDER, ZZZZ"])
    assert r.sectores_digitados == ["011", "012", "V15, 12", "SANTANDER"]
    assert r.descartados == ["ZZZZ"]
    assert r.homologos["V15, 12"] == ["V15,12M1", "V15,12M2"]
    por = {s.cod_sec: (s.sector_digitado, s.guias) for s in r.sectores}
    assert por["V15,12M1"] == ("V15, 12", 1) and por["V15,12M2"] == ("V15, 12", 1)
    assert por["_SANTAN"] == ("SANTANDER", 1)
    assert "V15, 1M1" not in por
    d = {x.sector: x for x in r.detalle_sectores}
    assert (d["SANTANDER"].guias_cajonera, d["SANTANDER"].guias_j_escaneadas) == (1, 1)
    assert r.total_guias == 3 + 3                        # 012 (3) + V15, 12 (2) + _SANTAN (1)

    async with AsyncSessionLocal() as db:
        env = await pl.crear_envio(await db.connection(), "0123", ["V15, 12 SANTANDER"], None, None, None)
        await db.commit()
    assert env.guias == 3 and env.sectores == ["V15, 12", "SANTANDER"]


def test_leer_resultado_del_sco():
    assert pl.leer_resultado("OK|412345|230|3|Planilla aplicada") == (
        "aplicado", "412345", 230, 3, "Planilla aplicada")
    assert pl.leer_resultado("RECHAZADO|0|0|5|Ninguna guia sigue en cajonera")[:2] == ("rechazado", None)
    assert pl.leer_resultado("ERROR|412346|10|0|Linea 120: File is in use")[0] == "error"
    assert pl.leer_resultado("basura")[0] == "error"


@pytest.mark.skipif(settings.environment != "test", reason="borra tablas: solo en bases de prueba")
async def test_puente_automatico_al_sco(cajonera, client):
    await _guia("LL08", "012A", tabla="guia2512")          # mismo sector, otro periodo
    login = await client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    h = {"Authorization": f"Bearer {login.json()['access_token']}"}
    base = "/api/gestiones/planillas/lleva"

    r = await client.post(f"{base}/envios", headers=h,
                          json={"cod_men": "0123", "sectores": ["12", "20"], "quitar": ["020"]})
    assert r.status_code == 201, r.text
    env = r.json()
    assert (env["guias"], env["estado"], env["quitados"]) == (4, "en_cola", ["020"])

    # El archivo que sube el replicador: ancho fijo, CRLF, ordenado por periodo y serial
    archivo = (await _sql("SELECT archivo FROM puente.lleva_salida WHERE id = :i", i=env["id"])).scalar()
    lineas = archivo.split("\r\n")
    assert lineas[-1] == "" and len(lineas) == 5 and all(len(x) == 38 for x in lineas[:-1])
    assert lineas[0] == "0123" + "2512" + "LL08".ljust(30)

    # Las guías de un envío sin resultado no entran en otro
    r = await client.post(f"{base}/envios", headers=h, json={"cod_men": "0456", "sectores": ["12"]})
    assert r.status_code == 422

    # El replicador lo sube: ya no se puede anular
    await _sql("UPDATE puente.lleva_salida SET entregado_en = now() WHERE id = :i", i=env["id"])
    assert (await client.get(f"{base}/envios", headers=h)).json()[0]["estado"] == "en_sco"
    assert (await client.post(f"{base}/envios/{env['id']}/anular", headers=h)).status_code == 409

    # El SCO lo aplica y el replicador trae el resultado
    await _sql("INSERT INTO puente.lleva_resultado (id, linea) VALUES (:i, 'OK|412345|3|1|Planilla aplicada')",
               i=env["id"])
    e = (await client.get(f"{base}/envios", headers=h)).json()[0]
    assert (e["estado"], e["planilla"], e["aplicadas"], e["omitidas"]) == ("aplicado", "412345", 3, 1)

    # Un envío que no se ha subido sí se anula, y sus guías quedan libres
    r = await client.post(f"{base}/envios", headers=h, json={"cod_men": "0456", "sectores": ["20"]})
    assert r.status_code == 201
    otro = r.json()["id"]
    assert (await client.post(f"{base}/envios/{otro}/anular", headers=h)).status_code == 204
    assert (await _sql("SELECT count(*) FROM puente.lleva_salida WHERE id = :i", i=otro)).scalar() == 0
    assert (await client.post(f"{base}/envios", headers=h,
                              json={"cod_men": "0456", "sectores": ["20"]})).status_code == 201

    # Latido del aplicador
    assert (await client.get(f"{base}/aplicador", headers=h)).json()["activo"] is False
    await _sql("""INSERT INTO puente.latido (clave, valor, visto_en, leido_en)
                  VALUES ('aplicador_lleva', '20261210 12:00:00', now(), now())""")
    assert (await client.get(f"{base}/aplicador", headers=h)).json()["activo"] is True


async def _etl_9901(minutos: int):
    """operacion._etl de la tabla de prueba: visto_hasta = now() + minutos."""
    await _sql("""INSERT INTO operacion._etl (tabla, ultima_corrida, visto_hasta)
                  VALUES ('guia9901', now(), now() + make_interval(mins => :m))
                  ON CONFLICT (tabla) DO UPDATE SET visto_hasta = EXCLUDED.visto_hasta""", m=minutos)


@pytest.mark.skipif(settings.environment != "test", reason="borra tablas: solo en bases de prueba")
async def test_envio_aplicado_sigue_excluido_hasta_el_etl(cajonera, client):
    """Envío #7 del 2026-12-11: tomó 179 guías que el #5 acababa de aplicar, porque
    operacion.guias las seguía mostrando en j/i hasta la siguiente corrida del ETL."""
    await _sql("DELETE FROM operacion._etl WHERE tabla = 'guia9901'")
    login = await client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    h = {"Authorization": f"Bearer {login.json()['access_token']}"}
    base = "/api/gestiones/planillas/lleva"
    try:
        r = await client.post(f"{base}/envios", headers=h, json={"cod_men": "0123", "sectores": ["12"]})
        assert r.status_code == 201, r.text
        env = r.json()["id"]
        # En cola: la vista previa ya no las cuenta (antes solo las excluía el envío)
        assert (await _vp(["12"])).total_guias == 0

        # El SCO lo aplica, pero el ETL corrió antes del resultado: siguen fuera
        await _sql("INSERT INTO puente.lleva_resultado (id, linea) VALUES (:i, 'OK|412345|3|0|Planilla aplicada')",
                   i=env)
        await _etl_9901(-1)
        assert (await _vp(["12"])).total_guias == 0
        r = await client.post(f"{base}/envios", headers=h, json={"cod_men": "0456", "sectores": ["12"]})
        assert r.status_code == 422
        # Dentro del margen de 2 min (relojes distintos) tampoco se liberan
        await _etl_9901(1)
        assert (await _vp(["12"])).total_guias == 0

        # Un RECHAZADO no escribió en el SCO: sus guías se liberan apenas llega
        await _etl_9901(-1)
        r = await client.post(f"{base}/envios", headers=h, json={"cod_men": "0789", "sectores": ["20"]})
        assert r.status_code == 201, r.text
        assert (await _vp(["20"])).total_guias == 0
        await _sql("INSERT INTO puente.lleva_resultado (id, linea) VALUES (:i, 'RECHAZADO|0|0|0|Sin guias')",
                   i=r.json()["id"])
        assert (await _vp(["20"])).total_guias == 1

        # Cuando el ETL ya cargó cambios vistos después del resultado, operacion.guias manda
        await _etl_9901(3)
        assert (await _vp(["12"])).total_guias == 3
    finally:
        await _sql("DELETE FROM operacion._etl WHERE tabla = 'guia9901'")
