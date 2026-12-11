"""Índice de operacion.guias por número de orden (consulta de órdenes).

app/services/consulta_ordenes.py filtra por rango de órdenes y por lista de órdenes sobre
`substring(btrim(orden) from '^-?[0-9]+')::bigint` (orden es texto); el índice es sobre esa
misma expresión. Sin él cada consulta recorría toda la tabla.

La migración que quita las columnas en claro de operacion.guias pasa a ser la 074.

Revision ID: 073
Revises: 072
Create Date: 2026-12-11
"""
from typing import Sequence, Union

from alembic import op

revision: str = "073"
down_revision: Union[str, None] = "072"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE INDEX IF NOT EXISTS ix_guias_orden_num ON operacion.guias "
               "((substring(btrim(orden) from '^-?[0-9]+')::bigint))")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS operacion.ix_guias_orden_num")
