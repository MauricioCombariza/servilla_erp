"""Buscar por dirección sin descifrar: guias.dirdes1_ix (ingreso_arrastre.anteriores).

Es el HMAC de la dirección como se compara (cifrado_s6.sql_indice_direccion). Las guías nuevas lo traen del ETL o
del ingreso directo; las de antes se llenan aparte con `scripts/llenar_indice_direccion.py`, por lotes. El índice es
parcial: crearlo con la columna vacía es inmediato.

Revision ID: 090
Revises: 089
Create Date: 2026-12-31
"""
from typing import Sequence, Union

from alembic import op

revision: str = "090"
down_revision: Union[str, None] = "089"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.execute("ALTER TABLE operacion.guias ADD COLUMN dirdes1_ix bytea")
    op.execute("""CREATE INDEX ix_guias_dirdes1_ix ON operacion.guias (dirdes1_ix, f_emi)
                  WHERE dirdes1_ix IS NOT NULL""")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.execute("ALTER TABLE operacion.guias DROP COLUMN dirdes1_ix")
