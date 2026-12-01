""""Revisar mis correos" desde Seguimiento > Desde correo.

Es el script correos/revisar_correos.py del PC de Mauricio corriendo en el servidor:
  1. lee por IMAP los no leídos de los últimos 60 días + destacados de cada buzón (solo lectura);
  2. Gemini los resume y propone tareas (el paso que antes se hacía a mano con Claude);
  3. las tareas quedan como propuestas en seguimiento_propuestas (se aprueban en la página);
  4. marca como leídos SOLO los correos que estaban sin leer y se revisaron.
Si algo falla antes del paso 4, no se marca nada. El cuerpo de los correos no se guarda en la
base: solo el análisis y los conteos (tabla revisiones_correo).
"""
from __future__ import annotations

import asyncio
import email
import html
import imaplib
import io
import json
import logging
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from email import policy
from email.utils import parsedate_to_datetime

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import AsyncSessionLocal
from app.models.seguimiento import RevisionCorreo
from app.schemas.seguimiento import PropuestaIn
from app.services import seguimiento_service as seg

log = logging.getLogger(__name__)

IMAP_HOST = "imap.gmail.com"  # gruposervilla.com y servilla.com.co usan Google Workspace
IMAP_PORT = 993
DIAS = 60
MAX_POR_BUZON = 500
LOTE = 50
MAX_CUERPO = 4000
MAX_CUERPO_AUTOMATICO = 300  # boletines y notificaciones: basta el inicio
MAX_ENTRADA_LLM = 700_000    # caracteres enviados a Gemini (~175k tokens)
MAX_TAREAS = 100             # lo mismo que acepta /propuestas/lote
EN_CURSO_VENCE = timedelta(minutes=30)  # si el backend se reinició, la corrida quedó huérfana
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent"
GEMINI_TIMEOUT_S = 300

REMITENTES_AUTO = re.compile(
    r"(no-?reply|do-?not-?reply|noresponder|no-responder|notificacion|notification|mailer-daemon|"
    r"alerts?@|jobalerts|newsletter|news@|info@|marketing|factura|billing@|updates?@|dmarc|notificador|"
    r"impresion_tramite|ecuenta)", re.I)


class RevisionCorreoError(Exception):
    """Falla con un mensaje que se le puede mostrar al usuario."""


class RevisionEnCursoError(Exception):
    pass


def autorizado(user: dict) -> bool:
    dueno = settings.correo_revision_usuario.strip()
    return bool(dueno) and user.get("username") == dueno


def buzones() -> list[tuple[str, str]]:
    """(correo, contraseña de aplicación) de cada buzón configurado."""
    pares = [(settings.correo_corp1_usuario, settings.correo_corp1_pass),
             (settings.correo_personal_usuario, settings.correo_personal_pass)]
    return [(c.strip(), p.replace(" ", "")) for c, p in pares if c.strip() and p.strip()]


# ── IMAP (sincrónico: corre en asyncio.to_thread) ──────────────────────────

def _conectar(correo: str, password: str) -> imaplib.IMAP4_SSL:
    imap = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT, timeout=30)
    try:
        imap.login(correo, password)
    except imaplib.IMAP4.error as e:
        imap.shutdown()
        msg = e.args[0].decode() if e.args and isinstance(e.args[0], bytes) else str(e)
        raise RevisionCorreoError(f"{correo}: no se pudo entrar ({msg}). Revisa la contraseña de "
                                  "aplicación y que IMAP esté habilitado.") from e
    return imap


def _texto_html(html_src: str) -> str:
    html_src = re.sub(r"(?is)<(script|style|head).*?</\1>", " ", html_src)
    html_src = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</li>", "\n", html_src)
    txt = html.unescape(re.sub(r"<[^>]+>", " ", html_src))
    return re.sub(r"[ \t\r\f\v]+", " ", re.sub(r"\n\s*\n+", "\n\n", txt)).strip()


def _cuerpo(msg) -> str:
    try:
        parte = msg.get_body(preferencelist=("plain", "html"))
        if parte is None:
            return ""
        contenido = parte.get_content()
        if parte.get_content_type() == "text/html":
            contenido = _texto_html(contenido)
        return contenido.strip()
    except Exception as e:  # noqa: BLE001 — charset raro, partes rotas
        return f"[no se pudo leer el cuerpo: {e}]"


def _adjuntos(msg) -> list[str]:
    nombres = []
    for parte in msg.iter_attachments():
        try:
            if n := parte.get_filename():
                nombres.append(n)
        except Exception:  # noqa: BLE001
            pass
    return nombres


def _es_automatico(msg, remitente: str) -> bool:
    if msg.get("List-Unsubscribe") or msg.get("List-Id"):
        return True
    if (msg.get("Precedence") or "").lower() in ("bulk", "list", "junk"):
        return True
    if (msg.get("Auto-Submitted") or "no").lower() != "no":
        return True
    return bool(REMITENTES_AUTO.search(remitente))


def _fecha_iso(valor: str | None) -> str | None:
    if not valor:
        return None
    try:
        return parsedate_to_datetime(valor).isoformat()
    except (TypeError, ValueError):
        return None


def recolectar_cuenta(correo: str, password: str, dias: int = DIAS, maximo: int = MAX_POR_BUZON) -> list[dict]:
    # X-GM-RAW = búsqueda de Gmail sobre IMAP. {a b} = a OR b
    consulta = f"{{is:starred (is:unread newer_than:{dias}d)}} -category:promotions -category:social"
    imap = _conectar(correo, password)
    try:
        imap.select("INBOX", readonly=True)  # readonly + BODY.PEEK: no marca nada como leído
        typ, data = imap.uid("SEARCH", "X-GM-RAW", f'"{consulta}"')
        if typ != "OK":
            raise RevisionCorreoError(f"{correo}: la búsqueda falló ({data})")
        uids = data[0].split()[-maximo:][::-1]  # más recientes primero
        correos = []
        for i in range(0, len(uids), LOTE):
            typ, resp = imap.uid("FETCH", b",".join(uids[i:i + LOTE]), "(X-GM-THRID FLAGS BODY.PEEK[])")
            if typ != "OK":
                raise RevisionCorreoError(f"{correo}: no se pudieron bajar los correos ({resp})")
            for item in resp:
                if not isinstance(item, tuple):
                    continue
                meta, raw = item[0].decode(errors="replace"), item[1]
                msg = email.message_from_bytes(raw, policy=policy.default)
                thrid = re.search(r"X-GM-THRID (\d+)", meta)
                flags = re.search(r"FLAGS \(([^)]*)\)", meta)
                flags = flags.group(1) if flags else ""
                remitente = str(msg.get("From", ""))
                hilo_hex = format(int(thrid.group(1)), "x") if thrid else None
                cuerpo = _cuerpo(msg)
                correos.append({
                    "buzon": correo,
                    "message_id": str(msg.get("Message-ID", "")).strip(),
                    "link": f"https://mail.google.com/mail/?authuser={correo}#all/{hilo_hex}" if hilo_hex else None,
                    "fecha": _fecha_iso(msg.get("Date")),
                    "de": remitente,
                    "para": str(msg.get("To", "")),
                    "cc": str(msg.get("Cc", "")),
                    "asunto": str(msg.get("Subject", "")),
                    "no_leido": "\\Seen" not in flags,
                    "destacado": "\\Flagged" in flags,
                    "automatico": _es_automatico(msg, remitente),
                    "adjuntos": _adjuntos(msg),
                    "cuerpo": cuerpo[:MAX_CUERPO],
                })
        return correos
    finally:
        imap.logout()


def marcar_leidos_cuenta(correo: str, password: str, message_ids: list[str]) -> int:
    """Marca como leídos esos Message-ID en INBOX. No quita estrellas."""
    if not message_ids:
        return 0
    imap = _conectar(correo, password)
    try:
        imap.select("INBOX")  # escritura: aquí sí cambia el estado
        uids = []
        for mid in message_ids:
            typ, data = imap.uid("SEARCH", "X-GM-RAW", f'"rfc822msgid:{mid.strip("<>")}"')
            uids += data[0].split() if typ == "OK" and data[0] else []
        for i in range(0, len(uids), LOTE):
            imap.uid("STORE", b",".join(uids[i:i + LOTE]), "+FLAGS.SILENT", r"(\Seen)")
        return len(uids)
    finally:
        imap.logout()


def recolectar_todos(cuentas: list[tuple[str, str]]) -> tuple[list[dict], list[dict]]:
    """Correos de todos los buzones sin repetir (el mismo correo puede llegar a varios)."""
    todos, vistos, detalle = [], set(), []
    for correo, pwd in cuentas:
        lista = recolectar_cuenta(correo, pwd)
        nuevos = 0
        for c in lista:
            clave = c["message_id"] or (c["buzon"], c["asunto"], c["fecha"])
            if clave in vistos:
                continue
            vistos.add(clave)
            todos.append(c)
            nuevos += 1
        detalle.append({"buzon": correo, "correos": len(lista),
                        "de_personas": sum(1 for c in lista if not c["automatico"]),
                        "duplicados": len(lista) - nuevos})
    todos.sort(key=lambda c: c["fecha"] or "", reverse=True)
    return todos, detalle


# ── Análisis con Gemini ─────────────────────────────────────────────────────

class Pendiente(BaseModel):
    prioridad: str
    tema: str
    accion: str
    fecha: str = ""
    origen: str = ""


class Responder(BaseModel):
    a: str
    asunto: str
    motivo: str


class TareaPropuesta(BaseModel):
    titulo: str
    descripcion: str | None = None
    fecha_programada: str
    fecha_limite: str | None = None
    prioridad: str = "media"


class Analisis(BaseModel):
    fecha: str
    modelo: str | None = None  # el modelo de Gemini que respondió (lo pone el código, no Gemini)
    cobertura: list[str] = Field(default_factory=list)
    resumen: list[str] = Field(default_factory=list)
    pendientes: list[Pendiente] = Field(default_factory=list)
    responder: list[Responder] = Field(default_factory=list)
    tareas: list[TareaPropuesta] = Field(default_factory=list)
    personales: list[str] = Field(default_factory=list)
    informativos: list[str] = Field(default_factory=list)


_S, _A, _O = "STRING", "ARRAY", "OBJECT"


def _lista(item: dict) -> dict:
    return {"type": _A, "items": item}


def _obj(props: dict, requeridos: list[str]) -> dict:
    return {"type": _O, "properties": props, "required": requeridos, "propertyOrdering": list(props)}


_PRIO = {"type": _S, "enum": ["critica", "alta", "media", "baja"]}
ESQUEMA = _obj({
    "fecha": {"type": _S},
    "cobertura": _lista({"type": _S}),
    "resumen": _lista({"type": _S}),
    "pendientes": _lista(_obj({"prioridad": _PRIO, "tema": {"type": _S}, "accion": {"type": _S},
                               "fecha": {"type": _S}, "origen": {"type": _S}},
                              ["prioridad", "tema", "accion", "fecha", "origen"])),
    "responder": _lista(_obj({"a": {"type": _S}, "asunto": {"type": _S}, "motivo": {"type": _S}},
                             ["a", "asunto", "motivo"])),
    "tareas": _lista(_obj({"titulo": {"type": _S}, "descripcion": {"type": _S},
                           "fecha_programada": {"type": _S},
                           "fecha_limite": {"type": _S, "nullable": True}, "prioridad": _PRIO},
                          ["titulo", "descripcion", "fecha_programada", "fecha_limite", "prioridad"])),
    "personales": _lista({"type": _S}),
    "informativos": _lista({"type": _S}),
}, ["fecha", "cobertura", "resumen", "pendientes", "responder", "tareas", "personales", "informativos"])


def _instrucciones(hoy: date, detalle: list[dict]) -> str:
    buz = "; ".join(f"{d['buzon']}: {d['correos']} correos ({d['de_personas']} de personas)" for d in detalle)
    return f"""Eres el asistente de Mauricio Combariza, gerente de Servilla (empresa de logística y
mensajería en Colombia). Revisa sus correos no leídos de los últimos {DIAS} días y los destacados,
y entrégale los puntos a trabajar. Hoy es {hoy.isoformat()} ({hoy.strftime('%A')}). Buzones: {buz}.
mauriciocombariza@servilla.com.co es un alias que llega al buzón de gruposervilla.com.

Reglas:
- Responde en español, conciso y concreto (nombres, cifras, fechas, clientes).
- Da más peso a los correos de personas ("automatico": false). gestion@servilla.com.co es trabajo
  operativo real, no automático. Los automáticos (boletines, notificaciones) van a "informativos"
  salvo que exijan una acción (vencimientos, pagos rechazados, alertas de seguridad, bloqueos).
- "fecha" = {hoy.isoformat()}.
- "cobertura": qué se revisó (cuántos correos por buzón, cuántos de personas, rango de fechas).
- "resumen": 3 a 8 viñetas con lo más importante.
- "pendientes": cada asunto que requiere acción, con prioridad (critica|alta|media|baja), tema, la
  acción concreta, fecha límite si se conoce (AAAA-MM-DD o "") y origen (remitente y asunto).
- "responder": correos que esperan respuesta de Mauricio (a quién, asunto, por qué).
- "tareas": tareas para su agenda, una por acción concreta, título corto (máx. 120 caracteres)
  que empiece con verbo, descripción con el contexto y el correo de origen. fecha_programada en
  formato AAAA-MM-DD, nunca antes de {hoy.isoformat()}, de lunes a sábado; reparte según urgencia
  (lo crítico hoy o mañana). fecha_limite AAAA-MM-DD o null, nunca antes de fecha_programada.
  No crees tareas para correos solo informativos ni duplicadas.
- "personales": asuntos personales (no de la empresa), una viñeta cada uno.
- "informativos": lo que no requiere acción, agrupado por tema.
"""


def _entrada(correos: list[dict]) -> str:
    """JSON de los correos para el modelo, recortado para no pasar de MAX_ENTRADA_LLM."""
    filas = []
    for c in correos:
        cuerpo = c["cuerpo"][:MAX_CUERPO_AUTOMATICO] if c["automatico"] else c["cuerpo"]
        filas.append({k: c[k] for k in ("buzon", "fecha", "de", "para", "cc", "asunto", "no_leido",
                                        "destacado", "automatico", "adjuntos")} | {"cuerpo": cuerpo})
    texto = json.dumps(filas, ensure_ascii=False)
    while len(texto) > MAX_ENTRADA_LLM and filas:
        # primero se recortan los cuerpos más largos; si no alcanza, se sueltan los más viejos
        mayor = max(filas, key=lambda f: len(f["cuerpo"]))
        if len(mayor["cuerpo"]) > 1000:
            mayor["cuerpo"] = mayor["cuerpo"][: len(mayor["cuerpo"]) // 2] + " […]"
        else:
            filas.pop()
        texto = json.dumps(filas, ensure_ascii=False)
    return texto


class _GeminiHTTPError(Exception):
    def __init__(self, codigo: int, mensaje: str):
        super().__init__(f"{codigo}: {mensaje}")
        self.codigo, self.mensaje = codigo, mensaje


def _post_gemini(modelo: str, cuerpo: bytes) -> dict:
    req = urllib.request.Request(GEMINI_URL.format(modelo=modelo), data=cuerpo, method="POST",
                                 headers={"x-goog-api-key": settings.gemini_api_key,
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=GEMINI_TIMEOUT_S) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            detalle = json.loads(e.read()).get("error", {}).get("message", e.reason)
        except Exception:  # noqa: BLE001
            detalle = e.reason
        raise _GeminiHTTPError(e.code, str(detalle)) from e


def modelos_gemini() -> list[str]:
    """El principal y luego los de respaldo, sin repetir."""
    todos = [settings.gemini_modelo, *settings.gemini_modelos_respaldo.split(",")]
    return list(dict.fromkeys(m.strip() for m in todos if m.strip()))


# Google responde 503 "high demand" / 429 cuando el modelo está saturado: se reintenta con
# espera y, si sigue, se pasa al siguiente modelo. 404 = modelo retirado: siguiente de una vez.
REINTENTOS_GEMINI = (5, 20)  # segundos de espera antes de cada reintento del mismo modelo
_SATURADO = {429, 500, 503, 504}


def _llamar_gemini(instrucciones: str, entrada: str) -> str:
    """Devuelve el texto (JSON) del análisis. Deja en `ultimo_modelo` el modelo que respondió."""
    if not settings.gemini_api_key:
        raise RevisionCorreoError("Falta GEMINI_API_KEY en el servidor")
    cuerpo = json.dumps({
        "systemInstruction": {"parts": [{"text": instrucciones}]},
        "contents": [{"role": "user", "parts": [{"text": "Correos (JSON):\n" + entrada}]}],
        "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json",
                             "responseSchema": ESQUEMA},
    }).encode()
    fallas = []
    for modelo in modelos_gemini():
        codigo = None
        for espera in (0, *REINTENTOS_GEMINI):
            time.sleep(espera)
            try:
                resp = _post_gemini(modelo, cuerpo)
            except _GeminiHTTPError as e:
                log.warning("Gemini %s respondió %s", modelo, e)
                codigo = e.codigo
                if e.codigo in _SATURADO:
                    continue  # reintentar el mismo modelo
                if e.codigo == 404:
                    break  # modelo retirado: siguiente
                raise RevisionCorreoError(f"Gemini respondió {e.codigo}: {e.mensaje}") from e
            except OSError as e:
                raise RevisionCorreoError(f"No se pudo conectar con Gemini: {e}") from e
            try:
                texto = resp["candidates"][0]["content"]["parts"][0]["text"]
            except (KeyError, IndexError, TypeError) as e:
                motivo = (resp.get("promptFeedback") or {}).get("blockReason") or \
                    ((resp.get("candidates") or [{}])[0].get("finishReason"))
                raise RevisionCorreoError(f"Gemini no devolvió el análisis ({motivo or 'respuesta vacía'})") from e
            _ultimo.modelo = modelo
            return texto
        fallas.append(f"{modelo}: {codigo}")
    raise RevisionCorreoError("Gemini no está disponible ahora (" + "; ".join(fallas)
                              + "). Intenta de nuevo en unos minutos.")


@dataclass
class _Ultimo:
    modelo: str | None = None


_ultimo = _Ultimo()


def analizar(correos: list[dict], detalle: list[dict], hoy: date) -> Analisis:
    _ultimo.modelo = None
    texto = _llamar_gemini(_instrucciones(hoy, detalle), _entrada(correos))
    try:
        return Analisis.model_validate_json(texto).model_copy(update={"modelo": _ultimo.modelo})
    except ValidationError as e:
        raise RevisionCorreoError(f"El análisis de Gemini no tiene el formato esperado: {e.errors()[:3]}") from e


def propuestas_validas(analisis: Analisis, hoy: date) -> list[dict]:
    """Tareas del análisis listas para seguimiento_propuestas. Las fechas pasadas se mueven a
    hoy; las que no se pueden leer se descartan."""
    salida = []
    for t in analisis.tareas[:MAX_TAREAS]:
        try:
            prog = max(date.fromisoformat(t.fecha_programada), hoy)
            lim = date.fromisoformat(t.fecha_limite) if t.fecha_limite else None
            if lim and lim < prog:
                lim = prog
            p = PropuestaIn(titulo=t.titulo.strip()[:200], descripcion=t.descripcion or None,
                            fecha_programada=prog, fecha_limite=lim,
                            prioridad=t.prioridad if t.prioridad in ("critica", "alta", "media", "baja") else "media")
        except (ValueError, ValidationError):
            log.warning("Tarea de Gemini descartada: %r", t)
            continue
        salida.append(p.model_dump())
    return salida


# ── Corrida ─────────────────────────────────────────────────────────────────

@dataclass
class _Estado:
    tarea: asyncio.Task | None = None


_estado = _Estado()  # referencia a la tarea en curso para que no la recoja el GC


async def iniciar(db: AsyncSession, user: dict) -> RevisionCorreo:
    if not buzones():
        raise RevisionCorreoError("No hay buzones configurados (CORREO_CORP1_PASS / CORREO_PERSONAL_PASS)")
    if not settings.gemini_api_key:
        raise RevisionCorreoError("Falta GEMINI_API_KEY en el servidor")
    ahora = datetime.now(seg.TZ)
    # Corridas huérfanas (el backend se reinició a mitad de camino)
    await db.execute(update(RevisionCorreo)
                     .where(RevisionCorreo.estado == "en_curso", RevisionCorreo.created_at < ahora - EN_CURSO_VENCE)
                     .values(estado="error", error="Se interrumpió (reinicio del servidor)", terminada_en=ahora))
    if await db.scalar(select(RevisionCorreo.id).where(RevisionCorreo.estado == "en_curso").limit(1)):
        await db.commit()
        raise RevisionEnCursoError("Ya hay una revisión de correos en curso")
    rev = RevisionCorreo(estado="en_curso", paso="Leyendo buzones", iniciada_por=user.get("id"))
    db.add(rev)
    await db.commit()
    await db.refresh(rev)
    _estado.tarea = asyncio.create_task(ejecutar(rev.id))
    return rev


async def _guardar(rid: int, **valores) -> None:
    if valores.get("paso"):
        valores["paso"] = valores["paso"][:60]
    async with AsyncSessionLocal() as db:
        await db.execute(update(RevisionCorreo).where(RevisionCorreo.id == rid).values(**valores))
        await db.commit()


async def ejecutar(rid: int) -> None:
    hoy = seg.hoy_bogota()
    try:
        cuentas = buzones()
        correos, detalle = await asyncio.to_thread(recolectar_todos, cuentas)
        de_personas = sum(1 for c in correos if not c["automatico"])
        await _guardar(rid, paso=f"Analizando {len(correos)} correos con Gemini", total_correos=len(correos),
                       de_personas=de_personas, buzones=detalle)

        if correos:
            analisis = await asyncio.to_thread(analizar, correos, detalle, hoy)
        else:
            analisis = Analisis(fecha=hoy.isoformat(), cobertura=["No hay correos sin leer ni destacados"])
        propuestas = propuestas_validas(analisis, hoy)

        await _guardar(rid, paso="Creando propuestas", analisis=analisis.model_dump())
        res = {"creadas": 0, "duplicadas": 0}
        if propuestas:
            async with AsyncSessionLocal() as db:
                res = await seg.recibir_propuestas(db, f"{hoy.isoformat()} r{rid}", "correo", propuestas)

        await _guardar(rid, paso="Marcando como leídos", propuestas_creadas=res["creadas"],
                       propuestas_duplicadas=res["duplicadas"])
        marcados = 0
        for correo, pwd in cuentas:
            ids = sorted({c["message_id"] for c in correos if c["buzon"] == correo and c["no_leido"] and c["message_id"]})
            marcados += await asyncio.to_thread(marcar_leidos_cuenta, correo, pwd, ids)

        await _guardar(rid, estado="ok", paso=None, marcados_leidos=marcados, terminada_en=datetime.now(seg.TZ))
    except RevisionCorreoError as e:
        await _guardar(rid, estado="error", paso=None, error=str(e)[:2000], terminada_en=datetime.now(seg.TZ))
    except Exception as e:  # noqa: BLE001
        log.exception("Revisión de correos %s falló", rid)
        await _guardar(rid, estado="error", paso=None, error=f"{type(e).__name__}: {e}"[:2000],
                       terminada_en=datetime.now(seg.TZ))


async def ultima(db: AsyncSession) -> RevisionCorreo | None:
    return await db.scalar(select(RevisionCorreo).order_by(RevisionCorreo.id.desc()).limit(1))


# ── PDF ─────────────────────────────────────────────────────────────────────

def generar_pdf(a: dict) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    def esc(v) -> str:
        return html.escape(str(v if v is not None else ""))

    ss = getSampleStyleSheet()
    chico = ParagraphStyle("chico", parent=ss["BodyText"], fontSize=8.5, leading=11)
    h2, body = ss["Heading2"], ss["BodyText"]
    colores_prio = {"critica": "#b00020", "crítica": "#b00020", "alta": "#d35400", "media": "#1f3a5f",
                    "baja": "#555555"}

    def tabla(filas, anchos):
        t = Table([[c if isinstance(c, Paragraph) else Paragraph(esc(c), chico) for c in f] for f in filas],
                  colWidths=anchos, repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1f3a5f")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#bbbbbb")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f2f5f9")]),
        ]))
        return t

    def vinetas(items):
        return [Paragraph("• " + esc(i), body) for i in items] or [Paragraph("—", body)]

    def encabezado(nombres):
        return [Paragraph(f"<font color='white'><b>{n}</b></font>", chico) for n in nombres]

    s = [Paragraph("Resumen de correos: puntos a trabajar", ss["Title"]),
         Paragraph(f"Fecha de corte: {esc(a.get('fecha'))}", body), Spacer(1, 6),
         Paragraph("1. Cobertura", h2), *vinetas(a.get("cobertura", [])),
         Paragraph("2. Resumen ejecutivo", h2), *vinetas(a.get("resumen", [])),
         Paragraph("3. Pendientes por prioridad", h2)]
    filas = [encabezado(["Prioridad", "Tema", "Acción", "Fecha", "Origen"])]
    for p in a.get("pendientes", []):
        c = colores_prio.get(str(p.get("prioridad", "")).lower(), "#000000")
        filas.append([Paragraph(f"<font color='{c}'><b>{esc(p.get('prioridad'))}</b></font>", chico),
                      p.get("tema"), p.get("accion"), p.get("fecha"), p.get("origen")])
    s.append(tabla(filas, [1.8 * cm, 3.4 * cm, 6.6 * cm, 2 * cm, 3.6 * cm]))
    s += [Paragraph("4. Correos que requieren respuesta", h2),
          tabla([encabezado(["Para", "Asunto", "Motivo"])]
                + [[r.get("a"), r.get("asunto"), r.get("motivo")] for r in a.get("responder", [])],
                [4.6 * cm, 6.6 * cm, 6.2 * cm]),
          Paragraph("5. Tareas propuestas para ERP Seguimiento", h2),
          tabla([encabezado(["Prioridad", "Título", "Programada", "Límite"])]
                + [[t.get("prioridad"), t.get("titulo"), t.get("fecha_programada"), t.get("fecha_limite") or "-"]
                   for t in a.get("tareas", [])],
                [2 * cm, 10 * cm, 2.7 * cm, 2.7 * cm]),
          Paragraph("6. Personales", h2), *vinetas(a.get("personales", [])),
          Paragraph("7. Informativos (sin acción)", h2), *vinetas(a.get("informativos", []))]
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=letter, leftMargin=1.8 * cm, rightMargin=1.8 * cm, topMargin=1.5 * cm,
                      bottomMargin=1.5 * cm, title=f"Resumen de correos {a.get('fecha', '')}").build(s)
    return buf.getvalue()
