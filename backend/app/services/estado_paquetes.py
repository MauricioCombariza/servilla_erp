"""Lo que el ERP sabe hoy de un paquete, para la pantalla de buscar.

- Recepción: /escaneo-tulas guarda cada lectura en tula_seriales (con la tula y la zona) y
  la base del paquete en paquetes_despacho (nombre, dirección, zona, estado).
- Gestión: /ordenes/carga-masiva guarda en seriales_gestion; tipo_gestion "Entrega" es
  entregado (fecha_entrega viene del informe Delivered de iMile) y "Devolucion", devuelto.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass
class Recepcion:
    serial: str
    fecha: datetime
    tula: str
    zona: str | None


@dataclass
class Despacho:
    serial: str
    nombre: str | None
    direccion: str | None
    localidad: str | None
    zona: str | None
    f_emi: date | None
    estado: str | None


def _escapar_like(valor: str) -> str:
    return valor.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def seriales_parecidos(db: AsyncSession, termino: str, limite: int) -> list[str]:
    """Seriales leídos en tulas o en la base de despacho que contienen el término."""
    filas = await db.execute(text("""
        SELECT serial FROM (
            SELECT serial FROM tula_seriales WHERE serial ILIKE :p
            UNION
            SELECT serial FROM paquetes_despacho WHERE serial ILIKE :p
        ) s ORDER BY serial DESC LIMIT :limite
    """), {"p": f"%{_escapar_like(termino.strip())}%", "limite": limite})
    return [f[0] for f in filas]


async def recepciones(db: AsyncSession, seriales: list[str]) -> dict[str, Recepcion]:
    """La última lectura en tula de cada serial."""
    if not seriales:
        return {}
    filas = await db.execute(text("""
        SELECT DISTINCT ON (ts.serial) ts.serial, ts.fecha_escaneo, t.codigo, t.sin_etiqueta, ts.zona
          FROM tula_seriales ts JOIN tulas t ON t.id = ts.tula_id
         WHERE ts.serial = ANY(:s)
         ORDER BY ts.serial, ts.fecha_escaneo DESC
    """), {"s": list(seriales)})
    return {f.serial: Recepcion(serial=f.serial, fecha=f.fecha_escaneo,
                                tula=f.codigo or ("Sin etiqueta" if f.sin_etiqueta else "—"), zona=f.zona)
            for f in filas}


async def despachos(db: AsyncSession, seriales: list[str]) -> dict[str, Despacho]:
    if not seriales:
        return {}
    filas = await db.execute(text("""
        SELECT serial, nombre, direccion, localidad, zona, f_emi, estado
          FROM paquetes_despacho WHERE serial = ANY(:s)
    """), {"s": list(seriales)})
    return {f.serial: Despacho(serial=f.serial, nombre=f.nombre, direccion=f.direccion, localidad=f.localidad,
                               zona=f.zona, f_emi=f.f_emi, estado=f.estado) for f in filas}


def situacion(tipo_gestion: str | None, recibido: bool) -> str | None:
    t = (tipo_gestion or "").strip().lower()
    if t == "entrega":
        return "Entregado"
    if t.startswith("devoluci"):
        return "Devuelto"
    return "Recibido" if recibido else None
