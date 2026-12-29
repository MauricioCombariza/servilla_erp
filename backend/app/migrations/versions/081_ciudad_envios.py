"""Planillas de ciudades creadas en el ERP (menú `plan` → 1 → Lotes), por el puente al SCO.

El ERP guarda el encabezado y las FIS leídas (operacion.ciudad_envios, ciudad_envio_fis) y deja el archivo
en puente.ciudad_salida. El replicador lo sube como ciNNNNNN.txt, plan_ciu.prg planilla y numera, y el
resultado vuelve a puente.ciudad_resultado. No lleva datos personales.
Ver actualizacion_programa/docs/puente_planilla_lleva.md.

Revision ID: 081
Revises: 080
Create Date: 2026-12-29
"""
from typing import Sequence, Union

from alembic import op

revision: str = "081"
down_revision: Union[str, None] = "080"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# También en replicador/sql/rol.sql, para una instalación nueva (el rol se crea después).
GRANTS_PUENTE = """
    GRANT SELECT, UPDATE (entregado_en) ON puente.ciudad_salida TO replicador;
    GRANT SELECT, INSERT ON puente.ciudad_resultado TO replicador;
"""


def upgrade() -> None:
    op.execute("""
        CREATE TABLE operacion.ciudad_envios (
            id          serial PRIMARY KEY,
            cod_men     text        NOT NULL,
            transporta  text        NOT NULL,
            num_guia    text        NOT NULL,
            lote_aj     text        NOT NULL,
            sobres_aj   integer     NOT NULL,   -- los que vio el ERP; los que valen los cuenta el SCO
            creado_por  integer,
            creado_en   timestamptz NOT NULL DEFAULT now(),
            anulado_en  timestamptz
        )
    """)
    op.execute("""
        CREATE TABLE operacion.ciudad_envio_fis (
            envio_id integer NOT NULL REFERENCES operacion.ciudad_envios(id) ON DELETE CASCADE,
            fis      text    NOT NULL,
            cod_sec  text    NOT NULL,
            orden    text    NOT NULL,
            sobres   integer NOT NULL,
            PRIMARY KEY (envio_id, fis)
        )
    """)
    op.execute("CREATE INDEX ix_ciudad_envio_fis ON operacion.ciudad_envio_fis (fis)")
    op.execute("""
        CREATE TABLE puente.ciudad_salida (
            id           integer     PRIMARY KEY,   -- = operacion.ciudad_envios.id
            archivo      text        NOT NULL,      -- contenido de ciNNNNNN.txt
            creado_en    timestamptz NOT NULL DEFAULT now(),
            entregado_en timestamptz
        )
    """)
    op.execute("""
        CREATE TABLE puente.ciudad_resultado (
            id       integer     PRIMARY KEY,       -- = operacion.ciudad_envios.id
            linea    text        NOT NULL,          -- ESTADO|planilla|sobres_fis|sobres_aj|omitidas|mensaje
            leido_en timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute(f"""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'replicador') THEN
                {GRANTS_PUENTE}
            END IF;
            -- Las crea el replicador: en una base nueva todavía no están
            IF to_regclass('legacy.cajon') IS NOT NULL THEN
                CREATE INDEX IF NOT EXISTS ix_cajon_serial ON legacy.cajon (btrim(serial));
            END IF;
            IF to_regclass('legacy.lote_apl') IS NOT NULL THEN
                CREATE INDEX IF NOT EXISTS ix_lote_apl_k ON legacy.lote_apl (btrim(lote))
                 WHERE btrim(retorno) = 'k';
            END IF;
        END $$
    """)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS legacy.ix_lote_apl_k")
    op.execute("DROP INDEX IF EXISTS legacy.ix_cajon_serial")
    op.execute("DROP TABLE puente.ciudad_resultado")
    op.execute("DROP TABLE puente.ciudad_salida")
    op.execute("DROP TABLE operacion.ciudad_envio_fis")
    op.execute("DROP TABLE operacion.ciudad_envios")
