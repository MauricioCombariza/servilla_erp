"""Contactos de seguimiento por courier y envío de pendientes por correo (/pendientes-entrega)."""
import bcrypt
import pytest
from sqlalchemy import delete, select

import app.services.correo_envio as correo_envio
import app.services.pendientes_entrega_service as pend_svc
from app.config import settings
from app.database import AsyncSessionLocal
from app.models.personal import EnvioPendientesCorreo, Personal
from app.models.usuarios import Usuario

CODIGOS = {"9961": "Courier Con Contacto", "9962": "Courier Sin Contacto", "9963": "Courier Sin Pendientes",
           "9964": "Courier Falla Envio", "9965": "Empresa Dos Codigos", "9966": "Empresa Dos Codigos"}
URL = "/api/pendientes-entrega"


def _fila(cod: str, serial: str, mes: str = "2026.11") -> dict:
    return {"serial": serial, "orden": "123000", "cod_men": cod, "f_emi": f"{mes}.05", "f_lleva": None,
            "no_entidad": "X", "nombred": "D", "dirdes1": "CL 1", "cod_sec": "1", "ciudad1": "BOGOTA",
            "dpto1": "CUN", "retorno": "", "ret_esc": "i", "motivo": "", "planilla": "PL1"}


class SMTPFalso:
    enviados: list = []
    fallar_a: set[str] = set()

    def __init__(self, host, port, timeout=None):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self):
        pass

    def login(self, user, pw):
        assert pw == "clave-app"

    def send_message(self, msg):
        if any(d in msg["To"] for d in self.fallar_a):
            raise correo_envio.smtplib.SMTPRecipientsRefused({msg["To"]: (550, b"no")})
        SMTPFalso.enviados.append(msg)


@pytest.fixture(scope="module")
async def headers(client):
    r = await client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _limpiar():
    async with AsyncSessionLocal() as db:
        ids = (await db.execute(select(Personal.id).where(Personal.codigo.in_(list(CODIGOS))))).scalars().all()
        if ids:
            await db.execute(delete(EnvioPendientesCorreo).where(EnvioPendientesCorreo.personal_id.in_(ids)))
        await db.execute(delete(Personal).where(Personal.codigo.in_(list(CODIGOS))))  # cascada a contactos
        await db.commit()


@pytest.fixture(autouse=True)
async def preparar(monkeypatch):
    await _limpiar()
    ids = {}
    async with AsyncSessionLocal() as db:
        for i, (codigo, nombre) in enumerate(CODIGOS.items()):
            p = Personal(codigo=codigo, nombre_completo=nombre, identificacion=f"TEST-ENV-{i}",
                         email="courier@ejemplo.com", tipo_personal="courier_externo", activo=True)
            db.add(p)
            await db.flush()
            ids[codigo] = p.id
        await db.commit()

    async def fetch_falso(codigos, dias_corte=60):
        filas = [_fila("9961", "S1"), _fila("9961", "S2", "2026.10"), _fila("9962", "S3"), _fila("9964", "S4"),
                 _fila("9965", "S5"), _fila("9966", "S6"), _fila("9966", "S7")]
        return [f for f in filas if int(f["cod_men"]) in codigos]

    monkeypatch.setattr(pend_svc, "fetch_pendientes_courier", fetch_falso)
    monkeypatch.setattr(settings, "pendientes_fuente", "bases_web")  # estas pruebas simulan histo
    monkeypatch.setattr(correo_envio.smtplib, "SMTP", SMTPFalso)
    monkeypatch.setattr(settings, "correo_envio_pass", "clave-app")
    SMTPFalso.enviados = []
    SMTPFalso.fallar_a = set()
    yield ids
    await _limpiar()


async def _agregar(client, headers, personal_id, email, nombre=None):
    return await client.post(f"{URL}/personal/{personal_id}/contactos", json={"email": email, "nombre": nombre},
                             headers=headers)


async def test_crud_contactos(client, headers, preparar):
    pid = preparar["9961"]
    r = await _agregar(client, headers, pid, "seg1@ejemplo.com", "Ana")
    assert r.status_code == 201
    assert (await _agregar(client, headers, pid, "SEG1@ejemplo.com")).status_code == 409
    assert (await _agregar(client, headers, pid, "no-es-correo")).status_code == 422
    assert (await _agregar(client, headers, 999999, "x@ejemplo.com")).status_code == 404

    lista = (await client.get(f"{URL}/contactos", params={"tipo": "courier_externo"}, headers=headers)).json()
    mio = next(c for c in lista if c["cod_men"] == "9961")
    assert [c["email"] for c in mio["contactos"]] == ["seg1@ejemplo.com"]

    assert (await client.delete(f"{URL}/contactos/{r.json()['id']}", headers=headers)).status_code == 204
    assert (await client.delete(f"{URL}/contactos/{r.json()['id']}", headers=headers)).status_code == 404


async def test_preview_y_envio(client, headers, preparar):
    await _agregar(client, headers, preparar["9961"], "seg1@ejemplo.com")
    await _agregar(client, headers, preparar["9961"], "seg2@ejemplo.com")
    await _agregar(client, headers, preparar["9963"], "seg3@ejemplo.com")
    await _agregar(client, headers, preparar["9964"], "rebota@ejemplo.com")
    SMTPFalso.fallar_a = {"rebota@ejemplo.com"}

    prev = (await client.get(f"{URL}/envio/preview", headers=headers)).json()
    assert prev["configurado"] is True
    acciones = {f["cod_men"]: f["accion"] for f in prev["filas"] if f["cod_men"] in CODIGOS}
    assert acciones == {"9961": "enviar", "9962": "sin_contactos", "9963": "sin_pendientes", "9964": "enviar",
                        "9965": "sin_contactos", "9966": "sin_contactos"}

    r = await client.post(f"{URL}/envio", json={"codigos": ["9961", "9962", "9963", "9964"]}, headers=headers)
    assert r.status_code == 200
    res = r.json()
    assert res["enviados"] == 1
    assert res["omitidos_sin_contactos"] == 1
    assert res["omitidos_sin_pendientes"] == 1
    assert [e["cod_men"] for e in res["errores"]] == ["9964"]

    (msg,) = SMTPFalso.enviados
    # Solo a los contactos de seguimiento, nunca al email del courier
    assert msg["To"] == "seg1@ejemplo.com, seg2@ejemplo.com"
    assert "courier@ejemplo.com" not in str(msg)
    assert msg["From"].endswith(f"<{settings.correo_envio_usuario}>")
    adjuntos = [p for p in msg.iter_attachments()]
    assert len(adjuntos) == 1 and adjuntos[0].get_filename().endswith(".xlsx")

    async with AsyncSessionLocal() as db:
        bitacora = (await db.execute(
            select(EnvioPendientesCorreo).where(EnvioPendientesCorreo.personal_id.in_(list(preparar.values())))
        )).scalars().all()
    assert sorted((b.estado, b.pendientes) for b in bitacora) == [("enviado", 2), ("error", 1)]


async def test_envio_sin_configurar(client, headers, preparar, monkeypatch):
    await _agregar(client, headers, preparar["9961"], "seg1@ejemplo.com")
    monkeypatch.setattr(settings, "correo_envio_pass", "")
    r = await client.post(f"{URL}/envio", json={"codigos": ["9961"]}, headers=headers)
    assert r.status_code == 503
    assert SMTPFalso.enviados == []


async def test_sin_permiso_de_envio(client):
    async with AsyncSessionLocal() as db:
        if await db.scalar(select(Usuario.id).where(Usuario.username == "test_sin_envio")) is None:
            db.add(Usuario(username="test_sin_envio", nombre_completo="Sin envío", rol="logistica",
                           password_hash=bcrypt.hashpw(b"clave-sin-envio-1", bcrypt.gensalt()).decode()))
            await db.commit()
    r = await client.post("/api/auth/login", json={"username": "test_sin_envio", "password": "clave-sin-envio-1"})
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert (await client.get(f"{URL}/contactos", headers=h)).status_code == 403
    assert (await client.post(f"{URL}/envio", json={}, headers=h)).status_code == 403


async def test_mismos_contactos_van_en_un_solo_correo(client, headers, preparar):
    for cod in ("9965", "9966"):
        await _agregar(client, headers, preparar[cod], "lidia@ejemplo.com")
        await _agregar(client, headers, preparar[cod], "leydy@ejemplo.com")
    # mismo grupo aunque cambie el orden y las mayúsculas
    await _agregar(client, headers, preparar["9961"], "LEYDY@ejemplo.com")
    await _agregar(client, headers, preparar["9961"], "lidia@ejemplo.com")

    prev = (await client.get(f"{URL}/envio/preview", headers=headers)).json()
    mias = [f for f in prev["filas"] if f["cod_men"] in CODIGOS and f["accion"] == "enviar"]
    assert len(mias) == 3

    r = await client.post(f"{URL}/envio", json={"codigos": ["9961", "9965", "9966"]}, headers=headers)
    res = r.json()
    assert (res["enviados"], res["couriers_enviados"]) == (1, 3)
    (msg,) = SMTPFalso.enviados
    adjuntos = sorted(a.get_filename() for a in msg.iter_attachments())
    assert len(adjuntos) == 3 and all(a.endswith(".xlsx") for a in adjuntos)
    assert "9965" in msg["Subject"] or "Empresa Dos Codigos" in msg["Subject"]
    texto = msg.get_body(("plain",)).get_content()
    assert "códigos 9961, 9965, 9966" in texto
    assert texto.count("Total:") == 3

    async with AsyncSessionLocal() as db:
        n = len((await db.execute(
            select(EnvioPendientesCorreo).where(EnvioPendientesCorreo.personal_id.in_(list(preparar.values())))
        )).scalars().all())
    assert n == 3  # bitácora: una fila por courier
