"""Guardar cómo se pidió ordenar las guías de cada orden (como llegó la base o por sector).

arrastre cambia sectores después de ingresar la orden: por sector, el orden y el número de impresión
se calculan al imprimir (impresion_guias.leer) y para eso hay que saber qué se pidió.

Las órdenes anteriores no lo guardaron. Se deduce de sus guías: si con varios sectores quedaron
ordenadas por sector, se pidió así. Con un solo sector no se sabe y no importa: queda NULL.

Revision ID: 078
Revises: 077
Create Date: 2026-12-22
"""
from typing import Sequence, Union

from alembic import op

revision: str = "078"
down_revision: Union[str, None] = "077"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""ALTER TABLE operacion.ingreso_ordenes ADD COLUMN ordenar_por varchar(10)
                  CHECK (ordenar_por IN ('archivo', 'sector'))""")
    # El mismo orden de ingreso_preparar.ordenar: por código de letra y sin sector al final
    op.execute("""
        UPDATE operacion.ingreso_ordenes o
           SET ordenar_por = CASE WHEN x.en_orden THEN 'sector' ELSE 'archivo' END
          FROM (SELECT ingreso_id, bool_and(anterior IS NULL OR clave >= anterior) AS en_orden
                  FROM (SELECT ingreso_id, clave, lag(clave) OVER (PARTITION BY ingreso_id ORDER BY secuencia) AS anterior
                          FROM (SELECT ingreso_id, secuencia,
                                       CASE WHEN coalesce(cod_sec, '') = '' THEN '1' ELSE '0' || cod_sec END
                                           COLLATE "C" AS clave
                                  FROM operacion.ingreso_guias) g) h
                 GROUP BY ingreso_id HAVING count(DISTINCT clave) > 1) x
         WHERE x.ingreso_id = o.id
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE operacion.ingreso_ordenes DROP COLUMN ordenar_por")
