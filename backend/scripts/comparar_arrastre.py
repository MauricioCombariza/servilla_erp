"""Compara el arrastre calculado en el ERP (services/arrastre.py) con el que hizo el SCO en una orden.

Sirve para órdenes ingresadas desde el ERP: operacion.ingreso_guias guarda el sector que tenía cada guía ANTES
del arrastre. Hace dos cosas:
1. modo "sco" contra lo que quedó en legacy.guiaNNNN: est_his, cod_sec, ruta y dir_num. Prueba las reglas.
2. modo "meses" (el que se usará desde el corte) contra el modo "sco": cuántas guías cambian.

No escribe nada en la base: la transacción es de solo lectura. Muestra solo secuencias, seriales, sectores,
rutas y estados; nunca nombre, dirección ni documento.

Uso, dentro del backend de producción:
    docker exec servilla_backend python -m scripts.comparar_arrastre --estructura
    docker exec servilla_backend python -m scripts.comparar_arrastre --orden 124048
    docker exec servilla_backend python -m scripts.comparar_arrastre --orden 124048 --excel /tmp/arrastre.xlsx
"""
from __future__ import annotations

import argparse
import asyncio
import time
from collections import Counter
from dataclasses import dataclass, replace
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.database import AsyncSessionLocal
from app.services import arrastre, ingreso_arrastre, ingreso_ordenes
from app.services import ingreso_reglas as reglas_ingreso

CAMPOS = ("est_his", "cod_sec", "ruta", "dir_num")
ALIADAS = ("PRINDEL", "LECTA")


class NoSePuede(ValueError):
    """El mensaje se muestra tal cual."""


@dataclass(frozen=True)
class Comparacion:
    guias: int
    faltan: list[str]
    sco: list[arrastre.Guia]
    meses: list[arrastre.Guia]
    real: list[dict[str, str]]  # serial y CAMPOS, como quedaron en el SCO
    campos: tuple[str, ...]

    def distintas(self, campo: str) -> list[int]:
        return [n for n, (g, r) in enumerate(zip(self.sco, self.real)) if getattr(g, campo).strip() != r[campo].strip()]

    def cambian(self) -> list[int]:
        return [n for n, (a, b) in enumerate(zip(self.sco, self.meses)) if a.cod_sec != b.cod_sec]


def _meses(est_his: str) -> tuple[str, ...]:
    """Los meses de las guías anteriores. Con una sola no se distingue cuál es: el replicador quita los espacios."""
    e = est_his.strip()
    return (e[:2], e[9:11]) if len(e) > 9 else (e[:2],)


def por_que(sco: str, erp: str) -> str:
    """En qué se diferencian dos estados históricos."""
    if not sco.strip() or not erp.strip():
        return "solo el SCO tiene historia" if sco.strip() else "solo el ERP tiene historia"
    if _meses(sco) != _meses(erp):
        return "otros meses"
    # Solo cambia la marca = # de la dirección
    return "misma historia, otra dirección" if sco.strip().translate(_SIN_MARCA) == erp.strip().translate(_SIN_MARCA) \
        else "mismos meses, otro estado"


_SIN_MARCA = str.maketrans("=#", "  ")


def _v(f: dict[str, Any], campo: str) -> str:
    v = f.get(campo)
    return "" if v is None else str(v).rstrip()


def _antes(f: dict[str, Any], sector: str, destino: str, reglas: arrastre.Reglas) -> arrastre.Guia:
    """La guía como la dejó ord_erp.prg, antes del arrastre."""
    aliada = destino == "bcs" and _v(f, "courrier") in ALIADAS
    g = arrastre.Guia(
        secuencia=_v(f, "secuencia"), no_entidad=_v(f, "no_entidad"), identdes=_v(f, "identdes"),
        nombred=_v(f, "nombred"), dirdes1=_v(f, "dirdes1"), dir_ori=_v(f, "dir_ori"), ciudad1=_v(f, "ciudad1"),
        cod_sec=sector, retorno="p" if aliada else "i", ret_esc="p" if aliada else "i")
    if reglas.rutas is not None:
        g.ruta = arrastre.ruta_de(reglas.rutas, g.ciudad1, g.cod_sec, g.dirdes1)
    if any(len(d) > 8 and d.upper() in g.dirdes1.upper() for d, _ in reglas.especiales):
        g.mot_esp = "SP"
        if destino == "bcs":
            g.cod_sec, g.entidad = "_VIP", "*VIP"
    return g


async def comparar(c: AsyncConnection | AsyncSession, orden: int) -> Comparacion:
    o = (await c.execute(text("""
        SELECT id, historico, destino, guias FROM operacion.ingreso_ordenes
         WHERE orden = :n AND anulado_en IS NULL AND NOT rechazada AND NOT prueba ORDER BY id DESC LIMIT 1
    """), {"n": orden})).first()
    if o is None:
        raise NoSePuede(f"La orden {orden} no se ingresó desde el ERP: no se sabe qué sector tenía antes del arrastre")
    tabla = f"guia{o.historico}"
    if not await arrastre.existe(c, tabla):
        raise NoSePuede(f"No está legacy.{tabla}")
    # El historico viene de la configuración del ERP y la tabla existe
    filas = {_v(f, "secuencia").strip(): f for f in await c.scalars(text(f"""
        SELECT to_jsonb(l) FROM legacy.{tabla} l
         WHERE NOT l._borrado AND btrim(l.orden) = :n ORDER BY l._recno DESC"""), {"n": str(orden)})}
    sectores = {str(f.secuencia): f.cod_sec for f in await c.execute(text(
        "SELECT secuencia, cod_sec FROM operacion.ingreso_guias WHERE ingreso_id = :i ORDER BY secuencia"), {"i": o.id})}
    if set(filas) != set(sectores):
        raise NoSePuede(f"La orden {orden} tiene {len(sectores)} guías en el ERP y {len(filas)} en legacy.{tabla}")
    orden_sec = sorted(sectores, key=int)
    reales = [filas[s] for s in orden_sec]

    provisional = [_antes(f, "", o.destino, arrastre.Reglas()) for f in reales]
    corregir = await c.scalar(text("""SELECT to_jsonb(x)->>'t_dir_cor' FROM legacy.ordenes x
                                       WHERE nro_orden = :n AND NOT _borrado LIMIT 1"""), {"n": orden}) == "T"
    reglas, faltan = await arrastre.cargar_reglas(c, provisional, corregir=corregir)
    guias = [_antes(f, sectores[s], o.destino, reglas) for s, f in zip(orden_sec, reales)]
    # dir_num como la manda el ERP: de la dirección como llegó
    original = [g.dir_ori or g.dirdes1 for g in guias]
    bogota = [d for d, g in zip(original, guias) if reglas_ingreso.es_bogota(g.ciudad1)]
    vistas = await ingreso_ordenes.conocidas(c, bogota)
    antes = await ingreso_arrastre.anteriores(c, bogota)
    guias = [replace(g, dir_num=ingreso_arrastre.dir_num(d, g.ciudad1, vistas, antes)) for d, g in zip(original, guias)]

    f_emi = await c.scalar(text(f"""SELECT min(f_emi) FROM legacy.{tabla}
                                     WHERE NOT _borrado AND btrim(orden) = :n"""), {"n": str(orden)})
    if f_emi is None:
        raise NoSePuede(f"Las guías de la orden {orden} no tienen fecha de emisión")
    salida = {}
    for modo in ("sco", "meses"):
        h = await arrastre.historia(c, guias, modo=modo, historico=o.historico, f_emi=f_emi)
        salida[modo] = arrastre.orden_completa(guias, h, reglas)
    return Comparacion(len(guias), faltan, salida["sco"], salida["meses"],
                       [{"serial": _v(f, "serial"), **{k: _v(f, k) for k in CAMPOS}} for f in reales],
                       CAMPOS if reglas.rutas is not None else tuple(k for k in CAMPOS if k != "ruta"))


def _devueltas(guias: list[arrastre.Guia]) -> int:
    return sum(g.cod_sec.startswith("*") for g in guias)


def mostrar(orden: int, r: Comparacion, muestra: int) -> None:
    print(f"Orden {orden}: {r.guias:,} guías")
    for f in r.faltan:
        print(f"  FALTA {f}")
    print("\n1. Reglas del ERP contra lo que quedó en el SCO")
    for campo in r.campos:
        malas = r.distintas(campo)
        print(f"  {campo}: {r.guias - len(malas):,} iguales, {len(malas):,} distintas")
        if campo == "est_his":
            for k, v in Counter(por_que(r.real[n][campo], r.sco[n].est_his) for n in malas).most_common():
                print(f"      {k}: {v:,}")
        elif malas:
            print(f"      con la historia igual: {len(set(malas) - set(r.distintas('est_his'))):,}")
        for n in malas[:muestra]:
            print(f"      sec {r.sco[n].secuencia} ({r.real[n]['serial']}): SCO={r.real[n][campo]!r} "
                  f"ERP={getattr(r.sco[n], campo)!r} {'+'.join(r.sco[n].marcas)}")
    en_sco = sum(x["cod_sec"].startswith("*") for x in r.real)
    print(f"  devoluciones: SCO {en_sco:,} · ERP {_devueltas(r.sco):,}")
    reglas = Counter(m for g in r.sco for m in g.marcas)
    print("  reglas que actuaron: " + (", ".join(f"{k} {v:,}" for k, v in reglas.most_common()) or "ninguna"))

    cambian = r.cambian()
    print("\n2. Dos últimos meses con guía (desde el corte) contra los períodos fijos del SCO")
    con = [sum(bool(g.est_his.strip()) for g in x) for x in (r.sco, r.meses)]
    print(f"  con historia: fijos {con[0]:,} · meses {con[1]:,}")
    print(f"  devoluciones: fijos {_devueltas(r.sco):,} · meses {_devueltas(r.meses):,}")
    print(f"  cambian de sector: {len(cambian):,}")
    tipo = Counter()
    for n in cambian:
        a, b = (x[n].cod_sec.startswith("*") for x in (r.sco, r.meses))
        tipo["pasan a devolución" if b and not a else "dejan de ser devolución" if a and not b
             else "otra devolución" if a else "otro sector"] += 1
    for k, v in tipo.most_common():
        print(f"      {k}: {v:,}")
    for n in cambian[:muestra]:
        print(f"      sec {r.sco[n].secuencia} ({r.real[n]['serial']}): fijos={r.sco[n].cod_sec!r} "
              f"meses={r.meses[n].cod_sec!r} historia={r.meses[n].est_his!r}")


def excel(r: Comparacion, ruta: str) -> int:
    """Solo las guías con alguna diferencia. Devuelve cuántas."""
    from openpyxl import Workbook
    libro = Workbook()
    hoja = libro.active
    hoja.title = "Diferencias"
    hoja.append(["Secuencia", "Serial", "Distinto del SCO en", *(f"{c} {x}" for c in r.campos for x in ("SCO", "ERP")),
                 "Cambia con meses", "cod_sec meses", "est_his meses", "Reglas"])
    malas = {c: set(r.distintas(c)) for c in r.campos}
    cambian = set(r.cambian())
    filas = sorted(set().union(cambian, *malas.values()))
    for n in filas:
        a, b, real = r.sco[n], r.meses[n], r.real[n]
        hoja.append([a.secuencia, real["serial"], ", ".join(c for c in r.campos if n in malas[c]),
                     *(v for c in r.campos for v in (real[c], getattr(a, c))),
                     "sí" if n in cambian else "", b.cod_sec, b.est_his, "+".join(a.marcas)])
    hoja.freeze_panes = "C2"
    libro.save(ruta)
    return len(filas)


async def estructura(c: AsyncConnection | AsyncSession) -> None:
    """Las filas de tab_est que hacen algo (son reglas, no datos de personas) y las columnas de todas."""
    for tabla in ("tab_est", "def_sect", "serial", "bas_eje", "dir_esp", "lote_apl"):
        columnas = list(await c.scalars(text("""
            SELECT column_name FROM information_schema.columns
             WHERE table_schema = 'legacy' AND table_name = :t AND column_name NOT LIKE '\\_%'
             ORDER BY ordinal_position"""), {"t": tabla}))
        print(f"{tabla}: {', '.join(columnas) if columnas else 'NO ESTÁ'}")
    if await arrastre.existe(c, "tab_est"):
        print("\nFilas de tab_est con instrucción o tipo:")
        for f in await c.scalars(text("""SELECT to_jsonb(x) - '_hash' - '_visto_en' - '_crudo' - '_borrado'
                                           FROM legacy.tab_est x WHERE NOT _borrado
                                            AND (coalesce(codigo1, '') <> '' OR coalesce(tipo, '') <> '')
                                          ORDER BY _recno""")):
            print("  ", {k: v for k, v in f.items() if v not in (None, "")})


async def main(a: argparse.Namespace) -> None:
    t0 = time.perf_counter()
    async with AsyncSessionLocal() as db:
        await db.execute(text("SET TRANSACTION READ ONLY"))
        if a.estructura:
            await estructura(db)
            return
        try:
            r = await comparar(db, a.orden)
        except (NoSePuede, LookupError, arrastre.MacroDesconocida) as e:
            raise SystemExit(str(e)) from None
    mostrar(a.orden, r, a.muestra)
    if a.excel:
        print(f"\n{excel(r, a.excel):,} guías con diferencias en {a.excel}")
    print(f"\nTiempo: {time.perf_counter() - t0:.1f} s")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    que = p.add_mutually_exclusive_group(required=True)
    que.add_argument("--orden", type=int)
    que.add_argument("--estructura", action="store_true", help="columnas y reglas que usa el arrastre")
    p.add_argument("--muestra", type=int, default=5, help="ejemplos por diferencia")
    p.add_argument("--excel", help="archivo .xlsx con solo las diferencias")
    asyncio.run(main(p.parse_args()))
