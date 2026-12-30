"""Contadores del ERP para después del corte (migración 079): seriales por histórico y planillas."""
import asyncio

import pytest
from sqlalchemy import text

from app.config import settings
from app.database import engine
from app.services import numeracion
from app.services.ingreso_reglas import serial_valido, seriales_desde

pytestmark = pytest.mark.skipif(settings.environment != "test", reason="borra tablas: solo en bases de prueba")


@pytest.fixture(autouse=True)
async def limpio():
    async with engine.begin() as c:
        await c.execute(text("TRUNCATE operacion.contadores"))
    yield
    async with engine.begin() as c:
        await c.execute(text("TRUNCATE operacion.contadores"))


async def test_sin_iniciar_no_numera():
    async with engine.begin() as c:
        with pytest.raises(numeracion.SinContador):
            await numeracion.tomar_seriales(c, "2601", 3)
        with pytest.raises(numeracion.SinContador):
            await numeracion.tomar_planilla(c)


async def test_seriales_siguen_la_regla_del_sco():
    ultimo = "1674686347"  # último de la 124049
    async with engine.begin() as c:
        await numeracion.iniciar_serial(c, "8853", ultimo)
        primeros = await numeracion.tomar_seriales(c, "8853", 5)
        siguientes = await numeracion.tomar_seriales(c, "8853", 2)
    assert primeros == seriales_desde(ultimo, 5)  # lo mismo que haría ord_erp.prg
    assert siguientes == seriales_desde(primeros[-1], 2)
    assert all(serial_valido(s) for s in primeros + siguientes)


async def test_transaccion_deshecha_no_gasta_numeros():
    async with engine.begin() as c:
        await numeracion.iniciar_planilla(c, 111739)
    with pytest.raises(RuntimeError):
        async with engine.begin() as c:
            assert await numeracion.tomar_planilla(c) == 111740
            raise RuntimeError("falla al escribir la planilla")
    async with engine.begin() as c:
        assert await numeracion.tomar_planilla(c) == 111740


async def test_iniciar_no_retrocede():
    async with engine.begin() as c:
        await numeracion.iniciar_planilla(c, 200)
        await numeracion.iniciar_planilla(c, 100)
        assert await numeracion.tomar_planilla(c) == 201


async def test_dos_a_la_vez_no_repiten():
    async with engine.begin() as c:
        await numeracion.iniciar_planilla(c, 0)

    async def una():
        async with engine.begin() as c:
            n = await numeracion.tomar_planilla(c)
            await asyncio.sleep(0.05)  # la otra transacción espera el bloqueo
            return n

    assert sorted(await asyncio.gather(*(una() for _ in range(5)))) == [1, 2, 3, 4, 5]


async def test_historico_y_serial_invalidos():
    async with engine.begin() as c:
        with pytest.raises(ValueError):
            await numeracion.iniciar_serial(c, "26O1", "1674686347")
        with pytest.raises(ValueError):
            await numeracion.iniciar_serial(c, "8853", "1674686348")  # dígito verificador malo


async def test_rango_del_piloto_se_agota_y_el_corte_lo_quita():
    async with engine.begin() as c:
        await numeracion.iniciar_planilla(c, 111740, tope=111742)
        assert [await numeracion.tomar_planilla(c) for _ in range(2)] == [111741, 111742]
        with pytest.raises(numeracion.SerieAgotada):
            await numeracion.tomar_planilla(c)
        await numeracion.iniciar_planilla(c, 111790)  # corte: el último del SCO, que ya va más adelante
        assert await numeracion.tomar_planilla(c) == 111791


async def test_planilla_de_ciudades_es_otra_serie():
    async with engine.begin() as c:
        await numeracion.iniciar_planilla(c, 111740)
        await numeracion.iniciar_planilla_ciudad(c, 351900)
        assert await numeracion.tomar_planilla_ciudad(c) == 351901
        assert await numeracion.tomar_planilla(c) == 111741
