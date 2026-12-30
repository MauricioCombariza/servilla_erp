"""Ingreso directo (corte del SCO, fase 3): lo que se imprime de una guía 'erp' y las devoluciones por revisar.

- ingreso_guias: lo que el SCO guardaba solo en guiaNNNN y sale en la etiqueta (mot_esp, barrd2, dirección
  corregida). `sector_arrastre` es el sector sin devolución y `propuesta`, la devolución (*DEV_n) que sugiere
  la historia: no se aplica sola (decidido el 2026-12-30). `devolver` es la decisión: NULL = por revisar.
- ingreso_ordenes: `configuracion`, copiada de la última orden del cliente como hacía ord_erp.prg (qué se imprime
  y si usa correcciones), y `arrastre_aviso`, lo que no se pudo calcular.

Revision ID: 084
Revises: 083
Create Date: 2026-12-30
"""
from typing import Sequence, Union

from alembic import op

revision: str = "084"
down_revision: Union[str, None] = "083"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""ALTER TABLE operacion.ingreso_guias
                  ADD COLUMN mot_esp text, ADD COLUMN barrd2 text, ADD COLUMN dirdes2_c bytea,
                  ADD COLUMN sector_arrastre text, ADD COLUMN propuesta text, ADD COLUMN devolver boolean,
                  ADD COLUMN decidido_por integer, ADD COLUMN decidido_en timestamptz""")
    op.execute("""CREATE INDEX ix_ingreso_guias_por_revisar ON operacion.ingreso_guias (ingreso_id)
                  WHERE propuesta IS NOT NULL AND devolver IS NULL""")
    op.execute("ALTER TABLE operacion.ingreso_ordenes ADD COLUMN configuracion jsonb, ADD COLUMN arrastre_aviso text")


def downgrade() -> None:
    op.execute("ALTER TABLE operacion.ingreso_ordenes DROP COLUMN configuracion, DROP COLUMN arrastre_aviso")
    op.execute("""ALTER TABLE operacion.ingreso_guias
                  DROP COLUMN mot_esp, DROP COLUMN barrd2, DROP COLUMN dirdes2_c, DROP COLUMN sector_arrastre,
                  DROP COLUMN propuesta, DROP COLUMN devolver, DROP COLUMN decidido_por, DROP COLUMN decidido_en""")
