"""Revisiones de correo lanzadas desde Seguimiento ("Revisar mis correos").

- revisiones_correo: cada corrida del botón (leer buzones por IMAP → análisis con Gemini →
  propuestas en seguimiento_propuestas → marcar leídos). Guarda el estado, los conteos y el
  análisis (resumen, pendientes, tareas) para mostrarlo y generar el PDF. No guarda el
  cuerpo de los correos.

Revision ID: 064
Revises: 063
Create Date: 2026-12-01
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "064"
down_revision: Union[str, None] = "063"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ts = sa.TIMESTAMP(timezone=True)
_now = sa.text("CURRENT_TIMESTAMP")


def upgrade() -> None:
    op.create_table(
        "revisiones_correo",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("estado", sa.String(10), nullable=False, server_default="en_curso"),
        sa.Column("paso", sa.String(60), nullable=True),
        sa.Column("iniciada_por", sa.Integer(),
                  sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", _ts, server_default=_now),
        sa.Column("terminada_en", _ts, nullable=True),
        sa.Column("total_correos", sa.Integer(), nullable=True),
        sa.Column("de_personas", sa.Integer(), nullable=True),
        sa.Column("propuestas_creadas", sa.Integer(), nullable=True),
        sa.Column("propuestas_duplicadas", sa.Integer(), nullable=True),
        sa.Column("marcados_leidos", sa.Integer(), nullable=True),
        sa.Column("buzones", JSONB(), nullable=True),
        sa.Column("analisis", JSONB(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
    )
    op.create_index("ix_revisiones_correo_created", "revisiones_correo", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_revisiones_correo_created", table_name="revisiones_correo")
    op.drop_table("revisiones_correo")
