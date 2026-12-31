"""S6: llaves y uso del cifrado de campos personales (docs/diseno_ola1_replicador.md §7.3).

- Dos llaves distintas: una cifra (pgp_sym_encrypt, AES-256) y otra arma los índices ciegos
  (HMAC-SHA256) para buscar por cédula o teléfono sin descifrar.
- Viven en archivos de solo lectura montados como secrets de Docker (/run/secrets/…), nunca
  en la base, el repositorio ni el .env. Copia en el gestor de claves de la empresa.
- Van siempre a Postgres como parámetros ($1), nunca pegadas en el SQL: si una consulta falla,
  el log (log_min_error_statement) muestra el texto con $1 y no la llave.
- `s2k-mode=1` (sin iteraciones): la llave es aleatoria de 384 bits y no necesita estirarse;
  con el modo por defecto la corrida completa del ETL tardaría más de una hora.

Descifrar es solo para el detalle de una guía: quien lo exponga en un endpoint debe dejar
cada descifrado en el registro de consultas (S4).
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.config import settings

log = logging.getLogger("app.services.etl_guias")

VERSION = "s6v1"
OPCIONES = "cipher-algo=aes256, s2k-mode=1"
LARGO_MINIMO = 32

# Campos de operacion.guias que se guardan cifrados (columna <campo>_c) y los que además
# tienen índice ciego (<campo>_ix). En datos_cliente: <campo>_c en base64.
CIFRADAS = ("nombred", "identdes", "dirdes1", "dir_ori", "teled1")
INDICES = {"identdes": "cedula", "teled1": "telefono"}
CLIENTE_CIFRADAS = ("nom_bcs", "dir_bcs", "cedula_bcs", "tel_bcs")

_NO_DIGITO = re.compile(r"[^0-9]")


class SinLlaves(RuntimeError):
    """Faltan las llaves S6 o no sirven: no se escribe nada en claro."""


@dataclass(frozen=True)
class Llaves:
    cifrado: str = field(repr=False)
    indice: str = field(repr=False)
    version: str = VERSION

    def __post_init__(self) -> None:
        if len(self.cifrado) < LARGO_MINIMO or len(self.indice) < LARGO_MINIMO:
            raise SinLlaves(f"las llaves S6 deben tener al menos {LARGO_MINIMO} caracteres")
        if self.cifrado == self.indice:
            raise SinLlaves("la llave de cifrado y la del índice deben ser distintas")


def cargar(ruta_cifrado: str | None = None, ruta_indice: str | None = None) -> Llaves:
    """Lee las dos llaves. Lanza SinLlaves si falta alguna o no sirve (sin mostrar su valor)."""
    rutas = (ruta_cifrado or settings.s6_llave_archivo, ruta_indice or settings.s6_indice_archivo)
    valores = []
    for ruta in rutas:
        try:
            valores.append(Path(ruta).read_text(encoding="utf-8").strip())
        except OSError as e:
            raise SinLlaves(f"no se pudo leer {ruta}: {e.strerror}") from None
    return Llaves(cifrado=valores[0], indice=valores[1])


# ── Normalización (la misma regla que usa el ETL en SQL) ─────────────────────────

def norm_cedula(valor: str | None) -> str | None:
    """Solo dígitos."""
    d = _NO_DIGITO.sub("", valor or "")
    return d or None


def norm_telefono(valor: str | None) -> str | None:
    """Los últimos 10 dígitos."""
    d = _NO_DIGITO.sub("", valor or "")[-10:]
    return d or None


def sql_norm_cedula(expr: str) -> str:
    return f"NULLIF(regexp_replace({expr}, '[^0-9]', '', 'g'), '')"


def sql_norm_telefono(expr: str) -> str:
    return f"NULLIF(right(regexp_replace({expr}, '[^0-9]', '', 'g'), 10), '')"


def indice_ciego(llaves: Llaves, normalizado: str) -> bytes:
    """El mismo valor que hmac(normalizado, llave_indice, 'sha256') de pgcrypto."""
    return hmac.new(llaves.indice.encode(), normalizado.encode(), hashlib.sha256).digest()


# La misma persona para el arrastre: cliente, documento y nombre, tal como llegan. El prefijo evita que coincida
# con el índice de la cédula, que usa la misma llave.
_SEP = "\x1f"


def clave_arrastre(llaves: Llaves, no_entidad: str, identdes: str, nombred: str) -> bytes:
    return indice_ciego(llaves, _SEP.join(("arrastre", no_entidad, identdes, nombred)))


def sql_clave_arrastre(no_entidad: str, identdes: str, nombred: str) -> str:
    """El mismo valor que clave_arrastre, con expresiones de texto. Usa :llave_indice."""
    partes = " || chr(31) || ".join(f"coalesce({x}, '')" for x in (no_entidad, identdes, nombred))
    return f"hmac('arrastre' || chr(31) || {partes}, :llave_indice, 'sha256')"


def sql_clave_arrastre_cifrada(alias: str) -> str:
    """Lo mismo, desde una guía ya cifrada. Usa :llave y :llave_indice."""
    return sql_clave_arrastre(f"{alias}.no_entidad", f"pgp_sym_decrypt({alias}.identdes_c, :llave)",
                              f"pgp_sym_decrypt({alias}.nombred_c, :llave)")


def sql_indice_direccion(expr: str) -> str:
    """HMAC de la dirección como se compara: mayúsculas y un solo espacio. NULL si está vacía. Usa :llave_indice.
    Se calcula siempre en Postgres, al guardar y al buscar, para que haya una sola regla."""
    normal = f"NULLIF(upper(btrim(regexp_replace({expr}, '\\s+', ' ', 'g'))), '')"
    return f"hmac('direccion' || chr(31) || {normal}, :llave_indice, 'sha256')"


# ── Búsqueda y detalle ───────────────────────────────────────────────────────────

async def buscar_por_cedula(c: AsyncConnection, llaves: Llaves, cedula: str) -> list[str]:
    """Seriales de las guías cuyo destinatario tiene esa cédula. No descifra nada."""
    n = norm_cedula(cedula)
    if n is None:
        return []
    filas = await c.execute(text("SELECT serial FROM operacion.guias WHERE identdes_ix = :ix ORDER BY serial"),
                            {"ix": indice_ciego(llaves, n)})
    return [f[0] for f in filas]


async def buscar_por_telefono(c: AsyncConnection, llaves: Llaves, telefono: str) -> list[str]:
    """Seriales de las guías con ese teléfono (comparando los últimos 10 dígitos)."""
    n = norm_telefono(telefono)
    if n is None:
        return []
    filas = await c.execute(text("SELECT serial FROM operacion.guias WHERE teled1_ix = :ix ORDER BY serial"),
                            {"ix": indice_ciego(llaves, n)})
    return [f[0] for f in filas]


async def descifrar_guia(c: AsyncConnection, llaves: Llaves, serial: str) -> dict[str, str | None] | None:
    """Campos personales de una guía, en claro. None si no existe.

    El llamador (un endpoint de detalle) debe registrar el descifrado en el registro de
    consultas (S4).
    """
    version = (await c.execute(text("SELECT llave_version FROM operacion.guias WHERE serial = :serial"),
                               {"serial": serial})).first()
    if version is None:
        return None
    if version[0] is not None and version[0] != llaves.version:
        raise SinLlaves(f"la guía está cifrada con {version[0]} y la llave cargada es {llaves.version}")
    campos = ", ".join(f"pgp_sym_decrypt({c_}_c, :llave) AS {c_}" for c_ in CIFRADAS)
    cliente = ", ".join(
        f"pgp_sym_decrypt(decode(datos_cliente->>'{c_}_c', 'base64'), :llave) AS {c_}" for c_ in CLIENTE_CIFRADAS)
    fila = (await c.execute(text(f"SELECT {campos}, {cliente} FROM operacion.guias WHERE serial = :serial"),
                            {"llave": llaves.cifrado, "serial": serial})).first()
    return dict(fila._mapping) if fila is not None else None
