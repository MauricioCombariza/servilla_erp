"""operacion.guias_mensajero: mensajero de cada guía traído una sola vez de bases_web.histo.

En las guías del SCO `cod_men` lo pone la asignación de zonas, y ese paso a veces falla: la guía
queda sin mensajero en el legado. El mensajero correcto se fija al escanear la guía en
/planillas (seriales_gestion.cod_men), que ya no cambia. bases_web.histo sí lo tiene para guías
viejas que no pasaron por /planillas, así que se copia aquí una vez
(scripts/cargar_mensajero_histo.py) para que /pendientes-entrega pueda dejar de leer histo.

Orden para saber de quién es una guía: planillas, luego el legado y al final esta tabla.
No va en operacion.guias porque el ETL la reescribe desde el SCO cada 10 minutos.

Revision ID: 070
Revises: 069
Create Date: 2026-12-07
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "070"
down_revision: Union[str, None] = "069"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "guias_mensajero",
        sa.Column("serial", sa.Text(), primary_key=True),
        sa.Column("cod_men", sa.Text(), nullable=False),
        sa.Column("fuente", sa.String(20), nullable=False, server_default="histo"),
        sa.Column("cargado", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        schema="operacion",
    )


def downgrade() -> None:
    op.drop_table("guias_mensajero", schema="operacion")
