"""Reglas del ingreso de órdenes, portadas del SCO (u/admin2/ordene1.prg, subirord.prg, subirbcs.prg).

Solo funciones puras: no leen la base ni escriben nada. El sector de Bogotá no sale de aquí sino de
la dirección (tabla `zonas` del SCO).

Diferencia con el legado: los textos se comparan sin tildes. En el SCO, "BOGOTÁ" o "CHOCÓ" con tilde
no coincidían con la regla y quedaban con la tarifa o el sector equivocados.
"""
from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal


def normalizar(texto: str | None) -> str:
    """Mayúsculas, sin tildes y sin espacios repetidos. La Ñ se conserva."""
    out = []
    for ch in (texto or "").upper():
        if ch == "Ñ":
            out.append(ch)
        else:
            out.extend(c for c in unicodedata.normalize("NFD", ch) if not unicodedata.combining(c))
    return " ".join("".join(out).split())


# ── Fecha de radicación (ordene1.prg) ────────────────────────────────────────────

def fecha_radicacion(ahora: datetime) -> date:
    """Antes de las 05:00, el mismo día; el sábado, el lunes; cualquier otro día, el siguiente.
    No mira festivos, igual que el SCO: en pantalla se puede cambiar."""
    if ahora.hour < 5:
        return ahora.date()
    return ahora.date() + timedelta(days=2 if ahora.weekday() == 5 else 1)


# ── Serial (PROCEDURE CONTROL de subirord.prg) ───────────────────────────────────

def digito_verificador(base: str) -> int:
    """Módulo 10 con pesos 3, 1, 3, 1… sobre los 9 primeros dígitos."""
    if len(base) != 9 or not (base.isascii() and base.isdigit()):
        raise ValueError("la base del serial debe tener 9 dígitos")
    suma = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(base))
    return -suma % 10


def serial_valido(serial: str) -> bool:
    return (len(serial) == 10 and serial.isascii() and serial.isdigit()
            and digito_verificador(serial[:9]) == int(serial[9]))


def seriales_desde(ultimo: str, cantidad: int) -> list[str]:
    """Los que asignaría subirord después de `ultimo`: salta a la decena siguiente + 100.
    En producción los asigna el SCO; esto sirve para comparar y para las pruebas."""
    inicio = int(ultimo[:9]) // 10 * 10 + 100
    bases = [str(inicio + n) for n in range(1, cantidad + 1)]
    return [b + str(digito_verificador(b)) for b in bases]


# ── Sector por departamento ──────────────────────────────────────────────────────

# (prefijo del departamento, sector). Los de CONTIENE se buscan en cualquier parte del texto.
SECTOR_DPTO: tuple[tuple[str, str], ...] = (
    ("ANTIO", "_ANTIOQ"), ("AT", "_ATLANT"), ("ARA", "_ARAUCA"), ("RAUC", "_ARAUCA"),
    ("BOLIV", "_BOLIVA"), ("BOYAC", "_BOYACA"), ("CALDA", "_CALDAS"), ("CASAN", "_CASANA"),
    ("CESAR", "_CESAR"), ("CHOCO", "_CHOCO"), ("HUILA", "_HUILA"), ("META", "_META"),
    ("GUAIN", "_GUAINI"), ("VALLE", "_VALLE"), ("CAQUE", "_CAQUET"), ("CAUCA", "_CAUCA"),
    ("NORTE", "_NORTE"), ("TOLIM", "_TOLIMA"), ("SANTA", "_SANTAN"), ("PUTU", "_PUTUMA"),
    ("GUAVI", "_GUAVIA"), ("AMAZO", "_AMAZON"), ("MAGDA", "_MAGDAL"),
    # No están en subirord; así quedaron en las órdenes 124015, 124016 y 124017
    ("RISAR", "_RISARA"), ("QUIND", "_QUINDI"), ("SUCRE", "_SUCRE"), ("NARIN", "_NARINO"),
    ("NARIÑ", "_NARINO"),
)
SECTOR_DPTO_CONTIENE: tuple[tuple[str, str], ...] = (("GUAJIR", "_GUAJIR"), ("RDOBA", "_CORDOB"))


def es_bogota(ciudad: str | None) -> bool:
    return normalizar(ciudad).startswith("BOGOTA")


def sector_por_departamento(dpto: str | None) -> str | None:
    """None si el departamento no basta (Bogotá va por dirección; Cundinamarca, por municipio) o no se
    conoce su sector (Vaupés, Vichada, San Andrés): no se inventa, se avisa en pantalla."""
    d = normalizar(dpto)
    for texto, sector in SECTOR_DPTO_CONTIENE:
        if texto in d:
            return sector
    for prefijo, sector in SECTOR_DPTO:
        if d.startswith(prefijo):
            return sector
    return None


def clave_municipio(ciudad: str | None) -> str:
    """Para buscar en sec_uni: "MOSQUERA - CMAR" → "MOSQUERA", "NARIÑO" → "NARINO".
    sec_uni guarda la Ñ en la codificación del DOS (byte 165), que en el ERP se lee como ¥."""
    return normalizar(normalizar(ciudad).split(" -")[0].replace("¥", "N").replace("Ñ", "N"))


def sectores_cundinamarca(sec_uni: Iterable[tuple[str, str]]) -> dict[str, str]:
    """{municipio: sector} con las filas (ciudad1, cod_sec) de Cundinamarca. Un municipio con dos
    sectores distintos no entra: lo decide una persona. Soacha no está en la lista y lleva uno fijo."""
    vistos: dict[str, set[str]] = {}
    for ciudad, sector in sec_uni:
        clave = clave_municipio(ciudad)
        if clave and sector.strip() and not es_bogota(clave):
            vistos.setdefault(clave, set()).add(sector.strip())
    return {"SOACHA": "A_SOACHA_1"} | {c: s.pop() for c, s in vistos.items() if len(s) == 1}


# Mensajería de cada departamento en el Banco. Va en el .DAT que se le devuelve. Sale de sus guías de
# sep-dic 2026: cada departamento tiene una sola, menos Cundinamarca.
COURRIER_BANCO: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("SERVILLA", ("BOGOTA",)),
    ("PRINDEL", ("ANTIO", "CALDA", "CAQUE", "CAUCA", "CHOCO", "HUILA", "NARIN", "NARIÑ", "QUIND", "RISAR",
                 "TOLIM", "VALLE")),
    ("LECTA", ("ATLAN", "BOLIV", "CESAR", "CORDO", "CUNDI", "GUAJI", "LA GUAJI", "MAGDA", "SAN ANDR", "SUCRE")),
    ("J.R.G.", ("SANTA",)), ("ENVIGOEX", ("NORTE",)),
    ("F&S", ("ARAUC", "CASAN", "META")), ("POSTAL_COL", ("BOYAC",)),
    ("SAUL_VARGAS", ("AMAZO", "GUAIN", "GUAVI", "PUTUM", "VICHA")),
)
COURRIER_BANCO_CUNDI = {"SOACHA": "SERVILLA", "FONTIBON": "SERVILLA", "GIRARDOT": "PRINDEL", "TOCAIMA": "PRINDEL"}


def courrier_banco(dpto: str | None, ciudad: str | None = "") -> str | None:
    d = normalizar(dpto)
    if d.startswith("CUNDI"):
        if es_bogota(ciudad):
            return "SERVILLA"
        if propia := COURRIER_BANCO_CUNDI.get(clave_municipio(ciudad)):
            return propia
    return next((c for c, prefijos in COURRIER_BANCO if d.startswith(prefijos)), None)


# Municipios de Cundinamarca con sector propio en el Banco, como quedan en guia8853. Los demás, _CUNDIN.
# Mosquera llega sin sector en todas sus guías: se le pone el de sec_uni.
_PROPIOS_BANCO = ("CAJICA", "CHIA", "COTA", "FACATATIVA", "FUNZA", "GACHANCIPA", "GIRARDOT", "LA CALERA",
                  "MADRID", "NEMOCON", "SIBATE", "SOPO", "TABIO", "TENJO", "TOCAIMA", "ZIPAQUIRA")


def sector_cundinamarca_banco(ciudad: str | None, sec_uni: Mapping[str, str]) -> str:
    clave = clave_municipio(ciudad)
    if clave in ("SOACHA", "MOSQUERA"):
        return sec_uni.get(clave, "")
    return f"_{clave[:9]}" if clave in _PROPIOS_BANCO else "_CUNDIN"


# ── Tarifa y peso ────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Tarifa:
    """Una fila de operacion.tarifas_guia. Los campos vacíos sirven para cualquiera."""
    peso: int
    valor: Decimal
    destino: str = ""
    entidad: str = ""  # prefijo
    servicio: str = ""  # prefijo
    zona: str = ""  # bogota | resto


def tarifa(tarifas: Iterable[Tarifa], destino: str, entidad: str, servicio: str,
           ciudad: str | None) -> Tarifa | None:
    """La más específica: cliente y servicio, luego destino, luego Bogotá o resto."""
    ent, ser = normalizar(entidad), normalizar(servicio)
    zona = "bogota" if es_bogota(ciudad) else "resto"
    sirven = [t for t in tarifas
              if t.destino in ("", destino) and t.zona in ("", zona)
              and ent.startswith(normalizar(t.entidad)) and ser.startswith(normalizar(t.servicio))]
    return max(sirven, default=None, key=lambda t: (
        len(t.entidad), len(t.servicio), bool(t.destino), bool(t.zona)))
