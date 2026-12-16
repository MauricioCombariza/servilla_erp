"""Importador del ingreso de órdenes. Todos los datos son inventados."""
import importlib
import io
from pathlib import Path

import pytest
from openpyxl import Workbook

from app.services.ingreso_importador import ArchivoInvalido, Layout, layout_de, leer

COLS = {"nombre": "CLIENTE", "direccion": "DIRECCION", "ciudad": "CIUDAD",
        "departamento": "DEPARTAMENTO", "documento": "DOC"}
FIJO = Layout("ancho_fijo", {"nombre": (1, 10), "direccion": (11, 20), "ciudad": (21, 26),
                             "departamento": (27, 30)}, largo=30)


def _excel(*filas):
    wb = Workbook()
    for f in filas:
        wb.active.append(f)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def test_excel_encabezado_sin_importar_tildes_y_numeros():
    x = _excel(["Cliente", "Dirección", "Ciudad", "Departamento", "Doc"],
               ["Ana  Ruiz", "CL 1 2 3", "CALI", "VALLE", 123.0], [None] * 5)
    [f] = leer(x, Layout("excel", COLS))
    assert f.numero == 2 and not f.errores
    assert f.datos["nombre"] == "Ana Ruiz" and f.datos["documento"] == "123"


def test_excel_columna_ausente_o_repetida():
    with pytest.raises(ArchivoInvalido, match="no está"):
        leer(_excel(["CLIENTE"], ["A"]), Layout("excel", COLS))
    with pytest.raises(ArchivoInvalido, match="repetida"):
        leer(_excel(["CLIENTE", "Cliente"], ["A", "B"]), Layout("excel", {"nombre": "CLIENTE"}))


def test_excel_invalido():
    with pytest.raises(ArchivoInvalido, match="Excel"):
        leer(b"no es excel", Layout("excel", COLS))


def test_delimitado_sin_encabezado_cp1252_y_comillas_literales():
    ly = Layout("delimitado", {"departamento": 1, "ciudad": 2, "nombre": 3, "direccion": 4},
                encabezado=False)
    filas = leer('CUNDINAMARCA  |BOGOTA |"PEÑA|CL 1\nCUNDINAMARCA|BOGOTA|LUZ'.encode("cp1252"), ly)
    assert filas[0].datos["nombre"] == '"PEÑA' and not filas[0].errores
    assert filas[1].errores == ["falta direccion"]


def test_ancho_fijo_y_linea_corrida():
    buena = "ANA PEÑA  CL 1 2 3  CALI  VALL"
    filas = leer(f"{buena}\r\n{buena}X\r\n".encode("cp1252"), FIJO)
    assert filas[0].datos == {"nombre": "ANA PEÑA", "direccion": "CL 1 2 3", "ciudad": "CALI",
                              "departamento": "VALL"}
    assert not filas[0].errores and filas[1].errores == ["la línea mide 31 y debe medir 30"]


def test_byte_sin_definir_en_cp1252_no_corre_los_campos():
    [f] = leer(b"ANA\x81PE\xd1A  CL 1 2 3  CALI  VALL", FIJO)
    assert not f.errores and f.datos["ciudad"] == "CALI"


def test_errores_y_avisos():
    f1, f2, f3 = leer("PE¿A      CL 1      CALI  VALL\nPE¿A      CL 1      CALI  VALL\n"
                      "LUZ       .         CALI  VALL".encode("cp1252"), FIJO)
    assert len(f1.avisos) == 2 and f1.avisos == f2.avisos and not f1.errores
    assert f3.errores == ["direccion no tiene letras ni números"]


def test_archivo_vacio():
    with pytest.raises(ArchivoInvalido, match="no tiene filas"):
        leer(b"\r\n", FIJO)


def test_layout_mal_definido():
    for args in (("excel", {"apellido": "X"}), ("excel", {"nombre": (1, 2)}),
                 ("ancho_fijo", {"nombre": 1})):
        with pytest.raises(ValueError):
            Layout(*args)
    with pytest.raises(ValueError):
        Layout("delimitado", {"nombre": "X"}, encabezado=False)


def test_paquetes_de_leonisa_en_xls():
    """Excel viejo con título y el encabezado en la fila 5, como DetalleRemision.xls."""
    m = importlib.import_module("app.migrations.versions.076_layout_leonisa_paquetes")
    a, b = leer((Path(__file__).parent / "datos" / "paquetes_leonisa.xls").read_bytes(), layout_de(m.DEFINICION))
    assert (a.numero, b.numero) == (6, 7) and not a.errores
    assert a.datos == {"nombre": "ANA PRUEBA", "documento": "123456789", "ciudad": "BOGOTA",
                       "departamento": "CUNDINAMARCA", "barrio": "CENTRO", "direccion": "KRA 1A BIS # 2B 03 PISO 2",
                       "telefono": "3000000000"}


def test_titulo_antes_del_encabezado():
    datos = ["Ana", "CL 1 2 3", "CALI", "VALLE", 1]
    [f] = leer(_excel(["REMISION"], [], list(COLS.values()), datos), Layout("excel", COLS))
    assert f.numero == 4 and f.datos["nombre"] == "Ana"
    # El error habla de la fila que parece encabezado, no del título
    with pytest.raises(ArchivoInvalido, match="«DOC» no está"):
        leer(_excel(["REMISION"], list(COLS.values())[:4], datos[:4]), Layout("excel", COLS))


def test_xls_danado():
    with pytest.raises(ArchivoInvalido, match="dañado"):
        leer(b"\xd0\xcf\x11\xe0" + b"x" * 600, Layout("excel", COLS))
