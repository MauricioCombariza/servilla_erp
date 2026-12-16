"""Direcciones inventadas."""
import pytest

from app.services.ingreso_direccion import abreviar


@pytest.mark.parametrize(("larga", "corta"), [
    ("CARRERA 80 # 55 - 65", "KRA 80 55 65"),
    ("CR 80 55 65", "KRA 80 55 65"),
    ("CALLE 54 C SUR # 88 I 65 TORRE 4 APTO 1106", "CLL 54C SUR 88I 65 APTO 1106 TO 4"),
    ("CARRERA 80 # 55D - 65 SUR CASA G12", "KRA 80 55D 65 SUR CS G12"),  # no pierde el número de la casa
    ("CALLE 10 # 20 - 30 CONJUNTO LOS PINOS 2", "CLL 10 20 30 CONJUNTO LOS PINOS 2"),  # ni el conjunto
    ("VEREDA EL ROSAL", "VEREDA EL ROSAL"),
])
def test_abrevia_sin_perder_nada(larga, corta):
    assert abreviar(larga, 55) == corta
    assert abreviar(corta, 55) == corta  # la pantalla la vuelve a revisar ya abreviada


def test_no_crece_mas_de_lo_que_cabe():
    justa = "CR 80 55 65 " + "X" * 31
    assert len(justa) == 43 and abreviar(justa, 43) == justa
