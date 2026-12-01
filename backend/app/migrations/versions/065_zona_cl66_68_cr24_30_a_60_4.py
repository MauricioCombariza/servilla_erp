"""El rectángulo CL 66–68 × CR 24–30 pasa de la zona 60_3 a la 60_4 (pedido del usuario, 2026-12-01).

En /geocercas la geocerca de 185.538 m² (id 19) ya se renombró a 60_4 desde la UI, pero las
geocercas no se usan para zonificar: la zona de cada paquete sale de las filas `tipo='zona'`
de `sectorizacion_limites`. Allí ese rectángulo era la fila de orden 7, llamada 60_3.

Se renombra por `orden`, igual que en la 043, para que sirva tanto en producción como en una base nueva.
Lo ya registrado (paquetes, tulas y asignaciones con 60_3) no se toca: el cambio rige para lo
que se cargue de aquí en adelante (decisión del usuario).

Revision ID: 065
Revises: 064
Create Date: 2026-12-01
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "065"
down_revision: Union[str, None] = "064"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# orden: (nombre anterior, nombre nuevo)
CAMBIOS = {
    7: ("60_3", "60_4"),
}

_RENOMBRAR = sa.text("UPDATE sectorizacion_limites SET nombre = :nombre WHERE tipo = 'zona' AND orden = :orden")


def upgrade() -> None:
    for orden, (_, nuevo) in CAMBIOS.items():
        op.get_bind().execute(_RENOMBRAR, {"orden": orden, "nombre": nuevo})


def downgrade() -> None:
    for orden, (anterior, _) in CAMBIOS.items():
        op.get_bind().execute(_RENOMBRAR, {"orden": orden, "nombre": anterior})
