"""Índices de operacion.guias por planilla y por lot_esc (paso 7, consumidor 3: /planillas).

/planillas busca las guías de una planilla por `planilla` o por `lot_esc`, sin distinguir
mayúsculas ni espacios (como el `=` de MySQL en bases_web.histo): app/services/planillas_guias.py
usa upper(trim(...)) y estos índices son sobre esas mismas expresiones. No son parciales: con un
WHERE como `trim(lot_esc) <> ''` el planificador no podría usarlos para `upper(trim(lot_esc)) = :p`.

La migración que quita las columnas en claro de operacion.guias pasa a ser la 073 (la 072 es lleva_envios).

Revision ID: 071
Revises: 070
Create Date: 2026-12-09
"""
from typing import Sequence, Union

from alembic import op

revision: str = "071"
down_revision: Union[str, None] = "070"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE INDEX IF NOT EXISTS ix_guias_planilla ON operacion.guias (upper(trim(planilla)))")
    op.execute("CREATE INDEX IF NOT EXISTS ix_guias_lot_esc ON operacion.guias (upper(trim(lot_esc)))")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS operacion.ix_guias_lot_esc")
    op.execute("DROP INDEX IF EXISTS operacion.ix_guias_planilla")
