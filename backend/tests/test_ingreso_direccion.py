"""Direcciones inventadas."""
import pytest

from app.services.ingreso_direccion import abreviar


@pytest.mark.parametrize(("larga", "corta"), [
    ("CARRERA 80 # 55 - 65", "CR 80 55 65"),
    ("KRA 80 55 65", "CR 80 55 65"),
    ("CLL 100 N 20 30", "CL 100 N 20 30"),  # en otras ciudades la N puede ser Norte: se conserva
    ("CL 100 Ñ 20 30", "CL 100 20 30"),  # "Nº" dañado
    ("TRANSVERSAL 5 # 10 - 20", "TR 5 10 20"),
    ("CALLE 54 C SUR # 88 I 65 TORRE 4 APTO 1106", "CL 54C SUR 88I 65 APTO 1106 TO 4"),
    ("CARRERA 80 # 55D - 65 SUR CASA G12", "CR 80 55D 65 SUR CS G12"),  # no pierde el número de la casa
    ("CALLE 10 # 20 - 30 CONJUNTO LOS PINOS 2", "CL 10 20 30 CONJUNTO LOS PINOS 2"),  # ni el conjunto
    ("VEREDA EL ROSAL", "VEREDA EL ROSAL"),
])
def test_abrevia_sin_perder_nada(larga, corta):
    assert abreviar(larga, 55) == corta
    assert abreviar(corta, 55) == corta  # la pantalla la vuelve a revisar ya abreviada


def test_no_crece_mas_de_lo_que_cabe():
    justa = "CL 80 55 65CA12 " + "X" * 27
    assert len(justa) == 43 and abreviar(justa, 43) == justa
