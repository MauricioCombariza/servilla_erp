"""Consulta de órdenes: las guías de un rango de órdenes de un cliente o de una lista de órdenes.

Reemplaza a ordenesPorCliente.py y ordenesPorNumero.py (en el PC de Mauricio), que filtraban
basesHisto.csv y dejaban ordenes_por_cliente.xlsx / ordenes_por_numero.xlsx. Aquí se lee
operacion.guias (al día cada 10 min, desde 2025) y se le agregan:
- los ajustes de updateDashboard.py (`gestion_guias.columnas_derivadas`, modo corregido):
  cliente (Carvajal si el serial tiene 16 dígitos), estado, planilla (planilla del courier
  externo o lot_esc) y colum_ciudad;
- lo que sabe el ERP de la guía (seriales_gestion): tipo de gestión, estado ERP y fecha de entrega;
- el tiempo de entrega con el mismo cálculo de la pantalla Tiempo de Entrega (horas reales,
  horas ajustadas, cumple ANS);
- n_servicio (el nombre del servicio), que operacion.guias no tiene: se lee de legacy.guiaNNNN.

Devuelve datos personales descifrados (nombre, identificación, dirección): quien llama registra
la consulta en audit.accesos (S4) con `registrar`.
"""
from __future__ import annotations

import re
from datetime import datetime

import pandas as pd
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.services import etl_guias, gestion_guias, guias_consulta
from app.services import tiempo_entrega_service as te
from app.services.cifrado_s6 import Llaves
from app.services.excel_utils import construir_excel

RECURSO = "consulta_ordenes"
MAX_FILAS = 50_000
MAX_ORDENES = 2_000

# operacion.guias.orden es texto; el índice ix_guias_orden_num (migración 073) es sobre esta expresión.
ORDEN_NUM = "substring(btrim(g.orden) from '^-?[0-9]+')::bigint"

_PERSONALES = ("nombred", "identdes", "dirdes1")

_SELECT = f"""
    SELECT g.no_entidad, g.orden, g.oficina, g.tabla_legacy, g.recno_legacy,
           {", ".join(f"CASE WHEN g.llave_version = :version THEN pgp_sym_decrypt(g.{c}_c, :llave) END AS {c}"
                      for c in _PERSONALES)},
           g.barrd1, g.ciudad1, g.dpto1, g.cod_sec, g.empresa, g.serial, g.f_grab, g.f_emi,
           g.comentario, g.f_rad, g.f_ven, g.retorno, g.f_ret, g.cod_mot, g.motivo, g.lote,
           g.ret_esc, g.f_esc, g.cod_esc, g.mot_esc, g.lot_esc, g.imagen, g.cod_men, g.valor,
           g.f_lleva, g.planilla, g.costado, g.dir_pred, g.dir_num,
           g.datos_cliente->>'courrier' AS courrier,
           sg.tipo_gestion, sg.estado AS estado_erp, sg.fecha_entrega, sg.fecha_llegada_ds,
           CASE WHEN sg.fecha_entrega IS NULL THEN NULL ELSE {te.SQL_INICIO_BODEGA} END AS inicio_bodega,
           CASE WHEN sg.novedades_imile IS NULL THEN NULL
                ELSE jsonb_array_length(sg.novedades_imile) END AS devoluciones,
           CASE WHEN sg.novedades_imile IS NULL THEN NULL
                ELSE (SELECT count(*) FROM jsonb_array_elements(sg.novedades_imile) n
                      WHERE n->>'motivo' ILIKE 'Need after%') END AS reprogramaciones
      FROM operacion.guias g
      LEFT JOIN seriales_gestion sg ON sg.serial = g.serial
"""

# Columnas del informe, en el orden de ordenes_por_*.xlsx y después las que agrega el ERP.
COLUMNAS = [
    "no_entidad", "n_servicio", "orden", "identdes", "oficina", "nombred", "dirdes1", "barrd1",
    "ciudad1", "dpto1", "cod_sec", "empresa", "f_grab", "serial", "f_emi", "comentario", "f_rad",
    "f_ven", "retorno", "f_ret", "cod_mot", "motivo", "lote", "ret_esc", "f_esc", "cod_esc",
    "mot_esc", "lot_esc", "imagen", "cod_men", "valor", "f_lleva", "planilla_guia", "costado",
    "dir_pred", "dir_num", "courrier", "cliente", "estado", "planilla", "colum_ciudad",
    "tipo_gestion", "estado_erp", "fecha_entrega", "fecha_inicial", "horas_reales",
    "horas_ajustadas", "cumple_ans",
]


class DemasiadasFilas(ValueError):
    pass


def parsear_ordenes(texto: str) -> list[int]:
    """Órdenes separadas por comas, espacios, punto y coma o saltos de línea; sin repetir."""
    vistas: dict[int, None] = {}
    for parte in re.split(r"[\s,;]+", texto or ""):
        if not parte:
            continue
        if not re.fullmatch(r"\d+", parte):
            raise ValueError(f"'{parte}' no es un número de orden")
        vistas.setdefault(int(parte), None)
    return list(vistas)


def _fecha_hora(v: datetime | None) -> str | None:
    return v.astimezone(te.TZ).strftime("%Y-%m-%d %H:%M") if v else None


def _texto(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return v


def armar_filas(crudas: list, courier_externo: set[int], n_servicios: dict[str, str]) -> list[dict]:
    """Filas de la consulta → filas del informe (ajustes del dashboard + tiempo de entrega)."""
    if not crudas:
        return []
    df = pd.DataFrame([dict(r._mapping) for r in crudas])
    df["planilla_guia"] = df["planilla"]
    gestion_guias.columnas_derivadas(df, courier_externo, corregir=True)

    filas = []
    for r, d in zip(crudas, df.to_dict("records")):
        fila = {c: _texto(d.get(c)) for c in COLUMNAS}
        fila["n_servicio"] = n_servicios.get(r.serial)
        fila["valor"] = float(r.valor) if r.valor is not None else None
        fila["fecha_entrega"] = _fecha_hora(r.fecha_entrega)
        if r.fecha_entrega is not None:
            g = te.medir(r)
            fila["fecha_inicial"] = _fecha_hora(g.fecha_inicial)
            fila["horas_reales"] = g.horas_reales
            fila["horas_ajustadas"] = g.horas_ajustadas
            fila["cumple_ans"] = None if g.cumple is None else ("Sí" if g.cumple else "No")
        else:
            fila.update(fecha_inicial=None, horas_reales=None, horas_ajustadas=None, cumple_ans=None)
        filas.append(fila)
    return filas


async def _n_servicios(c: AsyncConnection, crudas: list) -> dict[str, str]:
    """Serial → n_servicio, de la fila de legacy de donde salió cada guía.

    Las guías que creó el ERP no tienen fila en legacy y quedan sin nombre. El serial se compara
    porque el SCO puede compactar la tabla y mover los registros antes de la siguiente corrida del ETL.
    """
    por_tabla: dict[str, dict[int, str]] = {}
    for r in crudas:
        if r.tabla_legacy is not None and r.recno_legacy is not None:
            por_tabla.setdefault(r.tabla_legacy, {})[r.recno_legacy] = r.serial
    if not por_tabla:
        return {}
    legacy = await etl_guias._tablas_legacy(c)
    nombres: dict[str, str] = {}
    for tabla, seriales in por_tabla.items():
        if not {"serial", "n_servicio"} <= legacy.get(tabla, {}).keys():
            continue
        filas = await c.execute(text(f"""
            SELECT _recno, btrim(serial::text), btrim(n_servicio::text)
              FROM legacy.{etl_guias._id(tabla)}
             WHERE _recno = ANY(:recnos) AND btrim(n_servicio::text) <> ''
        """), {"recnos": list(seriales)})
        nombres.update({serial: nombre for recno, serial, nombre in filas if seriales[recno] == serial})
    return nombres


async def _consultar(c: AsyncConnection, llaves: Llaves, donde: str, params: dict) -> list[dict]:
    params = {**params, "version": llaves.version, "llave": llaves.cifrado, "tope": MAX_FILAS + 1}
    crudas = (await c.execute(
        text(f"{_SELECT} WHERE {donde} ORDER BY {ORDEN_NUM}, g.serial LIMIT :tope"), params)).all()
    if len(crudas) > MAX_FILAS:
        raise DemasiadasFilas(f"La consulta pasa de {MAX_FILAS:,} guías: acota el rango de órdenes")
    courier_externo = await gestion_guias.cargar_courier_externo(c)
    return armar_filas(crudas, courier_externo, await _n_servicios(c, crudas))


def filtro_cliente(cliente: str) -> tuple[str, dict]:
    """Igual que ordenesPorCliente.py: `cliente` (Carvajal si el serial tiene 16 dígitos, si no
    no_entidad) contiene el texto, sin distinguir mayúsculas. Vacío = todos los clientes."""
    cliente = (cliente or "").strip()
    if not cliente:
        return "TRUE", {}
    patron = "%" + cliente.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    return ("(CASE WHEN length(g.serial) = 16 THEN 'Carvajal' ELSE g.no_entidad END) ILIKE :patron",
            {"patron": patron})


async def por_cliente(c: AsyncConnection, llaves: Llaves, orden_desde: int, orden_hasta: int,
                      cliente: str) -> list[dict]:
    donde_cliente, params = filtro_cliente(cliente)
    return await _consultar(c, llaves, f"{ORDEN_NUM} BETWEEN :desde AND :hasta AND {donde_cliente}",
                            {**params, "desde": orden_desde, "hasta": orden_hasta})


async def por_numero(c: AsyncConnection, llaves: Llaves, ordenes: list[int]) -> list[dict]:
    if not ordenes:
        return []
    return await _consultar(c, llaves, f"{ORDEN_NUM} = ANY(:ordenes)", {"ordenes": list(ordenes)})


async def registrar(c: AsyncConnection, *, usuario: dict, ip: str | None, equipo: str | None,
                    modo: str, termino: str, filas: list[dict]) -> None:
    """Una fila en audit.accesos por consulta (S4). El commit es de quien llama."""
    await guias_consulta.registrar_acceso(
        c, usuario=usuario, ip=ip, equipo=equipo, recurso=RECURSO, modo=modo,
        termino=termino[:100], seriales=[f["serial"] for f in filas])


def excel(filas: list[dict], titulo: str) -> bytes:
    anchos = {"nombred": 30, "dirdes1": 35, "no_entidad": 24, "serial": 18, "comentario": 24,
              "motivo": 20, "estado": 20, "cliente": 20, "fecha_entrega": 17, "fecha_inicial": 17}
    return construir_excel(titulo, COLUMNAS, filas, [anchos.get(c, 12) for c in COLUMNAS])
