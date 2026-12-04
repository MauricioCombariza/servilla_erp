"""S4: registro de consultas de datos de clientes (audit.accesos) y búsqueda por serial.

- audit.accesos: una fila por consulta que muestra datos personales (contrato BCS 2.7.a:
  usuario, canal, equipo, fecha y hora, recurso; retención de 2 años). La primera que lo usa
  es la pantalla de buscar sobre operacion.guias (paso 7 de la Ola 1). Las cédulas y teléfonos
  buscados se guardan enmascarados, nunca completos.
- pg_trgm en operacion.guias.serial: la pantalla busca seriales por pedazos (ILIKE '%…%'),
  como hacía con bases_web.histo, sobre 1,4 M de filas.

Revision ID: 069
Revises: 068
Create Date: 2026-12-04
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "069"
down_revision: Union[str, None] = "068"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS audit")
    op.create_table(
        "accesos",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("fecha", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("usuario_id", sa.BigInteger(), sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("username", sa.String(50), nullable=True),
        sa.Column("canal", sa.String(20), nullable=False),
        sa.Column("ip", sa.String(45), nullable=True),
        sa.Column("equipo", sa.String(200), nullable=True),
        sa.Column("recurso", sa.String(50), nullable=False),
        sa.Column("resultados", sa.Integer(), nullable=False),
        sa.Column("detalle", JSONB(), nullable=True),
        schema="audit",
    )
    op.create_index("ix_accesos_fecha", "accesos", ["fecha"], schema="audit")
    op.create_index("ix_accesos_usuario", "accesos", ["usuario_id", "fecha"], schema="audit")

    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE INDEX IF NOT EXISTS ix_guias_serial_trgm ON operacion.guias USING gin (serial gin_trgm_ops)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS operacion.ix_guias_serial_trgm")
    op.drop_index("ix_accesos_usuario", table_name="accesos", schema="audit")
    op.drop_index("ix_accesos_fecha", table_name="accesos", schema="audit")
    op.drop_table("accesos", schema="audit")
    op.execute("DROP SCHEMA IF EXISTS audit")
