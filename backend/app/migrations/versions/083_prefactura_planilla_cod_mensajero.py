"""Código del courier en cada planilla de una prefactura.

Un courier con varios códigos (Domina: 1001, 1003 y 1010) puede facturarse en una sola prefactura;
prefactura_planillas.cod_mensajero dice de qué sucursal es cada línea. Queda nullable para que la
versión anterior del backend siga pudiendo insertar si hay que volver atrás.

Revision ID: 083
Revises: 082
Create Date: 2026-12-30
"""
from typing import Sequence, Union

from alembic import op

revision: str = "083"
down_revision: Union[str, None] = "082"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE prefactura_planillas ADD COLUMN cod_mensajero varchar(4)")
    op.execute("""
        UPDATE prefactura_planillas pp SET cod_mensajero = pf.cod_mensajero
          FROM prefacturas_courier pf WHERE pf.id = pp.prefactura_id
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE prefactura_planillas DROP COLUMN cod_mensajero")
