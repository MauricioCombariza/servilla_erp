"""Arrastre de las órdenes del ERP: el archivo, el envío automático, el estado y el botón."""
import pytest
from sqlalchemy import text

from app.config import settings
from app.services import cifrado_s6
from app.services.ingreso_arrastre import armar, dir_num, estado
from app.services.sector_sobres import dir_num_sco
from tests.test_ingreso_api import LLAVE, api, crear, filas  # noqa: F401  (api es la fixture)


def test_archivo():
    n = dir_num_sco("CL 10 20 30")
    assert armar(124036, "2601", False, [n, ""]).decode().split("\r\n") == [
        "C2     1240362601N".ljust(25), f"G1     {n}", "G2".ljust(25), ""]
    assert {len(x) for x in armar(1, "2601", True, [n] * 12).decode().splitlines()} == {25}
    with pytest.raises(ValueError):
        armar(1, "2601", True, [])


def test_dir_num():
    norte, sur = dir_num_sco("CL 11 21 31"), dir_num_sco("CL 11 21 31 SUR")
    assert dir_num("CL 11 21 31 APTO 2", "BOGOTA") == norte
    assert dir_num("CL 11 21 31", "BOGOTA D.C.", {sur}) == sur  # solo ha llegado como SUR
    assert dir_num("CL 11 21 31", "CALI", {sur}) == norte
    assert dir_num("CONJUNTO LOS PINOS", "BOGOTA") == ""
    # La que no se entiende toma el número con que llegó antes, solo en Bogotá
    antes = {"AV 1 DE MAYO 52 34 SUR": "211111111111111111"}
    assert dir_num("AV 1 DE MAYO  52 34 sur", "BOGOTA", (), antes) == "211111111111111111"
    assert dir_num("AV 1 DE MAYO 52 34 SUR", "CALI", (), antes) == ""
    assert dir_num("CL 11 21 31", "BOGOTA", (), {"CL 11 21 31": "211111111111111111"}) == norte


@pytest.mark.parametrize("args,esperado", [
    ((None, False, None), (None, None)),
    ((1, False, None), ("en_cola", None)),
    ((1, True, None), ("en_sco", None)),
    ((1, True, "OK|124036|1|0|0|Arrastre hecho"), ("hecho", None)),
    ((1, True, "OK|124036|90|3|1|"), ("hecho", "3 marcadas como devolución, 1 sin número de dirección ni sector: ponérselo antes de imprimir")),
    ((1, True, "ERROR|124036|0|0|0|Linea 5: x"), ("error", "Linea 5: x")),
    ((1, True, "RECHAZADO|1|0|0|0|no existe"), ("error", "no existe"))])
def test_estado(args, esperado):
    assert estado(*args) == esperado


async def _ultimo(api):
    client, cab, _ = api
    return (await client.get("/api/ingreso-ordenes", headers=cab)).json()[0]


async def _ingresada(api, i):
    await api[2].execute(text("INSERT INTO puente.orden_resultado (id, linea) VALUES (:i, :l)"),
                         {"i": i, "l": "OK|900100|2|1234567895|1234567901|"})


async def test_apagado_no_envia_ni_ofrece(api):
    client, cab, db = api
    i = (await crear(api)).json()["id"]
    await _ingresada(api, i)
    x = await _ultimo(api)
    assert x["arrastre"] is None and not x["puede_arrastre"]
    assert (await client.post(f"/api/ingreso-ordenes/{i}/arrastre", headers=cab)).status_code == 409


async def test_va_con_la_orden(api, monkeypatch):
    monkeypatch.setattr(settings, "ingreso_arrastre", True)
    client, cab, db = api
    r = await crear(api, filas=filas({}, {"direccion": "CALLE 10 # 20 - 30 SUR APTO 301"}))
    i = r.json()["id"]
    assert r.json()["arrastre"] == "en_cola"
    archivo = await db.scalar(text("SELECT pgp_sym_decrypt_bytea(archivo_c, :k) FROM puente.arrastre_salida"
                                   " WHERE ingreso_id = :i"), {"k": LLAVE, "i": i})
    n = dir_num_sco("CL 10 20 30 SUR")
    assert [x.split() for x in archivo.decode().splitlines()] == [["C2", "9001002601N"], ["G1", n], ["G2", n]]
    await _ingresada(api, i)
    assert (await client.post(f"/api/ingreso-ordenes/{i}/arrastre", headers=cab)).status_code == 409  # en camino
    a = await db.scalar(text("SELECT id FROM puente.arrastre_salida WHERE ingreso_id = :i"), {"i": i})
    await db.execute(text("INSERT INTO puente.arrastre_resultado (id, linea) VALUES (:a, 'ERROR|900100|0|0|0|x')"), {"a": a})
    assert await db.scalar(text("SELECT archivo_c IS NULL FROM puente.arrastre_salida WHERE id = :a"), {"a": a})
    x = await _ultimo(api)
    assert (x["arrastre"], x["arrastre_mensaje"], x["puede_arrastre"]) == ("error", "x", True)
    assert (await client.post(f"/api/ingreso-ordenes/{i}/arrastre", headers=cab)).status_code == 204
    assert (await _ultimo(api))["arrastre"] == "en_cola"


async def test_orden_anterior_a_esto(api, monkeypatch):
    client, cab, db = api
    i = (await crear(api)).json()["id"]
    monkeypatch.setattr(settings, "ingreso_arrastre", True)
    ruta = f"/api/ingreso-ordenes/{i}/arrastre"
    assert (await client.post(ruta, headers=cab)).status_code == 409  # sin ingresar en el SCO
    await _ingresada(api, i)
    assert (await _ultimo(api))["puede_arrastre"]
    assert (await client.post(ruta, headers=cab)).status_code == 204
    a = (await db.execute(text("SELECT id, pgp_sym_decrypt_bytea(archivo_c, :k) AS f FROM puente.arrastre_salida"
                               " WHERE ingreso_id = :i"), {"k": LLAVE, "i": i})).one()
    assert a.f.decode().count(dir_num_sco("CL 10 20 30 SUR")) == 2
    await db.execute(text("INSERT INTO puente.arrastre_resultado (id, linea) VALUES (:a, 'OK|900100|2|0|0|')"), {"a": a.id})
    r = await client.post(ruta, headers=cab)
    assert r.status_code == 409 and "ya se hizo" in r.json()["detail"]


async def test_anular_tambien_quita_el_arrastre(api, monkeypatch):
    monkeypatch.setattr(settings, "ingreso_arrastre", True)
    client, cab, db = api
    i = (await crear(api)).json()["id"]
    assert (await client.post(f"/api/ingreso-ordenes/{i}/anular", headers=cab)).status_code == 204
    assert not await db.scalar(text("SELECT count(*) FROM puente.arrastre_salida WHERE ingreso_id = :i"), {"i": i})


async def _llego(db, serial, direccion, n):
    """Una guía anterior como la deja el ETL: la dirección solo cifrada y con su índice."""
    ll = cifrado_s6.cargar()
    await db.execute(text(f"""
        INSERT INTO operacion.guias (serial, tabla_legacy, recno_legacy, hash_legacy, dirdes1_c, dirdes1_ix, llave_version,
                                     dir_num, f_emi)
        VALUES (:s, 'guia8853', CAST(:r AS integer), 1, pgp_sym_encrypt(CAST(:d AS text), :llave),
                {cifrado_s6.sql_indice_direccion('CAST(:d AS text)')}, :v, :n, current_date)"""),
                     {"s": serial, "r": int(serial[-3:]), "d": direccion, "llave": ll.cifrado,
                      "llave_indice": ll.indice, "v": ll.version, "n": n})


async def test_direccion_que_no_se_entiende_toma_el_numero_anterior(api, monkeypatch):
    monkeypatch.setattr(settings, "ingreso_arrastre", True)
    _, _, db = api
    n = "211111111111111111"
    await _llego(db, "9900000001", "Av 1 de Mayo 52 34  SUR", n)
    await _llego(db, "9900000002", "AV 1 DE MAYO 52 34 SUR", "")
    r = await crear(api, filas=filas({"direccion": "AV 1 DE MAYO 52 34 SUR"}, {"direccion": "AV 1 DE MAYO 99 99 SUR"}))
    archivo = await db.scalar(text("SELECT pgp_sym_decrypt_bytea(archivo_c, :k) FROM puente.arrastre_salida"
                                   " WHERE ingreso_id = :i"), {"k": LLAVE, "i": r.json()["id"]})
    assert [x.split() for x in archivo.decode().splitlines()][1:] == [["G1", n], ["G2"]]


async def test_revisar_pone_el_sector_con_que_llego_antes(api):
    client, cab, db = api
    n = dir_num_sco("CL 10 20 30 SUR")
    await _llego(db, "9900000003", "AV 1 DE MAYO 52 34 SUR", n)
    pedir = {"destino": "general", "filas": filas({"direccion": "AV 1 DE MAYO 52 34 SUR"},
                                                   {"direccion": "AV 1 DE MAYO 99 99 SUR"},
                                                   {"direccion": "CL 10 20 30 SUR"})}
    g = (await client.post("/api/ingreso-ordenes/revisar", headers=cab, json=pedir)).json()["guias"]
    assert g[0]["cod_sec"] == g[2]["cod_sec"] != "" and "llegó antes" in g[0]["avisos"][0]
    assert g[1]["cod_sec"] == "" and "falta el sector" in g[1]["avisos"][0]
