"""Esquema operacion: la base única de guías construida desde legacy.* (ola 1, paso 6).

- operacion.guias: una fila por serial (índice único desde el primer día: la medición del
  2026-12-01 dio solo 2 seriales vigentes repetidos y 4 vacíos). Núcleo común, pista
  administrativa, pista de escaneo, datos propios del cliente en JSONB y el origen en legacy.
- operacion.guias_conflictos: todas las versiones de los seriales repetidos (con la fila
  completa en `datos`, para recalcular el ganador sin releer legacy) y las filas sin serial.
- operacion._etl: hasta dónde llegó el ETL en cada tabla de legacy.
- operacion.v_seriales_conflicto: informe de repetidos y vacíos, sin datos personales.

Solo el backend escribe aquí: el rol `replicador` no recibe nada en este esquema.
Los datos personales (nombre, identificación, dirección, teléfono) quedan en claro hasta el
diseño S6; operacion.guias no se expone en pantallas antes de eso.
Ver docs/diseno_ola1_replicador.md §7.2 y app/services/etl_guias.py.

Revision ID: 066
Revises: 065
Create Date: 2026-12-02
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "066"
down_revision: Union[str, None] = "065"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ts = sa.TIMESTAMP(timezone=True)

# Las mismas listas están en app/services/etl_guias.py (las migraciones no importan código de
# la app): si cambian, hay que cambiarlas en los dos lados. Una prueba verifica que coincidan.
_NUCLEO = [
    ("orden", sa.Text), ("entidad", sa.Text), ("no_entidad", sa.Text), ("servicio", sa.Text),
    ("f_emi", sa.Date), ("f_rad", sa.Date), ("f_ven", sa.Date), ("f_grab", sa.Date),
    ("nombred", sa.Text), ("identdes", sa.Text), ("dirdes1", sa.Text), ("dir_ori", sa.Text),
    ("dir_num", sa.Text), ("dir_pred", sa.Text), ("barrd1", sa.Text), ("ciudad1", sa.Text),
    ("dpto1", sa.Text), ("teled1", sa.Text), ("oficina", sa.Text), ("empresa", sa.Text),
    ("cod_sec", sa.Text), ("ruta", sa.Text), ("costado", sa.Text), ("planilla", sa.Text),
    ("cod_men", sa.Text), ("f_lleva", sa.Date), ("valor", sa.Numeric), ("peso_volum", sa.Numeric),
    ("est_his", sa.Text), ("comentario", sa.Text),
]
_ADMINISTRATIVA = [
    ("retorno", sa.Text), ("cod_mot", sa.Text), ("motivo", sa.Text), ("f_ret", sa.Date),
    ("lote", sa.Text), ("usua_ret", sa.Text),
]
_ESCANEO = [
    ("ret_esc", sa.Text), ("cod_esc", sa.Text), ("mot_esc", sa.Text), ("f_esc", sa.Date),
    ("lot_esc", sa.Text), ("imagen", sa.Text), ("drive", sa.Text),
]


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS operacion")
    op.execute("REVOKE ALL ON SCHEMA operacion FROM PUBLIC")

    op.create_table(
        "guias",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("serial", sa.Text(), nullable=False),
        *[sa.Column(n, t(), nullable=True) for n, t in _NUCLEO + _ADMINISTRATIVA + _ESCANEO],
        sa.Column("datos_cliente", JSONB(), nullable=True),
        sa.Column("tabla_legacy", sa.String(64), nullable=False),
        sa.Column("recno_legacy", sa.Integer(), nullable=False),
        sa.Column("hash_legacy", sa.BigInteger(), nullable=False),
        sa.Column("actualizado", _ts, nullable=False, server_default=sa.func.now()),
        schema="operacion",
    )
    op.create_index("ux_guias_serial", "guias", ["serial"], unique=True, schema="operacion")
    op.create_index("ix_guias_origen", "guias", ["tabla_legacy", "recno_legacy"], schema="operacion")
    op.create_index("ix_guias_f_emi", "guias", ["f_emi"], schema="operacion")

    op.create_table(
        "guias_conflictos",
        sa.Column("tabla_legacy", sa.String(64), primary_key=True),
        sa.Column("recno_legacy", sa.Integer(), primary_key=True),
        sa.Column("serial", sa.Text(), nullable=True),
        sa.Column("hash_legacy", sa.BigInteger(), nullable=False),
        sa.Column("f_emi", sa.Date(), nullable=True),
        sa.Column("motivo", sa.String(20), nullable=False),
        sa.Column("gana", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("datos", JSONB(), nullable=False),
        sa.Column("detectado", _ts, nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("motivo IN ('repetido', 'sin_serial')", name="ck_guias_conflictos_motivo"),
        sa.CheckConstraint("(motivo = 'sin_serial') = (serial IS NULL)", name="ck_guias_conflictos_serial"),
        schema="operacion",
    )
    op.create_index("ix_guias_conflictos_serial", "guias_conflictos", ["serial"], schema="operacion")

    op.create_table(
        "_etl",
        sa.Column("tabla", sa.String(64), primary_key=True),
        sa.Column("ultima_corrida", _ts, nullable=False),
        sa.Column("visto_hasta", _ts, nullable=True),  # max(_visto_en) procesado (reloj del replicador)
        sa.Column("filas", sa.BigInteger(), nullable=False, server_default="0"),
        schema="operacion",
    )

    # Informe de repetidos y vacíos (paso 6, 2c): sin nombre, dirección, teléfono ni cédula.
    op.execute("""
        CREATE VIEW operacion.v_seriales_conflicto AS
        SELECT c.motivo, c.serial,
               count(*) OVER (PARTITION BY c.motivo, c.serial) AS versiones,
               c.gana, c.tabla_legacy, c.recno_legacy,
               c.datos->>'orden' AS orden, c.datos->>'entidad' AS entidad,
               c.datos->>'no_entidad' AS no_entidad, c.f_emi, c.detectado
          FROM operacion.guias_conflictos c
         ORDER BY c.motivo, c.serial, c.gana DESC, c.f_emi DESC NULLS LAST, c.recno_legacy DESC
    """)


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS operacion.v_seriales_conflicto")
    op.drop_table("_etl", schema="operacion")
    op.drop_index("ix_guias_conflictos_serial", table_name="guias_conflictos", schema="operacion")
    op.drop_table("guias_conflictos", schema="operacion")
    op.drop_index("ix_guias_f_emi", table_name="guias", schema="operacion")
    op.drop_index("ix_guias_origen", table_name="guias", schema="operacion")
    op.drop_index("ux_guias_serial", table_name="guias", schema="operacion")
    op.drop_table("guias", schema="operacion")
    op.execute("DROP SCHEMA IF EXISTS operacion")
