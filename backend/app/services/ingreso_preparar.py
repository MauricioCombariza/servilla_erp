"""De las filas leídas del archivo a las guías listas para enviar: sector, tarifa y serial.

No toca la base: recibe las tablas ya leídas. Una fila con errores no se puede ingresar; con avisos, sí.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

from app.services import ingreso_reglas as reglas
from app.services.ingreso_arrastre import clave
from app.services.ingreso_direccion import abreviar
from app.services.ingreso_importador import Fila
from app.services.sector_sobres import corregir_con_historial, dir_num_sco, sector_dir_num

Destino = Literal["general", "bcs", "serial_cliente"]
OrdenGuias = Literal["archivo", "sector"]

@dataclass(frozen=True)
class Anchos:
    """Lo que cabe en el histórico del SCO, que corta sin avisar (LIST STRUCTURE del 2026-12-15)."""
    bloquea: dict[str, int]  # la fila no pasa: cortada se puede perder el apto o la torre
    corta: dict[str, int]  # se corta y se avisa


ANCHOS: dict[Destino, Anchos] = {
    # guia2601: NOMBRED, DIRDES1, BARRD1, CIUDAD1
    "general": Anchos({"nombre": 50, "direccion": 55}, {"barrio": 25, "ciudad": 15}),
    # guia8853: NOM_BCS, DIR_BCS, BAR_BCS, CIU_BCS llevan el texto completo. NOMBRED (30), DIRDES1 (43),
    # BARRD1 (15) y CIUDAD1 (15) quedan cortados, como hoy: no se avisa porque no se pierde nada
    "bcs": Anchos({"nombre": 65, "direccion": 65}, {"barrio": 35, "ciudad": 35}),
    # guia8851: no hay otro campo con el texto completo. El nombre se corta, como hoy (1 de cada 5).
    # IDENTDES tiene 17 y no 20 como en los otros dos
    "serial_cliente": Anchos({"direccion": 43, "documento": 17, "referencia": 17},
                             {"nombre": 30, "barrio": 15, "ciudad": 15}),
}
ANCHO_SERIAL_CLIENTE = 16  # guia8851.SERIAL
# En los tres destinos, salvo lo que cambie ANCHOS. Un número de documento cortado sería el de otra persona: bloquea
COMUNES = Anchos({"documento": 20, "referencia": 20, "orden_cliente": 10, "consecutivo": 10},
                 {"telefono": 10, "celular": 10})


@dataclass
class Guia:
    numero: int  # fila del archivo
    datos: dict[str, str]
    cod_sec: str = ""
    courrier: str = ""  # solo Banco
    peso: int = 0
    valor: str = "0"
    serial: str | None = None  # None: lo asigna el SCO
    errores: list[str] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)


def _sector(datos: Mapping[str, str], destino: Destino, cundinamarca: Mapping[str, str],
            conocidas: set[str], antes: Mapping[str, str]) -> tuple[str, str | None]:
    """(sector, aviso). `antes`: dir_num de las direcciones que no se entienden pero ya llegaron."""
    ciudad, dpto = datos.get("ciudad", ""), datos.get("departamento", "")
    if reglas.es_bogota(ciudad) or reglas.clave_municipio(ciudad) == "FONTIBON":
        leida = dir_num_sco(datos.get("direccion"))
        if leida is None and reglas.es_bogota(ciudad) and (anterior := antes.get(clave(datos.get("direccion")))):
            sector = sector_dir_num(anterior) or ""
            return sector, ("no se pudo leer la dirección: se tomó el sector con que llegó antes" if sector
                            else "la dirección no está en ningún sector: falta el sector")
        if leida is None:
            return "", "no se pudo leer la dirección: falta el sector"
        dir_num = corregir_con_historial(leida, conocidas)
        sector = sector_dir_num(dir_num) or ""
        if not sector:
            return "", "la dirección no está en ningún sector: falta el sector"
        return sector, None if dir_num == leida else "se tomó como SUR: así llegó en órdenes anteriores"
    if reglas.normalizar(dpto).startswith("CUND"):
        if destino == "bcs":
            sector = reglas.sector_cundinamarca_banco(ciudad, cundinamarca)
        else:
            sector = cundinamarca.get(reglas.clave_municipio(ciudad), "")
        return sector, None if sector else "el municipio no está en sec_uni: falta el sector"
    sector = reglas.sector_por_departamento(dpto) or ""
    return sector, None if sector else "el departamento no tiene sector"


def _anchos(g: Guia, anchos: Anchos) -> None:
    for campo, ancho in anchos.bloquea.items():
        if (largo := len(g.datos.get(campo, ""))) > ancho:
            g.errores.append(f"{campo} tiene {largo} letras y en el SCO caben {ancho}")
    for campo, ancho in anchos.corta.items():
        if len(valor := g.datos.get(campo, "")) > ancho:
            g.datos[campo] = valor[:ancho].rstrip()
            g.avisos.append(f"{campo} se corta a {ancho} letras")


def preparar(filas: Sequence[Fila], *, destino: Destino, entidad: str, servicio: str,
             tarifas: Sequence[reglas.Tarifa], cundinamarca: Mapping[str, str],
             seriales_usados: Collection[str] = (), conocidas: Collection[str] = (),
             antes: Mapping[str, str] | None = None,
             sectores: Mapping[int, str] | None = None) -> list[Guia]:
    """`conocidas`: dir_num de guías anteriores (corregir_con_historial). `sectores`: los puestos a mano,
    por número de fila. `seriales_usados`: los del cliente que ya están en el histórico o en otro ingreso.
    subir51 no lo revisaba: una orden subida dos veces dejaba los seriales repetidos."""
    out = []
    vistas, a_mano = set(conocidas), sectores or {}
    for f in filas:
        g = Guia(f.numero, dict(f.datos), errores=list(f.errores), avisos=list(f.avisos))
        doc = g.datos.get("documento", "")
        if len(doc) > COMUNES.bloquea["documento"] and doc.startswith("0"):
            # Banco: 28 ceros de relleno y los 4 últimos dígitos, que también pueden empezar por 0. En
            # guia8853 quedan 13: arrastre busca ese documento en las órdenes anteriores
            g.datos["documento"] = doc.lstrip("0").zfill(13 if destino == "bcs" else 4)
        # La del Banco queda como llegó: la abreviada va aparte, en el archivo (ingreso_archivo.armar)
        if destino != "bcs" and (direccion := g.datos.get("direccion")):
            g.datos["direccion"] = abreviar(direccion, ANCHOS[destino].bloquea["direccion"])
        if f.numero in a_mano:
            g.cod_sec, aviso = a_mano[f.numero], None
        else:
            g.cod_sec, aviso = _sector(g.datos, destino, cundinamarca, vistas, antes or {})
        if aviso and g.datos.get("ciudad") and g.datos.get("departamento"):
            g.avisos.append(aviso)
        if destino == "bcs":
            g.courrier = reglas.courrier_banco(g.datos.get("departamento"), g.datos.get("ciudad")) or ""
            if not g.courrier and g.datos.get("departamento"):
                g.avisos.append("el departamento no tiene courier")
        t = reglas.tarifa(tarifas, destino, entidad, servicio, g.datos.get("ciudad"))
        if t is None:
            g.errores.append("no hay tarifa para este cliente y servicio")
        else:
            g.peso, g.valor = t.peso, str(t.valor)
        if destino == "serial_cliente":
            g.serial = g.datos.get("guia_cliente") or None
        propios = ANCHOS[destino]
        # Al final: el sector se busca con la ciudad completa
        _anchos(g, Anchos(COMUNES.bloquea | propios.bloquea, COMUNES.corta | propios.corta))
        out.append(g)

    if destino == "serial_cliente":
        usados = set(seriales_usados)
        veces = Counter(g.serial for g in out)
        for g in out:
            if g.serial is None:
                g.errores.append("falta la guía del cliente")
            elif not (g.serial.isascii() and g.serial.isdigit()):
                g.errores.append("la guía del cliente debe tener solo números")
            elif len(g.serial) > ANCHO_SERIAL_CLIENTE:
                g.errores.append(f"la guía del cliente tiene más de {ANCHO_SERIAL_CLIENTE} números")
            elif veces[g.serial] > 1:
                g.errores.append("la guía del cliente está repetida en el archivo")
            elif g.serial in usados:
                g.errores.append("la guía del cliente ya fue ingresada")
    return out


def clave_sector(cod_sec: str) -> tuple[int, str]:
    """Para ordenar por sector: al final las devoluciones (*DEV_, las marca arrastre) y después las que no tienen."""
    return (2 if not cod_sec else 1 if cod_sec.startswith("*") else 0), cod_sec


def ordenar(guias: Sequence[Guia], por: OrdenGuias) -> list[Guia]:
    """El orden en que salen los seriales. Dentro de cada sector se conserva el del archivo. El de impresión se
    vuelve a calcular al imprimir (impresion_guias.leer): arrastre todavía puede cambiar sectores."""
    return sorted(guias, key=lambda g: clave_sector(g.cod_sec)) if por == "sector" else list(guias)
