"""Excel para revisar los sectores de Bogotá: solo lo que hay que mirar.

    python -m scripts.comparar_sectores salida.xlsx [--real sectores_vps.csv] [--direcciones lista.txt]

--real: CSV sin encabezado con orden, fecha, cod_sec, dir_num (operacion.guias). Compara el sector que
        lleva hoy cada guía con el de la tabla.
--direcciones: una dirección por línea, para ver cruces y sectores sin M cuando no hay archivo real.
No usa la base ni lee nombres. La salida trae direcciones: es un archivo reservado.
"""
from __future__ import annotations

import argparse
import csv
import re
from collections import Counter, defaultdict

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from app.services.sector_sobres import dir_num_sco
from app.services.sector_sobres_tabla import RANGOS

EJEMPLOS = 3
CARDINAL = {"1": "", "2": " SUR", "3": " SUR ESTE", "4": " ESTE"}


def posibles(d: str) -> list[str]:
    """Todos los sectores donde cabe, en el orden de la tabla. El ERP toma el primero."""
    i = 1 if d[1] == "1" else 5
    return list(dict.fromkeys(r[0] for r in RANGOS
                              if r[i] <= d[:9] <= r[i + 1] and r[i + 2] <= d[9:] <= r[i + 3]))


def con_m(sector: str) -> bool:
    return bool(re.search(r"M\d*$", sector))


def igual(a: str, b: str) -> bool:
    return "".join(a.split()) == "".join(b.split())


def _letras(n: int) -> str:
    """Al revés de codificar_letras."""
    if n <= 100:
        return ""
    if n < 128:
        return "BIS" + (chr(64 + n - 101) if n > 101 else "")
    k, m = divmod(n - 129, 29)
    return chr(65 + k) + ("" if m == 0 else "BIS" + (chr(64 + m - 1) if m > 1 else ""))


def texto(d: str) -> str:
    """210050001012100020 → "CL 5 # 12 - 20 SUR"."""
    return (f"{'CL' if d[1] == '1' else 'CR'} {int(d[2:5])}{_letras(int(d[5:8]))} # "
            f"{int(d[9:12])}{_letras(int(d[12:15]))} - {int(d[15:])}{CARDINAL.get(d[0], '')}")


def _hoja(wb: Workbook, titulo: str, nota: str, encabezado: list[str], filas: list[list]) -> None:
    h = wb.create_sheet(titulo)
    h.append([nota])
    h["A1"].font = Font(italic=True)
    h.append(encabezado)
    for c in h[2]:
        c.font = Font(bold=True)
    for f in filas:
        h.append(f)
    h.freeze_panes = "A3"
    h.auto_filter.ref = f"A2:{get_column_letter(len(encabezado))}{len(filas) + 2}"
    for n in range(1, len(encabezado) + 1):
        largo = max((len(str(f[n - 1])) for f in [encabezado, *filas]), default=10)
        h.column_dimensions[get_column_letter(n)].width = min(largo + 3, 70)


def _agrupar(pares: list[tuple[tuple, str]]) -> list[list]:
    """[(clave, dir_num)] → [*clave, veces, ejemplos], de más a menos."""
    veces: Counter = Counter()
    ejemplos: dict[tuple, list[str]] = defaultdict(list)
    for clave, d in pares:
        veces[clave] += 1
        if len(ejemplos[clave]) < EJEMPLOS and texto(d) not in ejemplos[clave]:
            ejemplos[clave].append(texto(d))
    return [[*k, n, *(ejemplos[k] + [""] * EJEMPLOS)[:EJEMPLOS]] for k, n in veces.most_common()]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("salida")
    ap.add_argument("--real")
    ap.add_argument("--direcciones")
    a = ap.parse_args()

    resumen: list[list] = []
    reales: list[tuple[str, str]] = []  # (dir_num, sector de hoy)
    dirs: list[str] = []
    if a.real:
        with open(a.real, encoding="utf-8", newline="") as f:
            leidas = [(r[3].strip(), r[2].strip()) for r in csv.reader(f) if len(r) == 4]
        reales = [(d, s) for d, s in leidas if re.fullmatch(r"[1-4][13]\d{16}", d) and re.match("[A-Z]", s)]
        dirs = [d for d, _ in reales]
        resumen += [["Guías de Bogotá en el archivo", len(leidas)],
                    ["Comparables (con dirección numérica y sector normal)", len(reales)]]
    if a.direcciones:
        with open(a.direcciones, encoding="utf-8") as f:
            lineas = [x.strip() for x in f if x.strip()]
        nums = [dir_num_sco(x) for x in lineas]
        dirs += [d for d in nums if d]
        resumen += [["Direcciones en la lista", len(lineas)], ["No se pudieron leer", nums.count(None)]]

    cabe = {d: posibles(d) for d in set(dirs)}
    n = max(len(dirs), 1)

    def cuenta(nombre: str, cantidad: int, total: int) -> None:
        resumen.append([nombre, cantidad, f"{cantidad / max(total, 1):.1%}"])

    cuenta("Quedan en un sector con M", sum(bool(cabe[d]) and con_m(cabe[d][0]) for d in dirs), n)
    cuenta("Quedan en un sector sin M", sum(bool(cabe[d]) and not con_m(cabe[d][0]) for d in dirs), n)
    cuenta("Caben en más de un sector", sum(len(cabe[d]) > 1 for d in dirs), n)
    cuenta("No caben en ninguno", sum(not cabe[d] for d in dirs), n)

    wb = Workbook()
    wb.remove(wb.active)
    pos = [f"Ejemplo {i + 1}" for i in range(EJEMPLOS)]
    if reales:
        iguales = [(d, s) for d, s in reales if cabe[d] and igual(cabe[d][0], s)]
        otros = [(d, s) for d, s in reales if cabe[d] and not igual(cabe[d][0], s)]
        en_lista = [(d, s) for d, s in otros if any(igual(x, s) for x in cabe[d])]
        cuenta("IGUAL al sector real", len(iguales), len(reales))
        cuenta("DISTINTO al sector real", len(otros), len(reales))
        cuenta("   … y el real es otro de los posibles (solo falla el orden)", len(en_lista), len(reales))
        _hoja(wb, "Diferencias", "Empieza por arriba: son las que más se repiten.",
              ["Sector real", "Sector de la tabla", "¿El real también cabe?", "Guías", *pos],
              _agrupar([((s, cabe[d][0], "Sí" if any(igual(x, s) for x in cabe[d]) else "No"), d)
                        for d, s in otros]))
        _hoja(wb, "Sin sector en la tabla", "Tienen sector real, pero la tabla no los cubre.",
              ["Sector real", "Guías", *pos], _agrupar([((s,), d) for d, s in reales if not cabe[d]]))
    cruces = [((" / ".join(cabe[d]), cabe[d][0], "Sí" if any(map(con_m, cabe[d])) else "No"), d)
              for d in dirs if len(cabe[d]) > 1]
    _hoja(wb, "Cruces", "Direcciones que caben en varios sectores. Hoy gana el primero.",
          ["Sectores posibles", "Gana", "¿Alguno con M?", "Direcciones", *pos], _agrupar(cruces))
    _hoja(wb, "Fuera de los M", "Direcciones que no quedan en ningún sector con M.",
          ["Sector", "Direcciones", *pos],
          _agrupar([((cabe[d][0] if cabe[d] else "(ninguno)",), d) for d in dirs
                    if not any(map(con_m, cabe[d]))]))
    _hoja(wb, "Resumen", "Sectores de Bogotá: tabla de dirnum", ["Dato", "Cantidad", "%"],
          [[*f, ""][:3] for f in resumen])
    wb.move_sheet("Resumen", -len(wb.sheetnames))
    wb.save(a.salida)
    for f in resumen:
        print(*f, sep="\t")


if __name__ == "__main__":
    main()
