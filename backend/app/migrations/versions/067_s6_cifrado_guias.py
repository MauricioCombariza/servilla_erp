"""S6: cifrado de los campos personales de operacion.guias (docs/diseno_ola1_replicador.md §7.3).

Diseño aprobado por el Comité de Seguridad el 2026-12-03.

- pgcrypto: el ETL (app/services/etl_guias.py) cifra con pgp_sym_encrypt dentro del mismo SQL.
- operacion.guias recibe una columna bytea cifrada por cada campo personal (`<campo>_c`), los
  índices ciegos `identdes_ix` y `teled1_ix` (HMAC-SHA256 con una llave distinta) y
  `llave_version` (versión de la llave con que se cifró la fila, para poder rotarla).
- operacion._etl recibe `llave_version`: si cambia la versión, el ETL relee la tabla completa
  y recifra todo.

Las columnas en claro (nombred, identdes, dirdes1, dir_ori, teled1) NO se borran aquí: el ETL
nuevo las deja en NULL al reescribir cada fila. Se quitan en la 069, cuando el cifrado esté
verificado en producción. La fuente sigue siendo legacy.*, así que no se pierde nada.

Las llaves no pasan por aquí: viven en /root/servilla_llaves del VPS y llegan al backend como
secrets de Docker (/run/secrets/s6_llave y /run/secrets/s6_indice).

Revision ID: 067
Revises: 066
Create Date: 2026-12-03
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "067"
down_revision: Union[str, None] = "066"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Las mismas listas están en app/services/etl_guias.py (CIFRADAS e INDICES); una prueba
# verifica que coincidan.
_CIFRADAS = ["nombred", "identdes", "dirdes1", "dir_ori", "teled1"]
_INDICES = ["identdes", "teled1"]


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")
    for campo in _CIFRADAS:
        op.add_column("guias", sa.Column(f"{campo}_c", sa.LargeBinary(), nullable=True), schema="operacion")
    for campo in _INDICES:
        op.add_column("guias", sa.Column(f"{campo}_ix", sa.LargeBinary(), nullable=True), schema="operacion")
        op.create_index(f"ix_guias_{campo}_ix", "guias", [f"{campo}_ix"], schema="operacion")
    op.add_column("guias", sa.Column("llave_version", sa.Text(), nullable=True), schema="operacion")
    op.add_column("_etl", sa.Column("llave_version", sa.Text(), nullable=True), schema="operacion")
    _parametros_en_logs(apagar=True)


def _parametros_en_logs(apagar: bool) -> None:
    """Que Postgres nunca escriba en su log los parámetros de una consulta (donde va la llave).

    log_statement ya es none y log_parameter_max_length_on_error ya es 0 (por defecto); queda
    log_parameter_max_length, que vale -1 (todo) si alguien enciende el log de consultas.
    ALTER SYSTEM no corre dentro de una transacción y necesita superusuario (`servilla` lo es);
    con otro usuario se avisa y se sigue, para no frenar el despliegue.
    """
    with op.get_context().autocommit_block():
        conn = op.get_bind()
        if not conn.execute(sa.text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")).scalar():
            print("067: el usuario no es superusuario; poner a mano log_parameter_max_length = 0")
            return
        if apagar:
            conn.execute(sa.text("ALTER SYSTEM SET log_parameter_max_length = 0"))
        else:
            conn.execute(sa.text("ALTER SYSTEM RESET log_parameter_max_length"))
        conn.execute(sa.text("SELECT pg_reload_conf()"))


def downgrade() -> None:
    _parametros_en_logs(apagar=False)
    op.drop_column("_etl", "llave_version", schema="operacion")
    op.drop_column("guias", "llave_version", schema="operacion")
    for campo in _INDICES:
        op.drop_index(f"ix_guias_{campo}_ix", table_name="guias", schema="operacion")
        op.drop_column("guias", f"{campo}_ix", schema="operacion")
    for campo in _CIFRADAS:
        op.drop_column("guias", f"{campo}_c", schema="operacion")
    # pgcrypto se deja: otras partes podrían usarla y quitarla no deshace nada de esta migración
