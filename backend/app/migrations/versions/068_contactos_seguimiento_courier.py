"""Correos de seguimiento por courier y envío de pendientes desde /pendientes-entrega.

- personal_contactos_seguimiento: uno o varios correos de las personas que hacen el
  seguimiento de las entregas de cada courier/mensajero. Son los destinatarios del correo
  de pendientes (el email propio del courier NO se usa).
- envios_pendientes_correo: bitácora de cada correo enviado (o fallido).
- page_key pendientes_entrega_envio: permiso para gestionar contactos y enviar. Se da al
  administrador; a los demás roles se asigna desde Usuarios y Roles.

Revision ID: 068
Revises: 067
Create Date: 2026-12-04
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "068"
down_revision: Union[str, None] = "067"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ts = sa.TIMESTAMP(timezone=True)
_now = sa.text("CURRENT_TIMESTAMP")


def upgrade() -> None:
    op.create_table(
        "personal_contactos_seguimiento",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("personal_id", sa.Integer(),
                  sa.ForeignKey("personal.id", ondelete="CASCADE"), nullable=False),
        sa.Column("nombre", sa.String(120), nullable=True),
        sa.Column("email", sa.String(150), nullable=False),
        sa.Column("created_at", _ts, server_default=_now),
    )
    op.create_index(
        "uq_contacto_seguimiento_personal_email",
        "personal_contactos_seguimiento",
        ["personal_id", sa.text("lower(email)")],
        unique=True,
    )

    op.create_table(
        "envios_pendientes_correo",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("usuario_id", sa.Integer(),
                  sa.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True),
        sa.Column("personal_id", sa.Integer(),
                  sa.ForeignKey("personal.id", ondelete="SET NULL"), nullable=True),
        sa.Column("destinatarios", sa.Text(), nullable=False),
        sa.Column("pendientes", sa.Integer(), nullable=False),
        sa.Column("estado", sa.String(10), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", _ts, server_default=_now),
    )
    op.create_index("ix_envios_pendientes_correo_created", "envios_pendientes_correo", ["created_at"])

    op.execute("""
        INSERT INTO rol_paginas (rol, page_key) VALUES ('administrador', 'pendientes_entrega_envio')
        ON CONFLICT ON CONSTRAINT uq_rol_paginas_rol_page DO NOTHING
    """)


def downgrade() -> None:
    op.execute("DELETE FROM rol_paginas WHERE page_key = 'pendientes_entrega_envio'")
    op.drop_index("ix_envios_pendientes_correo_created", table_name="envios_pendientes_correo")
    op.drop_table("envios_pendientes_correo")
    op.drop_index("uq_contacto_seguimiento_personal_email", table_name="personal_contactos_seguimiento")
    op.drop_table("personal_contactos_seguimiento")
