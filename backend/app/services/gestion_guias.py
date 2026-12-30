"""Flujo 3 de la carga masiva (gestión de seriales) armado desde operacion.guias.

Hasta ahora el Flujo 3 llegaba como dashboard.csv: updateDashboard.py (en el PC de
Mauricio) leía bases_web.histo por internet, le aplicaba unos ajustes y el archivo se
subía a mano a POST /ordenes/carga-masiva. Desde el 2026-12-09 la MariaDB del WEB solo
acepta al VPS (FortiGate, política 27), así que ese script ya no corre desde fuera.

Este módulo hace lo mismo dentro del ERP:
- lee las mismas columnas de operacion.guias (al día cada 10 min, sin descifrar nada:
  ninguna columna es personal), con el mismo filtro y el mismo orden que la consulta a histo;
- les aplica `transformar_dashboard`, que es un port línea a línea de updateDashboard.py;
- pasa el resultado por un CSV en memoria y se lo da a ordenes_service.procesar_chunks,
  así que el ERP recibe exactamente lo que recibiría si se subiera el archivo.

**Paridad primero.** updateDashboard.py tiene tres errores que deciden si una guía entra
como Entrega o como Devolución (y con eso, lo que se factura):
1. busca `retorno == '0'` (cero) en vez de la letra `'o'` (dirección errada);
2. las llaves del mapeo `*DEV_` no llevan el espacio que trae cod_sec (`*DEV_ 1`);
3. compara `estado == 0` (número) cuando el valor es el texto `'0'`: el mapeo nunca se aplica.
Con `corregir=False` (lo que usa la carga) se reproducen tal cual, para que cambiar la fuente
no cambie la facturación. `corregir=True` solo lo usa scripts/comparar_gestion.py para contar
cuántas guías cambiarían; corregirlo de verdad es una decisión aparte.

GESTION_FUENTE (config.py): "csv" (por defecto) deja todo como está; "guias" corre la
actualización a diario a las 03:35 (Bogotá), después de la corrida completa del ETL.
POST /ordenes/actualizar-desde-guias la corre a mano (solo con "guias").

**Durante el día** (GESTION_INCREMENTAL, desde el 2026-12-15): después de cada corrida del ETL,
`despues_del_etl` pasa por la misma carga solo las guías que cambiaron, para que /planillas muestre
lo escaneado en el SCO sin esperar a las 03:35 (caso planilla 401620). No toca `ordenes` ni las
guías sin f_emi válida: eso lo deja para la corrida diaria.
"""
from __future__ import annotations

import asyncio
import io
import logging
from collections.abc import Iterator, Sequence
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import AsyncSessionLocal
from app.schemas.ordenes import CargaMasivaResult
from app.services import ordenes_service
from app.services.etl_guias import Resultado as ResultadoEtl

log = logging.getLogger(__name__)

ZONA = ZoneInfo("America/Bogota")
DIAS_VENTANA = 60  # igual que updateDashboard.py --dias (default)
HORA_DIARIA = (3, 35)  # después de la corrida completa del ETL (03:05)

# Mapeo de updateDashboard.py tal cual (sin el espacio que trae cod_sec: error 2).
MAPEO_DEV = {
    "*DEV_1": "Traslado",
    "*DEV_2": "Direccion Errad",
    "*DEV_5": "Dir Incompleta",
    "*DEV_17": "Desconocido",
    "*DEV_21": "Inconsistente",
    "*DEV_22": "Rehusada",
    "*DEV_33": "Dir Incompleta",
    "*DEV_36": "Zona Alto Riesg",
    "*DEV_48": "No Cubrimiento",
}
# El mismo motivo por su número (cod_mot), para las devoluciones sin texto de motivo.
MOTIVO_POR_CODIGO = {k.removeprefix("*DEV_"): v for k, v in MAPEO_DEV.items()}
_NACIONALES = (300, 591, 730)

# Columnas que deja dashboard.csv y que lee el Flujo 3 (ordenes_service._COLUMNAS_UTILES).
COLUMNAS_SALIDA = (
    "serial", "orden", "no_entidad", "f_emi", "f_esc", "ciudad1", "colum_ciudad",
    "estado", "planilla", "cod_men", "courrier",
)

# Misma consulta que updateDashboard.py sobre histo: f_emi o f_esc dentro de la ventana, y el
# mismo orden (importa: f_emi inválida se rellena con la de la fila anterior). En Postgres los
# NULL van primero con DESC; MySQL los pone al final, de ahí el NULLS LAST.
_SQL_GUIAS = text("""
    SELECT serial, orden, no_entidad, f_emi, f_esc, ciudad1, cod_sec, planilla, lot_esc,
           cod_men, retorno, ret_esc, motivo, datos_cliente->>'courrier' AS courrier
      FROM operacion.guias
     WHERE f_emi >= :corte OR f_esc >= :corte
     ORDER BY GREATEST(
                  COALESCE(substring(btrim(planilla) from '^[0-9]+')::bigint, 0),
                  COALESCE(substring(btrim(lot_esc)  from '^[0-9]+')::bigint, 0)
              ) DESC,
              substring(btrim(orden) from '^-?[0-9]+')::bigint DESC NULLS LAST
""")

# Guías que el ETL escribió después de :marca, en la misma ventana. Las de f_emi vacía o futura no
# van: transformar_dashboard les pone la de la fila anterior, y en un lote parcial sería otra.
_SQL_CAMBIADAS = text("""
    SELECT serial, orden, no_entidad, f_emi, f_esc, ciudad1, cod_sec, planilla, lot_esc,
           cod_men, retorno, ret_esc, motivo, datos_cliente->>'courrier' AS courrier, actualizado
      FROM operacion.guias
     WHERE actualizado > :marca
       AND (f_emi >= :corte OR f_esc >= :corte)
       AND f_emi <= :hoy
""")
# Las que acaba de escribir el ERP, por serial y no por `actualizado`: now() es la hora en que empezó la
# transacción, y la marca del ETL podría haberla pasado ya.
_SQL_ESCRITAS = text("""
    SELECT serial, orden, no_entidad, f_emi, f_esc, ciudad1, cod_sec, planilla, lot_esc,
           cod_men, retorno, ret_esc, motivo, datos_cliente->>'courrier' AS courrier
      FROM operacion.guias
     WHERE serial = ANY(CAST(:s AS text[]))
       AND (f_emi >= :corte OR f_esc >= :corte)
       AND f_emi <= :hoy
""")
HORAS_AL_ARRANCAR = 24  # lo que se repasa al iniciar el backend (la marca vive en memoria)

# La corrida diaria, la manual y la incremental escriben las mismas filas: de a una. Basta un
# candado en memoria porque el backend corre con un solo proceso de uvicorn.
_candado = asyncio.Lock()
_marca: datetime | None = None
_pendiente = True  # hay guías cambiadas sin pasar (al arrancar, o si la última vez falló)

_SQL_COURIER_EXTERNO = text(
    "SELECT codigo FROM personal WHERE tipo_personal = 'courier_externo'"
)


def _norm_cod_sec(v: object) -> str:
    return "".join(str(v).split()).upper() if isinstance(v, str) else ""


def _norm_cod_mot(v: object) -> str:
    """'05', ' 5', 5 o 5.0 → '5'; lo que no es número → ''."""
    try:
        return str(int(float(str(v).strip())))
    except (TypeError, ValueError):
        return ""


def transformar_dashboard(
    df: pd.DataFrame,
    courier_externo: set[int],
    *,
    corregir: bool = False,
    hoy: pd.Timestamp | None = None,
) -> pd.DataFrame:
    """Port de updateDashboard.connect() desde la lectura hasta el to_csv.

    `df` trae las columnas de histo (o de operacion.guias) en el orden de la consulta.
    Devuelve COLUMNAS_SALIDA con los tipos que escribiría el script (fechas datetime,
    cod_men entero); `a_csv` las deja como texto.
    """
    df = df.copy()
    hoy = (hoy or pd.Timestamp.today()).normalize()

    df["f_emi"] = pd.to_datetime(df["f_emi"], errors="coerce")
    df["f_esc"] = pd.to_datetime(df["f_esc"], errors="coerce")

    # Fechas futuras (errores de digitación) → NaT; f_emi se rellena con la fila anterior,
    # f_esc no (decide el período de tarifa: mejor que el ERP descarte la fila).
    df.loc[df["f_emi"] > hoy, "f_emi"] = pd.NaT
    df["f_emi"] = df["f_emi"].ffill()
    df.loc[df["f_esc"] > hoy, "f_esc"] = pd.NaT

    df["serial"] = df["serial"].astype(str)
    df["cod_men"] = pd.to_numeric(df["cod_men"], errors="coerce").fillna(0).astype(int)
    columnas_derivadas(df, courier_externo, corregir=corregir)
    return df[list(COLUMNAS_SALIDA)]


def columnas_derivadas(df: pd.DataFrame, courier_externo: set[int], *, corregir: bool) -> pd.DataFrame:
    """Los ajustes de updateDashboard.py sobre las columnas de la guía, en el mismo `df`:
    cliente, planilla, colum_ciudad y estado. No toca las demás columnas (cod_men, retorno…).
    Lo usan `transformar_dashboard` y la consulta de órdenes (consulta_ordenes.py)."""
    cod_men = pd.to_numeric(df["cod_men"], errors="coerce").fillna(0).astype(int)
    serial = df["serial"].astype(str)
    df["cliente"] = np.where(serial.str.len() == 16, "Carvajal", df["no_entidad"])

    # courier_externo usa la planilla; mensajeros y el resto, lot_esc.
    df["planilla"] = np.where(cod_men.isin(courier_externo), df["planilla"], df["lot_esc"])
    df["colum_ciudad"] = np.where(cod_men.isin(_NACIONALES) | (cod_men >= 1000), "nacional", "local")

    retorno = df["retorno"].astype(str)
    ret_esc = df["ret_esc"].astype(str)
    dir_errada = "o" if corregir else "0"  # error 1
    df["estado"] = np.where(
        retorno.isin(["D"]) | ret_esc.isin(["D"]), df["motivo"],
        np.where(
            retorno.isin([dir_errada]), "Dirección Errada",
            np.where(retorno.isin(["E"]) | ret_esc.isin(["E"]), "Entrega", "0"),
        ),
    )
    if corregir:  # errores 2 y 3: el mapeo *DEV_ sí se aplica, con o sin espacio
        sin_estado = df["estado"] == "0"
        mapeado = df.loc[sin_estado, "cod_sec"].map(_norm_cod_sec).map(MAPEO_DEV)
        df.loc[sin_estado, "estado"] = mapeado.fillna("0")
        # Devoluciones sin texto de motivo: una devolución inicial (*DEV_ n) escaneada como
        # devuelta (ret_esc D) con retorno i trae cod_mot 97 y motivo vacío, y el estado
        # quedaba vacío. Toman el motivo de su *DEV_ n; si no, el de cod_mot; si no, "Devolución".
        sin_motivo = df["estado"].map(lambda v: v.strip() if isinstance(v, str) else "") == ""
        if sin_motivo.any():
            por_dev = df.loc[sin_motivo, "cod_sec"].map(_norm_cod_sec).map(MAPEO_DEV)
            cod_mot = df["cod_mot"] if "cod_mot" in df else pd.Series("", index=df.index)
            por_cod = cod_mot[sin_motivo].map(_norm_cod_mot).map(MOTIVO_POR_CODIGO)
            df.loc[sin_motivo, "estado"] = por_dev.fillna(por_cod).fillna("Devolución")
    return df


def a_csv(df: pd.DataFrame) -> pd.DataFrame:
    """Ida y vuelta por CSV en memoria: deja los valores como los lee la carga de un archivo
    (read_csv dtype=str: vacíos como NaN, fechas 'YYYY-MM-DD', enteros sin '.0')."""
    return pd.read_csv(io.StringIO(df.to_csv(index=False)), dtype=str)


async def cargar_courier_externo(db: AsyncSession) -> set[int]:
    codigos: set[int] = set()
    for (codigo,) in await db.execute(_SQL_COURIER_EXTERNO):
        try:
            codigos.add(int(codigo))
        except (TypeError, ValueError):
            pass  # códigos no numéricos (p. ej. 'CE99') no aplican a cod_men
    return codigos


async def leer_guias(db: AsyncSession, dias: int = DIAS_VENTANA) -> pd.DataFrame:
    corte = date.today() - timedelta(days=dias)
    res = await db.execute(_SQL_GUIAS, {"corte": corte})
    return pd.DataFrame(res.fetchall(), columns=list(res.keys()))


async def filas_dashboard(
    db: AsyncSession, dias: int = DIAS_VENTANA, *, corregir: bool = False,
) -> pd.DataFrame:
    """Lo que tendría dashboard.csv, armado desde operacion.guias y ya en texto."""
    crudo = await leer_guias(db, dias)
    courier_externo = await cargar_courier_externo(db)
    return a_csv(transformar_dashboard(crudo, courier_externo, corregir=corregir))


def _en_bloques(df: pd.DataFrame) -> Iterator[pd.DataFrame]:
    for i in range(0, len(df), ordenes_service.CHUNK_FILAS):
        yield df.iloc[i:i + ordenes_service.CHUNK_FILAS]


async def actualizar_desde_guias(
    db: AsyncSession, dias: int = DIAS_VENTANA,
) -> CargaMasivaResult:
    """La carga masiva del Flujo 3 sin archivo: misma lógica que subir dashboard.csv."""
    async with _candado:
        df = await filas_dashboard(db, dias)
        log.info("gestion_guias: %d filas de operacion.guias (ventana %d días)", len(df), dias)
        return await ordenes_service.procesar_chunks(_en_bloques(df), db)


async def actualizar_cambiadas(
    db: AsyncSession, marca: datetime,
) -> tuple[CargaMasivaResult | None, datetime]:
    """Pasa a seriales_gestion las guías con `actualizado` posterior a `marca`.

    Devuelve el resultado (None si no había) y la marca nueva. No toca `ordenes`.
    """
    async with _candado:
        hoy = datetime.now(ZONA).date()
        res = await db.execute(_SQL_CAMBIADAS, {
            "marca": marca, "corte": hoy - timedelta(days=DIAS_VENTANA), "hoy": hoy})
        crudo = pd.DataFrame(res.fetchall(), columns=list(res.keys()))
        if crudo.empty:
            return None, marca
        nueva = max(crudo.pop("actualizado")).to_pydatetime()
        r = await _pasar(db, crudo, hoy)
    return r, nueva


async def _pasar(db: AsyncSession, crudo: pd.DataFrame, hoy: date) -> CargaMasivaResult:
    """Un lote parcial a seriales_gestion, sin tocar `ordenes`. Con el candado tomado."""
    courier_externo = await cargar_courier_externo(db)
    df = a_csv(transformar_dashboard(crudo, courier_externo, hoy=pd.Timestamp(hoy)))
    r = await ordenes_service.procesar_chunks(_en_bloques(df), db, con_ordenes=False)
    # procesar_chunks no lanza si falla un lote: lo deja en errores. Sin esto la marca avanzaría
    # y esas guías no llegarían hasta la corrida diaria.
    fallas = [e for e in r.errores if e.startswith("Error")]
    if fallas:
        raise RuntimeError(f"la carga de guías cambiadas tuvo errores: {fallas[0][:300]}")
    return r


async def despues_de_escribir(seriales: Sequence[str]) -> None:
    """Pasa a seriales_gestion las guías que acaba de escribir el ERP. Se llama después del commit.

    No lanza: la guía ya quedó bien escrita, y la corrida de las 03:35 repite lo que falte."""
    if not seriales or settings.gestion_fuente != "guias" or not settings.gestion_incremental:
        return
    try:
        async with _candado, AsyncSessionLocal() as db:
            hoy = datetime.now(ZONA).date()
            res = await db.execute(_SQL_ESCRITAS, {
                "s": list(seriales), "corte": hoy - timedelta(days=DIAS_VENTANA), "hoy": hoy})
            crudo = pd.DataFrame(res.fetchall(), columns=list(res.keys()))
            if not crudo.empty:
                await _pasar(db, crudo, hoy)
    except Exception:
        log.exception("gestion_guias: no se pasaron %d guías escritas por el ERP", len(seriales))


async def despues_del_etl(r: ResultadoEtl) -> None:
    """Lo llama etl_guias.ciclo después de cada corrida."""
    global _marca, _pendiente
    if settings.gestion_fuente != "guias" or not settings.gestion_incremental:
        return
    _pendiente = _pendiente or r.escritas > 0
    if not _pendiente:
        return
    desde = _marca or datetime.now(ZONA) - timedelta(hours=HORAS_AL_ARRANCAR)
    async with AsyncSessionLocal() as db:
        res, _marca = await actualizar_cambiadas(db, desde)
    _pendiente = False
    if res is not None:
        log.info(
            "gestion_guias: incremental filas=%d ignoradas=%d nuevos=%d actualizados=%d bloqueados=%d",
            res.total_filas, res.filas_ignoradas, res.seriales_nuevos,
            res.seriales_actualizados, res.seriales_bloqueados,
        )


def _espera(ahora: datetime) -> float:
    proxima = ahora.replace(hour=HORA_DIARIA[0], minute=HORA_DIARIA[1], second=0, microsecond=0)
    if proxima <= ahora:
        proxima += timedelta(days=1)
    return (proxima - ahora).total_seconds()


async def ciclo(session_factory) -> None:
    """A diario a las 03:35 (Bogotá) corre actualizar_desde_guias si GESTION_FUENTE=guias.

    La bandera se lee en cada vuelta: cambiarla en infra/.env y recrear el backend basta.
    """
    log.info("gestion_guias: ciclo iniciado (diario %02d:%02d)", *HORA_DIARIA)
    while True:
        await asyncio.sleep(_espera(datetime.now(ZONA)))
        if settings.gestion_fuente != "guias":
            continue
        try:
            async with session_factory() as db:
                r = await actualizar_desde_guias(db)
            log.info(
                "gestion_guias: filas=%d ignoradas=%d nuevos=%d actualizados=%d "
                "bloqueados=%d errores=%d",
                r.total_filas, r.filas_ignoradas, r.seriales_nuevos,
                r.seriales_actualizados, r.seriales_bloqueados, len(r.errores),
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("gestion_guias: la actualización falló; se reintenta mañana")
