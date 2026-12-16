"""Abrevia la dirección de una orden como se hacía antes de subirla al SCO: 'CARRERA 80 # 55 - 65' → 'CR 80 55 65'.

La vía va como la deja arrastre (CR, CL, TR): con esa forma busca la ruta en bas_eje y compara con el histórico.

Usa ajustar_dir_leonisa, que también pone el apartamento antes que la torre, pero solo si no pierde nada:
esa función quita nombres de conjunto y a veces el número de la casa ('CASA G99' → 'CS G'). Si pierde algo,
se abrevia palabra por palabra.
"""
from __future__ import annotations

import re
from collections import Counter

from app.services.direcciones_service import ajustar_dir_leonisa
from app.services.sector_sobres import N_DANADA, dir_num_sco

_PALABRAS = {
    **dict.fromkeys(("CARRERA", "CRA", "KRA", "KR", "CR"), "CR"),
    **dict.fromkeys(("CALLE", "CLLE", "CLL", "CL"), "CL"),
    **dict.fromkeys(("TRANSVERSAL", "TRANSV", "TRV", "TV"), "TR"),
    **dict.fromkeys(("DIAGONAL", "DIAG"), "DG"),
    **dict.fromkeys(("APARTAMENTO", "APTO", "APT", "AP"), "APTO"),
    **dict.fromkeys(("INTERIOR", "INT"), "INT"),
    "TORRE": "TO", "BLOQUE": "BL", "CASA": "CS", "PISO": "PS",
}
# Sin S, E, N, O (puntos cardinales) ni T (torre): '10 T 2' no es la calle 10T
_LETRA_SUELTA = re.compile(r"\b(\d+) ([A-DF-MP-RU-Z])(?= |$)")


def _basica(direccion: str) -> str:
    t = N_DANADA.sub(" ", re.sub(r"[#.,°º]", " ", direccion.upper()))
    t = re.sub(r"(?<=\w)\s*-\s*(?=\w)", " ", t)
    t = re.sub(r"(?<=[\dA-Z]) (?:NO|NRO) +(?=\d)", " ", t)
    # 'CRA50' y 'APTO301': solo se separan las palabras conocidas
    t = re.sub(r"\b([A-Z]+)(\d)", lambda m: f"{m[1]} {m[2]}" if m[1] in _PALABRAS else m[0], t)
    t = " ".join(_PALABRAS.get(p, p) for p in t.split())
    return _LETRA_SUELTA.sub(r"\1\2", t)


def _letras(texto: str) -> Counter[str]:
    return Counter(c for c in _basica(texto) if c.isalnum())


def abreviar(direccion: str, ancho: int) -> str:
    """No pierde letras ni números y no cambia el sector. Si no se puede, la devuelve como llegó.

    `ancho`: lo que cabe en el SCO. Puede crecer (51CA152 → 51 CS 152), pero no dejar por fuera una que cabía."""
    tope = max(ancho, len(direccion))
    for corta in (_basica(ajustar_dir_leonisa(direccion)), _basica(direccion)):
        if (corta and len(corta) <= tope and _letras(corta) == _letras(direccion)
                and dir_num_sco(corta) == dir_num_sco(direccion)):
            return corta
    return direccion
