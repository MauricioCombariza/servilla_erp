"""Planillas de ciudades: las del día y su envío por correo al courier.

Reemplaza /datos/guias/guias/planilla_ciudades.PRG (VFP, en un PC), que sacaba un archivo por planilla
en /u/planilla/AAAAMMDD. Mismas reglas:
- las planillas salen de planilla.his (legacy.planilla) por f_lleva, las que empiezan por 33 a 39;
- un archivo por planilla, `cccc_pppppp_(AAAAMMDD)`, con las mismas columnas (menos dos, ver abajo) y el encabezado en la
  primera fila;
- `lote` es la planilla y `f_ret` el día en que salió (así quedan en lote_apl al planillar), salvo que se
  pida otra `fecha_envio`.

Diferencias:
- se puede enviar con una fecha distinta a la de creación (`fecha_envio`): sale en el correo, en `f_ret` y
  en el nombre del archivo. No cambia nada en el SCO, y la lista del día sigue saliendo por f_lleva;
- las guías salen de operacion.guias por `planilla`, no de lote_apl: scripts/comparar_planillas_ciudades.py
  compara las dos. No se filtra por retorno, para que un reenvío tardío también salga completo;
- las que escribe el ERP salen de operacion.ciudad_envios (directo). Sus guías están completas desde el
  principio: el total es el de hoy, por si alguna pasó después a otra planilla;
- todos los courier reciben el mismo Excel: el formato Cadena (1017 a 1020) y el sector propio del 1006
  ya no se usan (usuario, 2026-12-29);
- el Excel no lleva identificación (identdes) ni teléfono (teled1): el usuario pidió no enviarlos
  (2026-12-29). Tampoco se descifran.

Nombre y dirección están cifrados (S6): solo se descifran para el Excel, y cada vez queda en
audit.accesos (S4) antes de entregarlo o enviarlo.
"""
from __future__ import annotations

import asyncio
import html
import io
from datetime import date, datetime

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.models.personal import Personal
from app.services import cifrado_s6, guias_consulta
from app.services.cifrado_s6 import Llaves
from app.services.correo_envio import Adjunto, Correo, CorreoNoConfigurado, enviar_lote, envio_configurado
from app.services.pendientes_entrega_service import Acceso
from app.services.pendientes_envio_service import _agrupar_por_destinatarios, contactos_por_personal

RECURSO = "planilla_ciudades"

# (columna del .PRG, ancho en el Excel)
COLUMNAS = [
    ("lote", 9), ("f_ret", 11), ("orden", 9), ("no_entidad", 24), ("n_servicio", 20), ("serial", 17),
    ("oficina", 12), ("nombred", 34), ("dirdes1", 40), ("barrd1", 20), ("ciudad1", 20),
    ("dpto1", 16), ("cod_sec", 11),
]


class SinPlanilla(Exception):
    """No es una planilla de ciudades."""


class PlanillaCiudad(BaseModel):
    planilla: str
    f_lleva: date
    cod_men: str
    courier: str | None            # None: ese código no está en personal
    ordenes: list[str]
    guias: int                     # las que ya están en operacion.guias
    guias_sco: int                 # el total que anotó el SCO al planillar
    destinatarios: list[str]
    enviada_en: datetime | None    # último envío que salió bien
    enviada_a: str | None
    enviada_con_fecha: date | None  # la que llevaba ese envío; None: la de creación


class PlanillasDelDia(BaseModel):
    configurado: bool
    planillas: list[PlanillaCiudad]


class ErrorEnvio(BaseModel):
    planilla: str
    error: str


class ResultadoEnvio(BaseModel):
    correos: int
    enviadas: list[str]
    errores: list[ErrorEnvio]


# En FoxPro, con SET EXACT OFF, `planilla <= "39"` incluye las 39xxxx: por eso va por los 2 primeros.
# n_servicio se lee por JSON para no fallar si planilla.his no trae esa columna.
_PLANILLAS = """
    SELECT upper(btrim(p.planilla)) AS planilla, p.f_lleva::date AS f_lleva,
           min(btrim(coalesce(p.cod_men, ''))) AS cod_men,
           array_agg(DISTINCT btrim(p.orden)) AS ordenes,
           coalesce(sum(p.q_tot), 0)::int AS guias_sco,
           jsonb_object_agg(btrim(p.orden), btrim(coalesce(to_jsonb(p)->>'n_servicio', ''))) AS servicios
      FROM legacy.planilla p
     WHERE NOT p._borrado AND btrim(p.orden) <> ''
       AND left(btrim(p.planilla), 2) BETWEEN '33' AND '39' AND {donde}
     GROUP BY 1, 2
    UNION ALL
    SELECT * FROM (
        SELECT e.planilla, (e.creado_en AT TIME ZONE 'America/Bogota')::date AS f_lleva, e.cod_men,
               coalesce(g.ordenes, '{{}}') AS ordenes, g.n AS guias_sco, '{{}}'::jsonb AS servicios
          FROM operacion.ciudad_envios e
          CROSS JOIN LATERAL (SELECT array_agg(DISTINCT btrim(orden)) AS ordenes, count(*)::int AS n
                                FROM operacion.guias WHERE upper(trim(planilla)) = e.planilla) g
         WHERE e.directo AND e.anulado_en IS NULL) p
     WHERE {donde}
"""
_DEL_DIA = text(_PLANILLAS.format(donde="p.f_lleva = :fecha") + " ORDER BY 1")
# La más reciente, si el número se hubiera repetido
_POR_NUMERO = text("SELECT DISTINCT ON (planilla) * FROM (" + _PLANILLAS.format(
    donde="upper(btrim(p.planilla)) = ANY(:planillas) AND p.f_lleva IS NOT NULL")
    + ") x ORDER BY planilla, f_lleva DESC")

_CONTEO = text("""
    SELECT upper(trim(planilla)) AS planilla, count(*) AS n
      FROM operacion.guias WHERE upper(trim(planilla)) = ANY(:p) GROUP BY 1
""")

_ENVIADAS = text("""
    SELECT DISTINCT ON (planilla) planilla, creado_en, destinatarios, fecha_envio
      FROM operacion.planilla_ciudad_correos
     WHERE planilla = ANY(:p) AND estado = 'enviado'
     ORDER BY planilla, creado_en DESC
""")


def _descifra(campo: str) -> str:
    return f"CASE WHEN llave_version = :version THEN pgp_sym_decrypt({campo}_c, :llave) END AS {campo}"


_GUIAS = text(f"""
    SELECT upper(trim(planilla)) AS planilla, serial, btrim(orden) AS orden, no_entidad, servicio, oficina,
           barrd1, ciudad1, dpto1, cod_sec, {', '.join(_descifra(c) for c in ('nombred', 'dirdes1'))}
      FROM operacion.guias
     WHERE upper(trim(planilla)) = ANY(:p)
     ORDER BY orden, cod_sec, serial
""")


def _codigo(cod: str | None) -> str:
    """'17' y '0017' son el mismo courier."""
    c = (cod or "").strip()
    return c.zfill(4) if c.isdigit() else c


async def _couriers(db: AsyncSession, codigos: set[str]) -> dict[str, Personal]:
    personas = (await db.execute(select(Personal).where(Personal.activo == True))).scalars().all()  # noqa: E712
    return {_codigo(p.codigo): p for p in personas if _codigo(p.codigo) in codigos}


async def _completar(db: AsyncSession, filas: list) -> list[tuple[PlanillaCiudad, Personal | None]]:
    c = await db.connection()
    nums = [f.planilla for f in filas]
    conteo = {f.planilla: f.n for f in await c.execute(_CONTEO, {"p": nums})}
    enviadas = {f.planilla: f for f in await c.execute(_ENVIADAS, {"p": nums})}
    personas = await _couriers(db, {_codigo(f.cod_men) for f in filas})
    contactos = await contactos_por_personal(db, [p.id for p in personas.values()])
    out = []
    for f in filas:
        persona = personas.get(_codigo(f.cod_men))
        env = enviadas.get(f.planilla)
        out.append((PlanillaCiudad(
            planilla=f.planilla, f_lleva=f.f_lleva, cod_men=_codigo(f.cod_men),
            courier=persona.nombre_completo if persona else None, ordenes=sorted(f.ordenes),
            guias=conteo.get(f.planilla, 0), guias_sco=f.guias_sco,
            destinatarios=[x.email for x in contactos.get(persona.id, [])] if persona else [],
            enviada_en=env.creado_en if env else None, enviada_a=env.destinatarios if env else None,
            enviada_con_fecha=env.fecha_envio if env else None,
        ), persona))
    return out


async def del_dia(db: AsyncSession, fecha: date) -> PlanillasDelDia:
    """Las planillas de ciudades que salieron ese día. No descifra nada."""
    filas = (await (await db.connection()).execute(_DEL_DIA, {"fecha": fecha})).all()
    return PlanillasDelDia(configurado=envio_configurado(),
                           planillas=[p for p, _ in await _completar(db, filas)])


async def _guias(
    c: AsyncConnection, llaves: Llaves, filas: list, fecha_envio: date | None,
) -> dict[str, list[dict]]:
    """{planilla: filas del Excel}, con los datos personales descifrados. No registra."""
    por = {f.planilla: f for f in filas}
    out: dict[str, list[dict]] = {p: [] for p in por}
    for g in await c.execute(_GUIAS, {"p": list(por), "version": llaves.version, "llave": llaves.cifrado}):
        p = por[g.planilla]
        d = dict(g._mapping)
        d.update(lote=p.planilla, f_ret=fecha_envio or p.f_lleva, n_servicio=p.servicios.get(g.orden) or g.servicio)
        out[p.planilla].append(d)
    return out


def nombre_archivo(p: PlanillaCiudad, fecha_envio: date | None = None) -> str:
    return f"{p.cod_men}_{p.planilla.zfill(6)}_({fecha_envio or p.f_lleva:%Y%m%d}).xlsx"


def construir_excel(filas: list[dict]) -> bytes:
    """Encabezado en la primera fila y sin título, como el .xls del .PRG: el courier lo puede importar."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Planilla"
    for col, (nombre, ancho) in enumerate(COLUMNAS, start=1):
        ws.cell(row=1, column=col, value=nombre).font = Font(bold=True)
        ws.column_dimensions[get_column_letter(col)].width = ancho
    for i, fila in enumerate(filas, start=2):
        for col, (nombre, _) in enumerate(COLUMNAS, start=1):
            v = fila.get(nombre)
            celda = ws.cell(row=i, column=col, value=v.strip() if isinstance(v, str) else v)
            if isinstance(v, str) and v.strip():
                celda.data_type = "s"   # una dirección que empiece por '=' no es una fórmula
    ws.freeze_panes = "A2"
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


async def _registrar(c: AsyncConnection, acceso: Acceso, guias: dict[str, list[dict]]) -> None:
    await guias_consulta.registrar_acceso(
        c, usuario=acceso.usuario, ip=acceso.ip, equipo=acceso.equipo, recurso=RECURSO, modo=acceso.modo,
        termino=acceso.termino[:100], seriales=[g["serial"] for filas in guias.values() for g in filas])


async def excel(
    db: AsyncSession, planilla: str, acceso: Acceso, fecha_envio: date | None = None,
) -> tuple[str, bytes]:
    c = await db.connection()
    filas = (await c.execute(_POR_NUMERO, {"planillas": [planilla.strip().upper()]})).all()
    if not filas:
        raise SinPlanilla
    p = (await _completar(db, filas))[0][0]
    guias = await _guias(c, cifrado_s6.cargar(), filas, fecha_envio)
    await _registrar(c, acceso, guias)
    await db.commit()
    return nombre_archivo(p, fecha_envio), construir_excel(guias[p.planilla])


_TD = "padding:4px 12px;border:1px solid #ddd"


def _correo(
    destinatarios: list[str], grupo: list[tuple[Personal, PlanillaCiudad]], guias: dict[str, list[dict]],
    fecha_envio: date | None,
) -> Correo:
    nombre = ", ".join(dict.fromkeys(persona.nombre_completo for persona, _ in grupo))
    ps = [p for _, p in grupo]
    total = sum(len(guias[p.planilla]) for p in ps)
    numeros = ", ".join(p.planilla for p in ps)
    varias = len(ps) > 1
    filas_html = "".join(
        f"<tr><td style='{_TD}'>{html.escape(p.planilla)}</td><td style='{_TD}'>{fecha_envio or p.f_lleva:%Y-%m-%d}</td>"
        f"<td style='{_TD};text-align:right'>{len(guias[p.planilla])}</td></tr>" for p in ps)
    adjunto = "los archivos adjuntos (uno por planilla)" if varias else "el archivo adjunto"
    return Correo(
        para=destinatarios,
        asunto=f"Planilla{'s' if varias else ''} {numeros} – {nombre}",
        html=f"""\
<div style="font-family:Arial,sans-serif;font-size:14px;color:#222">
  <p>Buen día,</p>
  <p>Relacionamos <b>{total}</b> envío(s) despachados a <b>{html.escape(nombre)}</b>:</p>
  <table style="border-collapse:collapse;margin:4px 0 8px">
    <tr style="background:#f3f4f6"><th style='{_TD};text-align:left'>Planilla</th><th style='{_TD}'>Fecha</th><th style='{_TD}'>Envíos</th></tr>
    {filas_html}
  </table>
  <p>El detalle está en {adjunto}. Si al recibir encuentran alguna diferencia, por favor respondan a este correo.</p>
  <p>Gracias,<br>Gestión Servilla</p>
</div>""",
        texto=(f"Buen día,\n\nRelacionamos {total} envío(s) despachados a {nombre}:\n\n"
               + "\n".join(f"  Planilla {p.planilla} ({fecha_envio or p.f_lleva:%Y-%m-%d}): {len(guias[p.planilla])}" for p in ps)
               + f"\n\nEl detalle está en {adjunto}. Si al recibir encuentran alguna diferencia, por favor "
               "respondan a este correo.\n\nGracias,\nGestión Servilla\n"),
        adjuntos=[Adjunto(nombre_archivo(p, fecha_envio), construir_excel(guias[p.planilla])) for p in ps],
    )


async def enviar(
    db: AsyncSession, planillas: list[str], reenviar: bool, acceso: Acceso, fecha_envio: date | None = None,
) -> ResultadoEnvio:
    """Un correo por courier (o por grupo de courier con los mismos contactos), con un Excel por planilla.
    Las que no se pueden enviar vuelven en `errores` y las demás salen. Sin `fecha_envio`, cada una lleva la
    de su creación."""
    if not envio_configurado():   # antes de descifrar nada
        raise CorreoNoConfigurado("El envío de correos no está configurado (CORREO_ENVIO_PASS).")
    pedidas = list(dict.fromkeys(p.strip().upper() for p in planillas if p.strip()))
    c = await db.connection()
    filas = (await c.execute(_POR_NUMERO, {"planillas": pedidas})).all()
    info = {p.planilla: (p, persona) for p, persona in await _completar(db, filas)}

    errores: list[ErrorEnvio] = []
    a_enviar: list[tuple[Personal, PlanillaCiudad, list[str]]] = []
    for num in pedidas:
        p, persona = info.get(num, (None, None))
        if p is None:
            motivo = "No es una planilla de ciudades"
        elif persona is None:
            motivo = f"El courier {p.cod_men} no está activo en Personal"
        elif not p.destinatarios:
            motivo = "El courier no tiene contactos de seguimiento"
        elif p.guias == 0:
            motivo = "Sus guías todavía no llegan del SCO"
        elif p.enviada_en is not None and not reenviar:
            motivo = "Ya se había enviado"
        else:
            a_enviar.append((persona, p, p.destinatarios))
            continue
        errores.append(ErrorEnvio(planilla=num, error=motivo))
    if not a_enviar:
        return ResultadoEnvio(correos=0, enviadas=[], errores=errores)

    elegidas = {p.planilla for _, p, _ in a_enviar}
    guias = await _guias(c, cifrado_s6.cargar(), [f for f in filas if f.planilla in elegidas], fecha_envio)
    await _registrar(c, acceso, guias)
    await db.commit()

    grupos = _agrupar_por_destinatarios(a_enviar)
    resultados = await asyncio.to_thread(enviar_lote, [_correo(d, g, guias, fecha_envio) for d, g in grupos])

    enviadas: list[str] = []
    for (destinatarios, grupo), error in zip(grupos, resultados):
        for persona, p in grupo:
            await db.execute(text("""
                INSERT INTO operacion.planilla_ciudad_correos
                       (planilla, personal_id, destinatarios, guias, estado, error, usuario_id, fecha_envio)
                VALUES (:p, :per, :d, :n, :e, :err, :u, :f)
            """), {"p": p.planilla, "per": persona.id, "d": ", ".join(destinatarios),
                   "n": len(guias[p.planilla]), "e": "error" if error else "enviado", "err": error,
                   "u": acceso.usuario.get("id"), "f": fecha_envio or p.f_lleva})
            if error:
                errores.append(ErrorEnvio(planilla=p.planilla, error=error))
            else:
                enviadas.append(p.planilla)
    await db.commit()
    return ResultadoEnvio(correos=sum(e is None for e in resultados), enviadas=enviadas, errores=errores)
