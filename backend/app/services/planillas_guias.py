"""Ciudades de una planilla sobre operacion.guias (paso 7 de la Ola 1, consumidor 3 de 8).

Reemplaza `bases_web._fetch_ciudades_sync` (MariaDB del servidor WEB, hallazgo S1) con la misma regla:
las guías cuya `planilla` o cuyo `lot_esc` es la planilla pedida, con su `ciudad1` (vacía = NULL).
En MySQL el `=` no distingue mayúsculas ni espacios al final; aquí va con upper(trim(...)), y la
migración 071 deja índices sobre esas mismas expresiones.

`ciudad1` no está cifrada (S6 solo cifra nombre, identificación, direcciones y teléfono), así que
esta consulta no descifra nada ni se registra en audit.accesos.
"""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.schemas.gestiones import PlanillaSco
from app.services import gestion_guias, ordenes_service
from app.services.planilla_estadisticas import _clasificar


async def ciudades(conn: AsyncConnection, planilla: str) -> list[tuple[str, str | None]]:
    """[(serial, ciudad1), ...] de las guías de esa planilla, como las devuelve bases_web."""
    p = (planilla or "").strip().upper()
    if not p:
        return []
    filas = await conn.execute(text("""
        SELECT serial, NULLIF(trim(ciudad1), '') AS ciudad
          FROM operacion.guias
         WHERE upper(trim(planilla)) = :p
            OR upper(trim(lot_esc)) = :p
    """), {"p": p})
    return [(f.serial, f.ciudad) for f in filas if f.serial]


_SQL_SCO = text("""
    SELECT upper(btrim(coalesce(g.planilla, ''))) AS planilla, upper(btrim(coalesce(g.lot_esc, ''))) AS lot_esc,
           btrim(coalesce(g.no_entidad, '')) AS no_entidad, g.cod_men, g.f_emi, g.f_esc,
           btrim(coalesce(g.retorno, '')) AS retorno, btrim(coalesce(g.ret_esc, '')) AS ret_esc,
           upper(btrim(coalesce(g.datos_cliente->>'courrier', ''))) AS courrier,
           upper(btrim(sg.planilla)) AS en_erp, sg.estado, sg.editado_manualmente
      FROM operacion.guias g
      LEFT JOIN seriales_gestion sg ON sg.serial = g.serial
     WHERE upper(trim(g.planilla)) = :p
        OR upper(trim(g.lot_esc)) = :p
""")
_SQL_DATO_SCO = text("SELECT max(ultima_buena) FROM legacy._archivos WHERE tabla ~ '^guia[0-9]{4}$'")


async def resumen_sco(db: AsyncSession, planilla: str) -> PlanillaSco:
    """Guías de la planilla en operacion.guias y, de cada una, si ya está en seriales_gestion o
    por qué no, con las mismas reglas de la carga (gestion_guias + ordenes_service)."""
    p = (planilla or "").strip().upper()
    n = dict.fromkeys(("entrega", "devolucion", "pendiente", "en_gestion", "otra_planilla", "sin_cliente",
                       "courier_excluido", "fuera_de_fecha", "en_espera"), 0)
    sin_mapear: set[str] = set()
    filas = (await db.execute(_SQL_SCO, {"p": p})).all() if p else []
    if filas:
        clientes = (await ordenes_service._cargar_maestros(db))[0]
        courier_externo = await gestion_guias.cargar_courier_externo(db)
        corte = date.today() - timedelta(days=gestion_guias.DIAS_VENTANA)

        for f in filas:
            n[_clasificar(f.retorno, f.ret_esc)] += 1
            if f.en_erp is not None:
                # La carga guarda la planilla-lleva si es courier externo y el lote de escáner si no
                try:
                    externo = int(f.cod_men or 0) in courier_externo
                except ValueError:
                    externo = False
                protegida = f.estado != "pendiente" or f.editado_manualmente
                if f.en_erp == p:
                    n["en_gestion"] += 1
                elif (f.planilla if externo else f.lot_esc) == p and not protegida:
                    n["en_espera"] += 1
                else:
                    n["otra_planilla"] += 1
            elif f.courrier in ordenes_service._COURIERS_EXCLUIDOS:
                n["courier_excluido"] += 1
            elif f.no_entidad.lower() not in clientes:
                n["sin_cliente"] += 1
                sin_mapear.add(f.no_entidad or "(vacío)")
            elif (max((d for d in (f.f_emi, f.f_esc) if d), default=date.min) < corte
                  or (f.f_esc or f.f_emi) < ordenes_service.DATE_CORTE):
                n["fuera_de_fecha"] += 1
            else:
                n["en_espera"] += 1

    return PlanillaSco(
        planilla=p, guias=len(filas), entregas=n.pop("entrega"), devoluciones=n.pop("devolucion"),
        pendientes=n.pop("pendiente"), clientes_sin_mapear=sorted(sin_mapear),
        dato_sco=await db.scalar(_SQL_DATO_SCO), **n,
    )
