"""Impresión de guías de una orden (prueba de entrega y guía chica). Datos inventados; nada se confirma."""
from datetime import datetime

import pytest
from reportlab.graphics.barcode.code128 import Code128
from sqlalchemy import text

from app.services import impresion_guias as svc
from tests.test_ingreso_api import api  # noqa: F401

GUIA = {"serial": "9006840016", "orden": "900100", "secuencia": "1", "cod_sec": "A 5, 8AM1", "dpto2": "OK",
        "nombred": "ANA PRUEBA", "dirdes1": "CR 80D 45A 15 SUR APTO 1106 TO 4 CONJUNTO LOS PINOS",
        "dir_ori": "CR 80D 45A 15 SUR APTO 1106 TO 4 CONJUNTO LOS PINOS", "ciudad1": "BOGOTA",
        "no_entidad": "CLIENTE X", "n_servicio": "SOBRES", "dir_num": "8004501", "ent_aux": ""}


def ver(guia: dict, orden: dict | None = None, sector: dict | None = None, periodo: str = "2601") -> svc._Guia:
    return svc._Guia({**GUIA, **guia}, orden or {}, {}, sector or {}, periodo, datetime(2026, 12, 16, 14, 5))


def test_apilar_deja_cada_monton_seguido():
    hojas = svc.apilar(list(range(1, 27)), 8)  # 3 hojas completas y sobran 2
    assert [hojas[s * 8] for s in range(3)] == [1, 2, 3]  # primer montón
    assert [hojas[s * 8 + 1] for s in range(3)] == [4, 5, 6]  # segundo
    assert hojas[24:] == [25, 26]
    assert sorted(hojas) == list(range(1, 27))


@pytest.mark.parametrize("n", [1, 7, 8, 21, 50])
def test_apilar_no_pierde_guias(n):
    for por_hoja in (8, 21):
        assert sorted(svc.apilar(list(range(n)), por_hoja)) == list(range(n))


def test_codigo_de_barras():
    assert svc._barras("9006840016", 20).value == "9006840016"
    largo = svc._barras("9980041770001", 20)  # 13 dígitos: la pistola lee 14, como en el SCO
    assert isinstance(largo, Code128) and largo.value == "09980041770001"


def test_renglones_sin_partir_palabras():
    g = ver({})
    assert [svc._renglon("dirdes1", n, 35, 2)(g) for n in (0, 1)] == \
        ["CR 80D 45A 15 SUR APTO 1106 TO 4", "CONJUNTO LOS PINOS"]
    # Si separando palabras no cabe, se parte donde caiga: no se pierde texto
    largo = ver({"dirdes1": "AAAAAAAAAAAA BBBBBBBBBBBB CCCCCCCCCCCC DDDDDDDDDDDDDDD 2"})
    assert "".join(svc._renglon("dirdes1", n, 17, 3)(largo) for n in range(3)).replace(" ", "") == \
        "AAAAAAAAAAAABBBBBBBBBBBBCCCCCCCCCCCCDDDDDDDDDDDDDDD2"


def test_expresiones_de_la_etiqueta():
    assert ver({}, {"f_radica": "2026-12-16"}).dias().startswith("-16-17-18")
    assert ver({}, {"f_radica": "2026-12-16"}).dias().count("-") == 17
    assert ver({"est_his": "11l75E50=12j71E50="}).estados() == "11 l75 E50= 12 j71 E50="
    assert ver({"mot_esp": "VI"}).sector() == "A 5, 8AM1 **VIP**"
    assert ver({"cod_sec": "_ANTIOQ"}, sector={"sec_hom": "ANT"}).sector() == "ANT _ANTIOQ"
    corregida = {"dirdes2": "CL 1 2 3", "ciudad1": "CHIA", "barrd1": "B1", "ciudad2": "CALI", "barrd2": "B2"}
    assert ver(corregida).corregida() == "Cl 1 2 3/Cali-B2"
    assert ver(corregida, periodo="8853").corregida() == "Cl 1 2 3/Chia-B1"
    assert ver({"barrd2": "CJ: C"}).corregida() == "/-CJ: C"  # como sale en una guía impresa
    assert svc._proper("KRA 1A 2B 03") == "Kra 1a 2b 03"


def test_meses_y_valor():
    assert ver({}, {"f_radica": "2026-11-28"}).meses() == "NOV DIC"
    assert ver({}, {"f_radica": "2026-12-07"}).meses() == "DICIEMBRE"
    assert ver({}, {"f_radica": "2026-12-17", "otros": "DICIEMBRE"}).meses() == "DICIEMBRE"  # a mano
    g = ver({"valor": 1449}, {"pes_vol": 50, "valor": 721.15})
    assert (g.valor(g.g), g.valor(g.o)) == ("50gr.$1449.0", "50gr.$721.15")


def test_sin_arrastre():
    guias = [{"dir_num": "8004501"}, {"dir_num": " "}, {"dir_num": "", "est_his": "11l75E50="},
             {"dir_num": "", "cod_sec": "*DEV_21"}]
    assert svc.Impresion(1, "2601", guias, {}, {}, {}).sin_arrastre == 1


def test_guia_chica_de_serial_largo():
    g = ver({"dir_num": "011012340567890123"})
    assert g.ruta_dir() == "1/101.234/567.890/23"
    assert ver({"dir_num": "8004501"}).ruta_dir() == ""
    assert ver({}, sector={"alias": "K", "sec_hom": "A5"}).alias() == "A5"
    assert ver({}, sector={"alias": "12", "sec_hom": "A5"}).alias() == "12"
    assert ver({"dirdes2": "CL 1 2 3"}).direccion() == "CL 1 2 3"


async def test_pronticourrier_solo_guia_chica(orden):
    client, cab, db = orden
    await db.execute(text("UPDATE legacy.guia9901 SET no_entidad = 'PRONTICOURRIER'"))
    base = "/api/ingreso-ordenes/impresion/900100"
    assert (await client.get(base, headers=cab)).json()["formatos"] == ["chica"]
    assert (await client.get(f"{base}/pdf", headers=cab, params={"formato": "prueba"})).status_code == 422
    assert (await client.get(f"{base}/pdf", headers=cab, params={"formato": "chica"})).status_code == 200


async def test_aliadas_del_banco_no_se_imprimen(orden):
    client, cab, db = orden
    base = "/api/ingreso-ordenes/impresion/900100"
    await db.execute(text("ALTER TABLE legacy.guia9901 ADD courrier text"))
    await db.execute(text("""UPDATE legacy.guia9901 SET courrier =
        CASE _recno WHEN 1 THEN 'PRINDEL   ' WHEN 2 THEN 'LECTA' ELSE 'SERVILLA' END"""))
    r = (await client.get(base, headers=cab)).json()
    assert (r["guias"], r["aliadas"]) == (1, 2)
    imp = await svc.leer(await db.connection(), 900100)
    assert [g["serial"] for g in imp.guias] == ["9906840014"]
    await db.execute(text("UPDATE legacy.guia9901 SET courrier = 'LECTA'"))
    assert (await client.get(base, headers=cab)).status_code == 422
    assert (await client.get(f"{base}/pdf", headers=cab, params={"formato": "prueba"})).status_code == 422


@pytest.fixture
async def orden(api):  # noqa: F811
    client, cab, db = api
    for q in ("DROP TABLE IF EXISTS legacy.guia9901, legacy.empresas, legacy.sec_uni, legacy.ordenes",
              """CREATE TABLE legacy.guia9901 (_recno integer PRIMARY KEY, _borrado boolean NOT NULL,
                 serial text, orden text, secuencia text, ent_aux text, cod_sec text, dpto2 text, nombred text,
                 dirdes1 text, dir_ori text, ciudad1 text, no_entidad text, n_servicio text, dir_num text)""",
              "CREATE TABLE legacy.empresas (_recno integer, _borrado boolean, no_entidad text, nit text)",
              "CREATE TABLE legacy.ordenes (_recno integer, _borrado boolean, nro_orden numeric, f_radica date)",
              "CREATE TABLE legacy.sec_uni (_recno integer, _borrado boolean, cod_sec text, alias text)",
              "INSERT INTO legacy.sec_uni VALUES (2, false, 'A 5, 8AM1', 'DOS'), (1, false, 'A 5, 8AM1 ', 'UNO')"):
        await db.execute(text(q))
    # recno 1..4 con la secuencia al revés; la 3 está borrada en el SCO y la 4 no ha pasado por arrastre
    for recno in range(1, 5):
        fila = {**GUIA, "serial": f"990684001{recno}", "orden": " 900100", "secuencia": str(12 - recno),
                "dir_num": "" if recno == 4 else "8004501"}
        cols = ", ".join(fila)
        await db.execute(text(f"""INSERT INTO legacy.guia9901 (_recno, _borrado, {cols})
                                  VALUES (:r, :b, {', '.join(f':{c}' for c in fila)})"""),
                         {**fila, "r": recno, "b": recno == 3})
        await db.execute(text("""INSERT INTO operacion.guias (serial, orden, tabla_legacy, recno_legacy, hash_legacy)
                                 VALUES (:s, ' 900100', 'guia9901', :r, 0)"""), {"s": fila["serial"], "r": recno})
    return client, cab, db


async def test_orden_para_imprimir(orden):
    client, cab, db = orden
    r = await client.get("/api/ingreso-ordenes/impresion/900100", headers=cab)
    assert r.status_code == 200, r.text
    assert r.json() == {"orden": 900100, "entidad": "CLIENTE X", "servicio": "SOBRES", "guias": 3, "aliadas": 0,
                        "sin_arrastre": 1, "formatos": ["prueba", "chica"], "partes": 1}
    imp = await svc.leer(await db.connection(), 900100)
    assert [g["secuencia"] for g in imp.guias] == ["8", "10", "11"]  # por número, no por texto
    assert imp.sectores["A 5, 8AM1"]["alias"] == "UNO"


@pytest.mark.parametrize("formato", ["prueba", "chica"])
async def test_pdf_y_registro(orden, formato):
    client, cab, db = orden
    r = await client.get("/api/ingreso-ordenes/impresion/900100/pdf", headers=cab, params={"formato": formato})
    assert r.status_code == 200, r.text
    assert r.content.startswith(b"%PDF") and r.headers["cache-control"] == "no-store"
    reg = (await db.execute(text("""SELECT username, resultados, detalle FROM audit.accesos
                                     WHERE recurso = 'impresion_guias' ORDER BY id DESC LIMIT 1"""))).one()
    assert (reg.username, reg.resultados) == ("admin", 3)
    assert reg.detalle["modo"] == formato and reg.detalle["termino"] == "900100"


async def test_codigo_postal(orden):
    _, _, db = orden
    c = await db.connection()
    await db.execute(text("DROP TABLE IF EXISTS legacy.cod_pos"))
    assert (await svc.leer(c, 900100)).postales == {}  # sin la tabla, la guía sale sin C.P
    await db.execute(text("""CREATE TABLE legacy.cod_pos (_recno integer, _borrado boolean, ciudad1 text,
                             cod_sec text, zona text)"""))
    await db.execute(text("""INSERT INTO legacy.cod_pos VALUES (1, false, 'BOGOTA', 'A 5, 8B', '222'),
        (2, false, 'BOGOTA', 'A 5, 8A', '111 '), (3, true, 'BOGOTA', 'A 5, 8', '999'), (4, false, 'CALI', 'A 5, 8', '3')"""))
    imp = await svc.leer(c, 900100)
    assert imp.postales[svc._llave_postal("BOGOTA", "A 5, 8AM1")] == "111"  # el primero del índice
    assert ver({}).postal() == ""


async def test_errores(orden):
    client, cab, _ = orden
    base = "/api/ingreso-ordenes/impresion"
    assert (await client.get(f"{base}/900555", headers=cab)).status_code == 404
    assert (await client.get(f"{base}/900100/pdf", headers=cab,
                             params={"formato": "prueba", "parte": 2})).status_code == 404
    assert (await client.get(f"{base}/900100/pdf", headers=cab, params={"formato": "otro"})).status_code == 422
    assert (await client.get(f"{base}/900100/pdf", params={"formato": "chica"})).status_code in (401, 403)
