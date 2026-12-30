"""Cajonera y planilla-lleva directas (corte del SCO, fase 3).

- page_key cajonera: solo el rol administrador la recibe; a bodega se le da desde Administración.
- lleva_envios.grupo: los movimientos de una planilla directa, para deshacerla completa.
- Índice de lo que está en cajonera: la vista previa y la planilla recorrían toda operacion.guias tres veces.

Revision ID: 086
Revises: 085
Create Date: 2026-12-30
"""
from typing import Sequence, Union

from alembic import op

revision: str = "086"
down_revision: Union[str, None] = "085"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Si el ETL tiene ocupada la tabla, falla y se reintenta
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.execute("""CREATE INDEX ix_guias_cajonera ON operacion.guias (btrim(cod_sec))
                  WHERE btrim(retorno) = 'j'""")
    op.execute("ALTER TABLE operacion.lleva_envios ADD COLUMN grupo bigint")
    op.execute("""INSERT INTO rol_paginas (rol, page_key) VALUES ('administrador', 'cajonera')
                  ON CONFLICT DO NOTHING""")


def downgrade() -> None:
    op.execute("DELETE FROM rol_paginas WHERE page_key = 'cajonera'")
    op.execute("ALTER TABLE operacion.lleva_envios DROP COLUMN grupo")
    op.execute("DROP INDEX operacion.ix_guias_cajonera")
