"""Escritura directa, base (corte del SCO, fase 3): lo que necesitan el ingreso y las planillas sin puente.

Con ESCRITURA_DIRECTA=no nada de esto se usa y el puente sigue igual.
- operacion.guias.secuencia: el puesto de la guía en la orden, que se imprime. Solo la llenan las guías 'erp'.
- operacion.ingreso_ordenes.directa: la orden se escribió en operacion.guias y no pasó por el puente.
- lleva_envios y ciudad_envios: `directo` y su resultado, que con el puente llega en puente.*_resultado.
- operacion.contadores: serie planilla_ciudad (compania.cs_cajon del SCO) y `tope`, para reservar un rango
  mientras el SCO sigue numerando (piloto). NULL = sin tope.
- operacion.movimientos_guia: `grupo` junta lo que se hizo de una vez, para deshacerlo completo; un movimiento
  deshecho dice cuándo y en qué grupo. Tipos nuevos: ciudad, devolucion y deshacer.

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

_TIPOS = "'ingreso', 'arrastre', 'cajonera', 'lleva', 'escaneo', 'ajuste', 'corte'"
_ENVIOS = {"lleva_envios": ("planilla", "aplicadas", "omitidas"),
           "ciudad_envios": ("planilla", "sobres_fis", "ajustes", "omitidas")}


def upgrade() -> None:
    # Columnas sin valor por defecto calculado: no reescriben la tabla, pero sí piden el bloqueo. Si el ETL la
    # tiene ocupada, la migración falla y se reintenta.
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.execute("ALTER TABLE operacion.guias ADD COLUMN secuencia integer")
    op.execute("ALTER TABLE operacion.ingreso_ordenes ADD COLUMN directa boolean NOT NULL DEFAULT false")
    for tabla, (planilla, *cantidades) in _ENVIOS.items():
        op.execute(f"""ALTER TABLE operacion.{tabla} ADD COLUMN directo boolean NOT NULL DEFAULT false,
                       ADD COLUMN {planilla} text, {', '.join(f'ADD COLUMN {x} integer' for x in cantidades)}""")

    op.execute("ALTER TABLE operacion.contadores ADD COLUMN tope bigint")
    op.execute("ALTER TABLE operacion.contadores DROP CONSTRAINT contadores_nombre_check")
    op.execute("""ALTER TABLE operacion.contadores ADD CONSTRAINT contadores_nombre_check
                  CHECK (nombre ~ '^(serial_[0-9]{4}|planilla|planilla_ciudad)$')""")

    op.execute("CREATE SEQUENCE operacion.movimientos_grupo_seq")
    op.execute("""ALTER TABLE operacion.movimientos_guia
                  ADD COLUMN grupo bigint, ADD COLUMN deshecho_en timestamptz, ADD COLUMN deshecho_por_grupo bigint""")
    op.execute("CREATE INDEX ix_movimientos_guia_grupo ON operacion.movimientos_guia (grupo)")
    op.execute("ALTER TABLE operacion.movimientos_guia DROP CONSTRAINT movimientos_guia_tipo_check")
    op.execute(f"""ALTER TABLE operacion.movimientos_guia ADD CONSTRAINT movimientos_guia_tipo_check
                   CHECK (tipo IN ({_TIPOS}, 'ciudad', 'devolucion', 'deshacer'))""")


def downgrade() -> None:
    # Falla si ya hay movimientos o series de los tipos nuevos: no se borra historia para devolverse.
    op.execute("ALTER TABLE operacion.movimientos_guia DROP CONSTRAINT movimientos_guia_tipo_check")
    op.execute(f"""ALTER TABLE operacion.movimientos_guia ADD CONSTRAINT movimientos_guia_tipo_check
                   CHECK (tipo IN ({_TIPOS}))""")
    op.execute("""ALTER TABLE operacion.movimientos_guia
                  DROP COLUMN grupo, DROP COLUMN deshecho_en, DROP COLUMN deshecho_por_grupo""")
    op.execute("DROP SEQUENCE operacion.movimientos_grupo_seq")
    op.execute("ALTER TABLE operacion.contadores DROP CONSTRAINT contadores_nombre_check")
    op.execute("""ALTER TABLE operacion.contadores ADD CONSTRAINT contadores_nombre_check
                  CHECK (nombre ~ '^(serial_[0-9]{4}|planilla)$')""")
    op.execute("ALTER TABLE operacion.contadores DROP COLUMN tope")
    for tabla, columnas in _ENVIOS.items():
        op.execute(f"ALTER TABLE operacion.{tabla} DROP COLUMN directo, "
                   + ", ".join(f"DROP COLUMN {x}" for x in columnas))
    op.execute("ALTER TABLE operacion.ingreso_ordenes DROP COLUMN directa")
    op.execute("ALTER TABLE operacion.guias DROP COLUMN secuencia")
