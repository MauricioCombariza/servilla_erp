"""Lectura de los archivos que mandan los clientes para el ingreso de órdenes.

Tres formas: Excel, texto delimitado y texto de ancho fijo. Las columnas de cada cliente se describen
una vez en un `Layout`. Aquí no se toca la base ni se registra ningún valor: los archivos traen datos
personales, así que los errores solo dicen fila y campo.
"""
from __future__ import annotations

import csv
import io
import re
import zipfile
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal

import xlrd
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from app.services.ingreso_reglas import normalizar

CAMPOS = ("nombre", "direccion", "barrio", "ciudad", "departamento", "telefono", "celular",
          "tipo_documento", "documento", "referencia", "guia_cliente", "orden_cliente", "producto",
          "consecutivo")
OBLIGATORIOS = ("nombre", "direccion", "ciudad", "departamento")
MAX_FILAS = 50_000
MAX_TITULOS = 20  # filas con título que puede haber antes del encabezado
_XLS = b"\xd0\xcf\x11\xe0"  # firma del Excel viejo

# Nombre de columna o posición desde 1 (Excel y delimitado), o (inicio, fin) desde 1 (ancho fijo).
Columna = str | int | tuple[int, int]


class ArchivoInvalido(ValueError):
    """El archivo no se puede leer con ese layout. El mensaje se muestra en pantalla."""


@dataclass(frozen=True)
class Layout:
    tipo: Literal["excel", "delimitado", "ancho_fijo"]
    columnas: dict[str, Columna]
    separador: str = "|"
    encabezado: bool = True
    largo: int | None = None  # ancho fijo: largo exacto de cada línea

    def __post_init__(self) -> None:
        if sobran := set(self.columnas) - set(CAMPOS):
            raise ValueError(f"campos desconocidos: {', '.join(sorted(sobran))}")
        for col in self.columnas.values():
            if isinstance(col, tuple) != (self.tipo == "ancho_fijo"):
                raise ValueError("las posiciones (inicio, fin) son solo para ancho fijo")
            if isinstance(col, str) and not self.encabezado:
                raise ValueError("sin encabezado las columnas van por posición")


def layout_de(definicion: dict) -> Layout:
    """De operacion.layouts_cliente.definicion (jsonb): las posiciones llegan como [inicio, fin].
    Lanza ValueError con el motivo si no sirve."""
    columnas = {c: tuple(v) if isinstance(v, list) else v for c, v in definicion["columnas"].items()}
    for campo, v in columnas.items():
        if isinstance(v, tuple) and not (len(v) == 2 and 1 <= v[0] <= v[1]):
            raise ValueError(f"las posiciones de {campo} no son válidas")
        if isinstance(v, int) and v < 1:
            raise ValueError(f"la columna de {campo} debe ser 1 o más")
    if faltan := [c for c in OBLIGATORIOS if c not in columnas]:
        raise ValueError(f"falta decir dónde está: {', '.join(faltan)}")
    if definicion["tipo"] == "delimitado" and len(definicion.get("separador", "|")) != 1:
        raise ValueError("el separador debe ser un solo carácter")
    return Layout(**{**definicion, "columnas": columnas})


@dataclass
class Fila:
    numero: int  # la del archivo, desde 1, contando el encabezado
    datos: dict[str, str]
    errores: list[str] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)


def _texto(valor: object) -> str:
    if valor is None:
        return ""
    if isinstance(valor, datetime | date):
        return valor.strftime("%Y-%m-%d")
    if isinstance(valor, float) and valor.is_integer():
        valor = int(valor)  # Excel guarda cédulas y teléfonos como 123.0
    return " ".join(str(valor).split())


def _decodificar(contenido: bytes) -> str:
    try:
        return contenido.decode("utf-8-sig")
    except UnicodeDecodeError:
        # latin-1 para los cinco bytes que cp1252 no define: nunca falla ni pierde la fila
        return "".join(bytes([b]).decode("cp1252", "ignore") or chr(b) for b in contenido)


def _lineas(contenido: bytes) -> list[str]:
    # splitlines() cortaría también en caracteres como \x85
    return [ln.rstrip("\r") for ln in _decodificar(contenido).replace("\x1a", "").split("\n")]


def _tabla_xls(contenido: bytes) -> Iterator[tuple[int, list[str]]]:
    try:
        libro = xlrd.open_workbook(file_contents=contenido, logfile=io.StringIO())
        hojas = [h for h in libro.sheets() if h.visibility == 0]
    except Exception as e:  # xlrd no tiene un error común para los archivos dañados o con clave
        raise ArchivoInvalido("el archivo .xls está dañado o tiene clave") from e
    if not hojas:
        raise ArchivoInvalido("el Excel no tiene hojas visibles")

    def valor(celda: xlrd.sheet.Cell) -> object:
        if celda.ctype == xlrd.XL_CELL_DATE:
            try:
                return xlrd.xldate_as_datetime(celda.value, libro.datemode)
            except (ValueError, OverflowError):
                return celda.value
        return None if celda.ctype == xlrd.XL_CELL_ERROR else celda.value

    for n in range(hojas[0].nrows):
        yield n + 1, [_texto(valor(c)) for c in hojas[0].row(n)]


def _tabla_excel(contenido: bytes) -> Iterator[tuple[int, list[str]]]:
    if contenido.startswith(_XLS):
        yield from _tabla_xls(contenido)
        return
    try:
        libro = load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
    except (InvalidFileException, zipfile.BadZipFile, KeyError, ValueError) as e:
        raise ArchivoInvalido("el archivo no es un Excel válido") from e
    try:
        hojas = [h for h in libro.worksheets if h.sheet_state == "visible"]
        if not hojas:
            raise ArchivoInvalido("el Excel no tiene hojas visibles")
        for n, fila in enumerate(hojas[0].iter_rows(values_only=True), start=1):
            yield n, [_texto(v) for v in fila]
    finally:
        libro.close()


def _tabla_delimitada(contenido: bytes, separador: str) -> Iterator[tuple[int, list[str]]]:
    # Las comillas solo agrupan en CSV; con | o tabulador son parte del texto
    comillas = csv.QUOTE_MINIMAL if separador in ",;" else csv.QUOTE_NONE
    lector = csv.reader(_lineas(contenido), delimiter=separador, quoting=comillas)
    try:
        for fila in lector:
            yield lector.line_num, [_texto(v) for v in fila]
    except csv.Error as e:
        raise ArchivoInvalido(f"línea {lector.line_num}: no se pudo separar en columnas") from e


def _posiciones(layout: Layout, encabezado: list[str] | None) -> dict[str, int]:
    nombres = [normalizar(h) for h in encabezado or []]
    out = {}
    for campo, col in layout.columnas.items():
        if isinstance(col, int):
            out[campo] = col - 1
        elif nombres.count(normalizar(str(col))) == 1:
            out[campo] = nombres.index(normalizar(str(col)))
        else:
            motivo = "está repetida" if normalizar(str(col)) in nombres else "no está"
            raise ArchivoInvalido(f"la columna «{col}» {motivo} en el encabezado")
    return out


def _filas_tabla(tabla: Iterable[tuple[int, list[str]]], layout: Layout) -> Iterator[Fila]:
    posiciones = None if layout.encabezado else _posiciones(layout, None)
    titulos, falla = 0, None
    for numero, celdas in tabla:
        if not any(celdas):
            continue
        if posiciones is None:
            # Algunos Excel traen un título antes del encabezado. Si ninguna fila sirve, se muestra lo que le
            # faltó a la que más columnas tiene, que es la que parece encabezado
            try:
                posiciones = _posiciones(layout, celdas)
            except ArchivoInvalido as e:
                titulos += 1
                if falla is None or sum(map(bool, celdas)) > falla[0]:
                    falla = (sum(map(bool, celdas)), e)
                if layout.tipo != "excel" or titulos == MAX_TITULOS:
                    raise falla[1] from None
            continue
        yield Fila(numero, {c: celdas[i] if i < len(celdas) else ""
                            for c, i in posiciones.items()})
    if posiciones is None and falla:
        raise falla[1]


def _filas_ancho_fijo(contenido: bytes, layout: Layout) -> Iterator[Fila]:
    for numero, linea in enumerate(_lineas(contenido), start=1):
        if not linea.strip():
            continue
        fila = Fila(numero, {c: _texto(linea[col[0] - 1:col[1]])
                             for c, col in layout.columnas.items() if isinstance(col, tuple)})
        if layout.largo and len(linea) != layout.largo:
            # Con un carácter de más o de menos, todos los campos siguientes quedan corridos
            fila.errores.append(f"la línea mide {len(linea)} y debe medir {layout.largo}")
        yield fila


def _revisar(fila: Fila) -> None:
    for campo in OBLIGATORIOS:
        valor = fila.datos.get(campo, "")
        if not valor:
            fila.errores.append(f"falta {campo}")
        elif not any(ch.isalnum() for ch in valor):
            fila.errores.append(f"{campo} no tiene letras ni números")
    for campo in ("nombre", "direccion", "barrio", "ciudad"):
        if re.search(r"[¿?�]", fila.datos.get(campo, "")):
            fila.avisos.append(f"{campo} trae un carácter dañado (posible Ñ o tilde)")


def revisar(filas: list[Fila]) -> list[Fila]:
    """Errores y avisos de cada fila. Sirve igual para el archivo y para lo digitado o corregido."""
    for fila in filas:
        _revisar(fila)

    def clave(f: Fila) -> tuple[str, ...]:
        return tuple(normalizar(f.datos.get(c)) for c in ("nombre", "direccion", "ciudad"))

    veces = Counter(clave(f) for f in filas)
    for fila in filas:
        if all(clave(fila)) and veces[clave(fila)] > 1:
            fila.avisos.append(f"destinatario repetido ({veces[clave(fila)]} veces)")
    return filas


def leer(contenido: bytes, layout: Layout) -> list[Fila]:
    """Todas las filas con dato, en el orden del archivo, con sus errores y avisos."""
    if layout.tipo == "excel":
        filas = _filas_tabla(_tabla_excel(contenido), layout)
    elif layout.tipo == "delimitado":
        filas = _filas_tabla(_tabla_delimitada(contenido, layout.separador), layout)
    else:
        filas = _filas_ancho_fijo(contenido, layout)

    out: list[Fila] = []
    for fila in filas:
        if len(out) == MAX_FILAS:
            raise ArchivoInvalido(f"el archivo tiene más de {MAX_FILAS} filas")
        out.append(fila)
    if not out:
        raise ArchivoInvalido("el archivo no tiene filas con datos")
    return revisar(out)
