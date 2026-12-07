"""Correos de pendientes de entrega a los contactos de seguimiento de cada courier.

Desde /pendientes-entrega (permiso pendientes_entrega_envio). Cada courier con pendientes y
al menos un contacto recibe: resumen por mes en el cuerpo + el mismo Excel que se descarga
en la página. Destinatarios = solo sus contactos de seguimiento (no el email del courier).
Los courier con exactamente los mismos contactos (p.ej. Domina con 3 códigos) van en un solo
correo: un resumen por código y un Excel adjunto por código.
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
    Acceso,
    calcular_desglose_mensual,
    completar_datos_personales,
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


_TD = "padding:4px 12px;border:1px solid #ddd"


def _nombre_grupo(personas: list[Personal]) -> str:
    """'Domina' si todos se llaman igual; si no, los nombres separados por coma."""
    nombres = list(dict.fromkeys(p.nombre_completo for p in personas))
    return ", ".join(nombres)


def _cuerpo(grupo: list[tuple[Personal, list[dict]]]) -> tuple[str, str]:
    """Cuerpo del correo para uno o varios courier con los mismos destinatarios:
    una tabla por mes para cada código y el total general."""
    hoy = date.today().isoformat()
    total = sum(len(f) for _, f in grupo)
    nombre = _nombre_grupo([p for p, _ in grupo])
    codigos = ", ".join(p.codigo for p, _ in grupo)
    etiqueta_cod = "código" if len(grupo) == 1 else "códigos"

    tablas_html, tablas_txt = [], []
    for persona, filas in grupo:
        desglose = calcular_desglose_mensual(filas)
        filas_html = "".join(
            f"<tr><td style='{_TD}'>{html.escape(d['mes'])}</td>"
            f"<td style='{_TD};text-align:right'>{d['pendientes']}</td></tr>"
            for d in desglose
        )
        titulo = (
            f"<p style='margin:12px 0 4px'><b>{html.escape(persona.nombre_completo)}</b> – código "
            f"{html.escape(persona.codigo)}</p>" if len(grupo) > 1 else ""
        )
        tablas_html.append(f"""{titulo}
  <table style="border-collapse:collapse;margin:4px 0 8px">
    <tr style="background:#f3f4f6"><th style='{_TD};text-align:left'>Mes</th><th style='{_TD}'>Pendientes</th></tr>
    {filas_html}
    <tr style="font-weight:bold"><td style='{_TD}'>Total</td><td style='{_TD};text-align:right'>{len(filas)}</td></tr>
  </table>""")
        lineas = "\n".join(f"  {d['mes']}: {d['pendientes']}" for d in desglose)
        encabezado = f"{persona.nombre_completo} – código {persona.codigo}\n" if len(grupo) > 1 else ""
        tablas_txt.append(f"{encabezado}{lineas}\n  Total: {len(filas)}")

    adjunto = "el archivo adjunto" if len(grupo) == 1 else "los archivos adjuntos (uno por código)"
    cuerpo_html = f"""\
<div style="font-family:Arial,sans-serif;font-size:14px;color:#222">
  <p>Buen día,</p>
  <p>Relacionamos los <b>{total}</b> envío(s) pendientes de entrega de <b>{html.escape(nombre)}</b>
     ({etiqueta_cod} {html.escape(codigos)}) con corte al {hoy}:</p>
  {"".join(tablas_html)}
  <p>En {adjunto} está el detalle por serial. Por favor revisen el estado de cada uno y
     respondan a este correo con la gestión realizada.</p>
  <p>Gracias,<br>Gestión Servilla</p>
</div>"""
    cuerpo_texto = (
        f"Buen día,\n\nRelacionamos los {total} envío(s) pendientes de entrega de {nombre} "
        f"({etiqueta_cod} {codigos}) con corte al {hoy}:\n\n" + "\n\n".join(tablas_txt)
        + f"\n\nEn {adjunto} está el detalle por serial. Por favor revisen el estado de cada uno y "
        "respondan a este correo con la gestión realizada.\n\nGracias,\nGestión Servilla\n"
    )
    return cuerpo_html, cuerpo_texto


def _agrupar_por_destinatarios(
    a_enviar: list[tuple[Personal, list[dict], list[str]]],
) -> list[tuple[list[str], list[tuple[Personal, list[dict]]]]]:
    """Un solo correo para los courier que tienen exactamente los mismos contactos
    (p.ej. Domina con varios códigos). Conserva el orden de aparición."""
    grupos: dict[frozenset[str], tuple[list[str], list[tuple[Personal, list[dict]]]]] = {}
    for persona, filas, destinatarios in a_enviar:
        clave = frozenset(d.lower() for d in destinatarios)
        if clave not in grupos:
            grupos[clave] = (destinatarios, [])
        grupos[clave][1].append((persona, filas))
    return list(grupos.values())


async def _plan(db: AsyncSession, tipo: str, dias_corte: int | None, codigos: list[str] | None):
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


async def preview(db: AsyncSession, tipo: str, dias_corte: int | None) -> dict:
    plan = await _plan(db, tipo, dias_corte, None)
    grupos = _agrupar_por_destinatarios([(p, f, d) for p, f, d, a in plan if a == "enviar"])
    return {
        "configurado": envio_configurado(),
        "remitente": settings.correo_envio_usuario,
        "correos": len(grupos),
        "filas": [
            {"cod_men": p.codigo, "nombre": p.nombre_completo, "pendientes": len(f),
             "destinatarios": d, "accion": a}
            for p, f, d, a in plan
        ],
    }


async def enviar(
    db: AsyncSession, tipo: str, dias_corte: int | None, codigos: list[str] | None, usuario_id: int | None,
    acceso: Acceso,
) -> dict:
    plan = await _plan(db, tipo, dias_corte, codigos)
    a_enviar = [(p, f, d) for p, f, d, a in plan if a == "enviar"]
    # Nombre y dirección solo de lo que se va a enviar, registrado en audit.accesos (S4)
    await completar_datos_personales(db, [fila for _, filas, _ in a_enviar for fila in filas], acceso)
    hoy = date.today().isoformat()

    grupos = _agrupar_por_destinatarios(a_enviar)
    correos: list[Correo] = []
    for destinatarios, grupo in grupos:
        cuerpo_html, cuerpo_texto = _cuerpo(grupo)
        correos.append(Correo(
            para=destinatarios,
            asunto=f"Pendientes de entrega – {_nombre_grupo([p for p, _ in grupo])} – {hoy}",
            html=cuerpo_html,
            texto=cuerpo_texto,
            adjuntos=[
                Adjunto(nombre_archivo_excel(p), construir_excel_courier(p.nombre_completo, f))
                for p, f in grupo
            ],
        ))

    resultados = await asyncio.to_thread(enviar_lote, correos) if correos else []

    errores = []
    for (destinatarios, grupo), error in zip(grupos, resultados):
        for persona, filas in grupo:
            db.add(EnvioPendientesCorreo(
                usuario_id=usuario_id, personal_id=persona.id, destinatarios=", ".join(destinatarios),
                pendientes=len(filas), estado="error" if error else "enviado", error=error,
            ))
            if error:
                errores.append({"cod_men": persona.codigo, "nombre": persona.nombre_completo, "error": error})
    await db.commit()

    return {
        "enviados": sum(1 for e in resultados if e is None),
        "couriers_enviados": sum(len(g) for (_, g), e in zip(grupos, resultados) if e is None),
        "omitidos_sin_contactos": sum(1 for *_, a in plan if a == "sin_contactos"),
        "omitidos_sin_pendientes": sum(1 for *_, a in plan if a == "sin_pendientes"),
        "errores": errores,
    }
