"""Ingreso de órdenes desde el ERP (reemplaza ordene1 + subirord / subirbcs / subir51 del SCO).

El ERP arma y valida la orden; el SCO la escribe en ordenes.dbf y en el histórico. El número viene del
cuaderno de órdenes y se escribe en el ERP, como hoy en ordene1 (c_orden.secuencia está atrasado):
1. El backend guarda la orden (operacion.ingreso_ordenes + ingreso_guias) y deja el archivo cifrado
   en puente.orden_salida.
2. El replicador lo descifra, lo sube a /datos/guias/erp_lleva/ y marca entregado_en.
3. ord_erp.prg lo aplica; su respuesta llega a puente.orden_resultado y ahí mismo se borra el
   contenido de orden_salida.

Tres destinos (`historico` es el periodo del archivo del SCO y cambia con el año):
- general        guia2601  el serial lo asigna el SCO
- bcs            guia8853  el serial lo asigna el SCO, en otra numeración
- serial_cliente guia8851  el serial es la guía del cliente (Pronticourrier)

Los campos personales van solo cifrados (<campo>_c, S6). La migración que quita las columnas en
claro de operacion.guias pasa a ser la 076.

Revision ID: 075
Revises: 074
Create Date: 2026-12-15
"""
import json
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

revision: str = "075"
down_revision: Union[str, None] = "074"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ROLES = ["administrador", "logistica"]

# Formatos de los archivos de las órdenes 124003, 124015 a 124017 y 124032
_BD = {"tipo": "ancho_fijo", "largo": 288, "columnas": {
    "tipo_documento": [1, 2], "documento": [3, 34], "consecutivo": [35, 40], "nombre": [41, 105],
    "direccion": [106, 170], "barrio": [171, 216], "ciudad": [217, 251], "departamento": [252, 286]}}
LAYOUTS = [
    ("Banco Caja Social (BD_…BDBC)", "bcs", _BD),
    ("Vehigroup (BD_BDBC_VHG)", "general", _BD),
    ("Leonisa (texto con |)", "general", {
        "tipo": "delimitado", "separador": "|", "encabezado": False, "columnas": {
            "departamento": 2, "ciudad": 3, "documento": 4, "nombre": 5, "direccion": 6, "barrio": 7,
            "telefono": 8, "celular": 9, "guia_cliente": 16, "producto": 17}}),
    ("Pronticourrier (Excel)", "serial_cliente", {
        "tipo": "excel", "columnas": {
            "nombre": "DESTINATARIO", "direccion": "DIRECCION", "ciudad": "MUNICIPIO",
            "departamento": "DEPARTAMENTO", "orden_cliente": "ORDEN DE SERVICIO",
            "referencia": "REFERENCIA", "guia_cliente": "NUMERO DE GUIA"}}),
]

# También en replicador/sql/rol.sql, para una instalación nueva (el rol se crea después).
GRANTS_PUENTE = """
    GRANT SELECT, UPDATE (entregado_en) ON puente.orden_salida TO replicador;
    GRANT SELECT, INSERT ON puente.orden_resultado TO replicador;
"""


def upgrade() -> None:
    op.execute("""
        CREATE TABLE operacion.layouts_cliente (
            id             serial PRIMARY KEY,
            nombre         text        NOT NULL UNIQUE,
            destino        text        NOT NULL CHECK (destino IN ('general', 'bcs', 'serial_cliente')),
            definicion     jsonb       NOT NULL,   -- ingreso_importador.Layout
            actualizado_por integer,
            actualizado_en timestamptz NOT NULL DEFAULT now()
        )
    """)
    # bindparams y no f-string: op.execute toma los ":" del JSON como parámetros
    op.get_bind().execute(
        text("INSERT INTO operacion.layouts_cliente (nombre, destino, definicion) VALUES (:n, :d, CAST(:j AS jsonb))"),
        [{"n": n, "d": d, "j": json.dumps(j)} for n, d, j in LAYOUTS])
    # Las de subirord y subir51, fijas en el código del SCO. '' = cualquiera. Gana la más específica.
    op.execute("""
        CREATE TABLE operacion.tarifas_guia (
            id       serial PRIMARY KEY,
            destino  text    NOT NULL CHECK (destino IN ('', 'general', 'bcs', 'serial_cliente')),
            entidad  text    NOT NULL DEFAULT '',   -- prefijo
            servicio text    NOT NULL DEFAULT '',   -- prefijo
            zona     text    NOT NULL DEFAULT '' CHECK (zona IN ('', 'bogota', 'resto')),
            peso     integer NOT NULL CHECK (peso > 0),
            valor    numeric(12, 2) NOT NULL CHECK (valor >= 0),
            UNIQUE (destino, entidad, servicio, zona)
        )
    """)
    op.execute("""
        INSERT INTO operacion.tarifas_guia (destino, entidad, servicio, zona, peso, valor) VALUES
            ('', '', '', 'bogota', 50, 721.75),
            ('', '', '', 'resto', 50, 801.08),
            ('', 'LEONISA', 'PAQUETES', '', 250, 3169),
            ('', 'LEONISA', 'CATALOGO', '', 200, 1449),
            ('', 'LEONISA', 'ACTIVATE', '', 150, 1449),
            ('serial_cliente', '', '', '', 200, 887.40)
    """)
    op.execute("""
        CREATE TABLE operacion.ingreso_ordenes (
            id             serial PRIMARY KEY,
            destino        text        NOT NULL CHECK (destino IN ('general', 'bcs', 'serial_cliente')),
            historico      text        NOT NULL CHECK (historico ~ '^[0-9]{4}$'),
            prueba         boolean     NOT NULL DEFAULT false,  -- el SCO escribe en erp_prueba/
            entidad        text        NOT NULL,
            servicio       text        NOT NULL,
            cod_ser        text        NOT NULL DEFAULT '',
            comentario     text        NOT NULL DEFAULT '',
            llego_en       timestamp   NOT NULL,                -- hora de Bogotá, como f_llego/h_llego
            f_radica       date        NOT NULL,
            f_vence        date        NOT NULL,
            guias          integer     NOT NULL CHECK (guias > 0),
            archivo_nombre text,                                -- NULL = digitada a mano
            archivo_sha256 text,
            creado_por     integer,
            creado_en      timestamptz NOT NULL DEFAULT now(),
            anulado_en     timestamptz,
            -- El del cuaderno de órdenes. Único aquí (índice de abajo); el SCO lo vuelve a comprobar
            orden          integer     NOT NULL CHECK (orden BETWEEN 1 AND 999999),
            nro_guia       integer     NOT NULL DEFAULT 0 CHECK (nro_guia BETWEEN 0 AND 999999),
            rechazada      boolean     NOT NULL DEFAULT false,  -- desde aquí, lo que responde el SCO
            serial_primero text,
            serial_ultimo  text,
            CHECK (f_vence >= f_radica)
        )
    """)
    # Una orden anulada o rechazada no llegó al SCO: su número se puede volver a usar
    op.execute("""
        CREATE UNIQUE INDEX uq_ingreso_ordenes_orden ON operacion.ingreso_ordenes (orden)
        WHERE anulado_en IS NULL AND NOT rechazada AND NOT prueba
    """)
    op.execute("CREATE INDEX ix_ingreso_ordenes_sha ON operacion.ingreso_ordenes (archivo_sha256)")
    op.execute("""
        CREATE TABLE operacion.ingreso_guias (
            ingreso_id    integer NOT NULL REFERENCES operacion.ingreso_ordenes(id) ON DELETE CASCADE,
            secuencia     integer NOT NULL CHECK (secuencia > 0),
            serial        text,                     -- serial_cliente: al crear; los demás: del SCO
            nombre_c      bytea   NOT NULL,
            direccion_c   bytea   NOT NULL,
            documento_c   bytea,
            telefono_c    bytea,
            celular_c     bytea,
            llave_version text    NOT NULL,
            barrio        text    NOT NULL DEFAULT '',
            ciudad        text    NOT NULL,
            departamento  text    NOT NULL,
            referencia    text    NOT NULL DEFAULT '',
            producto      text    NOT NULL DEFAULT '',
            cod_sec       text    NOT NULL,
            peso          integer NOT NULL,
            valor         numeric(12, 2) NOT NULL,
            PRIMARY KEY (ingreso_id, secuencia),
            UNIQUE (ingreso_id, serial)
        )
    """)
    op.execute("CREATE INDEX ix_ingreso_guias_serial ON operacion.ingreso_guias (serial)")

    op.execute("""
        CREATE TABLE puente.orden_salida (
            id           integer     PRIMARY KEY,   -- = operacion.ingreso_ordenes.id
            archivo_c    bytea,                     -- or<id>.txt, cifrado con la llave del puente
            creado_en    timestamptz NOT NULL DEFAULT now(),
            entregado_en timestamptz
        )
    """)
    op.execute("""
        CREATE TABLE puente.orden_resultado (
            id       integer     PRIMARY KEY,       -- = operacion.ingreso_ordenes.id
            linea    text        NOT NULL,          -- ESTADO|orden|guias|primero|ultimo|mensaje
            leido_en timestamptz NOT NULL DEFAULT now()
        )
    """)
    # En la base y no en el backend: los datos personales no quedan en el puente aunque el ERP esté caído
    op.execute("""
        CREATE FUNCTION puente.borrar_orden_salida() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
        BEGIN
            UPDATE puente.orden_salida SET archivo_c = NULL WHERE id = NEW.id;
            RETURN NULL;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER tr_orden_resultado AFTER INSERT ON puente.orden_resultado
        FOR EACH ROW EXECUTE FUNCTION puente.borrar_orden_salida()
    """)
    op.execute(f"""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'replicador') THEN
                {GRANTS_PUENTE}
            END IF;
        END $$
    """)

    valores = ", ".join(f"('{rol}', 'ingreso_ordenes')" for rol in ROLES)
    op.execute(f"""
        INSERT INTO rol_paginas (rol, page_key) VALUES {valores}
        ON CONFLICT ON CONSTRAINT uq_rol_paginas_rol_page DO NOTHING
    """)


def downgrade() -> None:
    op.execute("DELETE FROM rol_paginas WHERE page_key = 'ingreso_ordenes'")
    op.execute("DROP TABLE IF EXISTS puente.orden_resultado, puente.orden_salida")
    op.execute("DROP FUNCTION IF EXISTS puente.borrar_orden_salida()")
    op.execute("""DROP TABLE IF EXISTS operacion.ingreso_guias, operacion.ingreso_ordenes,
                  operacion.tarifas_guia, operacion.layouts_cliente""")
