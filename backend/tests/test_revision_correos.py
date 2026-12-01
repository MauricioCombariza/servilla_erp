"""'Revisar mis correos' (Seguimiento > Desde correo) con IMAP y Gemini falsos."""
import json
from datetime import date, timedelta

import pytest
from sqlalchemy import delete, select

from app.config import settings
from app.database import AsyncSessionLocal
from app.main import app
from app.models.seguimiento import PropuestaTarea, RevisionCorreo
from app.models.usuarios import Usuario
from app.routers import seguimiento as router_module
from app.services import revision_correos as rc
from app.services import seguimiento_service as svc

HOY = date(2026, 12, 1)
PREFIJO = "[test-correo]"
DUENO = {"username": "test_correo_dueno", "rol": "administrador"}
OTRO = {"username": "test_correo_otro", "rol": "administrador"}
CORP, PERS = "corp@ejemplo.test", "pers@ejemplo.test"


def _correo(buzon, mid, asunto, no_leido=True, automatico=False):
    return {"buzon": buzon, "message_id": mid, "link": None, "fecha": "2026-11-30T10:00:00-05:00",
            "de": "Jenny <gestion@servilla.com.co>", "para": buzon, "cc": "", "asunto": asunto,
            "no_leido": no_leido, "destacado": not no_leido, "automatico": automatico, "adjuntos": [],
            "cuerpo": "Por favor revisar"}


BUZONES = {
    CORP: [_correo(CORP, "<a@x>", "Planillas"), _correo(CORP, "<b@x>", "Contrato", no_leido=False),
           _correo(CORP, "<c@x>", "Repetido")],
    PERS: [_correo(PERS, "<c@x>", "Repetido"), _correo(PERS, "<d@x>", "Boletín", automatico=True)],
}


def _analisis(**kw):
    a = {"fecha": HOY.isoformat(), "cobertura": ["4 correos"], "resumen": ["Planillas pendientes"],
         "pendientes": [{"prioridad": "alta", "tema": "Planillas", "accion": "Revisar", "fecha": "", "origen": "Jenny"}],
         "responder": [{"a": "Jenny", "asunto": "Planillas", "motivo": "Pregunta"}],
         "tareas": [
             {"titulo": f"{PREFIJO} Revisar planillas", "descripcion": "De Jenny",
              "fecha_programada": HOY.isoformat(), "fecha_limite": None, "prioridad": "alta"},
             {"titulo": f"{PREFIJO} Firmar contrato", "descripcion": "x",
              "fecha_programada": (HOY - timedelta(days=3)).isoformat(),  # pasada → hoy
              "fecha_limite": (HOY - timedelta(days=5)).isoformat(), "prioridad": "urgente"},
             {"titulo": f"{PREFIJO} Fecha rota", "descripcion": "x", "fecha_programada": "mañana",
              "fecha_limite": None, "prioridad": "baja"},
         ],
         "personales": ["Cita médica"], "informativos": ["Boletín"]}
    return json.dumps(a | kw)


@pytest.fixture
async def entorno(monkeypatch):
    async with AsyncSessionLocal() as db:
        for u in (DUENO, OTRO):
            row = await db.scalar(select(Usuario).where(Usuario.username == u["username"]))
            if not row:
                row = Usuario(username=u["username"], password_hash="x", nombre_completo=u["username"],
                              rol=u["rol"], activo=True)
                db.add(row)
                await db.flush()
            u["id"] = row.id
        await db.execute(delete(RevisionCorreo))
        await db.commit()

    monkeypatch.setattr(svc, "hoy_bogota", lambda: HOY)
    for k, v in {"correo_revision_usuario": DUENO["username"], "correo_corp1_usuario": CORP,
                 "correo_corp1_pass": "abcd efgh", "correo_personal_usuario": PERS,
                 "correo_personal_pass": "x", "gemini_api_key": "k"}.items():
        monkeypatch.setattr(settings, k, v)
    marcados: dict[str, list[str]] = {}
    llamadas: list[str] = []
    monkeypatch.setattr(rc, "recolectar_cuenta", lambda correo, pwd, *a, **k: list(BUZONES[correo]))

    def marcar(correo, pwd, ids):
        marcados[correo] = ids
        return len(ids)
    monkeypatch.setattr(rc, "marcar_leidos_cuenta", marcar)
    monkeypatch.setattr(rc, "_llamar_gemini", lambda instr, entrada: llamadas.append(entrada) or _analisis())
    yield {"marcados": marcados, "llamadas": llamadas}

    app.dependency_overrides.pop(router_module._auth.dependency, None)
    async with AsyncSessionLocal() as db:
        await db.execute(delete(PropuestaTarea).where(PropuestaTarea.titulo.like(f"{PREFIJO}%")))
        await db.execute(delete(RevisionCorreo))
        await db.commit()


def _como(user):
    app.dependency_overrides[router_module._auth.dependency] = lambda: user


async def _revisar(client) -> dict:
    r = await client.post("/api/seguimiento/correos/revisar")
    assert r.status_code == 202, r.text
    await rc._estado.tarea
    return (await client.get("/api/seguimiento/correos/revision")).json()


async def test_solo_el_dueno(client, entorno):
    _como(OTRO)
    assert (await client.get("/api/seguimiento/propuestas")).json()["puede_revisar_correos"] is False
    assert (await client.post("/api/seguimiento/correos/revisar")).status_code == 403
    assert (await client.get("/api/seguimiento/correos/revision")).status_code == 403
    _como(DUENO)
    assert (await client.get("/api/seguimiento/propuestas")).json()["puede_revisar_correos"] is True
    settings.correo_revision_usuario = ""  # apagado
    assert (await client.post("/api/seguimiento/correos/revisar")).status_code == 403


async def test_flujo_completo(client, entorno):
    _como(DUENO)
    rev = await _revisar(client)
    assert rev["estado"] == "ok", rev
    assert rev["total_correos"] == 4 and rev["de_personas"] == 3  # <c@x> repetido en ambos buzones
    assert rev["propuestas_creadas"] == 2  # la de fecha rota se descarta
    assert rev["analisis"]["resumen"] == ["Planillas pendientes"]
    # solo los que estaban sin leer, cada uno en su buzón
    assert entorno["marcados"] == {CORP: ["<a@x>", "<c@x>"], PERS: ["<d@x>"]}
    assert rev["marcados_leidos"] == 3
    # los automáticos van recortados y el cuerpo no se guarda en la base
    assert "Boletín" in entorno["llamadas"][0]
    assert "Por favor revisar" not in json.dumps(rev)

    async with AsyncSessionLocal() as db:
        props = (await db.scalars(select(PropuestaTarea).where(PropuestaTarea.titulo.like(f"{PREFIJO}%"))
                                  .order_by(PropuestaTarea.titulo))).all()
    firmar = next(p for p in props if "contrato" in p.titulo)
    assert firmar.fecha_programada == HOY and firmar.fecha_limite == HOY and firmar.prioridad == "media"

    r = await client.get(f"/api/seguimiento/correos/revision/{rev['id']}/pdf")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert r.content.startswith(b"%PDF")

    # repetir no duplica propuestas
    rev2 = await _revisar(client)
    assert rev2["propuestas_creadas"] == 0 and rev2["propuestas_duplicadas"] == 2


async def test_gemini_falla_no_marca(client, entorno, monkeypatch):
    def falla(*a):
        raise rc.RevisionCorreoError("Gemini respondió 429: cuota")
    monkeypatch.setattr(rc, "_llamar_gemini", falla)
    _como(DUENO)
    rev = await _revisar(client)
    assert rev["estado"] == "error" and "429" in rev["error"]
    assert entorno["marcados"] == {}

    monkeypatch.setattr(rc, "_llamar_gemini", lambda *a: '{"fecha": 3}')  # formato inválido
    rev = await _revisar(client)
    assert rev["estado"] == "error" and "formato" in rev["error"]
    assert entorno["marcados"] == {}


async def test_en_curso_y_huerfanas(client, entorno):
    _como(DUENO)
    async with AsyncSessionLocal() as db:
        db.add(RevisionCorreo(estado="en_curso", iniciada_por=DUENO["id"]))
        await db.commit()
    r = await client.post("/api/seguimiento/correos/revisar")
    assert r.status_code == 409

    # una en curso de hace más de 30 min se da por perdida
    async with AsyncSessionLocal() as db:
        rev = await db.scalar(select(RevisionCorreo).where(RevisionCorreo.estado == "en_curso"))
        rev.created_at = rev.created_at - timedelta(hours=1)
        await db.commit()
    rev = await _revisar(client)
    assert rev["estado"] == "ok"


async def test_sin_configurar(client, entorno):
    _como(DUENO)
    settings.gemini_api_key = ""
    r = await client.post("/api/seguimiento/correos/revisar")
    assert r.status_code == 503 and "GEMINI" in r.json()["detail"]


def test_entrada_recortada(monkeypatch):
    monkeypatch.setattr(rc, "MAX_ENTRADA_LLM", 3000)
    correos = [_correo(CORP, f"<{i}@x>", f"asunto {i}") | {"cuerpo": "z" * 4000} for i in range(5)]
    assert len(rc._entrada(correos)) <= 3000


def test_gemini_respaldo(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "k")
    monkeypatch.setattr(settings, "gemini_modelo", "principal")
    monkeypatch.setattr(settings, "gemini_modelos_respaldo", "retirado, respaldo,principal")
    monkeypatch.setattr(rc.time, "sleep", lambda s: None)
    llamadas = []

    def post(modelo, cuerpo):
        llamadas.append(modelo)
        if modelo == "principal":
            raise rc._GeminiHTTPError(503, "high demand")
        if modelo == "retirado":
            raise rc._GeminiHTTPError(404, "no longer available")
        return {"candidates": [{"content": {"parts": [{"text": _analisis()}]}}]}
    monkeypatch.setattr(rc, "_post_gemini", post)
    a = rc.analizar([_correo(CORP, "<a@x>", "x")], [], HOY)
    assert a.modelo == "respaldo"
    # 3 intentos al saturado, 1 al retirado, sin repetir el principal al final
    assert llamadas == ["principal"] * 3 + ["retirado", "respaldo"]

    monkeypatch.setattr(rc, "_post_gemini", lambda m, c: (_ for _ in ()).throw(rc._GeminiHTTPError(503, "x")))
    with pytest.raises(rc.RevisionCorreoError, match="no está disponible"):
        rc.analizar([_correo(CORP, "<a@x>", "x")], [], HOY)

    monkeypatch.setattr(rc, "_post_gemini", lambda m, c: (_ for _ in ()).throw(rc._GeminiHTTPError(400, "API key")))
    with pytest.raises(rc.RevisionCorreoError, match="400"):
        rc.analizar([_correo(CORP, "<a@x>", "x")], [], HOY)
