"""Sector de Bogotá de un sobre a partir de su dirección.

Igual que buscar_sector de dirnum: la dirección se pasa a los 18 dígitos de dir_num del SCO y se busca
en los rangos de def_sect. Lo que no se pueda ubicar devuelve None: no se inventa, se elige a mano.

No confundir con sectorizacion_service: esas son las zonas de paquetes.
"""
from __future__ import annotations

import re
from functools import lru_cache

from app.services.dirnum_service import generar_direccion_numerica
from app.services.estandarizar_direcciones import estandarizar_direccion
from app.services.sector_sobres_tabla import RANGOS


def sector_dir_num(dir_num: str | None) -> str | None:
    if not dir_num or len(dir_num) != 18 or not dir_num.isdigit():
        return None
    via, cruce = dir_num[:9], dir_num[9:]
    i = 1 if dir_num[1] == "1" else 5  # calles y diagonales, o carreras y transversales
    for r in RANGOS:
        if r[i] <= via <= r[i + 1] and r[i + 2] <= cruce <= r[i + 3]:
            return r[0]
    return None


# "… 30 SUR TO 4 AP 301": estandarizar_direccion pierde el SUR si sigue una palabra de dos letras
_TRAS_CARDINAL = re.compile(r"(\d\s*[A-Z]?\s*(?:SUR\s*ESTE|SUR|ESTE))\s+(?!SUR\b|ESTE\b|OESTE\b)[A-Z].*$")
_VIA_TRAS_CARDINAL = re.compile(r"\b(SUR|ESTE)\s+(?:KR|CR|CRA|CL|DG|TV|TR|AV)\s+(?=\d)")  # "CL 5 SUR KR 10 20"
_PLACA_S = re.compile(r"^(\S+ \S+ \S+ \d+)S$")  # "30 S" o "30S": la placa no lleva letra, es SUR

# "CR 78A N 130 20": la N es "número". La Ñ entre números es un "Nº" dañado en el archivo del cliente
N_DANADA = re.compile(r"(?:(?<=\d)|(?<=\d[A-Z]))Ñ +(?=\d)|(?<=[\dA-Z]) Ñ *(?=\d)")
_N_DE_NUMERO = re.compile(N_DANADA.pattern + r"|(?<=[\dA-Z]) (?:N|NO|NRO|\*) +(?=\d)")


# Al ingresar una orden la misma dirección se pide unas 8 veces: con 6.000 guías eran 25 s
@lru_cache(maxsize=16_384)
def direccion_ajustada(direccion: str | None) -> str | None:
    texto = " ".join((direccion or "").upper().split())
    texto = re.sub(r"\bSUR\s+E\b", "SUR ESTE", texto)
    texto = _VIA_TRAS_CARDINAL.sub(r"\1 ", texto)
    # Si al cortar se pierde parte de la dirección ("CL 5 SUR KR 10 20"), vale el texto completo
    ajustada = estandarizar_direccion(_TRAS_CARDINAL.sub(r"\1", texto)) or estandarizar_direccion(texto)
    return _PLACA_S.sub(r"\1 SUR", ajustada) if ajustada else None


def dir_num_sco(direccion: str | None) -> str | None:
    """dir_num como la guarda el SCO: en las calles del sur y sur este el lado va al revés que en
    generar_direccion_numerica (comprobado con 7.682 guías de sep-dic 2026, sin excepciones)."""
    d = generar_direccion_numerica(direccion_ajustada(direccion))
    if not d and direccion and (sin_n := _N_DE_NUMERO.sub(" ", direccion.upper())) != direccion.upper():
        d = generar_direccion_numerica(direccion_ajustada(sin_n))
    if d and d[0] in "23" and d[1] == "1":
        d = d[:8] + ("1" if d[8] == "3" else "3") + d[9:]
    return d


def sector_bogota(direccion: str | None) -> str | None:
    return sector_dir_num(dir_num_sco(direccion))


def version_sur(dir_num: str) -> str | None:
    """La misma dirección, pero en el sur. None si ya trae cardinal."""
    if dir_num[0] != "1":
        return None
    lado = ("1" if dir_num[8] == "3" else "3") if dir_num[1] == "1" else dir_num[8]
    return f"2{dir_num[1:8]}{lado}{dir_num[9:]}"


def corregir_con_historial(dir_num: str, conocidas: set[str]) -> str:
    """Hay clientes que no escriben SUR. Si esta dirección nunca ha llegado como norte y sí como sur,
    es sur. `conocidas`: dir_num de las guías anteriores."""
    sur = version_sur(dir_num)
    return sur if sur and sur in conocidas and dir_num not in conocidas else dir_num
