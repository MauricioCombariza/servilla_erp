"""Envío de correos por SMTP (Google Workspace con contraseña de aplicación).

Síncrono: llamar con asyncio.to_thread. Una sola conexión para todo el lote; si un mensaje
falla, se registra el error y se sigue con los demás.
"""
from __future__ import annotations

import logging
import smtplib
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formataddr

from app.config import settings

logger = logging.getLogger(__name__)

XLSX_MIME = ("application", "vnd.openxmlformats-officedocument.spreadsheetml.sheet")


class CorreoNoConfigurado(RuntimeError):
    pass


@dataclass
class Adjunto:
    nombre: str
    contenido: bytes
    mime: tuple[str, str] = XLSX_MIME


@dataclass
class Correo:
    para: list[str]
    asunto: str
    html: str
    texto: str
    adjuntos: list[Adjunto] = field(default_factory=list)


def envio_configurado() -> bool:
    return bool(settings.correo_envio_usuario and settings.correo_envio_pass)


def _construir(correo: Correo) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = formataddr((settings.correo_envio_nombre, settings.correo_envio_usuario))
    msg["To"] = ", ".join(correo.para)
    msg["Reply-To"] = settings.correo_envio_usuario
    msg["Subject"] = correo.asunto
    msg.set_content(correo.texto)
    msg.add_alternative(correo.html, subtype="html")
    for adj in correo.adjuntos:
        msg.add_attachment(adj.contenido, maintype=adj.mime[0], subtype=adj.mime[1], filename=adj.nombre)
    return msg


def enviar_lote(correos: list[Correo]) -> list[str | None]:
    """Envía todos los correos. Devuelve, por cada uno, None si salió o el texto del error.

    Lanza CorreoNoConfigurado si falta la clave, y la excepción de SMTP si no se puede
    conectar o iniciar sesión (en ese caso no salió ninguno).
    """
    if not envio_configurado():
        raise CorreoNoConfigurado("El envío de correos no está configurado (CORREO_ENVIO_PASS).")
    resultados: list[str | None] = []
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30) as smtp:
        smtp.starttls()
        smtp.login(settings.correo_envio_usuario, settings.correo_envio_pass)
        for correo in correos:
            try:
                smtp.send_message(_construir(correo))
                resultados.append(None)
            except (smtplib.SMTPException, OSError) as exc:
                logger.error("Error enviando correo a %s: %s", correo.para, exc)
                resultados.append(str(exc) or exc.__class__.__name__)
    return resultados
