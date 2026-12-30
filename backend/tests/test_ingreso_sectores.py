"""Corregir el sector de una guía ya ingresada directo. Datos inventados."""
import pytest
from sqlalchemy import text

from app.config import settings
from app.services import ingreso_sectores
from app.services.ingreso_directo import NoSePuede
from tests.test_ingreso_api import api, crear, filas  # noqa: F401  (fixture)
from tests.test_ingreso_directo import RUTA, _devuelta_dos_veces, _guias, directo  # noqa: F401  (fixture)


@pytest.fixture
async def sin_sector(directo):
    """Una orden de dos guías; la segunda entró sin sector."""
    client, cab, db = directo
    await db.execute(text("INSERT INTO legacy.sec_uni VALUES (1, false, 'BOGOTA', 'BOGOTA', 'R 9, 9M9', '7', '3', 'X')"))
    i = (await crear(directo)).json()["id"]
    await _vaciar(db, i, 2)
    return client, cab, db, i


async def _vaciar(db, i, n):
    await db.execute(text("UPDATE operacion.guias SET cod_sec = '' WHERE orden = '900100' AND secuencia = :n"), {"n": n})
    await db.execute(text("UPDATE operacion.ingreso_guias SET sector_arrastre = '' WHERE ingreso_id = :i AND secuencia = :n"),
                     {"i": i, "n": n})


async def _poner(x, secuencias, sector):
    return await x[0].post(f"{RUTA}/{x[3]}/sectores", headers=x[1], json={"secuencias": secuencias, "sector": sector})


async def _lista(x, **params):
    return (await x[0].get(f"{RUTA}/{x[3]}/sectores", headers=x[1], params=params)).json()


async def _historial(x):
    return next(o for o in (await x[0].get(RUTA, headers=x[1])).json() if o["id"] == x[3])


async def test_lista_y_deja_el_acceso(sin_sector):
    _, _, db, _ = sin_sector
    r = await _lista(sin_sector)
    assert (r["sin_sector"], r["impresa"]) == (1, False)
    g = (await _guias(db))[1]
    assert [(x["secuencia"], x["serial"], x["direccion"], x["sector"], x["se_puede"]) for x in r["guias"]] == [
        (2, g.serial, "CL 10 20 30 SUR", "", True)]
    assert set(r["guias"][0]) == {"secuencia", "serial", "ciudad", "barrio", "direccion", "sector", "se_puede"}
    a = (await db.execute(text("SELECT * FROM audit.accesos WHERE recurso = 'ingreso_sectores'"))).one()
    assert (a.resultados, a.detalle["modo"], a.detalle["termino"], a.detalle["seriales"]) == (
        1, "sin_sector", "900100", [g.serial])
    assert (await _historial(sin_sector))["sin_sector"] == 1


async def test_buscar_por_numero_o_serial(sin_sector):
    s = (await _guias(sin_sector[2]))[0].serial
    for b in ("1", s, f"0{s}"):
        r = await _lista(sin_sector, buscar=b)
        assert [x["serial"] for x in r["guias"]] == [s] and r["sin_sector"] == 1
    assert (await _lista(sin_sector, buscar="99"))["guias"] == []


async def test_cambia_sector_caja_y_queda_quien(sin_sector):
    client, cab, db, i = sin_sector
    assert (await _poner(sin_sector, [2], "r 9, 9m9 ")).status_code == 204
    g = (await _guias(db))[1]
    assert (g.cod_sec, g.retorno) == ("R 9, 9M9", "i")
    x = (await db.execute(text("SELECT * FROM operacion.ingreso_guias WHERE ingreso_id = :i AND secuencia = 2"), {"i": i})).one()
    assert (x.sector_arrastre, x.barrd2) == ("R 9, 9M9", "CJ:7  C3")
    m = (await db.execute(text("SELECT * FROM operacion.movimientos_guia WHERE tipo = 'ajuste'"))).one()
    assert (m.antes["cod_sec"], m.despues["cod_sec"], m.usuario_id is not None) == ("", "R 9, 9M9", True)
    assert (await _lista(sin_sector))["guias"] == [] and (await _historial(sin_sector))["sin_sector"] == 0


async def test_vuelve_a_calcular_la_ruta(sin_sector):
    db = sin_sector[2]
    await db.execute(text("CREATE TABLE legacy.bas_eje (_recno integer, _borrado boolean, ciudad1 text, cod_sec text, eje text, ruta text)"))
    await db.execute(text("INSERT INTO legacy.bas_eje VALUES (1, false, 'BOGOTA D.C.', 'R 9, 9', 'CL 10 20 30 SUR', 'RUTA7')"))
    assert (await _poner(sin_sector, [2], "R 9, 9M9")).status_code == 204
    g = await _guias(db)
    assert g[1].ruta == "RUTA7" and g[0].ruta != "RUTA7"


async def test_impresion_avisa(sin_sector):
    client, cab, _, _ = sin_sector
    r = (await client.get(f"{RUTA}/impresion/900100", headers=cab)).json()
    assert (r["sin_sector"], r["pendiente"]) == (1, None)
    assert (await client.get(f"{RUTA}/impresion/900100/pdf", headers=cab, params={"formato": "prueba"})).status_code == 200
    assert (await _lista(sin_sector))["impresa"]


@pytest.mark.parametrize("sector, dice", [("NOEXISTE", "no existe"), ("*DEV_ 1", "propia lista")])
async def test_sector_que_no_sirve(sin_sector, sector, dice):
    c = await sin_sector[2].connection()
    with pytest.raises(NoSePuede, match=dice):
        await ingreso_sectores.cambiar(c, sin_sector[3], [2], sector, usuario_id=None)


async def test_ya_en_cajonera_no_cambia_ninguna(sin_sector):
    db = sin_sector[2]
    await db.execute(text("UPDATE operacion.guias SET retorno = 'j' WHERE orden = '900100' AND secuencia = 1"))
    assert not (await _lista(sin_sector, buscar="1"))["guias"][0]["se_puede"]
    antes = [g.cod_sec for g in await _guias(db)]
    c = await db.connection()
    sp = await c.begin_nested()
    with pytest.raises(NoSePuede, match="1 guías ya pasaron"):
        await ingreso_sectores.cambiar(c, sin_sector[3], [1, 2], "R 9, 9M9", usuario_id=None)
    await sp.rollback()
    assert [g.cod_sec for g in await _guias(db)] == antes
    with pytest.raises(NoSePuede, match="no es de esta orden"):
        await ingreso_sectores.cambiar(c, sin_sector[3], [2, 99], "R 9, 9M9", usuario_id=None)


async def test_con_devolucion_por_revisar(directo):
    """El sector que se ponga es el que conserva si no se devuelve; ya devuelta, no se cambia aquí."""
    client, cab, db = directo
    await db.execute(text("INSERT INTO legacy.sec_uni VALUES (1, false, 'BOGOTA', 'BOGOTA', 'R 9, 9M9', '7', '3', 'X')"))
    await _devuelta_dos_veces(db)
    x = (*directo, (await crear(directo)).json()["id"])
    assert (await _poner(x, [1], "R 9, 9M9")).status_code == 204

    async def decidir(devolver):
        return await client.post(f"{RUTA}/{x[3]}/devoluciones", headers=cab, json={"secuencias": [1], "devolver": devolver})
    assert (await decidir(True)).status_code == 204
    with pytest.raises(NoSePuede, match="Ver devoluciones"):
        await ingreso_sectores.cambiar(await db.connection(), x[3], [1], "R 9, 9M9", usuario_id=None)
    assert (await decidir(False)).status_code == 204
    assert (await _guias(db))[0].cod_sec == "R 9, 9M9"


async def test_las_del_sco_no(api):  # noqa: F811
    assert settings.escritura_directa == "no"
    client, cab, _ = api
    i = (await crear(api)).json()["id"]
    r = await client.get(f"{RUTA}/{i}/sectores", headers=cab)
    assert r.status_code == 409 and "SCO" in r.json()["detail"]
