"""Búsqueda de guías del histórico sobre operacion.guias (paso 7 de la Ola 1).

Reemplaza la consulta a bases_web.histo (MariaDB del servidor WEB, hallazgo S1) en la pantalla
de buscar:
- por serial: ILIKE sobre `serial`, que está en claro (índice de trigramas, migración 069);
- por cédula o teléfono: índice ciego HMAC (cifrado_s6), sin descifrar para buscar;
- por nombre: no se puede, porque `nombred` está cifrado y no tiene índice. Ese modo sigue en
  bases_web hasta que se decida (docs/plan_2026-12-04.md §1a).

Solo se descifran el nombre y la dirección de las filas que se devuelven (máximo LIMITE), y
cada consulta queda en audit.accesos (S4) en la misma transacción: si no se puede registrar,
no se devuelve nada.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.services import cifrado_s6
from app.services.cifrado_s6 import Llaves

LIMITE = 100
MODOS = ("serial", "cedula", "telefono")
RECURSO = "buscar_guias"


@dataclass
class GuiaEncontrada:
    serial: str
    nombre: str | None
    direccion: str | None
    ciudad: str | None
    f_emi: date | None
    cod_men: str | None
    estado: str | None


def _escapar_like(valor: str) -> str:
    return valor.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def es_relleno(normalizado: str) -> bool:
    """Un solo dígito repetido (0000000000000, 1111111…): el valor que se pone cuando no hay
    cédula o teléfono real. En producción `0…0` (13) lo comparten cientos de destinatarios
    distintos (medición del 2026-12-04), así que buscarlo mostraría guías de todos ellos."""
    return len(set(normalizado)) <= 1


def enmascarar(valor: str) -> str:
    """Para el registro: solo los últimos 4 dígitos de una cédula o un teléfono."""
    d = cifrado_s6.norm_cedula(valor) or ""
    return "*" * max(len(d) - 4, 0) + d[-4:]


# Descifra solo si la fila está cifrada con la llave cargada; si no, queda en NULL en vez de
# fallar toda la consulta (pasa durante una rotación de llave).
_SELECT = """
    SELECT serial, f_emi, ciudad1, cod_men, cod_esc,
           CASE WHEN llave_version = :version THEN pgp_sym_decrypt(nombred_c, :llave) END AS nombred,
           CASE WHEN llave_version = :version THEN pgp_sym_decrypt(dirdes1_c, :llave) END AS dirdes1
      FROM operacion.guias
"""


async def buscar(c: AsyncConnection, llaves: Llaves, termino: str, modo: str) -> list[GuiaEncontrada]:
    """Guías del histórico que coinciden, las más recientes primero. No registra (ver `registrar`)."""
    if modo not in MODOS:
        raise ValueError(f"modo no soportado: {modo}")
    termino = termino.strip()
    params: dict = {"version": llaves.version, "llave": llaves.cifrado, "limite": LIMITE}
    if modo == "serial":
        if not termino:
            return []
        donde = "serial ILIKE :patron"
        params["patron"] = f"%{_escapar_like(termino)}%"
    else:
        normal = cifrado_s6.norm_cedula(termino) if modo == "cedula" else cifrado_s6.norm_telefono(termino)
        if normal is None or es_relleno(normal):
            return []
        donde = "identdes_ix = :ix" if modo == "cedula" else "teled1_ix = :ix"
        params["ix"] = cifrado_s6.indice_ciego(llaves, normal)
    filas = await c.execute(
        text(f"{_SELECT} WHERE {donde} ORDER BY f_emi DESC NULLS LAST, serial LIMIT :limite"), params)
    return [GuiaEncontrada(serial=f.serial, nombre=f.nombred, direccion=f.dirdes1, ciudad=f.ciudad1,
                           f_emi=f.f_emi, cod_men=f.cod_men, estado=f.cod_esc) for f in filas]


async def buscar_seriales(c: AsyncConnection, llaves: Llaves, seriales: list[str]) -> dict[str, GuiaEncontrada]:
    """Guías con esos seriales EXACTOS (la búsqueda por listado), por serial. No registra."""
    if not seriales:
        return {}
    filas = await c.execute(text(f"{_SELECT} WHERE serial = ANY(:seriales)"),
                            {"version": llaves.version, "llave": llaves.cifrado, "seriales": list(seriales)})
    return {f.serial: GuiaEncontrada(serial=f.serial, nombre=f.nombred, direccion=f.dirdes1, ciudad=f.ciudad1,
                                     f_emi=f.f_emi, cod_men=f.cod_men, estado=f.cod_esc) for f in filas}


async def registrar(c: AsyncConnection, *, usuario: dict, ip: str | None, equipo: str | None,
                    modo: str, termino: str, guias: list[GuiaEncontrada], canal: str = "web") -> None:
    """Deja la consulta en audit.accesos (S4). El commit es de quien llama. Solo la cédula y el
    teléfono se enmascaran; el serial y el texto del listado ("listado de 25") quedan como van."""
    termino = termino.strip()
    await registrar_acceso(
        c, usuario=usuario, ip=ip, equipo=equipo, recurso=RECURSO, modo=modo,
        termino=enmascarar(termino) if modo in ("cedula", "telefono") else termino[:100],
        seriales=[g.serial for g in guias], canal=canal,
    )


async def registrar_acceso(c: AsyncConnection, *, usuario: dict, ip: str | None, equipo: str | None,
                           recurso: str, modo: str, termino: str, seriales: list[str], canal: str = "web") -> None:
    """Una fila en audit.accesos (S4) por cada consulta que muestra datos personales. El commit es
    de quien llama. `termino` va tal cual: quien llama enmascara lo que haga falta."""
    await c.execute(text("""
        INSERT INTO audit.accesos (usuario_id, username, canal, ip, equipo, recurso, resultados, detalle)
        VALUES (:uid, :username, :canal, :ip, :equipo, :recurso, :n,
                jsonb_build_object('modo', CAST(:modo AS text), 'termino', CAST(:termino AS text),
                                   'seriales', CAST(:seriales AS text[])))
    """), {
        "uid": usuario.get("id"), "canal": canal, "username": (usuario.get("username") or "")[:50] or None,
        "ip": ip, "equipo": (equipo or "")[:200] or None, "recurso": recurso, "n": len(seriales),
        "modo": modo, "termino": termino, "seriales": list(seriales),
    })
