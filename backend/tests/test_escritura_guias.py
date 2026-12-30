"""Cambios de estado que escribe el ERP: bloqueo, estado esperado, movimientos y deshacer."""
import asyncio
from datetime import date

import pytest
from sqlalchemy import text

from app.config import settings
from app.database import engine
from app.services import escritura_guias as eg
from app.services import gestion_guias

pytestmark = pytest.mark.skipif(settings.environment != "test", reason="borra tablas: solo en bases de prueba")

LLEVA = {"retorno": "l", "cod_mot": "75", "motivo": "Lleva Mensajero", "cod_men": "0123",
         "f_lleva": date(2026, 12, 30), "planilla": "111740"}
CAJONERA = {"retorno": ["j"], "ret_esc": ["i"]}


async def _limpiar():
    async with engine.begin() as c:
        await c.execute(text("TRUNCATE operacion.guias, operacion.movimientos_guia"))


@pytest.fixture(autouse=True)
async def guias(monkeypatch):
    monkeypatch.setattr(settings, "escritura_directa", "si")
    await _limpiar()
    async with engine.begin() as c:
        await c.execute(text("""
            INSERT INTO operacion.guias (serial, origen, tabla_legacy, recno_legacy, hash_legacy, retorno, ret_esc,
                                         cod_mot, planilla, f_emi, no_entidad, orden)
            VALUES ('E1', 'erp', NULL, NULL, NULL, 'j', 'i', '71', NULL, current_date, 'CLIENTE X', '125001'),
                   ('E2', 'erp', NULL, NULL, NULL, 'l', 'i', '75', '111700', current_date, 'CLIENTE X', '125001'),
                   ('S1', 'sco', 'guia2601', 1, 0, 'j ', 'i', '71', '', current_date, 'CLIENTE X', '125001')"""))
    yield
    await _limpiar()


async def _cambiar(seriales, valores=LLEVA, espera=CAJONERA, **k):
    async with engine.begin() as c:
        return await eg.cambiar(c, seriales, valores, tipo="lleva", espera=espera, usuario_id=None, **k)


async def _guia(serial):
    async with engine.connect() as c:
        return (await c.execute(text("SELECT * FROM operacion.guias WHERE serial = :s"), {"s": serial})).one()


async def test_aplica_omite_y_anota():
    r = await _cambiar(["E1", " S1", "E2", "NOEXISTE", "E1"], planilla="111740")
    assert (r.aplicadas, r.omitidas) == (["E1", "S1"], ["E2", "NOEXISTE"])
    s1 = await _guia("S1")
    assert (s1.origen, s1.retorno, s1.planilla, s1.f_lleva) == ("erp", "l", "111740", date(2026, 12, 30))
    assert (await _guia("E2")).planilla == "111700"
    async with engine.connect() as c:
        m = (await c.execute(text("SELECT * FROM operacion.movimientos_guia WHERE serial = 'S1'"))).one()
    assert m.antes["retorno"] == "j " and m.antes["f_lleva"] is None
    assert m.despues["f_lleva"] == "2026-12-30" and m.grupo == r.grupo and m.planilla == "111740"


async def test_piloto_no_toca_las_del_sco_y_apagada_no_escribe(monkeypatch):
    monkeypatch.setattr(settings, "escritura_directa", "piloto")
    r = await _cambiar(["E1", "S1"])
    assert (r.aplicadas, r.omitidas) == (["E1"], ["S1"])
    assert (await _guia("S1")).origen == "sco"
    monkeypatch.setattr(settings, "escritura_directa", "no")
    with pytest.raises(eg.EscrituraApagada):
        await _cambiar(["E1"])
    with pytest.raises(eg.EscrituraApagada):
        async with engine.begin() as c:
            await eg.deshacer(c, r.grupo, usuario_id=None)


async def test_deshacer_devuelve_el_estado_exacto():
    antes = await _guia("S1")
    r = await _cambiar(["E1", "S1"])
    async with engine.begin() as c:
        d = await eg.deshacer(c, r.grupo, usuario_id=None)
    assert d.aplicadas == ["E1", "S1"]
    despues = await _guia("S1")
    assert [getattr(antes, x) for x in eg.CAMPOS] == [getattr(despues, x) for x in eg.CAMPOS]
    async with engine.begin() as c:  # una sola vez, y el deshacer no se deshace
        assert (await eg.deshacer(c, r.grupo, usuario_id=None)).aplicadas == []
        assert (await eg.deshacer(c, d.grupo, usuario_id=None)).aplicadas == []


async def test_deshacer_omite_la_que_cambio_despues_y_acepta_una_sola():
    r = await _cambiar(["E1", "S1"])
    await _cambiar(["E1"], {"ret_esc": "E", "cod_esc": "50"}, {"retorno": ["l"]})
    await _cambiar(["E1"], {"cod_men": "0999"}, {"retorno": ["l"]})
    async with engine.begin() as c:
        d = await eg.deshacer(c, r.grupo, usuario_id=None, seriales=["E1"])
        assert (d.aplicadas, d.omitidas) == ([], ["E1"])
        assert (await eg.deshacer(c, r.grupo, usuario_id=None, seriales=["S1"])).aplicadas == ["S1"]


async def test_dos_planillas_a_la_vez_no_toman_la_misma():
    async def una(planilla):
        async with engine.begin() as c:
            r = await eg.cambiar(c, ["E1", "S1"], {**LLEVA, "planilla": planilla}, tipo="lleva", espera=CAJONERA,
                                 usuario_id=None)
            await asyncio.sleep(0.1)
            return r.aplicadas

    r = await asyncio.gather(una("1"), una("2"))
    assert sorted(map(len, r)) == [0, 2]


async def test_error_a_medias_no_deja_nada():
    with pytest.raises(RuntimeError):
        async with engine.begin() as c:
            await eg.cambiar(c, ["E1"], LLEVA, tipo="lleva", espera=CAJONERA, usuario_id=None)
            raise RuntimeError
    assert (await _guia("E1")).retorno == "j"
    async with engine.connect() as c:
        assert await c.scalar(text("SELECT count(*) FROM operacion.movimientos_guia")) == 0


async def test_campo_que_no_es_de_estado():
    with pytest.raises(ValueError):
        await _cambiar(["E1"], {"serial": "X"})
    with pytest.raises(ValueError):
        await _cambiar(["E1"], espera={"orden; --": ["x"]})


async def test_despues_de_escribir_pasa_solo_esas(monkeypatch):
    vistas = []

    async def pasar(db, crudo, hoy):
        vistas.extend(crudo["serial"])

    monkeypatch.setattr(gestion_guias, "_pasar", pasar)
    await gestion_guias.despues_de_escribir(["E1", "S1"])
    assert sorted(vistas) == ["E1", "S1"]

    async def falla(db, crudo, hoy):
        raise RuntimeError("x")

    monkeypatch.setattr(gestion_guias, "_pasar", falla)
    await gestion_guias.despues_de_escribir(["E1"])  # la guía ya está escrita: no se le muestra error a nadie
