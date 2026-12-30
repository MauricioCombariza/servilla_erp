"""Planillas de ciudades directas (corte del SCO, fase 5).

- ciudad_envios.grupo: los movimientos de la planilla, para deshacerla completa.
- ciudad_envio_fis: una planilla directa se arma con sectores de una orden, que no tienen FIS (queda '').
  Por eso la llave incluye la orden y el sector.

Revision ID: 088
Revises: 087
Create Date: 2026-12-30
"""
from typing import Sequence, Union

from alembic import op

revision: str = "088"
down_revision: Union[str, None] = "087"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE operacion.ciudad_envios ADD COLUMN grupo bigint")
    op.execute("""ALTER TABLE operacion.ciudad_envio_fis DROP CONSTRAINT ciudad_envio_fis_pkey,
                  ADD PRIMARY KEY (envio_id, fis, orden, cod_sec)""")


def downgrade() -> None:
    # Falla si ya hay planillas directas con más de un sector: no se borra historia para devolverse
    op.execute("""ALTER TABLE operacion.ciudad_envio_fis DROP CONSTRAINT ciudad_envio_fis_pkey,
                  ADD PRIMARY KEY (envio_id, fis)""")
    op.execute("ALTER TABLE operacion.ciudad_envios DROP COLUMN grupo")
