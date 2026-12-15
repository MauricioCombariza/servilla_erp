"""Número de orden repetido: en el SCO, en el ERP y a la vez."""
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.database import AsyncSessionLocal
from app.services.ingreso_ordenes import OrdenRepetida, comprobar_numero

ALTA = """INSERT INTO operacion.ingreso_ordenes
    (destino, historico, entidad, servicio, llego_en, f_radica, f_vence, guias, orden, prueba)
    VALUES ('general', '2601', 'CLIENTE X', 'SOBRES', now(), current_date, current_date, 1, :n, :p)"""


@pytest.fixture
async def db():
    async with AsyncSessionLocal() as s:  # nada se confirma: todo se deshace al salir
        await s.execute(text("DROP TABLE IF EXISTS legacy.ordenes"))
        await s.execute(text("""CREATE TABLE legacy.ordenes (nro_orden numeric, entidad text, f_llego date,
                                _borrado boolean NOT NULL DEFAULT false)"""))
        await s.execute(text("""INSERT INTO legacy.ordenes VALUES (900001, 'CLIENTE Y ', '2026-12-14', false),
                                (900002, 'BORRADA', '2026-12-14', true)"""))
        yield s
        await s.rollback()


async def test_repetida_en_el_sco(db):
    with pytest.raises(OrdenRepetida, match=r"900001 ya existe en el SCO \(CLIENTE Y, del 14/12/2026\)"):
        await comprobar_numero(db, 900001)
    await comprobar_numero(db, 900002)


async def test_repetida_en_el_erp(db):
    await db.execute(text(ALTA), {"n": 900003, "p": True})
    await comprobar_numero(db, 900003)  # una prueba no ocupa el número
    await db.execute(text(ALTA), {"n": 900003, "p": False})
    with pytest.raises(OrdenRepetida, match="ya se ingresó en el ERP"):
        await comprobar_numero(db, 900003)
    await db.execute(text("UPDATE operacion.ingreso_ordenes SET rechazada = true WHERE orden = 900003"))
    await comprobar_numero(db, 900003)  # el SCO la rechazó: se puede volver a usar


async def test_dos_personas_a_la_vez(db):
    await db.execute(text(ALTA), {"n": 900004, "p": False})
    with pytest.raises(IntegrityError, match="uq_ingreso_ordenes_orden"):
        await db.execute(text(ALTA), {"n": 900004, "p": False})
