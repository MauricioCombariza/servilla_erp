"""Planilla-lleva desde el ERP con el puente automático al SCO (Ola 2, opción 4 del menú `plan`).

Mientras el SCO siga siendo el maestro de la cajonera, el ERP no escribe en él:
1. El backend guarda el envío (operacion.lleva_envios + lleva_envio_guias) y deja el archivo en
   puente.lleva_salida.
2. El replicador (rol `replicador`, en la LAN del SCO) lo sube a /datos/guias/erp_lleva/ por el
   recurso Samba [erp_lleva] y marca entregado_en.
3. En el SCO, plan_erp_auto.prg lo aplica como plan_fis.prg (numera con compania.cs_plani) y deja
   lleva_<id>.res; el replicador lo copia a puente.lleva_resultado. vivo.txt → puente.latido.

El replicador solo tiene permisos en `puente` (y `legacy`), nunca en `operacion`.
Ver actualizacion_programa/docs/puente_planilla_lleva.md.

La migración que quita las columnas en claro de operacion.guias pasa a ser la 073.

Revision ID: 072
Revises: 071
Create Date: 2026-12-10
"""
from typing import Sequence, Union

from alembic import op

revision: str = "072"
down_revision: Union[str, None] = "071"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# También en replicador/sql/rol.sql, para una instalación nueva (el rol se crea después).
GRANTS_PUENTE = """
    GRANT USAGE ON SCHEMA puente TO replicador;
    GRANT SELECT, UPDATE (entregado_en) ON puente.lleva_salida TO replicador;
    GRANT SELECT, INSERT ON puente.lleva_resultado TO replicador;
    GRANT SELECT, INSERT, UPDATE ON puente.latido TO replicador;
"""


def upgrade() -> None:
    op.execute("""
        CREATE TABLE operacion.lleva_envios (
            id          serial PRIMARY KEY,
            cod_men     text        NOT NULL,
            sectores    text[]      NOT NULL,
            quitados    text[]      NOT NULL DEFAULT '{}',
            ordenes     text[]      NOT NULL DEFAULT '{}',
            guias       integer     NOT NULL,
            creado_por  integer,
            creado_en   timestamptz NOT NULL DEFAULT now(),
            anulado_en  timestamptz
        )
    """)
    op.execute("""
        CREATE TABLE operacion.lleva_envio_guias (
            envio_id integer NOT NULL REFERENCES operacion.lleva_envios(id) ON DELETE CASCADE,
            serial   text    NOT NULL,
            periodo  text    NOT NULL,
            cod_sec  text    NOT NULL,
            orden    text,
            PRIMARY KEY (envio_id, serial)
        )
    """)
    op.execute("CREATE INDEX ix_lleva_envio_guias_serial ON operacion.lleva_envio_guias (serial)")

    op.execute("CREATE SCHEMA IF NOT EXISTS puente")
    op.execute("""
        CREATE TABLE puente.lleva_salida (
            id           integer     PRIMARY KEY,   -- = operacion.lleva_envios.id
            archivo      text        NOT NULL,      -- contenido de lleva_<id>.txt
            creado_en    timestamptz NOT NULL DEFAULT now(),
            entregado_en timestamptz
        )
    """)
    op.execute("""
        CREATE TABLE puente.lleva_resultado (
            id       integer     PRIMARY KEY,       -- = operacion.lleva_envios.id
            linea    text        NOT NULL,          -- ESTADO|planilla|aplicadas|omitidas|mensaje
            leido_en timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TABLE puente.latido (
            clave    text PRIMARY KEY,              -- 'aplicador_lleva'
            valor    text NOT NULL,                 -- contenido de vivo.txt (fecha y hora del SCO)
            visto_en timestamptz NOT NULL,          -- cuándo cambió por última vez (reloj de Postgres)
            leido_en timestamptz NOT NULL
        )
    """)
    op.execute(f"""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'replicador') THEN
                {GRANTS_PUENTE}
            END IF;
        END $$
    """)


def downgrade() -> None:
    op.execute("DROP SCHEMA IF EXISTS puente CASCADE")
    op.execute("DROP TABLE IF EXISTS operacion.lleva_envio_guias")
    op.execute("DROP TABLE IF EXISTS operacion.lleva_envios")
