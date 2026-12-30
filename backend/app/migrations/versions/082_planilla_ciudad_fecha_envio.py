"""Fecha con la que se envió cada planilla de ciudades al courier.

operacion.planilla_ciudad_correos.fecha_envio: la que salió en el correo, en f_ret y en el nombre del
Excel. Puede ser distinta al día en que se creó la planilla. NULL en los envíos anteriores a esta
migración: salieron con la fecha de creación.

Revision ID: 082
Revises: 081
Create Date: 2026-12-30
"""
from typing import Sequence, Union

from alembic import op

revision: str = "082"
down_revision: Union[str, None] = "081"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE operacion.planilla_ciudad_correos ADD COLUMN fecha_envio date")


def downgrade() -> None:
    op.execute("ALTER TABLE operacion.planilla_ciudad_correos DROP COLUMN fecha_envio")
