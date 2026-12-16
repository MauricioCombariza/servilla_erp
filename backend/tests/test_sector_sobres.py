"""Sector de Bogotá por dirección. Direcciones inventadas."""
import pytest

from app.services.sector_sobres import (
    corregir_con_historial,
    dir_num_sco,
    direccion_ajustada,
    sector_bogota,
    sector_dir_num,
    version_sur,
)
from app.services.sector_sobres_tabla import RANGOS


def test_tabla_completa():
    assert len(RANGOS) == 597
    assert all(len(r) == 9 and all(len(x) == 9 and x.isdigit() for x in r[1:]) for r in RANGOS)


def test_limite_par_e_impar():
    # A 0, 1M1: de la Cra 10 impar a la Cra 14 par, entre calles 2 y 12Z sur
    assert sector_bogota("CL 5 SUR # 12 - 20") == "A 0, 1M1"
    # A 0, 1M2 empieza en la acera impar de la misma carrera 14
    assert sector_bogota("KR 14 # 5 - 20 SUR") == "A 0, 1M1"
    assert sector_bogota("KR 14 # 5 - 21 SUR") == "A 0, 1M2"


@pytest.mark.parametrize("direccion", ["", None, "FINCA LA ESPERANZA", "CL 900 # 900 - 1"])
def test_sin_sector(direccion):
    assert sector_bogota(direccion) is None


def test_dir_num_invalida():
    assert sector_dir_num("123") is None and sector_dir_num("X" * 18) is None


@pytest.mark.parametrize("direccion, ajustada", [
    ("KR 10 20 30 SUR TO 4 AP 301", "CR 10 20 30 SUR"),
    ("KR 10 20 30 S PI 2", "CR 10 20 30 SUR"),
    ("CL 10 20 30S", "CL 10 20 30 SUR"),
    ("CL 10 SUR KR 20 30", "CL 10 20 30 SUR"),
    ("CL 10 20 30 SUR ESTE AP 2", "CL 10 20 30 SUR ESTE"),
    ("CL 10 20 30 AP 301", "CL 10 20 30"),
])
def test_no_pierde_el_sur(direccion, ajustada):
    assert direccion_ajustada(direccion) == ajustada


def test_lado_de_las_calles_del_sur():
    assert dir_num_sco("CL 10 20 30")[8] == "3"
    assert dir_num_sco("CL 10 20 30 SUR")[8] == "1"
    assert dir_num_sco("KR 10 20 30")[8] == dir_num_sco("KR 10 20 30 SUR")[8] == "1"


def test_historial_completa_el_sur():
    norte, sur = dir_num_sco("CL 10 20 30"), dir_num_sco("CL 10 20 30 SUR")
    assert version_sur(norte) == sur and version_sur(sur) is None
    assert version_sur(dir_num_sco("KR 10 20 30")) == dir_num_sco("KR 10 20 30 SUR")
    assert corregir_con_historial(norte, {sur}) == sur
    assert corregir_con_historial(norte, {sur, norte}) == norte  # existen las dos: no se toca
    assert corregir_con_historial(norte, set()) == norte


def test_la_n_es_numero():
    buena = dir_num_sco("KRA 78A 130 20")
    assert buena
    for danada in ("KRA 78A N 130 20", "KRA 78 A Ñ 130 20", "KRA 78AÑ 130 20"):
        assert dir_num_sco(danada) == buena
