"""Planillas de ciudades: las del día, el Excel y el correo al courier (planilla_ciudades.PRG)."""
import io
from datetime import date
from itertools import count

import pytest
from openpyxl import load_workbook
from sqlalchemy import text

import app.services.correo_envio as correo_envio
from app.config import settings
from app.database import AsyncSessionLocal
from app.models.personal import Personal, PersonalContactoSeguimiento
from app.services import cifrado_s6
from app.services import planilla_ciudades as pc
from tests.test_etl_guias import LLAVES, _sql, limpio  # noqa: F401
from tests.test_pendientes_envio import SMTPFalso

pytestmark = pytest.mark.skipif(settings.environment != "test", reason="borra tablas: solo en bases de prueba")

URL = "/api/gestiones/planillas/ciudades"
HOY = date(2026, 12, 29)
_recno = count(1)
CODIGOS = {"9971": "Courier Uno", "9972": "Courier Sin Contacto", "9973": "Courier Uno B", "9974": "Courier Falla"}


async def planilla(num, cod, orden="125001", dia=HOY, q=1, servicio="SOBRES", borrado=False):
    await _sql("INSERT INTO legacy.planilla VALUES (:r, :b, :p, :c, :o, :f, :tot, :s)", r=next(_recno), b=borrado,
               p=num, c=cod, o=orden, f=dia, tot=q, s=servicio)


async def guia(serial, num, orden="125001", retorno="l", direccion="CL 1 2 3"):
    await _sql("""
        INSERT INTO operacion.guias (serial, tabla_legacy, recno_legacy, hash_legacy, planilla, orden, retorno,
               ciudad1, llave_version, nombred_c, identdes_c, dirdes1_c, teled1_c)
        VALUES (:s, 'guia9901', :r, 0, :p, :o, :ret, 'TUNJA', :v, pgp_sym_encrypt('ANA RUIZ', :k),
                pgp_sym_encrypt('0012345', :k), pgp_sym_encrypt(:d, :k), pgp_sym_encrypt('3001234567', :k))
    """, s=serial, r=next(_recno), p=num, o=orden, ret=retorno, d=direccion, v=LLAVES.version, k=LLAVES.cifrado)


async def _borrar():
    await _sql("DROP TABLE IF EXISTS legacy.planilla")
    await _sql("TRUNCATE operacion.planilla_ciudad_correos")
    await _sql("DELETE FROM audit.accesos WHERE recurso = 'planilla_ciudades'")
    await _sql("DELETE FROM personal WHERE codigo = ANY(:c)", c=list(CODIGOS))


@pytest.fixture(autouse=True)
async def preparar(limpio, monkeypatch):  # noqa: F811
    await _borrar()
    await _sql("""CREATE TABLE legacy.planilla (_recno int, _borrado boolean, planilla text, cod_men text,
                  orden text, f_lleva date, q_tot numeric, n_servicio text)""")
    async with AsyncSessionLocal() as db:
        for i, (cod, nombre) in enumerate(CODIGOS.items()):
            p = Personal(codigo=cod, nombre_completo=nombre, identificacion=f"TEST-CIU-{i}",
                         tipo_personal="courier_externo", activo=True)
            db.add(p)
            await db.flush()
            if cod != "9972":
                correo = "falla@ejemplo.com" if cod == "9974" else "uno@ejemplo.com"
                db.add(PersonalContactoSeguimiento(personal_id=p.id, email=correo))
        await db.commit()
    monkeypatch.setattr(cifrado_s6, "cargar", lambda *a: LLAVES)
    monkeypatch.setattr(settings, "correo_envio_usuario", "gestion@ejemplo.com")
    monkeypatch.setattr(settings, "correo_envio_pass", "clave-app")
    monkeypatch.setattr(correo_envio.smtplib, "SMTP", SMTPFalso)
    monkeypatch.setattr(SMTPFalso, "enviados", [])
    monkeypatch.setattr(SMTPFalso, "fallar_a", {"falla@ejemplo.com"})
    yield
    await _borrar()


@pytest.fixture
async def headers(client):
    r = await client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _accesos():
    async with AsyncSessionLocal() as db:
        return (await db.execute(text(
            "SELECT detalle FROM audit.accesos WHERE recurso = 'planilla_ciudades' ORDER BY id"))).scalars().all()


async def test_del_dia_como_el_prg(client, headers):
    await planilla("333001", "9971", q=2)
    await planilla("333001", "9971", orden="125002", q=1)
    await planilla("390001", "9972")                       # FoxPro: "390001" <= "39" es verdadero
    await planilla("111720", "9971")                       # planilla de mensajero
    await planilla("400322", "9971")
    await planilla("333002", "9971", dia=date(2026, 12, 28))
    await planilla("333003", "9971", borrado=True)
    await planilla("333004", "9900")                       # no está en personal
    await guia("C1", "333001")
    await guia("C2", " 333001 ", retorno="E")              # ya entregada: también cuenta

    r = await client.get(URL, params={"fecha": HOY.isoformat()}, headers=headers)
    assert r.status_code == 200, r.text
    ps = {p["planilla"]: p for p in r.json()["planillas"]}
    assert list(ps) == ["333001", "333004", "390001"]
    p = ps["333001"]
    assert (p["guias"], p["guias_sco"], p["ordenes"]) == (2, 3, ["125001", "125002"])
    assert p["courier"] == "Courier Uno" and p["destinatarios"] == ["uno@ejemplo.com"]
    assert ps["390001"]["destinatarios"] == [] and ps["333004"]["courier"] is None
    assert await _accesos() == []                          # la lista no descifra nada


async def test_excel_y_registro(client, headers):
    await planilla("333001", "9971")
    await guia("C1", "333001", direccion="=CL 1")
    r = await client.get(f"{URL}/333001/excel", headers=headers)
    assert r.status_code == 200, r.text
    assert 'filename="9971_333001_(20261229).xlsx"' in r.headers["content-disposition"]
    ws = load_workbook(io.BytesIO(r.content)).active
    assert [c.value for c in ws[1]] == [
        "lote", "f_ret", "orden", "no_entidad", "n_servicio", "serial", "oficina", "nombred",
        "dirdes1", "barrd1", "ciudad1", "dpto1", "cod_sec"]
    f = dict(zip([c.value for c in ws[1]], ws[2]))
    assert (f["lote"].value, f["f_ret"].value.date(), f["n_servicio"].value) == ("333001", HOY, "SOBRES")
    assert f["nombred"].value == "ANA RUIZ"
    # ni la cédula ni el teléfono salen, en ninguna columna
    valores = {str(c.value) for fila in ws.iter_rows() for c in fila}
    assert not valores & {"0012345", "3001234567"}
    assert f["dirdes1"].value == "=CL 1" and f["dirdes1"].data_type == "s"
    assert [(a["modo"], a["seriales"]) for a in await _accesos()] == [("excel", ["C1"])]
    assert (await client.get(f"{URL}/111720/excel", headers=headers)).status_code == 404


async def test_enviar_agrupa_omite_y_no_repite(client, headers):
    for num, cod in (("333001", "9971"), ("333002", "9971"), ("333003", "9973"), ("333004", "9972"),
                     ("333005", "9974"), ("333006", "9971")):
        await planilla(num, cod)
        if num != "333006":
            await guia(f"S{num}", num)
    pedidas = [f"33300{i}" for i in range(1, 7)] + ["111720"]
    r = await client.post(f"{URL}/enviar", json={"planillas": pedidas}, headers=headers)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["correos"] == 1 and d["enviadas"] == ["333001", "333002", "333003"]
    assert {e["planilla"] for e in d["errores"]} == {"333004", "333005", "333006", "111720"}
    # los dos courier con el mismo contacto van en un solo correo, con un Excel por planilla
    [msg] = SMTPFalso.enviados
    assert msg["To"] == "uno@ejemplo.com"
    assert [a.get_filename() for a in msg.iter_attachments()] == [
        "9971_333001_(20261229).xlsx", "9971_333002_(20261229).xlsx", "9973_333003_(20261229).xlsx"]
    [acceso] = await _accesos()
    assert set(acceso["seriales"]) == {"S333001", "S333002", "S333003", "S333005"}

    lista = (await client.get(URL, params={"fecha": HOY.isoformat()}, headers=headers)).json()["planillas"]
    assert {p["planilla"] for p in lista if p["enviada_en"]} == {"333001", "333002", "333003"}

    otra = (await client.post(f"{URL}/enviar", json={"planillas": ["333001"]}, headers=headers)).json()
    assert otra["correos"] == 0 and otra["errores"][0]["error"] == "Ya se había enviado"
    r = await client.post(f"{URL}/enviar", json={"planillas": ["333001"], "reenviar": True}, headers=headers)
    assert r.json()["enviadas"] == ["333001"] and len(SMTPFalso.enviados) == 2


async def test_enviar_con_otra_fecha(client, headers):
    await planilla("333001", "9971")
    await planilla("333005", "9974")                       # su correo falla
    await guia("C1", "333001")
    await guia("C5", "333005")
    r = await client.post(f"{URL}/enviar", headers=headers,
                          json={"planillas": ["333001", "333005"], "fecha_envio": "2027-01-04"})
    assert r.status_code == 200 and r.json()["enviadas"] == ["333001"], r.text
    [msg] = SMTPFalso.enviados
    [adjunto] = msg.iter_attachments()
    assert adjunto.get_filename() == "9971_333001_(20270104).xlsx"
    ws = load_workbook(io.BytesIO(adjunto.get_content())).active
    assert ws["B1"].value == "f_ret" and ws["B2"].value.date() == date(2027, 1, 4)
    for tipo in ("html", "plain"):
        cuerpo = msg.get_body((tipo,)).get_content()
        assert "2027-01-04" in cuerpo and "2026-12-29" not in cuerpo
    async with AsyncSessionLocal() as db:
        fechas = (await db.execute(text("SELECT fecha_envio FROM operacion.planilla_ciudad_correos"))).scalars().all()
    assert fechas == [date(2027, 1, 4)] * 2                # también queda en el que falló

    # la lista sigue saliendo por el día de creación
    lista = (await client.get(URL, params={"fecha": HOY.isoformat()}, headers=headers)).json()["planillas"]
    assert [(p["f_lleva"], p["enviada_con_fecha"]) for p in lista] == [("2026-12-29", "2027-01-04"), ("2026-12-29", None)]
    otra = (await client.get(URL, params={"fecha": "2027-01-04"}, headers=headers)).json()["planillas"]
    assert otra == []


async def test_excel_con_otra_fecha(client, headers):
    await planilla("333001", "9971")
    await guia("C1", "333001")
    r = await client.get(f"{URL}/333001/excel", params={"fecha_envio": "2026-12-30"}, headers=headers)
    assert r.status_code == 200 and "(20261230).xlsx" in r.headers["content-disposition"]
    assert load_workbook(io.BytesIO(r.content)).active["B2"].value.date() == date(2026, 12, 30)
    r = await client.get(f"{URL}/333001/excel", params={"fecha_envio": "30/12/2026"}, headers=headers)
    assert r.status_code == 422


async def test_sin_correo_configurado_no_descifra(client, headers, monkeypatch):
    monkeypatch.setattr(settings, "correo_envio_pass", "")
    await planilla("333001", "9971")
    await guia("C1", "333001")
    r = await client.post(f"{URL}/enviar", json={"planillas": ["333001"]}, headers=headers)
    assert r.status_code == 503 and await _accesos() == []


def test_codigo_con_ceros():
    assert pc._codigo("17") == pc._codigo(" 0017 ") == "0017"
