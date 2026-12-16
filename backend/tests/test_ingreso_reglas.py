"""Reglas del ingreso de órdenes (services/ingreso_reglas.py). No usan la base."""
from datetime import date, datetime
from decimal import Decimal

import pytest

from app.services import ingreso_reglas as r


# Extremos de los rangos medidos en legacy.* el 2026-12-01 (guia8853 y guia2601)
@pytest.mark.parametrize("serial", ["1663759014", "1674416265", "9006766491"])
def test_digito_de_seriales_reales(serial):
    assert r.serial_valido(serial)


def test_serial_invalido():
    assert not r.serial_valido("1663759015")
    assert not r.serial_valido("166375901")
    assert not r.serial_valido("16637590A4")
    with pytest.raises(ValueError):
        r.digito_verificador("12")


def test_seriales_desde_salta_a_la_decena_mas_100():
    s = r.seriales_desde("9006766491", 3)
    assert [x[:9] for x in s] == ["900676741", "900676742", "900676743"]
    assert all(r.serial_valido(x) for x in s)


@pytest.mark.parametrize("ahora, esperada", [
    (datetime(2026, 12, 15, 4, 59), date(2026, 12, 15)),   # martes de madrugada
    (datetime(2026, 12, 15, 5, 0), date(2026, 12, 16)),
    (datetime(2026, 12, 18, 10, 0), date(2026, 12, 19)),   # viernes → sábado, como el SCO
    (datetime(2026, 12, 19, 10, 0), date(2026, 12, 21)),   # sábado → lunes
    (datetime(2026, 12, 20, 10, 0), date(2026, 12, 21)),   # domingo → lunes
])
def test_fecha_radicacion(ahora, esperada):
    assert r.fecha_radicacion(ahora) == esperada


@pytest.mark.parametrize("dpto, sector", [
    ("ANTIOQUIA", "_ANTIOQ"), ("Atlántico", "_ATLANT"), ("Chocó", "_CHOCO"), ("CORDOBA", "_CORDOB"),
    ("La Guajira", "_GUAJIR"), ("NORTE DE SANTANDER", "_NORTE"), ("SANTANDER", "_SANTAN"),
    ("VALLE DEL CAUCA", "_VALLE"), ("CAUCA", "_CAUCA"), ("CAQUETA", "_CAQUET"),
])
def test_sector_por_departamento(dpto, sector):
    assert r.sector_por_departamento(dpto) == sector


@pytest.mark.parametrize("dpto", ["", None, "BOGOTA D.C.", "CUNDINAMARCA", "VAUPES",
                                  "VICHADA", "SAN ANDRES"])
def test_departamentos_sin_sector_en_el_legado(dpto):
    assert r.sector_por_departamento(dpto) is None


T = [  # las mismas que siembra la migración 075
    r.Tarifa(50, Decimal("721.75"), zona="bogota"), r.Tarifa(50, Decimal("801.08"), zona="resto"),
    r.Tarifa(250, Decimal(3169), entidad="LEONISA", servicio="PAQUETES"),
    r.Tarifa(200, Decimal("887.40"), destino="serial_cliente"),
]


@pytest.mark.parametrize(("args", "valor"), [
    (("general", "CLIENTE X", "SOBRES", "Bogotá D.C."), "721.75"),
    (("bcs", "CLIENTE X", "SOBRES", "CALI"), "801.08"),
    (("general", "LEONISA S.A.", "PAQUETES", "BOGOTA"), "3169"),
    (("general", "LEONISA", "OTRO", "BOGOTA"), "721.75"),
    (("serial_cliente", "PRONTICOURRIER", "NOTIFICACIONES", "BOGOTA"), "887.40"),
])
def test_tarifas(args, valor):
    t = r.tarifa(T, *args)
    assert t is not None and t.valor == Decimal(valor)


def test_sin_tarifa():
    assert r.tarifa([], "general", "X", "Y", "CALI") is None


def test_normalizar_conserva_la_enie():
    assert r.normalizar("  nariño   bogotá ") == "NARIÑO BOGOTA"


@pytest.mark.parametrize(("dpto", "sector"), [
    ("RISARALDA", "_RISARA"), ("Quindío", "_QUINDI"), ("SUCRE", "_SUCRE"), ("NARIÑO", "_NARINO"),
    ("NARINO", "_NARINO"), ("VALLE DEL CAU", "_VALLE"), ("NORTE DE SANT", "_NORTE"),
])
def test_sector_de_las_ordenes_de_ejemplo(dpto, sector):
    """Los dos últimos llegan cortados a 13 letras en los archivos del Banco."""
    assert r.sector_por_departamento(dpto) == sector


def test_el_serial_de_una_orden_sigue_al_de_la_anterior():
    # Último de la 124015 → primero de la 124016 (guia8853); 124016 tiene 95 guías
    seriales = r.seriales_desde("1674619048", 95)
    assert (seriales[0], seriales[-1]) == ("1674620013", "1674620952")


def test_sector_de_cundinamarca_por_municipio():
    s = r.sectores_cundinamarca([
        ("BOGOTA", "_EXCLUIR"), ("MOSQUERA", "_MOSQUE"), ("NARI¥O", "_NARI¥O"), ("CHIA", "_CHIA "),
        ("CHIA", "_CHIA"), ("DOBLE", "_A"), ("DOBLE", "_B"), ("", "_X"),
    ])
    assert s == {"SOACHA": "A_SOACHA_1", "MOSQUERA": "_MOSQUE", "NARINO": "_NARI¥O", "CHIA": "_CHIA"}
    assert r.clave_municipio("Mosquera - CMAR") == "MOSQUERA"
    assert r.clave_municipio("SAN FRANCISCO -") == "SAN FRANCISCO"
    assert r.clave_municipio("NARIÑO - CMARCA") == r.clave_municipio("NARI¥O")


@pytest.mark.parametrize(("dpto", "courrier"), [
    ("BOGOTA D.C.", "SERVILLA"), ("VALLE DEL CAU", "PRINDEL"), ("ATLÁNTICO", "LECTA"),
    ("NORTE DE SANT", "ENVIGOEX"), ("SANTANDER", "J.R.G."), ("VAUPES", None), ("", None)])
def test_courrier_del_banco(dpto, courrier):
    assert r.courrier_banco(dpto) == courrier


@pytest.mark.parametrize(("ciudad", "courrier", "sector"), [
    ("SOACHA", "SERVILLA", "A_SOACHA_1"), ("GIRARDOT", "PRINDEL", "_GIRARDOT"), ("TOCAIMA", "PRINDEL", "_TOCAIMA"),
    ("ZIPAQUIRÁ", "LECTA", "_ZIPAQUIRA"), ("FACATATIVA", "LECTA", "_FACATATIV"), ("LA CALERA", "LECTA", "_LA CALERA"),
    ("FUSAGASUGA", "LECTA", "_CUNDIN"), ("MOSQUERA - CMAR", "LECTA", "_MOSQUE")])
def test_cundinamarca_en_el_banco(ciudad, courrier, sector):
    sec_uni = {"SOACHA": "A_SOACHA_1", "MOSQUERA": "_MOSQUE", "FUSAGASUGA": "_FUSAGA"}
    assert r.courrier_banco("CUNDINAMARCA", ciudad) == courrier
    assert r.sector_cundinamarca_banco(ciudad, sec_uni) == sector
