"""Propuestas de tareas que llegan de fuera (revisión de correos) y esperan aprobación.

- seguimiento_propuestas: cada propuesta con título, fechas y prioridad sugeridas. Un
  administrador la aprueba (se crea la tarea real en tareas_seguimiento, con las fechas que
  haya ajustado) o la descarta. Las sube un script con la llave de servicio
  SEGUIMIENTO_PROPUESTAS_LLAVE, que solo puede crear propuestas, no tareas.

Revision ID: 063
Revises: 062
Create Date: 2026-11-30
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "063"
down_revision: Union[str, None] = "062"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ts = sa.TIMESTAMP(timezone=True)
_now = sa.text("CURRENT_TIMESTAMP")


def upgrade() -> None:
    op.create_table(
        "seguimiento_propuestas",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("titulo", sa.String(200), nullable=False),
        sa.Column("descripcion", sa.Text(), nullable=True),
        sa.Column("fecha_programada", sa.Date(), nullable=False),
        sa.Column("fecha_limite", sa.Date(), nullable=True),
        sa.Column("prioridad", sa.String(10), nullable=False, server_default="media"),
        sa.Column("origen", sa.String(60), nullable=False, server_default="correo"),
        sa.Column("lote", sa.String(40), nullable=False),
        sa.Column("estado", sa.String(12), nullable=False, server_default="pendiente"),
        sa.Column("tarea_id", sa.Integer(),
                  sa.ForeignKey("tareas_seguimiento.id", ondelete="SET NULL"), nullable=True),
        sa.Column("resuelta_por", sa.Integer(),
                  sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("resuelta_en", _ts, nullable=True),
        sa.Column("created_at", _ts, server_default=_now),
    )
    op.create_index("ix_seg_propuestas_estado", "seguimiento_propuestas", ["estado"])


def downgrade() -> None:
    op.drop_index("ix_seg_propuestas_estado", table_name="seguimiento_propuestas")
    op.drop_table("seguimiento_propuestas")
