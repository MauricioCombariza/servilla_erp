"""Escritura directa (corte del SCO, fase 2): el ERP pasa a ser dueño de sus guías.

Decidido el 2026-12-21: operacion.guias es el maestro y el SCO se corta para todos los clientes a la vez.
Plan en actualizacion_programa/docs/inventario_corte_sco.md. Hasta el corte, todo esto existe pero no se usa:
- `origen` en operacion.guias: 'sco' (la copia que trae el ETL) o 'erp' (la escribe el ERP). El ETL nunca
  pisa ni borra una fila 'erp'. Una 'erp' no tiene fila en legacy: tabla_legacy, recno_legacy y hash_legacy
  quedan en NULL. En el corte, las guías abiertas pasan a 'erp' y conservan de dónde vinieron.
- Si el SCO trae un serial que ya es 'erp', va a guias_conflictos con motivo 'erp'.
- operacion.contadores: el último número usado de cada serie (seriales por histórico, planillas). Se toma con
  la fila bloqueada, dentro de la transacción que escribe: no deja huecos. Se llenan el día del corte con
  el último número del SCO (vacía = la serie no se puede usar todavía).
- operacion.movimientos_guia: cada cambio de estado que hace el ERP (reemplaza lote_apl y arrastre.his).
  Sin datos personales.

Revision ID: 079
Revises: 078
Create Date: 2026-12-21
"""
from typing import Sequence, Union

from alembic import op

revision: str = "079"
down_revision: Union[str, None] = "078"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Las restricciones y el índice recorren operacion.guias con la tabla bloqueada. Si el ETL u otra
    # consulta la tiene ocupada, la migración falla y se reintenta: no deja a todos en fila detrás de ella.
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.execute("ALTER TABLE operacion.guias ADD COLUMN origen text NOT NULL DEFAULT 'sco'")
    op.execute("""ALTER TABLE operacion.guias ADD CONSTRAINT ck_guias_origen
                  CHECK (origen IN ('sco', 'erp'))""")
    op.execute("""ALTER TABLE operacion.guias
                  ALTER COLUMN tabla_legacy DROP NOT NULL,
                  ALTER COLUMN recno_legacy DROP NOT NULL,
                  ALTER COLUMN hash_legacy DROP NOT NULL""")
    op.execute("""ALTER TABLE operacion.guias ADD CONSTRAINT ck_guias_legacy
                  CHECK (origen = 'erp' OR (tabla_legacy IS NOT NULL AND recno_legacy IS NOT NULL
                                            AND hash_legacy IS NOT NULL))""")
    op.execute("CREATE INDEX ix_guias_erp ON operacion.guias (orden) WHERE origen = 'erp'")

    op.execute("ALTER TABLE operacion.guias_conflictos DROP CONSTRAINT ck_guias_conflictos_motivo")
    op.execute("""ALTER TABLE operacion.guias_conflictos ADD CONSTRAINT ck_guias_conflictos_motivo
                  CHECK (motivo IN ('repetido', 'sin_serial', 'erp'))""")

    op.execute("""
        CREATE TABLE operacion.contadores (
            nombre        text        PRIMARY KEY,  -- serial_2601, serial_8853, serial_8851, planilla
            ultimo        bigint      NOT NULL,     -- último número usado (en seriales, la base de 9 dígitos)
            actualizado   timestamptz NOT NULL DEFAULT now(),
            CHECK (nombre ~ '^(serial_[0-9]{4}|planilla)$'),
            CHECK (ultimo >= 0)
        )
    """)

    op.execute("""
        CREATE TABLE operacion.movimientos_guia (
            id          bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            serial      text        NOT NULL,
            tipo        text        NOT NULL,
            antes       jsonb,                 -- solo campos de estado: retorno, cod_mot, ret_esc, cod_sec…
            despues     jsonb,
            planilla    text,
            lote        text,
            usuario_id  integer,
            creado_en   timestamptz NOT NULL DEFAULT now(),
            CHECK (tipo IN ('ingreso', 'arrastre', 'cajonera', 'lleva', 'escaneo', 'ajuste', 'corte'))
        )
    """)
    op.execute("CREATE INDEX ix_movimientos_guia_serial ON operacion.movimientos_guia (serial, creado_en)")
    op.execute("CREATE INDEX ix_movimientos_guia_planilla ON operacion.movimientos_guia (planilla) "
               "WHERE planilla IS NOT NULL")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS operacion.movimientos_guia, operacion.contadores")
    op.execute("DELETE FROM operacion.guias_conflictos WHERE motivo = 'erp'")
    op.execute("ALTER TABLE operacion.guias_conflictos DROP CONSTRAINT ck_guias_conflictos_motivo")
    op.execute("""ALTER TABLE operacion.guias_conflictos ADD CONSTRAINT ck_guias_conflictos_motivo
                  CHECK (motivo IN ('repetido', 'sin_serial'))""")
    # Las filas 'erp' sin fila en legacy no caben en el esquema anterior: el downgrade falla si las hay.
    op.execute("DROP INDEX IF EXISTS operacion.ix_guias_erp")
    op.execute("ALTER TABLE operacion.guias DROP CONSTRAINT ck_guias_legacy")
    op.execute("""ALTER TABLE operacion.guias
                  ALTER COLUMN tabla_legacy SET NOT NULL,
                  ALTER COLUMN recno_legacy SET NOT NULL,
                  ALTER COLUMN hash_legacy SET NOT NULL""")
    op.execute("ALTER TABLE operacion.guias DROP CONSTRAINT ck_guias_origen")
    op.execute("ALTER TABLE operacion.guias DROP COLUMN origen")
