"""Sector, tarifa y serial de las guías antes de enviarlas. Datos inventados."""
from decimal import Decimal

from app.services.ingreso_importador import Fila
from app.services.ingreso_preparar import Guia, ordenar, preparar
from app.services.ingreso_reglas import Tarifa

TARIFAS = [Tarifa(50, Decimal("721.75"), zona="bogota"), Tarifa(50, Decimal("801.08"), zona="resto"),
           Tarifa(200, Decimal("887.40"), destino="serial_cliente")]


def _filas(*filas):
    return [Fila(n, {"nombre": "ANA", "direccion": "CL 1", "ciudad": c, "departamento": d,
                     "guia_cliente": g}) for n, (c, d, g) in enumerate(filas, start=2)]


def _preparar(filas, destino="general", **kw):
    return preparar(filas, destino=destino, entidad="CLIENTE X", servicio="SOBRES", tarifas=TARIFAS,
                    cundinamarca={"CHIA": "_CHIA"}, **kw)


def test_sector_y_tarifa():
    g = _preparar(_filas(("CALI", "VALLE DEL CAU", ""), ("CHIA", "CUNDINAMARCA", ""),
                         ("APULO", "CUNDINAMARCA", ""), ("BOGOTA", "CUNDINAMARCA", ""),
                         ("MITU", "VAUPES", "")))
    assert [x.cod_sec for x in g] == ["_VALLE", "_CHIA", "", "", ""]
    assert [len(x.avisos) for x in g] == [0, 0, 1, 1, 1]
    assert [x.valor for x in g] == ["801.08", "801.08", "801.08", "721.75", "801.08"]
    assert all(x.serial is None and not x.errores for x in g)


def test_serial_del_cliente():
    g = _preparar(_filas(*(("BOGOTA", "CUNDINAMARCA", s) for s in
                           ("1000000000001", "", "10-2", "1000000000003", "1000000000003",
                            "1000000000004"))),
                  destino="serial_cliente", seriales_usados=["1000000000004"])
    assert g[0].serial == "1000000000001" and not g[0].errores and g[0].valor == "887.40"
    assert [x.errores[0].split()[-1] for x in g[1:]] == [
        "cliente", "números", "archivo", "archivo", "ingresada"]


def test_sin_tarifa_bloquea():
    [g] = preparar(_filas(("CALI", "VALLE", "")), destino="general", entidad="X", servicio="Y",
                   tarifas=[], cundinamarca={})
    assert g.errores == ["no hay tarifa para este cliente y servicio"]


def test_anchos_del_sco():
    justa, larga = _filas(("CALI", "VALLE", ""), ("GUADALAJARA DE BUGA", "VALLE", ""))
    justa.datos |= {"nombre": "A" * 50, "direccion": "B" * 55}
    larga.datos |= {"direccion": "B" * 56}
    a, b = _preparar([justa, larga])
    assert not a.errores and not a.avisos
    assert b.errores == ["direccion tiene 56 letras y en el SCO caben 55"]
    assert b.datos["ciudad"] == "GUADALAJARA DE" and b.avisos == ["ciudad se corta a 15 letras"]
    assert larga.datos["ciudad"] == "GUADALAJARA DE BUGA"


def test_anchos_segun_el_historico():
    def una(destino):
        [f] = _filas(("CALI", "VALLE", "1000000000001"))
        f.datos |= {"nombre": "A" * 40, "direccion": "B" * 50}
        return _preparar([f], destino=destino)[0]

    assert not una("general").errores and not una("general").avisos
    banco = una("bcs")  # el texto completo va en NOM_BCS y DIR_BCS
    assert not banco.errores and not banco.avisos and len(banco.datos["nombre"]) == 40
    cliente = una("serial_cliente")
    assert cliente.errores == ["direccion tiene 50 letras y en el SCO caben 43"]
    assert len(cliente.datos["nombre"]) == 30 and cliente.avisos == ["nombre se corta a 30 letras"]


def test_serial_del_cliente_muy_largo():
    [g] = _preparar(_filas(("CALI", "VALLE", "1" * 17)), destino="serial_cliente")
    assert g.errores == ["la guía del cliente tiene más de 16 números"]


def test_documento_del_banco_sin_ceros_de_relleno():
    datos = {"nombre": "ANA", "direccion": "CL 10 20 30", "ciudad": "TUNJA", "departamento": "BOYACA"}
    filas = [Fila(1, {**datos, "documento": "0" * 28 + "0123"}), Fila(2, {**datos, "documento": "1" * 21})]
    a, b = preparar(filas, destino="bcs", entidad="BANCO", servicio="X", cundinamarca={},
                    tarifas=[Tarifa(50, Decimal("1"))])
    assert a.datos["documento"] == "0000000000123" and not a.errores
    assert b.errores == ["documento tiene 21 letras y en el SCO caben 20"]  # cortado sería de otra persona


def test_referencia_en_guia8851_tiene_17():
    datos = {"nombre": "ANA", "direccion": "CL 10 20 30", "ciudad": "TUNJA", "departamento": "BOYACA",
             "guia_cliente": "1", "referencia": "R" * 18}
    comun = {"entidad": "X", "servicio": "X", "cundinamarca": {}, "tarifas": [Tarifa(50, Decimal("1"))]}
    (c,) = preparar([Fila(1, dict(datos))], destino="serial_cliente", **comun)
    (g,) = preparar([Fila(1, dict(datos))], destino="general", **comun)
    assert c.errores == ["referencia tiene 18 letras y en el SCO caben 17"] and not g.errores


def test_por_sector_las_que_no_tienen_van_al_final():
    guias = [Guia(n, {}, cod_sec=s) for n, s in ((1, "V15, 12"), (2, ""), (3, "A 5, 8AM1"), (4, "V15, 12"))]
    assert [g.numero for g in ordenar(guias, "sector")] == [3, 1, 4, 2]
    assert [g.numero for g in ordenar(guias, "archivo")] == [1, 2, 3, 4]


def test_abrevia_la_direccion_menos_la_del_banco():
    datos = {"nombre": "ANA", "direccion": "CARRERA 80 # 55 - 65", "ciudad": "TUNJA", "departamento": "BOYACA",
             "guia_cliente": "1"}
    comun = {"entidad": "X", "servicio": "X", "cundinamarca": {}, "tarifas": [Tarifa(50, Decimal("1"))]}
    dirs = [preparar([Fila(1, dict(datos))], destino=d, **comun)[0].datos["direccion"]
            for d in ("general", "serial_cliente", "bcs")]
    assert dirs == ["CR 80 55 65", "CR 80 55 65", "CARRERA 80 # 55 - 65"]
