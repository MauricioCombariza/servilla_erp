"""Creación de planillas de ciudades por el puente (menú `plan` → 1 → Lotes)."""
from datetime import date, timedelta
from itertools import count

import pytest

from app.config import settings
from app.database import AsyncSessionLocal
from app.models.personal import Personal
from app.services import planilla_ciudad_crear as cc
from tests.test_etl_guias import _sql

pytestmark = pytest.mark.skipif(settings.environment != "test", reason="borra tablas: solo en bases de prueba")

URL = "/api/gestiones/planillas/ciudades"
_recno = count(1)
_TABLAS = {
    "cajon": "serial text, cod_sec text, orden text, no_entidad text, nro_imp_g numeric, retorno text",
    "lote_adm": "lote numeric, retorno text",
    "lote_apl": "serial text, lote text, retorno text, cod_men text",
}
CUERPO = {"cod_men": "9981", "transporta": "servien", "num_guia": "123456789", "lote_aj": "500100",
          "fis": ["0000000001", "0000000002"]}


async def _borrar():
    for t in _TABLAS:
        await _sql(f"DROP TABLE IF EXISTS legacy.{t}")
    await _sql("TRUNCATE operacion.guias")
    await _sql("TRUNCATE operacion.ciudad_envios RESTART IDENTITY CASCADE")
    await _sql("TRUNCATE puente.ciudad_salida, puente.ciudad_resultado")
    await _sql("DELETE FROM personal WHERE codigo = '9981'")


async def _fila(tabla, **v):
    await _sql(f"INSERT INTO legacy.{tabla} (_recno, {', '.join(v)}) VALUES (:r, {', '.join(':' + k for k in v)})",
               r=next(_recno), **v)


async def _k(serial, planilla="500100", retorno="k", ret_esc="i", cod="9981"):
    """Guía cargada al lote k 500100; `planilla` y `retorno` son los de hoy en el histórico."""
    await _fila("lote_apl", serial=serial, lote="500100", retorno="k", cod_men=cod)
    await _sql("""INSERT INTO operacion.guias (serial, tabla_legacy, recno_legacy, hash_legacy, planilla, retorno, ret_esc)
                  VALUES (:s, 'guia9901', :r, 0, :p, :ret, :esc)""",
               s=serial, r=next(_recno), p=planilla, ret=retorno, esc=ret_esc)


@pytest.fixture(autouse=True)
async def preparar(monkeypatch):
    await _borrar()
    for t, cols in _TABLAS.items():
        await _sql(f"CREATE TABLE legacy.{t} (_recno int, _borrado boolean NOT NULL DEFAULT false, {cols})")
    async with AsyncSessionLocal() as db:
        db.add(Personal(codigo="9981", nombre_completo="Courier Crear", identificacion="TEST-CREAR",
                        tipo_personal="courier_externo", activo=True))
        await db.commit()
    for n, ret, sobres in ((1, "i", 10), (2, "i", 5), (3, "j", 7)):
        await _fila("cajon", serial=f"{n:010}", cod_sec=" TUNJA", orden="125001", no_entidad="CLIENTE",
                    nro_imp_g=sobres, retorno=ret)
    await _fila("lote_adm", lote=500100, retorno="k")
    await _fila("lote_adm", lote=500200, retorno="j")
    monkeypatch.setattr(settings, "planilla_ciudad_crear", True)
    yield
    await _borrar()


@pytest.fixture
async def headers(client):
    r = await client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def test_fis(client, headers):
    r = await client.get(f"{URL}/fis/0000000001", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json() == {"fis": "0000000001", "cod_sec": "TUNJA", "orden": "125001", "entidad": "CLIENTE", "sobres": 10}
    for fis, motivo in (("0000000003", "ya se procesó"), ("0000000099", "no existe")):
        r = await client.get(f"{URL}/fis/{fis}", headers=headers)
        assert r.status_code == 422 and motivo in r.json()["detail"]


async def test_lote_ajuste_solo_cuenta_las_que_siguen_en_k(client, headers):
    await _k("K1")
    await _k("K2", retorno="j", ret_esc="k")               # cargada por la pista de escaneo
    await _k("K3", planilla="351000", retorno="l")         # ya planillada: repetir el lote no la vuelve a sacar
    await _k("K4", planilla="351000", retorno="l", ret_esc="k")
    await _k("K5", cod="9999")                             # de otro courier
    r = await client.get(f"{URL}/lote-ajuste/500100", params={"cod_men": "9981"}, headers=headers)
    assert r.json() == {"lote": "500100", "sobres": 2, "ya_salieron": 2}
    r = await client.get(f"{URL}/lote-ajuste/500200", params={"cod_men": "9981"}, headers=headers)
    assert r.status_code == 422 and "no existe como lote de ajustes" in r.json()["detail"]


async def test_crear_aplicar_y_liberar(client, headers):
    await _k("K1")
    r = await client.post(f"{URL}/envios", headers=headers, json=CUERPO)
    assert r.status_code == 201, r.text
    e = r.json()
    assert (e["estado"], e["courier"], e["transporta"], e["fis"], e["sobres"]) == (
        "en_cola", "Courier Crear", "SERVIEN", 2, 16)

    archivo = (await _sql("SELECT archivo FROM puente.ciudad_salida WHERE id = :i", i=e["id"])).scalar()
    lineas = archivo.split("\r\n")
    assert lineas == ["C" + " " * 10 + "9981" + "SERVIEN   " + "123456789      " + "500100" + "   2",
                      "F0000000001" + " " * 39, "F0000000002" + " " * 39, ""]
    assert {len(x) for x in lineas[:-1]} == {50}

    # Las FIS van en ese envío: no entran en otro
    r = await client.post(f"{URL}/envios", headers=headers, json=CUERPO)
    assert r.status_code == 422 and f"envío #{e['id']}" in r.json()["detail"]

    # Ya en el SCO no se anula
    await _sql("UPDATE puente.ciudad_salida SET entregado_en = now() WHERE id = :i", i=e["id"])
    assert (await client.post(f"{URL}/envios/{e['id']}/anular", headers=headers)).status_code == 409

    await _sql("INSERT INTO puente.ciudad_resultado (id, linea) VALUES (:i, 'OK|351900|10|1|1|FIS omitidas: 2')", i=e["id"])
    r = (await client.get(f"{URL}/envios", headers=headers)).json()
    assert r["encendido"] is True
    x = r["envios"][0]
    assert (x["estado"], x["planilla"], x["sobres_fis"], x["sobres_aj"], x["omitidas"], x["mensaje"]) == (
        "aplicado", "351900", 10, 1, 1, "FIS omitidas: 2")

    # Recién aplicada la réplica puede no mostrarla; pasada la hora manda legacy.cajon
    assert (await client.get(f"{URL}/fis/0000000001", headers=headers)).status_code == 422
    await _sql("UPDATE puente.ciudad_resultado SET leido_en = now() - interval '2 hours'")
    assert (await client.get(f"{URL}/fis/0000000001", headers=headers)).status_code == 200


async def test_rechazado_y_anulado_liberan_las_fis(client, headers):
    a = (await client.post(f"{URL}/envios", headers=headers, json=CUERPO)).json()["id"]
    assert (await client.post(f"{URL}/envios/{a}/anular", headers=headers)).status_code == 204
    assert (await client.post(f"{URL}/envios/{a}/anular", headers=headers)).status_code == 404
    b = (await client.post(f"{URL}/envios", headers=headers, json=CUERPO)).json()["id"]
    await _sql("INSERT INTO puente.ciudad_resultado (id, linea) VALUES (:i, 'RECHAZADO|0|0|0|2|Nada')", i=b)
    r = await client.post(f"{URL}/envios", headers=headers, json=CUERPO)
    assert r.status_code == 201
    estados = [e["estado"] for e in (await client.get(f"{URL}/envios", headers=headers)).json()["envios"]]
    assert estados == ["en_cola", "rechazado", "anulado"]


@pytest.mark.parametrize("cambio", [
    {"transporta": ""}, {"num_guia": "  "}, {"transporta": "DEMASIADO LARGA"}, {"num_guia": "1\r\nF0000000009"},
    {"lote_aj": "0"}, {"fis": ["12345678901"]}, {"fis": ["12 34"]}, {"cod_men": "9999"}, {"lote_aj": "500200"},
    {"fis": []},   # el lote no tiene sobres de este courier
])
async def test_datos_que_no_pasan(client, headers, cambio):
    r = await client.post(f"{URL}/envios", headers=headers, json=CUERPO | cambio)
    assert r.status_code == 422
    assert (await _sql("SELECT count(*) FROM puente.ciudad_salida")).scalar() == 0


async def test_apagado_y_sin_replica(client, headers, monkeypatch):
    await _sql("DROP TABLE legacy.cajon")
    assert (await client.get(f"{URL}/fis/1", headers=headers)).status_code == 503
    monkeypatch.setattr(settings, "planilla_ciudad_crear", False)
    assert (await client.post(f"{URL}/envios", headers=headers, json=CUERPO)).status_code == 503
    assert (await client.get(f"{URL}/envios", headers=headers)).json() == {
        "encendido": False, "directa": "no", "envios": []}


def test_leer_resultado():
    assert cc.leer_resultado("ERROR|351901|3|0|0|Linea 20: a|b")["mensaje"] == "Linea 20: a|b"
    assert cc.leer_resultado("ERROR|0|0|0|0|x")["planilla"] is None
    assert cc.leer_resultado("basura")["estado"] == "error"


# ── Por orden (planilla_ciudad_ordenes) ──────────────────────────────────────────

@pytest.fixture
async def historia():
    """9981 lleva Santander; 9982, Boyacá. Barbosa se la reparten: 30 % es de 9981."""
    await _sql("DROP TABLE IF EXISTS legacy.planilla")
    await _sql("""CREATE TABLE legacy.planilla (_borrado boolean NOT NULL DEFAULT false, planilla text, cod_men text,
                  f_lleva date)""")
    dia = date.today() - timedelta(days=20)
    for num, cod, f in (("350001", "9981", dia), ("350002", "9982", dia), ("111000", "9982", dia),
                        ("350003", "9982", date.today() - timedelta(days=400))):
        await _sql("INSERT INTO legacy.planilla (planilla, cod_men, f_lleva) VALUES (:p, :c, :f)", p=num, c=cod, f=f)
    for num, dpto, ciudad, n in (("350001", "SANTANDER", "BUCARAMANGA", 3), ("350001", "SANTANDER", "BARBOSA", 3),
                                 ("350002", "BOYACA", "TUNJA", 4), ("350002", "SANTANDER", "BARBOSA", 7),
                                 ("350003", "SANTANDER", "BUCARAMANGA", 50),   # muy vieja
                                 ("111000", "SANTANDER", "BUCARAMANGA", 50)):  # de mensajero, no de ciudades
        for _ in range(n):
            await _guia_destino(num, dpto, ciudad, retorno="l")
    yield
    await _sql("DROP TABLE IF EXISTS legacy.planilla")


async def _guia_destino(planilla, dpto, ciudad, *, retorno="i", orden="125001", sector="X"):
    r = next(_recno)
    await _sql("""INSERT INTO operacion.guias (serial, tabla_legacy, recno_legacy, hash_legacy, planilla, retorno,
                                               orden, cod_sec, dpto1, ciudad1)
                  VALUES (:s, 'guia9901', :r, 0, :p, :ret, :o, :sec, :d, :c)""",
               s=f"D{r}", r=r, p=planilla, ret=retorno, o=orden, sec=sector, d=dpto, c=ciudad)


async def _sector(fis, sector, *destinos, orden="124001"):
    if fis:
        await _fila("cajon", serial=fis, cod_sec=sector, orden=orden, no_entidad="CLIENTE", nro_imp_g=99, retorno="i")
    for dpto, ciudad in destinos:
        await _guia_destino("", dpto, ciudad, orden=orden, sector=sector)


async def test_por_orden(client, headers, historia):
    await _sector("0000000101", "_SANTAN", ("SANTANDER", "BUCARAMANGA"), ("SANTANDER", "Bucaramanga "))
    await _sector("0000000102", "_SANTAN", ("SANTANDER", "GIRON"), orden="124002")       # nueva: manda el departamento
    await _sector("0000000103", "_BARBO", ("SANTANDER", "BARBOSA"))                      # la comparten
    await _sector("0000000104", "_MIXTO", ("SANTANDER", "BUCARAMANGA"), ("BOYACA", "TUNJA"))
    await _sector("0000000105", "_BOYACA", ("BOYACA", "TUNJA"))                          # de otro courier
    await _sector("0000000106", "012A", ("BOGOTA", "BOGOTA"))                            # nadie la lleva
    await _sector(None, "_BUCAR", ("SANTANDER", "BUCARAMANGA"))                          # sin ficha
    await _sector("0000000107", "_SANTAN")                                              # ficha reimpresa del mismo sector
    r = await client.post(f"{URL}/por-orden", headers=headers,
                          json={"cod_men": "9981", "ordenes": ["124001", "124002", "124003", "124001"]})
    assert r.status_code == 200, r.text
    d = r.json()
    fis = {f["fis"]: f for f in d["fis"]}
    # Girón: el departamento lo lleva más 9982 por Barbosa (7 contra 6), así que no sale marcada
    assert {k: f["marcada"] for k, f in fis.items()} == {
        "0000000107": True, "0000000102": False, "0000000103": False, "0000000104": False}
    assert (fis["0000000107"]["sobres"], fis["0000000107"]["entidad"]) == (2, "CLIENTE")
    assert sorted(fis["0000000104"]["ciudades"]) == ["BUCARAMANGA (1)", "TUNJA (1)"]
    assert "9982" in fis["0000000103"]["aviso"] and "9982" in fis["0000000104"]["aviso"]
    assert {(o["cod_men"], o["fis"], o["sobres"]) for o in d["otros"]} == {("9982", 1, 1), (None, 1, 1)}
    assert (d["sin_ficha"], d["sin_pendientes"], d["en_envio"]) == (1, ["124003"], 0)

    # Las marcadas se mandan igual que las leídas con la pistola, y ya no vuelven a salir
    r = await client.post(f"{URL}/envios", headers=headers, json=CUERPO | {"fis": ["0000000107"]})
    assert r.status_code == 201, r.text
    d = (await client.post(f"{URL}/por-orden", headers=headers, json={"cod_men": "9981", "ordenes": ["124001"]})).json()
    assert "0000000107" not in {f["fis"] for f in d["fis"]} and d["en_envio"] == 1


async def test_cobertura_y_validacion(client, headers, historia):
    r = await client.get(f"{URL}/cobertura/9981", headers=headers)
    assert r.json() == [{"departamento": "SANTANDER", "ciudades": ["BARBOSA", "BUCARAMANGA"]}]
    assert (await client.get(f"{URL}/cobertura/9999", headers=headers)).json() == []
    for ordenes in ([], ["12A"], ["1234567"]):
        r = await client.post(f"{URL}/por-orden", headers=headers, json={"cod_men": "9981", "ordenes": ordenes})
        assert r.status_code == 422
