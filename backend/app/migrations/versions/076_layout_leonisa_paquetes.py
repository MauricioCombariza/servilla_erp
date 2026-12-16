"""Formato de los paquetes de Leonisa (DetalleRemision.xls) para el ingreso de órdenes.

El serial lo pone Servilla: NRO.GUIA, Desc Premio y Guia Master no se usan.

Revision ID: 076
Revises: 075
Create Date: 2026-12-16
"""
import json
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

revision: str = "076"
down_revision: Union[str, None] = "075"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NOMBRE = "Leonisa paquetes (DetalleRemision)"
DEFINICION = {"tipo": "excel", "columnas": {
    "nombre": "NOMBRE", "documento": "CEDULA", "ciudad": "CIUDAD", "departamento": "DEPARTAMENTO",
    "barrio": "BARRIO", "direccion": "DIRECCION", "telefono": "TELEFONO"}}


def upgrade() -> None:
    # bindparams: op.execute tomaría los ":" del JSON como parámetros
    op.get_bind().execute(text("""
        INSERT INTO operacion.layouts_cliente (nombre, destino, definicion)
        VALUES (:n, 'general', CAST(:j AS jsonb)) ON CONFLICT (nombre) DO NOTHING
    """), {"n": NOMBRE, "j": json.dumps(DEFINICION)})


def downgrade() -> None:
    op.get_bind().execute(text("DELETE FROM operacion.layouts_cliente WHERE nombre = :n"), {"n": NOMBRE})
