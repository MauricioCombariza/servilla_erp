"""Escaneo de entregas y devoluciones (corte del SCO, fase 4).

- operacion.motivos_retorno: el código y el texto con que queda la guía. Los de siempre, más los que el SCO usó en
  devoluciones en los últimos seis meses (retorno/motivos.dbf no se replica). `activo` = sale en la pantalla.
- Índice de movimientos por tipo y fecha: cada guía escaneada deja una fila.
- page_key escaneo_guias: solo el rol administrador la recibe; a bodega se le da desde Administración.

Revision ID: 087
Revises: 086
Create Date: 2026-12-30
"""
from typing import Sequence, Union

from alembic import op

revision: str = "087"
down_revision: Union[str, None] = "086"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE operacion.motivos_retorno (
            clase   text    NOT NULL CHECK (clase IN ('E', 'D')),
            cod_mot text    NOT NULL CHECK (cod_mot ~ '^[1-9][0-9]?$'),
            motivo  text    NOT NULL CHECK (btrim(motivo) <> ''),
            activo  boolean NOT NULL DEFAULT true,
            PRIMARY KEY (clase, cod_mot)
        )
    """)
    # Los textos son los que reconocen la carga de gestión y el .DAT del Banco (el SCO los corta a 15 letras)
    op.execute("""
        INSERT INTO operacion.motivos_retorno (clase, cod_mot, motivo) VALUES
            ('E', '50', 'Entrega'), ('D', '1', 'Traslado'), ('D', '2', 'Direccion Errad'), ('D', '5', 'Dir Incompleta'),
            ('D', '17', 'Desconocido'), ('D', '21', 'Inconsistente'), ('D', '22', 'Rehusada'),
            ('D', '33', 'Dir Incompleta'), ('D', '36', 'Zona Alto Riesg'), ('D', '48', 'No Cubrimiento')
    """)
    op.execute("""
        INSERT INTO operacion.motivos_retorno (clase, cod_mot, motivo)
        SELECT 'D', btrim(cod_mot), mode() WITHIN GROUP (ORDER BY btrim(motivo))
          FROM operacion.guias
         WHERE btrim(retorno) = 'D' AND btrim(cod_mot) ~ '^[1-9][0-9]?$' AND btrim(cod_mot) NOT IN ('50', '97')
           AND btrim(motivo) <> '' AND f_ret > current_date - 180
         GROUP BY 2 HAVING count(*) >= 10
        ON CONFLICT DO NOTHING
    """)
    op.execute("CREATE INDEX ix_movimientos_guia_tipo ON operacion.movimientos_guia (tipo, creado_en)")
    op.execute("""INSERT INTO rol_paginas (rol, page_key) VALUES ('administrador', 'escaneo_guias')
                  ON CONFLICT DO NOTHING""")


def downgrade() -> None:
    op.execute("DELETE FROM rol_paginas WHERE page_key = 'escaneo_guias'")
    op.execute("DROP INDEX operacion.ix_movimientos_guia_tipo")
    op.execute("DROP TABLE operacion.motivos_retorno")
