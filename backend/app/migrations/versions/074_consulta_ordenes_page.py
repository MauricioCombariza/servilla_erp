"""Concede la page_key consulta_ordenes (consulta de órdenes) a administrador y logistica.

Sin esta fila en rol_paginas, require_page("consulta_ordenes") responde 403 "Sin permisos"
aunque el frontend deje ver la página al administrador.

Revision ID: 074
Revises: 073
Create Date: 2026-12-14
"""
from typing import Sequence, Union

from alembic import op

revision: str = "074"
down_revision: Union[str, None] = "073"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ROLES = ["administrador", "logistica"]


def upgrade() -> None:
    valores = ", ".join(f"('{rol}', 'consulta_ordenes')" for rol in ROLES)
    op.execute(f"""
        INSERT INTO rol_paginas (rol, page_key) VALUES {valores}
        ON CONFLICT ON CONSTRAINT uq_rol_paginas_rol_page DO NOTHING
    """)


def downgrade() -> None:
    op.execute("DELETE FROM rol_paginas WHERE page_key = 'consulta_ordenes'")
