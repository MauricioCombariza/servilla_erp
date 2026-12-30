"""El único sitio donde el ERP cambia el estado de una guía ya creada (corte del SCO, fase 3).

Cajonera, planillas y escaneo llaman a `cambiar`: bloquea las guías, comprueba que sigan en el estado esperado,
las escribe y deja en operacion.movimientos_guia lo que tenían y lo que quedó. Las que alguien movió antes se
omiten y se devuelven, como hacía plan_erp.prg. `deshacer` devuelve un grupo completo o algunas de sus guías.

Según ESCRITURA_DIRECTA:
- "no": no escribe; el maestro es el SCO.
- "piloto": solo guías con origen 'erp'. Las del SCO siguen por el puente.
- "si": todas. Una guía 'sco' pasa a 'erp' con el primer cambio, y desde ahí el ETL no la toca.

El commit es de quien llama. Después del commit se llama gestion_guias.despues_de_escribir(seriales), para que
/planillas y la liquidación queden al día. No lee ni escribe datos personales.
"""
from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.config import settings

Conexion = AsyncConnection | AsyncSession

# Lo que se puede cambiar, con su tipo en Postgres. Los nombres van al SQL: nunca salen de lo que llega de afuera.
CAMPOS = {
    "retorno": "text", "cod_mot": "text", "motivo": "text", "f_ret": "date", "lote": "text", "usua_ret": "text",
    "ret_esc": "text", "cod_esc": "text", "mot_esc": "text", "f_esc": "date", "lot_esc": "text", "imagen": "text",
    "cod_sec": "text", "ruta": "text", "oficina": "text", "planilla": "text", "cod_men": "text", "f_lleva": "date",
}


class EscrituraApagada(RuntimeError):
    """ESCRITURA_DIRECTA=no: el maestro sigue siendo el SCO."""


@dataclass(frozen=True)
class Resultado:
    grupo: int
    aplicadas: list[str]
    omitidas: list[str]  # no existen, ya no estaban en el estado esperado o son del SCO durante el piloto


def origenes() -> list[str]:
    """De qué guías puede escribir hoy el ERP. Lanza EscrituraApagada si de ninguna."""
    if settings.escritura_directa == "no":
        raise EscrituraApagada("El ERP todavía no escribe las guías: se hace en el SCO")
    return ["erp"] if settings.escritura_directa == "piloto" else ["erp", "sco"]


def _estado(alias: str, campos: Collection[str]) -> str:
    return "jsonb_build_object(" + ", ".join(f"'{x}', {alias}.{x}" for x in campos) + ")"


def _unicos(seriales: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(s for x in seriales if (s := x.strip())))


async def _grupo(c: Conexion) -> int:
    return await c.scalar(text("SELECT nextval('operacion.movimientos_grupo_seq')"))


async def cambiar(c: Conexion, seriales: Sequence[str], valores: Mapping[str, str | date | None], *, tipo: str,
                  espera: Mapping[str, Collection[str]], usuario_id: int | None, planilla: str | None = None,
                  lote: str | None = None, imagenes: Mapping[str, str] | None = None,
                  grupo: int | None = None) -> Resultado:
    """Pone `valores` en las guías que estén en `espera` (campo → valores permitidos, sin espacios; '' = vacío).
    `imagenes` (serial → imagen) es lo único que cambia de una guía a otra. `grupo`: se suma a uno ya empezado,
    para que se deshagan juntos."""
    if not valores or not (valores.keys() | espera.keys()) <= CAMPOS.keys():
        raise ValueError(f"campos no válidos: {sorted((valores.keys() | espera.keys()) - CAMPOS.keys())}")
    permitidos, seriales = origenes(), _unicos(seriales)
    campos = [*valores, *(["imagen"] if imagenes is not None else [])]
    imagen = une = ""
    if imagenes is not None:
        imagen = ", imagen = coalesce(nullif(i.imagen, ''), g.imagen)"
        une = "LEFT JOIN unnest(CAST(:i_s AS text[]), CAST(:i_i AS text[])) AS i(serial, imagen) ON i.serial = a.serial"
    grupo = grupo or await _grupo(c)
    # La condición se vuelve a mirar al obtener el bloqueo: si otra persona la movió mientras tanto, no entra.
    # ORDER BY: dos planillas a la vez bloquean en el mismo orden y no se traban entre sí.
    condicion = "".join(f" AND btrim(coalesce(g.{x}::text, '')) = ANY(CAST(:e_{x} AS text[]))" for x in espera)
    aplicadas = set(await c.scalars(text(f"""
        WITH a AS MATERIALIZED (
            SELECT g.id, g.serial, {_estado('g', campos)} AS antes FROM operacion.guias g
             WHERE g.serial = ANY(CAST(:s AS text[])) AND g.origen = ANY(CAST(:o AS text[])){condicion}
             ORDER BY g.id FOR UPDATE),
        u AS (
            UPDATE operacion.guias g SET {', '.join(f'{x} = CAST(:v_{x} AS {CAMPOS[x]})' for x in valores)}{imagen},
                   origen = 'erp', actualizado = now()
              FROM a {une} WHERE g.id = a.id RETURNING g.serial, a.antes, {_estado('g', campos)} AS despues)
        INSERT INTO operacion.movimientos_guia (serial, tipo, antes, despues, planilla, lote, usuario_id, grupo)
        SELECT serial, :tipo, antes, despues, :planilla, :lote, :u, :g FROM u RETURNING serial
    """), {"s": seriales, "o": permitidos, "tipo": tipo, "planilla": planilla, "lote": lote, "u": usuario_id,
           "g": grupo, **{f"e_{x}": sorted(v) for x, v in espera.items()},
           **{f"v_{x}": v for x, v in valores.items()},
           **({"i_s": list(imagenes), "i_i": list(imagenes.values())} if imagenes is not None else {})}))
    return Resultado(grupo, [s for s in seriales if s in aplicadas], [s for s in seriales if s not in aplicadas])


async def deshacer(c: Conexion, grupo: int, *, usuario_id: int | None,
                   seriales: Sequence[str] | None = None) -> Resultado:
    """Devuelve las guías del grupo (o solo `seriales`) a como estaban. Las que cambiaron después se omiten."""
    permitidos = origenes()
    pedidas = _unicos(seriales) if seriales is not None else list(await c.scalars(text("""
        SELECT serial FROM operacion.movimientos_guia
         WHERE grupo = :g AND tipo <> 'deshacer' AND deshecho_en IS NULL ORDER BY id"""), {"g": grupo}))
    nuevo = await _grupo(c)
    vuelve = ", ".join(f"{x} = CASE WHEN a.antes ? '{x}' THEN (a.antes->>'{x}')::{t} ELSE g.{x} END"
                       for x, t in CAMPOS.items())
    aplicadas = set(await c.scalars(text(f"""
        WITH a AS MATERIALIZED (
            SELECT g.id, m.id AS mov, m.antes, m.despues, m.planilla, m.lote
              FROM operacion.guias g JOIN operacion.movimientos_guia m ON m.serial = g.serial
             WHERE m.grupo = :g AND m.tipo <> 'deshacer' AND m.deshecho_en IS NULL
               AND m.serial = ANY(CAST(:s AS text[])) AND g.origen = ANY(CAST(:o AS text[]))
               AND {_estado('g', CAMPOS)} @> m.despues
             ORDER BY g.id FOR UPDATE OF g, m),
        u AS (UPDATE operacion.guias g SET {vuelve}, origen = 'erp', actualizado = now()
                FROM a WHERE g.id = a.id RETURNING g.serial, a.mov, a.antes, a.despues, a.planilla, a.lote),
        d AS (UPDATE operacion.movimientos_guia m SET deshecho_en = now(), deshecho_por_grupo = :n
                FROM u WHERE m.id = u.mov)
        INSERT INTO operacion.movimientos_guia (serial, tipo, antes, despues, planilla, lote, usuario_id, grupo)
        SELECT serial, 'deshacer', despues, antes, planilla, lote, :u, :n FROM u RETURNING serial
    """), {"g": grupo, "n": nuevo, "s": pedidas, "o": permitidos, "u": usuario_id}))
    return Resultado(nuevo, [s for s in pedidas if s in aplicadas], [s for s in pedidas if s not in aplicadas])
