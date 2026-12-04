"""Paso 7 de la Ola 1: compara la búsqueda por serial en bases_web.histo y en operacion.guias.

Toma N seriales al azar de operacion.guias (de los 2 últimos años) y los busca exactos en las
dos fuentes. Reporta cuántos coinciden y, de los que no, el serial y QUÉ campos difieren,
nunca los valores: la salida no lleva nombres ni direcciones. La corrida queda en
audit.accesos (canal 'script'), porque descifra datos personales para comparar.

Uso, dentro del backend de producción (lee las llaves de /run/secrets):
    docker exec servilla_backend python -m scripts.comparar_buscar --n 50
"""

import argparse
import asyncio
import re

from sqlalchemy import text

from app.database import engine
from app.services import cifrado_s6, guias_consulta
from app.services.bases_web import buscar_histo

CAMPOS = (("nombre", "nombred"), ("direccion", "dirdes1"), ("ciudad", "ciudad1"),
          ("cod_men", "cod_men"), ("estado", "cod_esc"))


def _n(v) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip().upper()


def _fecha(v) -> str:
    """Solo los dígitos de la fecha: date(2025, 3, 7) y '2025.03.07' quedan en '20250307'."""
    return re.sub(r"\D", "", str(v or ""))[:8]


async def main(n: int) -> None:
    llaves = cifrado_s6.cargar()
    async with engine.connect() as c:
        seriales = [s for (s,) in await c.execute(text(
            "SELECT serial FROM operacion.guias TABLESAMPLE SYSTEM (1) "
            "WHERE f_emi >= now() - interval '2 years' ORDER BY random() LIMIT :n"), {"n": n})]
        iguales, sin_histo, distintos = 0, [], []
        vistos = []
        for serial in seriales:
            g = next((x for x in await guias_consulta.buscar(c, llaves, serial, "serial") if x.serial == serial), None)
            h = next((r for r in await buscar_histo(serial, "serial") if str(r.get("serial") or "").strip() == serial.strip()), None)
            if g is not None:
                vistos.append(g)
            if h is None:
                sin_histo.append(serial)
                continue
            dif = [campo for campo, col in CAMPOS if _n(getattr(g, campo)) != _n(h.get(col))]
            # histo.f_emi es VARCHAR 'YYYY.MM.DD'; guias.f_emi es date.
            if _fecha(g.f_emi) != _fecha(h.get("f_emi")):
                dif.append("f_emi")
            if dif:
                distintos.append((serial, dif))
            else:
                iguales += 1
        await guias_consulta.registrar(c, usuario={"username": "script:comparar_buscar"}, ip=None, equipo=None,
                                       modo="serial", termino=f"muestra de {len(seriales)}", guias=vistos,
                                       canal="script")
        await c.commit()

    print(f"Seriales comparados: {len(seriales)}")
    print(f"  iguales en todos los campos: {iguales}")
    print(f"  no están en bases_web.histo: {len(sin_histo)} {sin_histo[:10]}")
    print(f"  con diferencias: {len(distintos)}")
    conteo: dict[str, int] = {}
    for _, dif in distintos:
        for campo in dif:
            conteo[campo] = conteo.get(campo, 0) + 1
    print(f"  campos que difieren (veces): {conteo}")
    for serial, dif in distintos[:20]:
        print(f"    {serial}: {', '.join(dif)}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--n", type=int, default=50)
    asyncio.run(main(p.parse_args().n))
