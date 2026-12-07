from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from datetime import date, timedelta

from dataclasses import dataclass

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.personal import Personal
from app.services import cifrado_s6, guias_consulta, pendientes_guias
from app.services.bases_web import PENDIENTES_DIAS_CORTE, fetch_pendientes_courier
from app.services.excel_utils import construir_excel

RECURSO = "pendientes_entrega"

_MESES_ES = [
    "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio",
    "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre",
]

COLUMNAS_EXCEL = [
    "serial", "orden", "cod_men", "planilla", "f_emi", "f_lleva", "no_entidad", "nombred",
    "dirdes1", "cod_sec", "ciudad1", "dpto1", "retorno", "ret_esc", "motivo",
]

COLUMNAS_EXCEL_MENSUAL = ["tipo_personal", "courier", *COLUMNAS_EXCEL]

TIPOS_PERSONAL = ("courier_externo", "mensajero")

_NOMBRE_INVALIDO_RE = re.compile(r"[^A-Za-z0-9_-]")


def dias_corte_tipo(tipo_personal: str, dias_corte: int | None = None) -> int:
    """Días de corte: el que se pida explícitamente o el del tipo de personal (courier 180, mensajero 60)."""
    return dias_corte if dias_corte is not None else PENDIENTES_DIAS_CORTE[tipo_personal]


def corte_f_emi(dias: int) -> str:
    """Fecha de corte en el formato de histo.f_emi ('YYYY.MM.DD')."""
    return (date.today() - timedelta(days=dias)).strftime("%Y.%m.%d")


@dataclass
class Acceso:
    """Quién pide los pendientes con nombre y dirección (Excel o correo), para audit.accesos (S4)."""
    usuario: dict
    ip: str | None
    equipo: str | None
    modo: str      # excel_courier | excel_mensual | envio_correo
    termino: str   # qué se pidió, sin datos personales (p. ej. "courier_externo 9971")


async def _quitar_cerradas_en_erp(db: AsyncSession, rows: list[dict]) -> list[dict]:
    """Quita los seriales que el ERP ya tiene entregados o devueltos (seriales_gestion, carga
    masiva): el legado los cierra después (histo a las 4:00, el SCO cuando lo digitan)."""
    seriales = list({str(r["serial"]).strip() for r in rows if r.get("serial")})
    if not seriales:
        return rows
    cerradas = set((await db.execute(text("""
        SELECT serial FROM seriales_gestion
         WHERE serial = ANY(:seriales)
           AND (lower(trim(tipo_gestion)) = 'entrega' OR lower(trim(tipo_gestion)) LIKE 'devoluci%')
    """), {"seriales": seriales})).scalars())
    return [r for r in rows if str(r["serial"]).strip() not in cerradas]


async def _fetch(db: AsyncSession, codigos: list[int], dias_corte: int) -> list[dict]:
    """Pendientes de esos códigos según PENDIENTES_FUENTE, sin lo que el ERP ya cerró. Desde
    operacion.guias vienen sin nombre ni dirección (ver `completar_datos_personales`)."""
    if not codigos:
        return []
    if settings.pendientes_fuente == "bases_web":
        rows = await fetch_pendientes_courier(codigos, dias_corte)
    else:
        rows = await pendientes_guias.pendientes(
            await db.connection(), codigos, date.today() - timedelta(days=dias_corte))
    return await _quitar_cerradas_en_erp(db, rows)


async def completar_datos_personales(db: AsyncSession, rows: list[dict], acceso: Acceso) -> None:
    """Pone nombre y dirección en las filas que van a un Excel o a un correo, y lo registra en
    audit.accesos en la misma transacción: si no se puede registrar, no se entrega nada.
    Desde operacion.guias descifra solo esas filas; sin llaves lanza cifrado_s6.SinLlaves."""
    c = await db.connection()
    if settings.pendientes_fuente != "bases_web" and rows:
        datos = await pendientes_guias.descifrar(c, cifrado_s6.cargar(), [r["serial"] for r in rows])
        for r in rows:
            r["nombred"], r["dirdes1"] = datos.get(r["serial"], (None, None))
    await guias_consulta.registrar_acceso(
        c, usuario=acceso.usuario, ip=acceso.ip, equipo=acceso.equipo, recurso=RECURSO,
        modo=acceso.modo, termino=acceso.termino[:100], seriales=[r["serial"] for r in rows],
    )
    await db.commit()


def _slug_archivo(nombre: str) -> str:
    normalizado = unicodedata.normalize("NFKD", nombre).encode("ascii", "ignore").decode("ascii")
    return _NOMBRE_INVALIDO_RE.sub("", normalizado.replace(" ", "_")) or "courier"


async def _get_personal_activo(db: AsyncSession, tipo_personal: str) -> list[Personal]:
    result = await db.execute(
        select(Personal)
        .where(Personal.tipo_personal == tipo_personal, Personal.activo == True)  # noqa: E712
        .order_by(Personal.nombre_completo)
    )
    return list(result.scalars().all())


async def _get_personal_activo_todos(db: AsyncSession) -> dict[str, list[Personal]]:
    result = await db.execute(
        select(Personal)
        .where(Personal.tipo_personal.in_(TIPOS_PERSONAL), Personal.activo == True)  # noqa: E712
        .order_by(Personal.nombre_completo)
    )
    por_tipo: dict[str, list[Personal]] = defaultdict(list)
    for persona in result.scalars().all():
        por_tipo[persona.tipo_personal].append(persona)
    return por_tipo


def _codigos_numericos(personas: list[Personal]) -> dict[int, Personal]:
    """Mapea codigo numérico -> Personal, descartando códigos no numéricos
    (ej. 'CE99'), igual que updateDashboard.py::cargar_courier_externo."""
    out: dict[int, Personal] = {}
    for p in personas:
        try:
            out[int(p.codigo)] = p
        except (TypeError, ValueError):
            continue
    return out


def _agrupar_por_cod_men(rows: list[dict]) -> dict[str, list[dict]]:
    """Agrupa filas de histo por cod_men y deduplica por serial dentro de cada
    grupo (igual a drop_duplicates('serial', keep='first') del script original)."""
    agrupado: dict[str, list[dict]] = defaultdict(list)
    vistos: dict[str, set] = defaultdict(set)
    for row in rows:
        cod_men = str(row["cod_men"])
        serial = row["serial"]
        if serial in vistos[cod_men]:
            continue
        vistos[cod_men].add(serial)
        agrupado[cod_men].append(row)
    return agrupado


def _anomes_valido(anomes: str) -> bool:
    return len(anomes) == 7 and anomes[4] == "."


def mes_label_desde_anomes(anomes: str) -> str | None:
    if not _anomes_valido(anomes):
        return None
    anio, mes = anomes.split(".")
    try:
        return f"{_MESES_ES[int(mes) - 1]} {anio}"
    except (ValueError, IndexError):
        return None


def calcular_desglose_mensual(rows: list[dict]) -> list[dict]:
    conteo: dict[str, int] = defaultdict(int)
    for row in rows:
        anomes = (row.get("f_emi") or "")[:7]  # 'YYYY.MM'
        if not _anomes_valido(anomes):
            continue
        conteo[anomes] += 1

    desglose = []
    for anomes in sorted(conteo):
        etiqueta = mes_label_desde_anomes(anomes)
        if etiqueta is None:
            continue
        desglose.append({"mes": etiqueta, "pendientes": conteo[anomes]})
    return desglose


def calcular_desglose_planillas(rows: list[dict]) -> list[dict]:
    conteo: dict[str, int] = defaultdict(int)
    for row in rows:
        planilla = row.get("planilla") or "(sin planilla)"
        conteo[planilla] += 1
    return [{"planilla": planilla, "pendientes": conteo[planilla]} for planilla in sorted(conteo)]


async def get_pendientes_agrupados(
    db: AsyncSession, tipo_personal: str, dias_corte: int | None = None,
) -> list[tuple[Personal, list[dict]]]:
    """(persona, filas de pendientes) de cada persona activa del tipo, en una sola consulta.
    Incluye a quienes no tienen pendientes (lista vacía)."""
    personas = await _get_personal_activo(db, tipo_personal)
    codigos_map = _codigos_numericos(personas)
    if not codigos_map:
        return []

    rows = await _fetch(db, list(codigos_map.keys()), dias_corte_tipo(tipo_personal, dias_corte))
    agrupado = _agrupar_por_cod_men(rows)
    return [(persona, agrupado.get(str(codigo), [])) for codigo, persona in codigos_map.items()]


async def get_pendientes_por_personal(
    db: AsyncSession, tipo_personal: str, dias_corte: int | None = None,
) -> list[dict]:
    resultado = []
    for persona, filas in await get_pendientes_agrupados(db, tipo_personal, dias_corte):
        if not filas:
            continue
        email = persona.email
        resultado.append({
            "cod_men": persona.codigo,
            "nombre": persona.nombre_completo,
            "email": email,
            "tiene_email": bool(email and "@" in email),
            "pendientes": len(filas),
            "desglose_mensual": calcular_desglose_mensual(filas),
        })
    resultado.sort(key=lambda r: r["nombre"])
    return resultado


async def _pendientes_todos(
    db: AsyncSession, dias_corte: int | None,
) -> tuple[dict[int, Personal], dict[str, list[dict]]]:
    """Pendientes de courier_externo + mensajero en una sola consulta, cada uno con el corte
    de su tipo: se trae con el corte más largo y se recorta por tipo (f_emi 'YYYY.MM.DD'
    compara bien como texto)."""
    por_tipo = await _get_personal_activo_todos(db)
    codigos_map: dict[int, Personal] = {}
    for tipo in TIPOS_PERSONAL:
        codigos_map.update(_codigos_numericos(por_tipo.get(tipo, [])))
    if not codigos_map:
        return {}, {}

    dias_max = max(dias_corte_tipo(t, dias_corte) for t in TIPOS_PERSONAL)
    rows = await _fetch(db, list(codigos_map.keys()), dias_max)
    agrupado = _agrupar_por_cod_men(rows)
    for codigo, persona in codigos_map.items():
        corte = corte_f_emi(dias_corte_tipo(persona.tipo_personal, dias_corte))
        clave = str(codigo)
        if clave in agrupado:
            agrupado[clave] = [f for f in agrupado[clave] if (f.get("f_emi") or "") >= corte]
    return codigos_map, agrupado


async def get_resumen_mensual(db: AsyncSession, dias_corte: int | None = None) -> list[dict]:
    """Total de pendientes por mes, combinando courier_externo + mensajero."""
    codigos_map, agrupado = await _pendientes_todos(db, dias_corte)
    if not codigos_map:
        return []

    conteo: dict[str, dict[str, int]] = defaultdict(lambda: {"courier_externo": 0, "mensajero": 0})
    filas_por_mes: dict[str, list[dict]] = defaultdict(list)
    for codigo, persona in codigos_map.items():
        for fila in agrupado.get(str(codigo), []):
            anomes = (fila.get("f_emi") or "")[:7]
            if not _anomes_valido(anomes):
                continue
            conteo[anomes][persona.tipo_personal] += 1
            filas_por_mes[anomes].append(fila)

    resultado = []
    for anomes in sorted(conteo):
        etiqueta = mes_label_desde_anomes(anomes)
        if etiqueta is None:
            continue
        c = conteo[anomes]
        resultado.append({
            "anomes": anomes,
            "mes": etiqueta,
            "courier_externo": c["courier_externo"],
            "mensajero": c["mensajero"],
            "total": c["courier_externo"] + c["mensajero"],
            "planillas": calcular_desglose_planillas(filas_por_mes[anomes]),
        })
    return resultado


async def get_pendientes_mes(db: AsyncSession, anomes: str, dias_corte: int | None = None) -> list[dict]:
    """Pendientes de un mes específico, combinando courier_externo + mensajero."""
    codigos_map, agrupado = await _pendientes_todos(db, dias_corte)
    if not codigos_map:
        return []

    resultado = []
    for codigo, persona in codigos_map.items():
        for fila in agrupado.get(str(codigo), []):
            if (fila.get("f_emi") or "")[:7] != anomes:
                continue
            enriquecida = dict(fila)
            enriquecida["tipo_personal"] = persona.tipo_personal
            enriquecida["courier"] = persona.nombre_completo
            resultado.append(enriquecida)

    resultado.sort(key=lambda r: (r["tipo_personal"], r["courier"], r.get("f_emi") or ""))
    return resultado


async def get_pendientes_courier_individual(
    db: AsyncSession, codigo: str, tipo_personal: str, dias_corte: int | None = None,
) -> tuple[Personal, list[dict]] | None:
    result = await db.execute(
        select(Personal).where(
            Personal.codigo == codigo,
            Personal.tipo_personal == tipo_personal,
            Personal.activo == True,  # noqa: E712
        )
    )
    persona = result.scalar_one_or_none()
    if persona is None:
        return None
    try:
        codigo_int = int(persona.codigo)
    except (TypeError, ValueError):
        return persona, []

    rows = await _fetch(db, [codigo_int], dias_corte_tipo(tipo_personal, dias_corte))
    agrupado = _agrupar_por_cod_men(rows)
    return persona, agrupado.get(str(codigo_int), [])


def nombre_archivo_excel(persona: Personal) -> str:
    return f"pendientes_{persona.codigo}_{_slug_archivo(persona.nombre_completo)}.xlsx"


def construir_excel_courier(nombre: str, filas: list[dict]) -> bytes:
    titulo = "Pendientes de entrega" + (f" - {nombre}" if nombre else "")
    widths = [16, 10, 10, 12, 12, 12, 26, 26, 30, 10, 16, 12, 10, 10, 20]
    return construir_excel(titulo, COLUMNAS_EXCEL, filas, widths)


def construir_excel_mensual(mes_label: str, filas: list[dict]) -> bytes:
    titulo = f"Pendientes de entrega - {mes_label}"
    widths = [16, 26, 16, 10, 10, 12, 12, 12, 26, 26, 30, 10, 16, 12, 10, 10, 20]
    return construir_excel(titulo, COLUMNAS_EXCEL_MENSUAL, filas, widths)
