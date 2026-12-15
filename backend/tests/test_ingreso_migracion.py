"""Migración 075: el contenido del puente se borra al llegar el resultado y los permisos quedan dados."""
from sqlalchemy import text

from app.database import AsyncSessionLocal


async def test_el_resultado_borra_el_contenido_del_puente():
    async with AsyncSessionLocal() as db:
        await db.execute(text("INSERT INTO puente.orden_salida (id, archivo_c) VALUES (990001, 'x'), (990002, 'y')"))
        await db.execute(text("INSERT INTO puente.orden_resultado (id, linea) VALUES (990001, 'OK|1|1|1|1|')"))
        filas = await db.execute(text(
            "SELECT id, archivo_c IS NULL FROM puente.orden_salida WHERE id IN (990001, 990002) ORDER BY id"))
        assert [tuple(f) for f in filas] == [(990001, True), (990002, False)]
        await db.rollback()


async def test_tarifas_y_permiso_sembrados():
    async with AsyncSessionLocal() as db:
        assert await db.scalar(text("SELECT count(*) FROM operacion.tarifas_guia")) == 6
        roles = await db.scalars(text("SELECT rol FROM rol_paginas WHERE page_key = 'ingreso_ordenes' ORDER BY rol"))
        assert list(roles) == ["administrador", "logistica"]
