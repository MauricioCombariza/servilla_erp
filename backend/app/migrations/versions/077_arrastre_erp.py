"""arrastre desde el ERP: un envío por orden, después de ingresarla.

El ERP calcula dir_num (antes lo hacía dirnum_sco.py en el servidor web) y lo manda con la orden;
arr_erp.prg aplica en el SCO las reglas de arrastre.prg. Mismo recorrido que 075:
arrastre_salida (cifrado) → ar<id>.txt → ar<id>.res → arrastre_resultado.

Una orden puede tener varios envíos: si uno falla, se pide otro.

Revision ID: 077
Revises: 076
Create Date: 2026-12-16
"""
from typing import Sequence, Union

from alembic import op

revision: str = "077"
down_revision: Union[str, None] = "076"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE puente.arrastre_salida (
            id           integer     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            ingreso_id   integer     NOT NULL REFERENCES operacion.ingreso_ordenes(id) ON DELETE CASCADE,
            archivo_c    bytea,                     -- ar<id>.txt, cifrado con la llave del puente
            creado_en    timestamptz NOT NULL DEFAULT now(),
            creado_por   integer,
            entregado_en timestamptz
        )
    """)
    op.execute("CREATE INDEX ix_arrastre_salida_ingreso ON puente.arrastre_salida (ingreso_id, id DESC)")
    op.execute("""
        CREATE TABLE puente.arrastre_resultado (
            id       integer     PRIMARY KEY,       -- = arrastre_salida.id
            linea    text        NOT NULL,          -- ESTADO|orden|guias|devoluciones|sin_numero|mensaje
            leido_en timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE FUNCTION puente.borrar_arrastre_salida() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
        BEGIN
            UPDATE puente.arrastre_salida SET archivo_c = NULL WHERE id = NEW.id;
            RETURN NULL;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER tr_arrastre_resultado AFTER INSERT ON puente.arrastre_resultado
        FOR EACH ROW EXECUTE FUNCTION puente.borrar_arrastre_salida()
    """)
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'replicador') THEN
                GRANT SELECT, UPDATE (entregado_en) ON puente.arrastre_salida TO replicador;
                GRANT SELECT, INSERT ON puente.arrastre_resultado TO replicador;
            END IF;
        END $$
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS puente.arrastre_resultado, puente.arrastre_salida")
    op.execute("DROP FUNCTION IF EXISTS puente.borrar_arrastre_salida()")
