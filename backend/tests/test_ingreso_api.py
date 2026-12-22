"""Ingreso de órdenes por la API, de punta a punta. Datos inventados; nada se confirma en la base."""
import json

import pytest
from sqlalchemy import text

from app.config import settings
from app.database import AsyncSessionLocal, get_db
from app.main import app
from app.services.sector_sobres import dir_num_sco

LLAVE = "llave-del-puente-solo-para-pruebas-000000"
DATOS = {"nombre": "Ana Muñoz", "direccion": "CL 10 20 30 SUR", "barrio": "CENTRO", "ciudad": "BOGOTA D.C.",
         "departamento": "BOGOTA", "telefono": "3000000000", "documento": "123"}
ORDEN = {"numero": 900100, "destino": "general", "entidad": "CLIENTE X", "servicio": "SOBRES", "cod_ser": "0001",
         "comentario": "PRUEBA", "f_radica": "2026-12-16", "f_vence": "2026-12-20",
         "ordenar_por": "archivo"}


@pytest.fixture
async def api(client, tmp_path, monkeypatch):
    for nombre, valor in (("s6_llave_archivo", "c" * 40), ("s6_indice_archivo", "i" * 40),
                          ("ordenes_llave_archivo", LLAVE)):
        (tmp_path / nombre).write_text(valor)
        monkeypatch.setattr(settings, nombre, str(tmp_path / nombre))
    monkeypatch.setattr(settings, "ingreso_ordenes_prueba", False)
    r = await client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    cab = {"Authorization": f"Bearer {r.json()['access_token']}"}
    async with AsyncSessionLocal() as db:
        monkeypatch.setattr(db, "commit", db.flush)
        await db.execute(text("DROP TABLE IF EXISTS legacy.ordenes, legacy.sec_uni"))
        await db.execute(text("""CREATE TABLE legacy.ordenes (nro_orden numeric, entidad text, servicio text,
            cod_ser text, f_llego date, _borrado boolean NOT NULL DEFAULT false)"""))
        await db.execute(text("""INSERT INTO legacy.ordenes VALUES
            (900001, 'CLIENTE X ', 'SOBRES ', '0001', current_date)"""))
        await db.execute(text("""CREATE TABLE legacy.sec_uni (ciudad1 text, dpto1 text, cod_sec text,
            _borrado boolean NOT NULL DEFAULT false)"""))
        await db.execute(text("INSERT INTO legacy.sec_uni VALUES ('CHIA', 'CUNDINAMARCA', '_CHIA')"))

        async def misma():
            yield db
        app.dependency_overrides[get_db] = misma
        try:
            yield client, cab, db
        finally:
            app.dependency_overrides.pop(get_db)
            await db.rollback()


def filas(*cambios: dict) -> list[dict]:
    return [{"numero": n, "datos": {**DATOS, **c}} for n, c in enumerate(cambios, start=1)]


async def crear(api, **cambios):
    client, cab, _ = api
    return await client.post("/api/ingreso-ordenes", headers=cab,
                             json={**ORDEN, "filas": filas({}, {"nombre": "Luis"}), **cambios})


async def test_opciones(api):
    client, cab, _ = api
    r = (await client.get("/api/ingreso-ordenes/opciones", headers=cab)).json()
    assert r["siguiente"] == 900002 and not r["prueba"]
    assert r["clientes"] == [{"entidad": "CLIENTE X", "servicio": "SOBRES", "cod_ser": "0001", "ordenes": 1}]
    assert len(r["layouts"]) == 5 and "_CHIA" in r["sectores"]


async def test_leer_archivo(api):
    client, cab, db = api
    lid = await db.scalar(text("SELECT id FROM operacion.layouts_cliente WHERE nombre LIKE 'Leonisa%'"))
    linea = ["1", "BOGOTA", "BOGOTA", "55", "Ana", "CL 10 20 30 SUR", "CENTRO", "3000000000", "", *[""] * 6, "G1", "P"]
    mala = [*linea[:5], "", *linea[6:]]
    contenido = "\n".join("|".join(x) for x in (linea, mala)).encode()
    r = await client.post("/api/ingreso-ordenes/leer", headers=cab, files={"archivo": ("a.txt", contenido)},
                          data={"layout_id": lid, "entidad": "LEONISA", "servicio": "CATALOGO"})
    assert r.status_code == 200, r.text
    r = r.json()
    assert (r["total"], r["con_errores"], r["ya_ingresado_en"]) == (2, 1, None)
    assert r["guias"][0]["peso"] == 200 and r["guias"][0]["cod_sec"]
    assert r["guias"][1]["errores"] == ["falta direccion"]


async def test_formato_equivocado(api):
    client, cab, db = api
    lid = await db.scalar(text("SELECT id FROM operacion.layouts_cliente WHERE nombre LIKE 'Pronti%'"))
    r = await client.post("/api/ingreso-ordenes/leer", headers=cab, files={"archivo": ("a.txt", b"hola")},
                          data={"layout_id": lid})
    assert r.status_code == 422 and "no es un Excel" in r.json()["detail"]


async def test_crear_cifra_y_deja_el_archivo_en_el_puente(api):
    r = await crear(api)
    assert r.status_code == 201, r.text
    assert (r.json()["estado"], r.json()["guias"]) == ("en_cola", 2)
    db, i = api[2], r.json()["id"]
    archivo = await db.scalar(text("SELECT pgp_sym_decrypt_bytea(archivo_c, :k) FROM puente.orden_salida WHERE id = :i"),
                              {"k": LLAVE, "i": i})
    lineas = archivo.decode("ascii").splitlines()
    assert len(lineas) == 3 and lineas[0].startswith("C2") and "ANA MUNOZ" in lineas[1]
    nombre = await db.scalar(text("""SELECT pgp_sym_decrypt(nombre_c, :k) FROM operacion.ingreso_guias
                                      WHERE ingreso_id = :i AND secuencia = 1"""), {"k": "c" * 40, "i": i})
    assert nombre == "Ana Muñoz"


async def test_numero_repetido(api):
    assert (await crear(api)).status_code == 201
    r = await crear(api)
    assert r.status_code == 409 and "900100 ya se ingresó en el ERP" in r.json()["detail"]
    r = await crear(api, numero=900001)
    assert r.status_code == 409 and "ya existe en el SCO (CLIENTE X" in r.json()["detail"]


async def test_con_errores_no_se_envia(api):
    r = await crear(api, filas=filas({}, {"direccion": ""}))
    assert r.status_code == 422 and "1 guías con errores" in r.json()["detail"]


async def test_sector_a_mano(api):
    client, cab, _ = api
    f = filas({"direccion": "CONJUNTO LOS PINOS"}, {"direccion": "CONJUNTO LOS PINOS"})
    f[0]["sector"], f[1]["sector"] = "_CHIA", "NOEXISTE"
    r = (await client.post("/api/ingreso-ordenes/revisar", headers=cab, json={"destino": "general", "filas": f})).json()
    assert r["guias"][0]["cod_sec"] == "_CHIA" and not r["guias"][0]["errores"]
    assert r["guias"][1]["errores"] == ["el sector NOEXISTE no existe"]


async def test_usa_el_historial_para_el_sur(api):
    client, cab, db = api
    sin_sur = {"direccion": "CL 11 21 31"}
    pedir = {"destino": "general", "filas": filas(sin_sur)}
    norte = (await client.post("/api/ingreso-ordenes/revisar", headers=cab, json=pedir)).json()["guias"][0]
    await db.execute(text("""INSERT INTO operacion.guias (serial, tabla_legacy, recno_legacy, hash_legacy, dir_num, f_emi)
                             VALUES ('9900000001', 'guia2601', 1, 1, :d, current_date)"""), {"d": dir_num_sco("CL 11 21 31 SUR")})
    sur = (await client.post("/api/ingreso-ordenes/revisar", headers=cab, json=pedir)).json()["guias"][0]
    assert sur["cod_sec"] != norte["cod_sec"] and any("SUR" in a for a in sur["avisos"])


async def test_respuesta_del_sco(api):
    client, cab, db = api
    ok, mal = (await crear(api)).json()["id"], (await crear(api, numero=900101)).json()["id"]
    await db.execute(text("INSERT INTO puente.orden_resultado (id, linea) VALUES (:a, :la), (:b, :lb)"), {
        "a": ok, "la": "OK|900100|2|1234567895|1234567901|Orden ingresada",
        "b": mal, "lb": "RECHAZADO|900101|0|||La orden 900101 ya existe en el SCO"})
    r = {x["id"]: x for x in (await client.get("/api/ingreso-ordenes", headers=cab)).json()}
    assert (r[ok]["estado"], r[ok]["serial_ultimo"]) == ("ingresada", "1234567901")
    assert r[mal]["estado"] == "rechazada" and "ya existe" in r[mal]["mensaje"]
    seriales = list(await db.scalars(text(
        "SELECT serial FROM operacion.ingreso_guias WHERE ingreso_id = :i ORDER BY secuencia"), {"i": ok}))
    assert seriales == ["1234567895", "1234567901"]
    assert (await crear(api, numero=900101)).status_code == 201  # rechazada: el número queda libre


async def test_anular(api):
    client, cab, db = api
    i = (await crear(api)).json()["id"]
    assert (await client.post(f"/api/ingreso-ordenes/{i}/anular", headers=cab)).status_code == 204
    i = (await crear(api)).json()["id"]  # anulada: el número queda libre
    await db.execute(text("UPDATE puente.orden_salida SET entregado_en = now() WHERE id = :i"), {"i": i})
    assert (await client.post(f"/api/ingreso-ordenes/{i}/anular", headers=cab)).status_code == 409


async def test_sin_llave_no_envia(api, monkeypatch):
    monkeypatch.setattr(settings, "ordenes_llave_archivo", "/no/existe")
    assert (await crear(api)).status_code == 503


async def test_layout_incompleto(api):
    client, cab, _ = api
    d = {"tipo": "excel", "columnas": {"nombre": "A"}}
    r = await client.put("/api/ingreso-ordenes/layouts", headers=cab,
                         json={"nombre": "X", "destino": "general", "definicion": d})
    assert r.status_code == 422 and "falta decir dónde está" in json.dumps(r.json(), ensure_ascii=False)


async def test_sin_permiso(client):
    assert (await client.get("/api/ingreso-ordenes")).status_code in (401, 403)


async def test_orden_de_las_guias(api):
    client, cab, db = api
    chia = {"nombre": "Luis", "ciudad": "CHIA", "departamento": "CUNDINAMARCA", "direccion": "CARRERA 5 # 6 - 7"}
    dos = filas(chia, {})
    sin_elegir = {k: v for k, v in ORDEN.items() if k != "ordenar_por"}
    r = await client.post("/api/ingreso-ordenes", headers=cab, json={**sin_elegir, "filas": dos})
    assert r.status_code == 422
    r = await crear(api, filas=dos, ordenar_por="sector")
    assert r.status_code < 300, r.text
    sectores = list(await db.scalars(text(
        "SELECT cod_sec FROM operacion.ingreso_guias WHERE ingreso_id = :i ORDER BY secuencia"), {"i": r.json()["id"]}))
    assert sectores[1] == "_CHIA" and sectores == sorted(sectores)  # Bogotá estaba de segunda
    assert await db.scalar(text("SELECT ordenar_por FROM operacion.ingreso_ordenes WHERE id = :i"),
                           {"i": r.json()["id"]}) == "sector"
