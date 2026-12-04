"""Correos de pendientes de entrega a los contactos de seguimiento de cada courier.

Desde /pendientes-entrega (permiso pendientes_entrega_envio). Cada courier con pendientes y
al menos un contacto recibe: resumen por mes en el cuerpo + el mismo Excel que se descarga
en la página. Destinatarios = solo sus contactos de seguimiento (no el email del courier).
"""
from __future__ import annotations

import asyncio
import html
from collections import defaultdict
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.personal import EnvioPendientesCorreo, Personal, PersonalContactoSeguimiento
from app.services.correo_envio import Adjunto, Correo, enviar_lote, envio_configurado
from app.services.pendientes_entrega_service import (
    calcular_desglose_mensual,
    construir_excel_courier,
    get_pendientes_agrupados,
    nombre_archivo_excel,
)


async def contactos_por_personal(db: AsyncSession, personal_ids: list[int]) -> dict[int, list[PersonalContactoSeguimiento]]:
    if not personal_ids:
        return {}
    filas = (await db.execute(
        select(PersonalContactoSeguimiento)
        .where(PersonalContactoSeguimiento.personal_id.in_(personal_ids))
        .order_by(PersonalContactoSeguimiento.id)
    )).scalars().all()
    out: dict[int, list[PersonalContactoSeguimiento]] = defaultdict(list)
    for c in filas:
        out[c.personal_id].append(c)
    return out


async def listar_contactos(db: AsyncSession, tipo: str) -> list[dict]:
    personas = (await db.execute(
        select(Personal)
        .where(Personal.tipo_personal == tipo, Personal.activo == True)  # noqa: E712
        .order_by(Personal.nombre_completo)
    )).scalars().all()
    contactos = await contactos_por_personal(db, [p.id for p in personas])
    return [
        {
            "personal_id": p.id,
            "cod_men": p.codigo,
            "nombre": p.nombre_completo,
            "contactos": [{"id": c.id, "nombre": c.nombre, "email": c.email} for c in contactos.get(p.id, [])],
        }
        for p in personas
    ]


def _cuerpo(persona: Personal, filas: list[dict]) -> tuple[str, str]:
    desglose = calcular_desglose_mensual(filas)
    total = len(filas)
    nombre = html.escape(persona.nombre_completo)
    filas_html = "".join(
        f"<tr><td style='padding:4px 12px;border:1px solid #ddd'>{html.escape(d['mes'])}</td>"
        f"<td style='padding:4px 12px;border:1px solid #ddd;text-align:right'>{d['pendientes']}</td></tr>"
        for d in desglose
    )
    cuerpo_html = f"""\
<div style="font-family:Arial,sans-serif;font-size:14px;color:#222">
  <p>Buen día,</p>
  <p>Relacionamos los <b>{total}</b> envío(s) pendientes de entrega de <b>{nombre}</b>
     (código {html.escape(persona.codigo)}) con corte al {date.today().isoformat()}:</p>
  <table style="border-collapse:collapse;margin:8px 0">
    <tr style="background:#f3f4f6"><th style='padding:4px 12px;border:1px solid #ddd;text-align:left'>Mes</th>
        <th style='padding:4px 12px;border:1px solid #ddd'>Pendientes</th></tr>
    {filas_html}
    <tr style="font-weight:bold"><td style='padding:4px 12px;border:1px solid #ddd'>Total</td>
        <td style='padding:4px 12px;border:1px solid #ddd;text-align:right'>{total}</td></tr>
  </table>
  <p>En el archivo adjunto está el detalle por serial. Por favor revisen el estado de cada uno y
     respondan a este correo con la gestión realizada.</p>
  <p>Gracias,<br>Gestión Servilla</p>
</div>"""
    lineas = "\n".join(f"  {d['mes']}: {d['pendientes']}" for d in desglose)
    cuerpo_texto = (
        f"Buen día,\n\nRelacionamos los {total} envío(s) pendientes de entrega de "
        f"{persona.nombre_completo} (código {persona.codigo}) con corte al {date.today().isoformat()}:\n\n"
        f"{lineas}\n  Total: {total}\n\nEn el archivo adjunto está el detalle por serial. Por favor "
        "revisen el estado de cada uno y respondan a este correo con la gestión realizada.\n\n"
        "Gracias,\nGestión Servilla\n"
    )
    return cuerpo_html, cuerpo_texto


async def _plan(db: AsyncSession, tipo: str, dias_corte: int, codigos: list[str] | None):
    """[(persona, filas, destinatarios, accion)] para los courier seleccionados."""
    agrupados = await get_pendientes_agrupados(db, tipo, dias_corte)
    if codigos is not None:
        elegidos = set(codigos)
        agrupados = [(p, f) for p, f in agrupados if p.codigo in elegidos]
    contactos = await contactos_por_personal(db, [p.id for p, _ in agrupados])
    plan = []
    for persona, filas in agrupados:
        destinatarios = [c.email for c in contactos.get(persona.id, [])]
        if not filas:
            accion = "sin_pendientes"
        elif not destinatarios:
            accion = "sin_contactos"
        else:
            accion = "enviar"
        plan.append((persona, filas, destinatarios, accion))
    plan.sort(key=lambda x: x[0].nombre_completo)
    return plan


async def preview(db: AsyncSession, tipo: str, dias_corte: int) -> dict:
    plan = await _plan(db, tipo, dias_corte, None)
    return {
        "configurado": envio_configurado(),
        "remitente": settings.correo_envio_usuario,
        "filas": [
            {"cod_men": p.codigo, "nombre": p.nombre_completo, "pendientes": len(f),
             "destinatarios": d, "accion": a}
            for p, f, d, a in plan
        ],
    }


async def enviar(
    db: AsyncSession, tipo: str, dias_corte: int, codigos: list[str] | None, usuario_id: int | None,
) -> dict:
    plan = await _plan(db, tipo, dias_corte, codigos)
    a_enviar = [(p, f, d) for p, f, d, a in plan if a == "enviar"]
    hoy = date.today().isoformat()

    correos: list[Correo] = []
    for persona, filas, destinatarios in a_enviar:
        cuerpo_html, cuerpo_texto = _cuerpo(persona, filas)
        correos.append(Correo(
            para=destinatarios,
            asunto=f"Pendientes de entrega – {persona.nombre_completo} – {hoy}",
            html=cuerpo_html,
            texto=cuerpo_texto,
            adjuntos=[Adjunto(nombre_archivo_excel(persona), construir_excel_courier(persona.nombre_completo, filas))],
        ))

    resultados = await asyncio.to_thread(enviar_lote, correos) if correos else []

    errores = []
    for (persona, filas, destinatarios), error in zip(a_enviar, resultados):
        db.add(EnvioPendientesCorreo(
            usuario_id=usuario_id, personal_id=persona.id, destinatarios=", ".join(destinatarios),
            pendientes=len(filas), estado="error" if error else "enviado", error=error,
        ))
        if error:
            errores.append({"cod_men": persona.codigo, "nombre": persona.nombre_completo, "error": error})
    await db.commit()

    return {
        "enviados": sum(1 for e in resultados if e is None),
        "omitidos_sin_contactos": sum(1 for *_, a in plan if a == "sin_contactos"),
        "omitidos_sin_pendientes": sum(1 for *_, a in plan if a == "sin_pendientes"),
        "errores": errores,
    }
