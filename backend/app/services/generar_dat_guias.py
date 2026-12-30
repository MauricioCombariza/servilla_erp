"""Filas de una orden para Generar DAT BCS sobre operacion.guias (paso 7 de la Ola 1, consumidor 6).

Reemplaza `bases_web.fetch_histo_orden` (MariaDB del servidor WEB, hallazgo S1), que usan las
cuatro pantallas de /generar-dat (DAT, formato Servilla, orden completa e informe global):
mismas columnas y mismo formato, para que los .dat salgan iguales byte a byte.

- `identdes` y `nombred` están cifrados (S6): se descifran solo los de esa orden, y quien llama
  registra la consulta en audit.accesos (S4, recurso `generar_dat`) en la misma transacción.
  Con bases_web esas pantallas no dejaban registro.
- `dir_pred`, `barrd1`, `ciudad1`… van en claro, como en histo.
- `f_emi` sale como en histo ('YYYY.MM.DD'); `courrier` sale de datos_cliente (guia8853).
- Una fila por serial (en operacion.guias el serial es único); en histo puede haber repetidos y
  los servicios se quedan con la última. Orden de las filas: el del legado (tabla y registro);
  en las órdenes del ERP, el de ingreso (secuencia).

La orden se busca por su número (índice ix_guias_orden_num, migración 073), igual que la
consulta de órdenes.
"""
from __future__ import annotations

from datetime import date

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.services.cifrado_s6 import Llaves

RECURSO = "generar_dat"

# Las columnas de fetch_histo_orden, en el mismo orden.
COLUMNAS = ("identdes", "oficina", "nombred", "dir_pred", "barrd1", "ciudad1", "dpto1", "serial", "courrier",
            "orden", "retorno", "ret_esc", "motivo", "cod_sec", "f_emi")

_SQL = text("""
    SELECT CASE WHEN llave_version = :version THEN pgp_sym_decrypt(identdes_c, :llave) END AS identdes,
           oficina,
           CASE WHEN llave_version = :version THEN pgp_sym_decrypt(nombred_c, :llave) END AS nombred,
           dir_pred, barrd1, ciudad1, dpto1, serial, datos_cliente->>'courrier' AS courrier,
           orden, retorno, ret_esc, motivo, cod_sec, f_emi
      FROM operacion.guias
     WHERE (substring(btrim(orden) from '^-?[0-9]+')::bigint) = :n
     ORDER BY tabla_legacy, recno_legacy, secuencia, serial
""")


def _fecha(v: date | None) -> str | None:
    return v.strftime("%Y.%m.%d") if v else None


async def filas_orden(c: AsyncConnection, llaves: Llaves, orden: str) -> list[dict]:
    """Las guías de la orden, como las devuelve fetch_histo_orden. No registra."""
    orden = (orden or "").strip()
    if not orden.isdigit():
        return []
    res = await c.execute(_SQL, {"n": int(orden), "version": llaves.version, "llave": llaves.cifrado})
    filas = []
    for f in res.mappings():
        fila = {k: f[k] for k in COLUMNAS}
        fila["f_emi"] = _fecha(fila["f_emi"])
        filas.append(fila)
    return filas
