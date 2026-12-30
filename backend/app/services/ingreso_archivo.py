"""El archivo orNNNNNN.txt que lee ord_erp.prg en el SCO: ancho fijo, una línea por la orden y una por guía.

Solo ASCII: el SCO guarda los nombres sin tildes y con N en vez de Ñ (tildes.prg), y sus tablas mezclan
la codificación del DOS con la de Windows. En el ERP el texto queda como llegó.
"""
from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime

from app.services.ingreso_direccion import abreviar
from app.services.ingreso_preparar import Destino, Guia

# (campo, ancho) en el mismo orden de `create table &wcar` de ord_erp.prg
COLUMNAS = (("tip", 1), ("secuencia", 6), ("serial", 16), ("nombre", 65), ("direccion", 65),
            ("barrio", 35), ("ciudad", 35), ("dpto", 35), ("tipdoc", 2), ("ident", 20), ("tel1", 10),
            ("tel2", 10), ("oficina", 10), ("cod_sec", 10), ("peso", 3), ("valor", 8), ("empresa", 30),
            ("consecut", 10), ("courrier", 20), ("dir_cor", 65))
LETRA_DESTINO: dict[Destino, str] = {"general": "G", "bcs": "B", "serial_cliente": "C"}


@dataclass(frozen=True)
class Orden:
    numero: int  # el del cuaderno
    destino: Destino
    historico: str  # 2601, 8853, 8851
    entidad: str
    servicio: str
    cod_ser: str
    comentario: str
    llego_en: datetime
    f_radica: date
    f_vence: date
    nro_guia: int = 0  # 0: el mismo número de la orden, como el Banco y Vehigroup
    prueba: bool = True


def ascii_sco(texto: str) -> str:
    """Mayúsculas, sin tildes y Ñ → N. Lo que no tenga equivalente queda como espacio."""
    plano = "".join(c for c in unicodedata.normalize("NFD", texto.upper()) if not unicodedata.combining(c))
    return "".join(c if " " <= c <= "~" else " " for c in plano)


def _campo(nombre: str, valor: str, ancho: int) -> str:
    v = ascii_sco(valor).rstrip()
    if len(v) > ancho:  # preparar() ya lo debió bloquear o cortar: aquí no se corta nada en silencio
        raise ValueError(f"{nombre} tiene {len(v)} letras y caben {ancho}")
    return v.ljust(ancho)


def _linea(**valores: str) -> str:
    return "".join(_campo(n, valores.get(n, ""), a) for n, a in COLUMNAS)


def valores_guia(orden: Orden, g: Guia) -> dict[str, str]:
    """Los campos de la guía como los recibe ord_erp.prg, sin recortar ni pasar a ASCII. También los usa el
    ingreso directo (ingreso_directo.py)."""
    d = g.datos
    return {
        "nombre": d["nombre"], "direccion": d["direccion"], "barrio": d.get("barrio", ""), "ciudad": d["ciudad"],
        "dpto": d["departamento"], "tipdoc": d.get("tipo_documento", "")[:2],
        "ident": d.get("documento") or d.get("referencia", ""), "tel1": d.get("telefono", ""),
        "tel2": d.get("celular", ""), "oficina": d.get("orden_cliente") or d.get("consecutivo", ""),
        "cod_sec": g.cod_sec, "peso": str(g.peso), "valor": f"{float(g.valor):.2f}",
        # Solo Leonisa la lleva (zona y campaña, igual al comentario)
        "empresa": orden.comentario if orden.entidad.upper().startswith("LEONISA") else "",
        "consecut": d.get("consecutivo", ""), "courrier": g.courrier,
        # Banco: dirdes1 va abreviada y dir_ori / dir_bcs como llegó. Los demás ya la traen abreviada
        "dir_cor": abreviar(d["direccion"], 65) if orden.destino == "bcs" else ""}


def armar(orden: Orden, guias: Sequence[Guia]) -> bytes:
    if not guias or any(g.errores for g in guias):
        raise ValueError("hay guías con errores o no hay guías")
    nombre = "".join(_campo(n, v, a) for n, v, a in (
        ("entidad", orden.entidad, 25), ("servicio", orden.servicio, 15),
        ("cod_ser", orden.cod_ser, 4), ("comentario", orden.comentario, 20)))
    direccion = (f"{orden.llego_en:%Y%m%d%H:%M}{orden.f_radica:%Y%m%d}{orden.f_vence:%Y%m%d}"
                 f"{_campo('historico', orden.historico, 4)}{LETRA_DESTINO[orden.destino]}"
                 f"{'S' if orden.prueba else 'N'}{orden.nro_guia or orden.numero:07d}")
    lineas = [_linea(tip="C", secuencia=str(len(guias)), serial=str(orden.numero),
                     nombre=nombre, direccion=direccion)]
    for n, g in enumerate(guias, start=1):
        lineas.append(_linea(tip="G", secuencia=str(n), serial=g.serial or "", **valores_guia(orden, g)))
    return ("\r\n".join(lineas) + "\r\n").encode("ascii")
