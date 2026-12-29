"""Envío de las planillas de ciudades al courier por correo (reemplaza planilla_ciudades.PRG).

- operacion.planilla_ciudad_correos: bitácora de cada planilla enviada (o que falló). De aquí sale el
  aviso "ya enviada el…" de /planillas. Sin datos personales de los destinatarios de las guías.
- page_key planillas_ciudades_envio: permiso para enviar y para descargar el Excel, que lleva nombre,
  identificación, dirección y teléfono. Se da al administrador.

Revision ID: 080
Revises: 079
Create Date: 2026-12-29
"""
from typing import Sequence, Union

from alembic import op

revision: str = "080"
down_revision: Union[str, None] = "079"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE operacion.planilla_ciudad_correos (
            id            integer     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            planilla      text        NOT NULL,
            personal_id   integer     REFERENCES personal(id) ON DELETE SET NULL,
            destinatarios text        NOT NULL,
            guias         integer     NOT NULL,
            estado        text        NOT NULL CHECK (estado IN ('enviado', 'error')),
            error         text,
            usuario_id    integer     REFERENCES usuarios(id) ON DELETE SET NULL,
            creado_en     timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX ix_planilla_ciudad_correos ON operacion.planilla_ciudad_correos (planilla, creado_en DESC)")
    op.execute("""
        INSERT INTO rol_paginas (rol, page_key) VALUES ('administrador', 'planillas_ciudades_envio')
        ON CONFLICT ON CONSTRAINT uq_rol_paginas_rol_page DO NOTHING
    """)


def downgrade() -> None:
    op.execute("DELETE FROM rol_paginas WHERE page_key = 'planillas_ciudades_envio'")
    op.execute("DROP TABLE operacion.planilla_ciudad_correos")
