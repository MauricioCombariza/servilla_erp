"""Envíos de planilla-lleva del ERP al SCO (puente de la Ola 2, opción 4 del menú `plan`).

Mientras el SCO siga siendo el maestro de la cajonera, el ERP no genera la planilla: arma la lista
de guías (operador, sectores con homólogos, sectores quitados) y la guarda como un envío. El
archivo del envío se deja en H:\\datos\\guias\\erp_lleva\\ y en el SCO lo aplica plan_erp.prg, que
numera con compania.cs_plani y escribe como plan_fis.prg. El ERP ve el resultado por el replicador.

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


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS operacion.lleva_envio_guias")
    op.execute("DROP TABLE IF EXISTS operacion.lleva_envios")
