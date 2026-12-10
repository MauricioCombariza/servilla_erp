"""Estadísticas de una planilla-lleva: opción 9 del menú `plan` del SCO ("Estadísticas por
Planilla/Mensajero", procedimiento PLA_EST de lote2e; fuente en datos/guias/salida2e.prg).

Para una planilla (y, si se indica, solo un mensajero) devuelve por orden: guías, devoluciones,
entregas, pendientes y el promedio de días hábiles desde que el mensajero la llevó hasta la
entrega. Mismas reglas que el legado (PLA_EST + BUSCA):
- se excluyen las guías que siguen en cajonera (retorno 'j' y ret_esc 'i');
- entrega: retorno o ret_esc 'E' (se mira primero, como el DO CASE del legado);
- devolución: retorno o ret_esc 'D', o retorno 'o';
- pendiente: el resto;
- días hábiles de una entrega: desde f_lleva (o f_ret, o f_rad si falta) hasta f_esc si el
  escáner la marcó 'E' (si no, f_ret), menos los días con f_h = 'F' en /u/admin2/fechas.dbf
  (legacy.fechas) dentro de ese rango.

Diferencias con el legado, a propósito:
- el legado busca solo por el campo `planilla` (número de la planilla-lleva, consecutivo
  compania.cs_plani); aquí también, con upper(trim(...)) como la migración 071;
- cuenta guías (una fila por serial) en vez de sumar nro_imp_g, que operacion.guias no trae;
- por orden muestra el promedio de días (el legado mostraba la suma; el total sí era promedio);
- las columnas de GPS (q_gps, n_d_gps) salen de /u/admin2/retorno/lote_ubi.dbf, que todavía no
  se replica: van en None hasta que el replicador lo copie.

No lee columnas personales (nombre, cédula, dirección, teléfono): no descifra nada ni se
registra en audit.accesos.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncConnection

from app.services.calendario_service import es_domingo_o_festivo


class FilaOrden(BaseModel):
    orden: str
    no_entidad: str | None
    f_emi: date | None
    guias: int
    devoluciones: int
    entregas: int
    pendientes: int
    dias_entrega_prom: float | None
    gps: int | None = None
    dias_gps_prom: float | None = None


class EstadisticasPlanilla(BaseModel):
    planilla: str
    cod_men: str | None
    mensajeros: list[str]
    ordenes: list[FilaOrden]
    total: FilaOrden
    pct_devolucion: float
    pct_entrega: float
    pct_pendiente: float
    excluidas_cajonera: int
    festivos_fuente: str  # "legacy.fechas" o "calendario" (si la tabla no está replicada)


_SQL = text("""
    SELECT orden, no_entidad, f_emi, f_rad, f_ret, f_esc, f_lleva, cod_men,
           btrim(coalesce(retorno, '')) AS retorno, btrim(coalesce(ret_esc, '')) AS ret_esc
      FROM operacion.guias
     WHERE upper(trim(planilla)) = :p
       AND (:m = '' OR btrim(cod_men) = :m)
""")

_SQL_FESTIVOS = text("""
    SELECT fecha FROM legacy.fechas
     WHERE NOT _borrado AND upper(btrim(f_h)) = 'F' AND fecha BETWEEN :desde AND :hasta
""")


async def _festivos(conn: AsyncConnection, desde: date, hasta: date) -> tuple[set[date], str]:
    """Días no hábiles del rango: los de legacy.fechas (f_h = 'F'), como el legado. Si la tabla
    no está (bases de prueba), los domingos y festivos de calendario_service."""
    try:
        async with conn.begin_nested():
            filas = await conn.execute(_SQL_FESTIVOS, {"desde": desde, "hasta": hasta})
            return {f.fecha for f in filas}, "legacy.fechas"
    except ProgrammingError:
        dias = (hasta - desde).days
        return {d for i in range(dias + 1)
                if es_domingo_o_festivo(d := desde + timedelta(days=i))}, "calendario"


def _clasificar(retorno: str, ret_esc: str) -> str:
    if retorno == "E" or ret_esc == "E":
        return "entrega"
    if retorno == "D" or ret_esc == "D" or retorno == "o":
        return "devolucion"
    return "pendiente"


def _prom(xs: list[int]) -> float | None:
    return round(sum(xs) / len(xs), 1) if xs else None


async def estadisticas(
    conn: AsyncConnection, planilla: str, cod_men: str | None = None,
) -> EstadisticasPlanilla | None:
    p = (planilla or "").strip().upper()
    m = (cod_men or "").strip()
    if not p:
        return None
    filas = (await conn.execute(_SQL, {"p": p, "m": m})).all()
    if not filas:
        return None

    excluidas = 0
    guias = []
    for f in filas:
        if f.retorno == "j" and f.ret_esc == "i":  # sigue en cajonera
            excluidas += 1
            continue
        tipo = _clasificar(f.retorno, f.ret_esc)
        ini = f.f_lleva or f.f_ret or f.f_rad
        fin = (f.f_esc if f.ret_esc == "E" else f.f_ret) if tipo == "entrega" else None
        guias.append((f, tipo, ini, fin))

    rangos = [(ini, fin) for _, t, ini, fin in guias if ini and fin and fin >= ini]
    festivos, fuente = (set(), "legacy.fechas")
    if rangos:
        festivos, fuente = await _festivos(
            conn, min(r[0] for r in rangos), max(r[1] for r in rangos))

    por_orden: dict[str, dict] = defaultdict(lambda: {
        "no_entidad": None, "f_emi": None, "guias": 0, "devolucion": 0, "entrega": 0,
        "pendiente": 0, "dias": []})
    todos_dias: list[int] = []
    for f, tipo, ini, fin in guias:
        o = por_orden[(f.orden or "").strip()]
        o["no_entidad"] = o["no_entidad"] or (f.no_entidad or "").strip() or None
        if f.f_emi and (o["f_emi"] is None or f.f_emi < o["f_emi"]):
            o["f_emi"] = f.f_emi
        o["guias"] += 1
        o[tipo] += 1
        if ini and fin and fin >= ini:
            no_habiles = sum(1 for d in festivos if ini <= d <= fin)
            dias = (fin - ini).days - no_habiles
            o["dias"].append(dias)
            todos_dias.append(dias)

    def fila(orden: str, o: dict) -> FilaOrden:
        return FilaOrden(
            orden=orden, no_entidad=o["no_entidad"], f_emi=o["f_emi"], guias=o["guias"],
            devoluciones=o["devolucion"], entregas=o["entrega"], pendientes=o["pendiente"],
            dias_entrega_prom=_prom(o["dias"]),
        )

    ordenes = [fila(k, v) for k, v in sorted(por_orden.items(), key=lambda kv: kv[0])]
    n = sum(o.guias for o in ordenes)
    total = FilaOrden(
        orden="TOTAL", no_entidad=None, f_emi=None, guias=n,
        devoluciones=sum(o.devoluciones for o in ordenes),
        entregas=sum(o.entregas for o in ordenes),
        pendientes=sum(o.pendientes for o in ordenes),
        dias_entrega_prom=_prom(todos_dias),
    )
    pct = (lambda x: round(100 * x / n, 2) if n else 0.0)
    return EstadisticasPlanilla(
        planilla=p, cod_men=m or None,
        mensajeros=sorted({(f.cod_men or "").strip() for f in filas} - {""}),
        ordenes=ordenes, total=total,
        pct_devolucion=pct(total.devoluciones), pct_entrega=pct(total.entregas),
        pct_pendiente=pct(total.pendientes),
        excluidas_cajonera=excluidas, festivos_fuente=fuente,
    )
