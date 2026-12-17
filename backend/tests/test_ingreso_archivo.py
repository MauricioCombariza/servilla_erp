"""El archivo que va al SCO. Datos inventados."""
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from app.services.ingreso_archivo import COLUMNAS, Orden, armar, ascii_sco
from app.services.ingreso_preparar import Guia

ORDEN = Orden(124033, "general", "2601", "LEONISA", "ACTIVATE", "11", "Z375 C2701",
              datetime(2026, 12, 15, 8, 5, tzinfo=UTC), date(2026, 12, 16), date(2026, 12, 21))


def _guia(**datos):
    return Guia(2, {"nombre": "Peña Íñigo", "direccion": "CL 1 # 2-3", "ciudad": "BOGOTA",
                    "departamento": "CUNDINAMARCA"} | datos, cod_sec="V15, 12", peso=150, valor="1449")


def _leer(linea):
    out, i = {}, 0
    for n, a in COLUMNAS:
        out[n], i = linea[i:i + a], i + a
    assert i == len(linea)
    return out


def test_archivo():
    lineas = armar(ORDEN, [_guia(), _guia()]).decode("ascii").split("\r\n")
    assert lineas[-1] == "" and len(lineas) == 4
    c, g = _leer(lineas[0]), _leer(lineas[2])
    # Las mismas posiciones que corta ord_erp.prg (desde 1)
    assert (c["tip"], int(c["secuencia"]), int(c["serial"])) == ("C", 2, 124033)
    assert [c["nombre"][a:b].strip() for a, b in ((0, 25), (25, 40), (40, 44), (44, 64))] == [
        "LEONISA", "ACTIVATE", "11", "Z375 C2701"]
    assert c["direccion"].strip() == "2026121508:0520261216202612212601GS0124033"
    assert c["direccion"][29:33] == "2601" and c["direccion"][33:35] == "GS"
    assert (g["nombre"].strip(), g["secuencia"].strip(), g["valor"].strip()) == ("PENA INIGO", "2", "1449.00")


def test_banco_manda_la_direccion_de_las_dos_formas():
    g = _guia(direccion="KR 7 57 A 05")
    banco = _leer(armar(replace(ORDEN, destino="bcs"), [g]).decode("ascii").split("\r\n")[1])
    assert (banco["direccion"].strip(), banco["dir_cor"].strip()) == ("KR 7 57 A 05", "CR 7 57A 05")
    assert _leer(armar(ORDEN, [g]).decode("ascii").split("\r\n")[1])["dir_cor"].strip() == ""


def test_no_corta_en_silencio_ni_acepta_errores():
    with pytest.raises(ValueError, match="nombre tiene 66"):
        armar(ORDEN, [_guia(nombre="A" * 66)])
    mala = _guia()
    mala.errores.append("falta algo")
    for guias in ([], [mala]):
        with pytest.raises(ValueError, match="guías"):
            armar(ORDEN, guias)


def test_ascii():
    assert ascii_sco("Muñoz Güiza ¿?") == "MUNOZ GUIZA  ?"
