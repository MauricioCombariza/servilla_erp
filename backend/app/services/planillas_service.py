from __future__ import annotations

import logging
from datetime import date

from sqlalchemy import ARRAY, Numeric, String, bindparam, delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.gestiones import SerialGestion
from app.models.planillas_revisadas import PlanillaRevisada
from app.services.excel_utils import construir_excel_multi
from app.schemas.gestiones import (
    BloquearRangoRequest,
    BloquearRangoResult,
    BulkPatchRequest,
    BulkPatchResult,
    CambiarMensajeroRequest,
    CiudadGrupo,
    MarcarRevisadaResult,
    PlanillaActionResult,
    PlanillaResumen,
    PrecioCiudadesRequest,
    PrecioCiudadesResult,
    PrecioCourierRequest,
    PrecioCourierResult,
    RecalcularRequest,
    RecalcularResult,
)

logger = logging.getLogger(__name__)


async def _seriales_filtrados(
    db: AsyncSession,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
    cod_men: str | None = None,
    planilla: str | None = None,
    mensajero_id: int | None = None,
) -> list[SerialGestion]:
    """Trae los seriales a resumir por planilla.

    Una planilla puede tener seriales con f_esc fuera del rango usado para
    descubrirla: reintentos/devoluciones en otra fecha, o — el caso reportado en
    planilla 401218 — seriales que quedaron liquidados en un mes distinto al de
    los que siguen pendientes de la misma planilla física, porque el dashboard.csv
    completa la columna planilla progresivamente. Filtrar por f_esc fila a fila
    subcontaba esas planillas (mismo bug ya corregido en pagos_ciudades.py,
    commit f6de2a8). Por eso, si hay filtro de fecha, primero se descubren las
    planillas con actividad en el rango y luego se traen TODOS sus seriales sin
    acotar por fecha. Si se pide una planilla exacta, se ignora la fecha: se
    quiere el total real de esa planilla, no una porción.
    """
    if planilla:
        q = select(SerialGestion).where(SerialGestion.planilla == planilla)
        if cod_men:
            q = q.where(SerialGestion.cod_men == cod_men)
        if mensajero_id is not None:
            q = q.where(SerialGestion.mensajero_id == mensajero_id)
        seriales = list((await db.execute(q)).scalars().all())
    else:
        dq = select(SerialGestion.planilla).distinct()
        if fecha_desde:
            dq = dq.where(SerialGestion.f_esc >= fecha_desde)
        if fecha_hasta:
            dq = dq.where(SerialGestion.f_esc <= fecha_hasta)
        if cod_men:
            dq = dq.where(SerialGestion.cod_men == cod_men)
        if mensajero_id is not None:
            dq = dq.where(SerialGestion.mensajero_id == mensajero_id)

        if fecha_desde or fecha_hasta:
            planillas_en_rango = (await db.execute(dq)).scalars().all()
            if not planillas_en_rango:
                return []
            q = select(SerialGestion).where(SerialGestion.planilla.in_(planillas_en_rango))
        else:
            q = select(SerialGestion)
        if cod_men:
            q = q.where(SerialGestion.cod_men == cod_men)
        if mensajero_id is not None:
            q = q.where(SerialGestion.mensajero_id == mensajero_id)
        seriales = list((await db.execute(q)).scalars().all())
    return seriales


async def resumen_planillas(
    db: AsyncSession,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
    cod_men: str | None = None,
    planilla: str | None = None,
    mensajero_id: int | None = None,
) -> list[PlanillaResumen]:
    seriales = await _seriales_filtrados(db, fecha_desde, fecha_hasta, cod_men, planilla, mensajero_id)
    return await _agrupar_resumen(db, seriales)


async def _agrupar_resumen(db: AsyncSession, seriales: list[SerialGestion]) -> list[PlanillaResumen]:
    if not seriales:
        return []

    # Cargar planillas revisadas para lookup O(1)
    revisadas_rows = (await db.execute(select(PlanillaRevisada.lot_esc))).scalars().all()
    revisadas: set[str] = set(revisadas_rows)

    # Agrupar por (planilla, mensajero_id): mensajero_id es el FK autoritativo hacia
    # personal. cod_men es un texto denormalizado que puede quedar desincronizado
    # (ver bug histórico corregido en reportes.py/liquidaciones.py) y agrupar por él
    # puede partir los seriales de un mismo mensajero en grupos distintos. Los
    # seriales sin mensajero asignado se agrupan por su cod_men crudo para no
    # perderlos ni fusionarlos incorrectamente entre sí.
    groups: dict[tuple[str, int | str], list[SerialGestion]] = {}
    for sg in seriales:
        key = (sg.planilla, sg.mensajero_id if sg.mensajero_id is not None else f"__sin_id__{sg.cod_men}")
        groups.setdefault(key, []).append(sg)

    result: list[PlanillaResumen] = []
    for (plan, _group_key), items in groups.items():
        total = len(items)
        entregas = sum(1 for s in items if s.tipo_gestion == "Entrega")
        devoluciones = sum(1 for s in items if s.tipo_gestion == "Devolucion")
        total_cli = sum(float(s.precio_cliente) for s in items)
        total_men = sum(float(s.precio_mensajero) for s in items)
        avg_men = total_men / total if total else 0.0
        avg_cli = total_cli / total if total else 0.0

        estados: dict[str, int] = {}
        for s in items:
            estados[s.estado] = estados.get(s.estado, 0) + 1

        con_precio_cero = sum(1 for s in items if float(s.precio_mensajero) == 0)
        bloqueada = all(s.editado_manualmente for s in items)
        fecha_esc = min((s.f_esc for s in items), default=None)

        first = items[0]
        mensajero_nombre = first.mensajero.nombre_completo if first.mensajero else None
        mensajero_tipo = first.mensajero.tipo_personal if first.mensajero else None
        precio_local_men = float(first.mensajero.precio_local) if first.mensajero and first.mensajero.precio_local else None
        precio_nac_men = float(first.mensajero.precio_nacional) if first.mensajero and first.mensajero.precio_nacional else None
        # Preferir el código autoritativo de personal sobre el cod_men denormalizado
        cmn = first.mensajero.codigo if first.mensajero else first.cod_men

        result.append(
            PlanillaResumen(
                planilla=plan,
                cod_men=cmn,
                mensajero_nombre=mensajero_nombre,
                mensajero_id=first.mensajero_id,
                tipo_personal=mensajero_tipo,
                fecha_escaner=fecha_esc,
                entregas=entregas,
                devoluciones=devoluciones,
                total_seriales=total,
                total_cliente=round(total_cli, 2),
                total_mensajero=round(total_men, 2),
                precio_promedio_mensajero=round(avg_men, 2),
                precio_promedio_cliente=round(avg_cli, 2),
                estados=estados,
                bloqueada=bloqueada,
                con_precio_cero=con_precio_cero,
                revisada=(plan in revisadas),
                precio_local_mensajero=precio_local_men,
                precio_nacional_mensajero=precio_nac_men,
            )
        )

    result.sort(key=lambda r: r.fecha_escaner or date.min, reverse=True)
    return result


COLUMNAS_EXCEL_PLANILLAS = [
    "Planilla", "Mensajero", "Nombre", "Tipo", "Fecha", "Entregas", "Devoluciones",
    "Total seriales", "Valor mensajero", "Valor cliente", "$/Envío", "Sin precio",
    "Bloqueada", "Revisada",
]
COLUMNAS_EXCEL_SERIALES = [
    "Serial", "Planilla", "Mensajero", "Nombre mensajero", "Cliente", "Orden",
    "F. emisión", "F. escaneo", "Tipo gestión", "Tipo envío", "Ámbito", "Ciudad",
    "Estado", "Precio mensajero", "Precio cliente", "Bloqueado", "Observaciones",
]
_FORMATOS_EXCEL = {
    c: "#,##0" for c in ("Valor mensajero", "Valor cliente", "$/Envío", "Precio mensajero", "Precio cliente")
}


async def excel_planillas(
    db: AsyncSession,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
    cod_men: str | None = None,
    planilla: str | None = None,
    mensajero_id: int | None = None,
) -> bytes | None:
    """Excel con el mismo resultado que /planillas/resumen: hoja de planillas + hoja de seriales.

    None si el filtro no trae seriales.
    """
    seriales = await _seriales_filtrados(db, fecha_desde, fecha_hasta, cod_men, planilla, mensajero_id)
    if not seriales:
        return None
    resumen = await _agrupar_resumen(db, seriales)

    filas_planillas = [
        {
            "Planilla": p.planilla,
            "Mensajero": p.cod_men,
            "Nombre": p.mensajero_nombre or "",
            "Tipo": p.tipo_personal or "",
            "Fecha": p.fecha_escaner,
            "Entregas": p.entregas,
            "Devoluciones": p.devoluciones,
            "Total seriales": p.total_seriales,
            "Valor mensajero": p.total_mensajero,
            "Valor cliente": p.total_cliente,
            "$/Envío": p.precio_promedio_mensajero,
            "Sin precio": p.con_precio_cero,
            "Bloqueada": "Sí" if p.bloqueada else "No",
            "Revisada": "Sí" if p.revisada else "No",
        }
        for p in resumen
    ]
    filas_planillas.append({
        "Planilla": "TOTAL",
        "Entregas": sum(p.entregas for p in resumen),
        "Devoluciones": sum(p.devoluciones for p in resumen),
        "Total seriales": sum(p.total_seriales for p in resumen),
        "Valor mensajero": round(sum(p.total_mensajero for p in resumen), 2),
        "Valor cliente": round(sum(p.total_cliente for p in resumen), 2),
        "Sin precio": sum(p.con_precio_cero for p in resumen),
    })

    filas_seriales = [
        {
            "Serial": s.serial,
            "Planilla": s.planilla,
            "Mensajero": s.mensajero.codigo if s.mensajero else s.cod_men,
            "Nombre mensajero": s.mensajero.nombre_completo if s.mensajero else "",
            "Cliente": s.cliente.nombre_empresa if s.cliente else "",
            "Orden": s.orden,
            "F. emisión": s.f_emi,
            "F. escaneo": s.f_esc,
            "Tipo gestión": s.tipo_gestion,
            "Tipo envío": s.tipo_envio,
            "Ámbito": s.ambito,
            "Ciudad": s.ciudad,
            "Estado": s.estado,
            "Precio mensajero": float(s.precio_mensajero),
            "Precio cliente": float(s.precio_cliente),
            "Bloqueado": "Sí" if s.editado_manualmente else "No",
            "Observaciones": s.observaciones,
        }
        for s in sorted(seriales, key=lambda s: (s.planilla, s.f_esc, s.serial))
    ]

    if planilla:
        filtro = f"planilla {planilla}"
    else:
        filtro = f"{fecha_desde or '…'} a {fecha_hasta or '…'}"
    if cod_men:
        filtro += f" · mensajero {cod_men}"

    return construir_excel_multi(
        [
            ("Planillas", f"Planillas {filtro}", COLUMNAS_EXCEL_PLANILLAS, filas_planillas,
             [12, 10, 30, 16, 12, 10, 12, 13, 15, 15, 10, 10, 10, 10]),
            ("Seriales", f"Seriales {filtro}", COLUMNAS_EXCEL_SERIALES, filas_seriales,
             [16, 12, 10, 30, 28, 12, 12, 12, 12, 10, 10, 20, 12, 15, 15, 10, 30]),
        ],
        formatos=_FORMATOS_EXCEL,
    )


async def cambiar_mensajero_planilla(
    planilla: str,
    req: CambiarMensajeroRequest,
    db: AsyncSession,
) -> PlanillaActionResult:
    # Solo se reasignan los pendientes. Una planilla puede contener seriales ya
    # liquidados a otro mensajero: el dashboard.csv les pone la planilla de su
    # último despacho (_PLANILLA_FIX_UPDATE), pero su gestión anterior ya se pagó
    # a quien la hizo. Cambiarles el mensajero los dejaba apuntando a alguien
    # distinto del dueño de su liquidación (caso planilla 401350). El bloqueo sí
    # se aplica a toda la planilla: _COND_PLANILLA_LIQUIDABLE exige que ningún
    # serial de la planilla quede sin bloquear.
    result = await db.execute(
        text("""
            UPDATE seriales_gestion
            SET cod_men      = CASE WHEN estado = 'pendiente' THEN :cod_men ELSE cod_men END,
                mensajero_id = CASE WHEN estado = 'pendiente' THEN :men_id  ELSE mensajero_id END,
                editado_manualmente = TRUE
            WHERE planilla = :planilla
        """),
        {"cod_men": req.cod_men, "men_id": req.mensajero_id, "planilla": planilla},
    )
    await db.commit()
    return PlanillaActionResult(planilla=planilla, seriales_actualizados=result.rowcount)


async def cambiar_precio_planilla(
    planilla: str,
    precio_mensajero: float,
    db: AsyncSession,
) -> PlanillaActionResult:
    result = await db.execute(
        text("""
            UPDATE seriales_gestion
            SET precio_mensajero = :precio,
                editado_manualmente = TRUE
            WHERE planilla = :planilla
        """),
        {"precio": precio_mensajero, "planilla": planilla},
    )
    await db.commit()
    return PlanillaActionResult(planilla=planilla, seriales_actualizados=result.rowcount)


async def bloquear_planilla(planilla: str, db: AsyncSession) -> PlanillaActionResult:
    result = await db.execute(
        text("UPDATE seriales_gestion SET editado_manualmente = TRUE WHERE planilla = :p"),
        {"p": planilla},
    )
    await db.commit()
    return PlanillaActionResult(planilla=planilla, seriales_actualizados=result.rowcount)


async def desbloquear_planilla(planilla: str, db: AsyncSession) -> PlanillaActionResult:
    result = await db.execute(
        text("UPDATE seriales_gestion SET editado_manualmente = FALSE WHERE planilla = :p"),
        {"p": planilla},
    )
    await db.commit()
    return PlanillaActionResult(planilla=planilla, seriales_actualizados=result.rowcount)


async def recalcular_precios(req: RecalcularRequest, db: AsyncSession) -> RecalcularResult:
    # Filtros opcionales del WHERE sobre seriales_gestion
    filtros = ["sg.editado_manualmente = FALSE"]
    params: dict = {}

    if req.solo_precio_cero:
        filtros.append("sg.precio_mensajero = 0")
    if req.fecha_desde:
        filtros.append("sg.f_esc >= :fecha_desde")
        params["fecha_desde"] = req.fecha_desde
    if req.fecha_hasta:
        filtros.append("sg.f_esc <= :fecha_hasta")
        params["fecha_hasta"] = req.fecha_hasta
    if req.cliente_id:
        filtros.append("sg.cliente_id = :cliente_id")
        params["cliente_id"] = req.cliente_id
    if req.cod_men:
        # Resolver contra personal.codigo en vez de comparar sg.cod_men directo:
        # ese campo es texto denormalizado que puede estar desincronizado del
        # mensajero_id real (ver bug histórico en reportes.py/liquidaciones.py).
        filtros.append("sg.mensajero_id = (SELECT id FROM personal WHERE codigo = :cod_men)")
        params["cod_men"] = req.cod_men

    where_clause = " AND ".join(filtros)

    # CTE que selecciona, por cada serial candidato, el precio vigente más reciente
    # según (cliente_id, tipo_envio, ambito, f_esc). DISTINCT ON garantiza una fila
    # por serial tomando el precio con vigencia_desde más alta.
    # Regla de precio: entrega y devolución tienen el mismo precio (precio_entrega).
    # Excepción: editado_manualmente=TRUE indica precio especial (ej. motivo 21 = $0)
    # que no debe ser sobreescrito.
    update_sql = text(f"""
        WITH candidatos AS (
            SELECT sg.id,
                   sg.tipo_gestion,
                   sg.precio_cliente,
                   sg.editado_manualmente,
                   sg.cliente_id,
                   sg.tipo_envio,
                   sg.ambito,
                   sg.f_esc,
                   sg.mensajero_id
            FROM seriales_gestion sg
            WHERE {where_clause}
              AND sg.editado_manualmente = FALSE
        ),
        precio_vigente AS (
            SELECT DISTINCT ON (c.id)
                   c.id                          AS serial_id,
                   c.tipo_gestion,
                   c.precio_cliente              AS precio_cli_actual,
                   c.ambito,
                   pc.precio_entrega,
                   pc.costo_mensajero_entrega,
                   pc.costo_mensajero_devolucion,
                   men.tipo_personal             AS tipo_men,
                   men.precio_local              AS men_local,
                   men.precio_nacional           AS men_nac
            FROM candidatos c
            JOIN precios_cliente pc
              ON pc.cliente_id    = c.cliente_id
             AND pc.tipo_servicio = c.tipo_envio
             AND pc.ambito        = c.ambito
             AND pc.activo        = TRUE
             AND pc.vigencia_desde <= c.f_esc
             AND (pc.vigencia_hasta IS NULL OR pc.vigencia_hasta >= c.f_esc)
            LEFT JOIN personal men ON men.id = c.mensajero_id
            ORDER BY c.id, pc.vigencia_desde DESC
        ),
        updated AS (
            UPDATE seriales_gestion sg
            SET precio_cliente   = CASE
                                     WHEN pv.precio_entrega > 0 THEN pv.precio_entrega
                                     ELSE pv.precio_cli_actual
                                   END,
                precio_mensajero = CASE
                                     WHEN pv.tipo_men = 'courier_externo' THEN
                                         CASE pv.ambito
                                             WHEN 'bogota'
                                             THEN COALESCE(NULLIF(pv.men_local, 0), pv.costo_mensajero_entrega)
                                             ELSE COALESCE(NULLIF(pv.men_nac,   0), pv.costo_mensajero_entrega)
                                         END
                                     WHEN pv.tipo_gestion = 'Entrega'
                                     THEN pv.costo_mensajero_entrega
                                     ELSE pv.costo_mensajero_devolucion
                                   END
            FROM precio_vigente pv
            WHERE sg.id = pv.serial_id
            RETURNING sg.id
        )
        SELECT COUNT(*) AS actualizados FROM updated
    """)

    # Seriales sin precio: los que quedan con precio_mensajero = 0 tras el UPDATE
    count_sql = text(f"""
        SELECT COUNT(*) AS sin_precio
        FROM seriales_gestion sg
        WHERE sg.precio_mensajero = 0
          AND {where_clause}
    """)

    result = (await db.execute(update_sql, params)).mappings().one()
    actualizados = int(result["actualizados"])

    sin_precio_row = (await db.execute(count_sql, params)).mappings().one()
    sin_precio = int(sin_precio_row["sin_precio"])

    await db.commit()
    logger.info("Recalcular: actualizados=%d sin_precio=%d", actualizados, sin_precio)
    return RecalcularResult(
        seriales_actualizados=actualizados,
        seriales_sin_precio=sin_precio,
        errores=[],
    )


async def bloquear_por_rango(req: BloquearRangoRequest, db: AsyncSession) -> BloquearRangoResult:
    params: dict = {"fd": req.fecha_desde, "fh": req.fecha_hasta}
    # Resolver contra personal.codigo en vez de comparar sg.cod_men directo (ver
    # nota en recalcular_precios sobre cod_men desincronizado).
    cod_filter = "AND sg.mensajero_id = (SELECT id FROM personal WHERE codigo = :cod_men)" if req.cod_men else ""
    if req.cod_men:
        params["cod_men"] = req.cod_men

    result = (
        await db.execute(
            text(f"""
                WITH updated AS (
                    UPDATE seriales_gestion sg
                    SET editado_manualmente = TRUE
                    WHERE sg.f_esc BETWEEN :fd AND :fh
                      {cod_filter}
                    RETURNING sg.planilla
                )
                SELECT COUNT(*) AS seriales, COUNT(DISTINCT planilla) AS planillas
                FROM updated
            """),
            params,
        )
    ).mappings().one()

    await db.commit()
    return BloquearRangoResult(
        seriales_actualizados=int(result["seriales"]),
        planillas_afectadas=int(result["planillas"]),
    )


async def marcar_revisada(planilla: str, revisado_por: str | None, db: AsyncSession) -> MarcarRevisadaResult:
    existing = (
        await db.execute(select(PlanillaRevisada).where(PlanillaRevisada.lot_esc == planilla))
    ).scalar_one_or_none()

    if existing is None:
        db.add(PlanillaRevisada(
            lot_esc=planilla,
            fecha_revision=date.today(),
            revisado_por=revisado_por,
        ))
        await db.commit()

    return MarcarRevisadaResult(planilla=planilla, revisada=True)


async def desmarcar_revisada(planilla: str, db: AsyncSession) -> MarcarRevisadaResult:
    await db.execute(
        delete(PlanillaRevisada).where(PlanillaRevisada.lot_esc == planilla)
    )
    await db.commit()
    return MarcarRevisadaResult(planilla=planilla, revisada=False)


async def cambiar_precio_courier(
    planilla: str,
    req: PrecioCourierRequest,
    db: AsyncSession,
) -> PrecioCourierResult:
    result = (
        await db.execute(
            text("""
                WITH updated AS (
                    UPDATE seriales_gestion
                    SET precio_mensajero = CASE ambito WHEN 'bogota' THEN CAST(:pl AS NUMERIC) ELSE CAST(:pn AS NUMERIC) END,
                        editado_manualmente = TRUE
                    WHERE planilla = :planilla
                    RETURNING ambito
                )
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN ambito = 'bogota' THEN 1 ELSE 0 END) AS bogota,
                    SUM(CASE WHEN ambito != 'bogota' THEN 1 ELSE 0 END) AS nacional
                FROM updated
            """).bindparams(
                bindparam("pl", type_=Numeric),
                bindparam("pn", type_=Numeric),
            ),
            {"pl": req.precio_local, "pn": req.precio_nacional, "planilla": planilla},
        )
    ).mappings().one()
    await db.execute(
        text("""
            UPDATE personal
            SET precio_local    = :pl,
                precio_nacional = :pn
            WHERE id = (
                SELECT mensajero_id FROM seriales_gestion
                WHERE planilla = :planilla AND mensajero_id IS NOT NULL
                LIMIT 1
            )
            AND tipo_personal = 'courier_externo'
        """),
        {"pl": req.precio_local, "pn": req.precio_nacional, "planilla": planilla},
    )
    await db.commit()
    return PrecioCourierResult(
        planilla=planilla,
        seriales_actualizados=int(result["total"]),
        bogota=int(result["bogota"] or 0),
        nacional=int(result["nacional"] or 0),
    )


async def bulk_patch_seriales(req: BulkPatchRequest, db: AsyncSession) -> BulkPatchResult:
    ids = [item.id for item in req.items]
    rows = (await db.execute(
        select(SerialGestion).where(SerialGestion.id.in_(ids))
    )).scalars().all()
    seriales = {sg.id: sg for sg in rows}

    for item in req.items:
        sg = seriales.get(item.id)
        if sg is None:
            continue
        if item.precio_mensajero is not None:
            sg.precio_mensajero = item.precio_mensajero
        if item.precio_cliente is not None:
            sg.precio_cliente = item.precio_cliente
        if item.cod_men is not None:
            sg.cod_men = item.cod_men
        if item.mensajero_id is not None:
            sg.mensajero_id = item.mensajero_id
        sg.editado_manualmente = True

    await db.commit()
    return BulkPatchResult(actualizados=len(ids))


async def recalcular_bloqueados_sin_precio(planilla: str, db: AsyncSession) -> RecalcularResult:
    """Corrige seriales bloqueados (editado_manualmente=TRUE) con precio_mensajero=0.

    Desbloquea temporalmente solo esos seriales, corre el recálculo desde precios_cliente
    y los vuelve a bloquear si recibieron un precio > 0.
    """
    await db.execute(
        text("""
            UPDATE seriales_gestion
            SET editado_manualmente = FALSE
            WHERE planilla = :p AND precio_mensajero = 0 AND editado_manualmente = TRUE
        """),
        {"p": planilla},
    )

    update_sql = text("""
        WITH candidatos AS (
            SELECT sg.id,
                   sg.tipo_gestion,
                   sg.precio_cliente,
                   sg.cliente_id,
                   sg.tipo_envio,
                   sg.ambito,
                   sg.f_esc,
                   sg.mensajero_id
            FROM seriales_gestion sg
            WHERE sg.planilla = :planilla
              AND sg.editado_manualmente = FALSE
              AND sg.precio_mensajero = 0
        ),
        precio_vigente AS (
            SELECT DISTINCT ON (c.id)
                   c.id                          AS serial_id,
                   c.tipo_gestion,
                   c.precio_cliente              AS precio_cli_actual,
                   c.ambito,
                   pc.precio_entrega,
                   pc.costo_mensajero_entrega,
                   pc.costo_mensajero_devolucion,
                   men.tipo_personal             AS tipo_men,
                   men.precio_local              AS men_local,
                   men.precio_nacional           AS men_nac
            FROM candidatos c
            JOIN precios_cliente pc
              ON pc.cliente_id    = c.cliente_id
             AND pc.tipo_servicio = c.tipo_envio
             AND pc.ambito        = c.ambito
             AND pc.activo        = TRUE
             AND pc.vigencia_desde <= c.f_esc
             AND (pc.vigencia_hasta IS NULL OR pc.vigencia_hasta >= c.f_esc)
            LEFT JOIN personal men ON men.id = c.mensajero_id
            ORDER BY c.id, pc.vigencia_desde DESC
        ),
        updated AS (
            UPDATE seriales_gestion sg
            SET precio_cliente   = CASE
                                     WHEN pv.precio_entrega > 0 THEN pv.precio_entrega
                                     ELSE pv.precio_cli_actual
                                   END,
                precio_mensajero = CASE
                                     WHEN pv.tipo_men = 'courier_externo' THEN
                                         CASE pv.ambito
                                             WHEN 'bogota'
                                             THEN COALESCE(NULLIF(pv.men_local, 0), pv.costo_mensajero_entrega)
                                             ELSE COALESCE(NULLIF(pv.men_nac,   0), pv.costo_mensajero_entrega)
                                         END
                                     WHEN pv.tipo_gestion = 'Entrega'
                                     THEN pv.costo_mensajero_entrega
                                     ELSE pv.costo_mensajero_devolucion
                                   END,
                editado_manualmente = TRUE
            FROM precio_vigente pv
            WHERE sg.id = pv.serial_id
            RETURNING sg.id
        )
        SELECT COUNT(*) AS actualizados FROM updated
    """)

    result = (await db.execute(update_sql, {"planilla": planilla})).mappings().one()
    actualizados = int(result["actualizados"])

    sin_precio_row = (await db.execute(
        text("""
            SELECT COUNT(*) AS sin_precio
            FROM seriales_gestion
            WHERE planilla = :planilla AND precio_mensajero = 0
        """),
        {"planilla": planilla},
    )).mappings().one()
    sin_precio = int(sin_precio_row["sin_precio"])

    await db.commit()
    return RecalcularResult(
        seriales_actualizados=actualizados,
        seriales_sin_precio=sin_precio,
        errores=[],
    )


async def _ciudades_fuente(planilla: str, db: AsyncSession) -> list[tuple[str, str | None]]:
    """[(serial, ciudad1), ...] según PLANILLAS_FUENTE: operacion.guias (al día cada 10 min) o
    bases_web.histo (MariaDB del WEB, se actualiza a las 4:00)."""
    if settings.planillas_fuente == "bases_web":
        from app.services.bases_web import fetch_ciudades_planilla
        return await fetch_ciudades_planilla(planilla)
    from app.services import planillas_guias
    return await planillas_guias.ciudades(await db.connection(), planilla)


async def sincronizar_ciudades(planilla: str, db: AsyncSession) -> int:
    """Pone en seriales_gestion.ciudad la ciudad1 de cada serial de la planilla. Devuelve cuántos cambió."""
    rows = await _ciudades_fuente(planilla, db)
    if not rows:
        return 0
    sql = text("""
        UPDATE seriales_gestion sg
        SET ciudad = data.ciudad
        FROM unnest(:serials, :ciudades) AS data(serial, ciudad)
        WHERE sg.serial   = data.serial
          AND sg.planilla = :planilla
          AND sg.ciudad IS DISTINCT FROM data.ciudad
    """).bindparams(
        bindparam("serials",  type_=ARRAY(String)),
        bindparam("ciudades", type_=ARRAY(String)),
    )
    result = await db.execute(sql, {"serials": [r[0] for r in rows], "ciudades": [r[1] for r in rows],
                                    "planilla": planilla})
    await db.commit()
    return result.rowcount


async def ciudades_planilla(planilla: str, db: AsyncSession) -> list[CiudadGrupo]:
    await sincronizar_ciudades(planilla, db)

    rows = (
        await db.execute(
            text("""
                SELECT
                    COALESCE(sg.ciudad, '(Sin ciudad)') AS ciudad,
                    sg.ambito                           AS ambito,
                    COUNT(*)::int                       AS seriales
                FROM seriales_gestion sg
                WHERE sg.planilla = :planilla
                GROUP BY COALESCE(sg.ciudad, '(Sin ciudad)'), sg.ambito
                ORDER BY COUNT(*) DESC
            """),
            {"planilla": planilla},
        )
    ).mappings().all()
    return [CiudadGrupo(ciudad=r["ciudad"], ambito=r["ambito"], seriales=r["seriales"]) for r in rows]


async def precio_por_ciudades(
    planilla: str,
    req: PrecioCiudadesRequest,
    db: AsyncSession,
) -> PrecioCiudadesResult:
    params: dict = {
        "planilla": planilla,
        "pl": req.precio_local,
        "pn": req.precio_nacional,
        "ciudades_local": req.ciudades_local,
        "ciudades_nacional": req.ciudades_nacional,
    }

    sql = text("""
        WITH clasificacion AS (
            SELECT unnest(:ciudades_local)    AS ciudad, 'local'    AS tipo
            UNION ALL
            SELECT unnest(:ciudades_nacional) AS ciudad, 'nacional' AS tipo
        ),
        updated AS (
            UPDATE seriales_gestion sg
            SET precio_mensajero    = CASE cl.tipo WHEN 'local' THEN :pl ELSE :pn END,
                ambito              = CASE cl.tipo WHEN 'local' THEN 'bogota' ELSE 'nacional' END,
                editado_manualmente = TRUE
            FROM clasificacion cl
            WHERE sg.planilla = :planilla
              AND COALESCE(sg.ciudad, '(Sin ciudad)') = cl.ciudad
            RETURNING CASE cl.tipo WHEN 'local' THEN 1 ELSE 0 END AS es_local
        )
        SELECT
            COUNT(*)                 AS total,
            SUM(es_local)            AS local,
            COUNT(*) - SUM(es_local) AS nacional
        FROM updated
    """).bindparams(
        bindparam("ciudades_local",    type_=ARRAY(String)),
        bindparam("ciudades_nacional", type_=ARRAY(String)),
        bindparam("pl",                type_=Numeric),
        bindparam("pn",                type_=Numeric),
    )
    result = (await db.execute(sql, params)).mappings().one()

    await db.execute(
        text("""
            UPDATE personal
            SET precio_local    = :pl,
                precio_nacional = :pn
            WHERE id = (
                SELECT mensajero_id FROM seriales_gestion
                WHERE planilla = :planilla AND mensajero_id IS NOT NULL
                LIMIT 1
            )
            AND tipo_personal = 'courier_externo'
        """),
        {"pl": req.precio_local, "pn": req.precio_nacional, "planilla": planilla},
    )
    await db.commit()
    total = int(result["total"] or 0)
    local = int(result["local"] or 0)
    return PrecioCiudadesResult(
        planilla=planilla,
        seriales_actualizados=total,
        local=local,
        nacional=total - local,
        sin_ciudad=0,
    )
