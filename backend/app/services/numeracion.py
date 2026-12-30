"""Números que da el ERP desde el corte del SCO: seriales de guía por histórico y planillas (migración 079).

Siguen las mismas series del SCO. El día del corte se cargan los contadores con el último número de allá
(`iniciar`). Desde ahí se toman aquí, con la fila bloqueada y dentro de la transacción que escribe las guías
o la planilla: si esa transacción se deshace, el número no se gasta, y dos personas no reciben el mismo.

Seriales: la regla de ord_erp.prg y subirord.prg. Después del último serial se salta a la decena siguiente
más 100 y se sigue de uno en uno; el décimo dígito es el verificador (ingreso_reglas.digito_verificador).
Planillas: compania.cs_plani del SCO, de uno en uno (plan_erp.prg). Las de ciudades llevan otra serie,
compania.cs_cajon (ciu_erp.prg).

Piloto: el SCO todavía numera. Se adelanta allá el consecutivo y se le da al ERP el rango que quedó libre, con
`tope`: al llegar a él la serie se agota en vez de seguir con números del SCO. El corte lo quita.
"""
from __future__ import annotations

import re

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.services.ingreso_reglas import digito_verificador, serial_valido

_HISTORICO = re.compile(r"^[0-9]{4}$")


class SinContador(RuntimeError):
    """La serie no se ha iniciado: antes del corte, el SCO es quien numera."""


class SerieAgotada(RuntimeError):
    """Se acabó el rango reservado para el piloto."""


def _nombre_serial(historico: str) -> str:
    if not _HISTORICO.match(historico):
        raise ValueError(f"histórico no válido: {historico!r}")
    return f"serial_{historico}"


async def _tomar(c: AsyncConnection, nombre: str, avance) -> tuple[int, int]:
    """(último antes, último después). `avance(ultimo)` dice hasta dónde llega la serie."""
    f = (await c.execute(text("SELECT ultimo, tope FROM operacion.contadores WHERE nombre = :n FOR UPDATE"),
                         {"n": nombre})).first()
    if f is None:
        raise SinContador(f"El contador {nombre} no se ha iniciado: hasta el corte numera el SCO")
    ultimo, nuevo = f.ultimo, avance(f.ultimo)
    if f.tope is not None and nuevo > f.tope:
        raise SerieAgotada(f"El contador {nombre} llegó al final del rango reservado ({f.tope})")
    await c.execute(text("UPDATE operacion.contadores SET ultimo = :u, actualizado = now() WHERE nombre = :n"),
                    {"u": nuevo, "n": nombre})
    return ultimo, nuevo


async def tomar_seriales(c: AsyncConnection, historico: str, cantidad: int) -> list[str]:
    """`cantidad` seriales seguidos del histórico, con su dígito verificador."""
    if cantidad < 1:
        raise ValueError("la cantidad debe ser al menos 1")
    _, fin = await _tomar(c, _nombre_serial(historico), lambda u: u // 10 * 10 + 100 + cantidad)
    bases = [str(b) for b in range(fin - cantidad + 1, fin + 1)]
    if len(bases[-1]) != 9:
        raise RuntimeError(f"la serie del histórico {historico} se pasó de 9 dígitos")
    return [b + str(digito_verificador(b)) for b in bases]


async def tomar_planilla(c: AsyncConnection) -> int:
    """El número de la planilla nueva."""
    _, nuevo = await _tomar(c, "planilla", lambda u: u + 1)
    return nuevo


async def tomar_planilla_ciudad(c: AsyncConnection) -> int:
    """El número de la planilla de ciudades nueva."""
    _, nuevo = await _tomar(c, "planilla_ciudad", lambda u: u + 1)
    return nuevo


async def iniciar_serial(c: AsyncConnection, historico: str, ultimo_serial: str) -> None:
    """Día del corte: el último serial que dio el SCO en ese histórico. No retrocede una serie ya iniciada."""
    if not serial_valido(ultimo_serial):
        raise ValueError(f"el último serial no es válido: {ultimo_serial!r}")
    await _iniciar(c, _nombre_serial(historico), int(ultimo_serial[:9]))


async def iniciar_planilla(c: AsyncConnection, ultima: int, tope: int | None = None) -> None:
    """Día del corte: la última planilla que numeró el SCO (compania.cs_plani menos 1). Con `tope`, el rango
    del piloto: de ultima + 1 a tope."""
    await _iniciar(c, "planilla", ultima, tope)


async def iniciar_planilla_ciudad(c: AsyncConnection, ultima: int, tope: int | None = None) -> None:
    """La última planilla de ciudades del SCO (compania.cs_cajon)."""
    await _iniciar(c, "planilla_ciudad", ultima, tope)


async def _iniciar(c: AsyncConnection, nombre: str, ultimo: int, tope: int | None = None) -> None:
    await c.execute(text("""
        INSERT INTO operacion.contadores (nombre, ultimo, tope) VALUES (:n, :u, :t)
        ON CONFLICT (nombre) DO UPDATE SET ultimo = greatest(operacion.contadores.ultimo, EXCLUDED.ultimo),
               tope = EXCLUDED.tope, actualizado = now()
    """), {"n": nombre, "u": ultimo, "t": tope})
