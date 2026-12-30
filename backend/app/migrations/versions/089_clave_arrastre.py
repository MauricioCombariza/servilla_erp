"""La historia del arrastre desde operacion.guias y no desde legacy (corte del SCO, fase 6).

- guias.clave_arrastre: HMAC de cliente, documento y nombre (cifrado_s6.clave_arrastre), para encontrar las guías
  anteriores de la misma persona sin descifrar. Las nuevas la traen del ETL o del ingreso directo; las de antes se
  llenan aparte con `scripts/llenar_clave_arrastre.py`, por lotes, para no hacer crecer la tabla.
- Los dos índices son parciales: crearlos con la columna vacía es inmediato, y ix_guias_sin_clave queda vacío al
  terminar.

Revision ID: 089
Revises: 088
Create Date: 2026-12-30
"""
from typing import Sequence, Union

from alembic import op

revision: str = "089"
down_revision: Union[str, None] = "088"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.execute("ALTER TABLE operacion.guias ADD COLUMN clave_arrastre bytea")
    op.execute("""CREATE INDEX ix_guias_clave_arrastre ON operacion.guias (clave_arrastre, f_emi)
                  WHERE clave_arrastre IS NOT NULL""")
    op.execute("CREATE INDEX ix_guias_sin_clave ON operacion.guias (id) WHERE clave_arrastre IS NULL")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.execute("ALTER TABLE operacion.guias DROP COLUMN clave_arrastre")
