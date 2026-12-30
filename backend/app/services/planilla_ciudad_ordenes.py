"""FIS de unas órdenes que van para un courier, sin leerlas una por una con la pistola.

Qué cubre cada courier sale de sus propias planillas de ciudades de los últimos MESES meses: el departamento y
la ciudad de las guías que se le mandaron. No hay que mantener una tabla.
- Cada ciudad es del courier que más guías recibió. Si la ciudad no se ha mandado antes, la del departamento.
- La FIS es un sector de una orden y se planilla completa: solo sale marcada si todas sus guías son del courier.
  Si va mezclada, sale sin marcar y con el aviso, para que decida una persona.
- Con `directa`, los sectores salen de las guías y no de las fichas: las órdenes del ERP no tienen FIS.

Solo lee ciudad y departamento: no descifra nada.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import date, timedelta

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.services import cajonera, escritura_guias
from app.services.ingreso_reglas import clave_municipio, normalizar, sector_por_departamento
from app.services.planilla_ciudad_crear import _TOMADAS, Fis
from app.services.planilla_ciudades import _codigo

DIAS = 180
MINIMO = 0.2  # desde esta parte de las guías de una ciudad, el courier también la lleva


class FisOrden(Fis):
    departamento: str
    ciudades: list[str]
    marcada: bool
    aviso: str | None = None


class OtroCourier(BaseModel):
    cod_men: str | None     # None: a esa ciudad no se le ha mandado a nadie
    courier: str | None
    fis: int
    sobres: int


class PorOrden(BaseModel):
    fis: list[FisOrden]
    otros: list[OtroCourier]
    en_envio: int               # FIS que ya van en otra planilla creada en el ERP
    sin_ficha: int              # sobres del courier que siguen en i pero no tienen FIS
    sin_pendientes: list[str]   # órdenes sin nada por planillar en ciudades


class DepartamentoCubierto(BaseModel):
    departamento: str
    ciudades: list[str]


class Destinos:
    """A qué courier va cada ciudad, según las guías ya planilladas."""

    def __init__(self, filas: Iterable[tuple[str, str | None, str | None, int]]):
        self.ciudad: dict[tuple[str, str], Counter] = defaultdict(Counter)
        self.dpto: dict[str, Counter] = defaultdict(Counter)
        self.nombre: dict[str, Counter] = defaultdict(Counter)  # cómo se escribe el departamento
        for cod, dpto, ciudad, n in filas:
            d, c = self.clave(dpto, ciudad)
            if not d and not c:
                continue
            self.ciudad[d, c][_codigo(cod)] += n
            self.nombre[d][normalizar(dpto)] += n
            if d:
                self.dpto[d][_codigo(cod)] += n

    @staticmethod
    def clave(dpto: str | None, ciudad: str | None) -> tuple[str, str]:
        # "SANTANDER" y "SANTAND" son el mismo: se usa el sector del departamento cuando lo tiene
        return sector_por_departamento(dpto) or normalizar(dpto), clave_municipio(ciudad)

    def couriers(self, dpto: str | None, ciudad: str | None) -> Counter:
        d, c = self.clave(dpto, ciudad)
        return self.ciudad.get((d, c)) or self.dpto.get(d) or Counter()


_HISTORIA = text("""
    WITH p AS (
        SELECT DISTINCT upper(btrim(planilla)) AS planilla, btrim(cod_men) AS cod_men FROM legacy.planilla
         WHERE NOT _borrado AND left(btrim(planilla), 2) BETWEEN '33' AND '39' AND btrim(cod_men) <> ''
           AND f_lleva >= :desde AND f_lleva < :hasta
        UNION
        SELECT planilla, cod_men FROM operacion.ciudad_envios
         WHERE directo AND anulado_en IS NULL
           AND (creado_en AT TIME ZONE 'America/Bogota')::date >= :desde
           AND (creado_en AT TIME ZONE 'America/Bogota')::date < :hasta)
    SELECT p.cod_men, g.dpto1, g.ciudad1, count(*) AS n
      FROM p JOIN operacion.guias g ON upper(trim(g.planilla)) = p.planilla
     GROUP BY 1, 2, 3
""")

# Misma expresión del índice ix_guias_orden_num (073)
_PENDIENTES = text("""
    SELECT btrim(orden) AS orden, btrim(coalesce(cod_sec, '')) AS cod_sec, btrim(coalesce(dpto1, '')) AS dpto,
           btrim(coalesce(ciudad1, '')) AS ciudad, count(*) AS n
      FROM operacion.guias
     WHERE (substring(btrim(orden) from '^-?[0-9]+')::bigint) = ANY(CAST(:o AS bigint[]))
       AND btrim(retorno) = ANY(CAST(:r AS text[])) AND origen = ANY(CAST(:orig AS text[]))
       AND (NOT :directa OR btrim(coalesce(ret_esc, '')) = 'i')
     GROUP BY 1, 2, 3, 4
""")

_FICHAS = text("""
    SELECT btrim(serial) AS fis, btrim(cod_sec) AS cod_sec, btrim(orden) AS orden,
           btrim(coalesce(no_entidad, '')) AS entidad
      FROM legacy.cajon
     WHERE NOT _borrado AND btrim(retorno) = 'i' AND btrim(serial) <> '' AND btrim(orden) = ANY(:o)
     ORDER BY _recno DESC
""")

_ENTIDADES = text("""
    SELECT btrim(orden) AS orden, max(btrim(coalesce(no_entidad, ''))) AS entidad FROM operacion.guias
     WHERE (substring(btrim(orden) from '^-?[0-9]+')::bigint) = ANY(CAST(:o AS bigint[])) GROUP BY 1
""")

_NOMBRES = text("SELECT codigo, nombre_completo FROM personal WHERE codigo = ANY(:c)")


async def destinos(conn: AsyncConnection, hasta: date | None = None) -> Destinos:
    hasta = hasta or date.today() + timedelta(days=1)
    filas = await conn.execute(_HISTORIA, {"desde": hasta - timedelta(days=DIAS), "hasta": hasta})
    return Destinos((f.cod_men, f.dpto1, f.ciudad1, f.n) for f in filas)


def cobertura(d: Destinos, cod_men: str) -> list[DepartamentoCubierto]:
    por: dict[str, list[str]] = defaultdict(list)
    for (dpto, ciudad), n in d.ciudad.items():
        if n.get(cod_men, 0) >= MINIMO * n.total():
            por[d.nombre[dpto].most_common(1)[0][0]].append(ciudad)
    return [DepartamentoCubierto(departamento=k, ciudades=sorted(c for c in v if c)) for k, v in sorted(por.items())]


def clasificar(d: Destinos, cod_men: str, guias: list[tuple[str, str, int]]) -> tuple[bool, bool, str | None]:
    """guias = [(departamento, ciudad, cantidad)] de una FIS → (lleva alguna, todas son suyas, el otro courier
    al que más le tocan). El otro es None si nadie ha llevado esa ciudad."""
    alguna, todas, otros = False, True, Counter()
    for dpto, ciudad, n in guias:
        cs = d.couriers(dpto, ciudad)
        principal = cs.most_common(1)[0][0] if cs else None
        if cs and cs.get(cod_men, 0) >= MINIMO * cs.total():
            alguna = True
        if principal != cod_men:
            todas = False
            otros[principal] += n
    return alguna, todas, otros.most_common(1)[0][0] if otros else None


async def por_orden(conn: AsyncConnection, cod_men: str, ordenes: list[str], directa: bool = False) -> PorOrden:
    ordenes = list(dict.fromkeys(ordenes))
    d = await destinos(conn)
    guias: dict[tuple[str, str], list[tuple[str, str, int]]] = defaultdict(list)
    for f in await conn.execute(_PENDIENTES, {
            "o": [int(o) for o in ordenes], "directa": directa, "r": ["i", "j"] if directa else ["i"],
            "orig": escritura_guias.origenes() if directa else ["sco"]}):
        guias[f.orden, f.cod_sec].append((f.dpto, f.ciudad, f.n))
    # Una ficha reimpresa queda dos veces: sirve cualquiera, porque el SCO toma todo el sector de la orden
    fichas: dict[tuple[str, str], list] = defaultdict(list)
    tomadas: set[str] = set()
    entidades: dict[str, str] = {}
    if directa:
        entidades = {f.orden: f.entidad for f in await conn.execute(_ENTIDADES, {"o": [int(o) for o in ordenes]})}
        revisar = await cajonera.por_revisar(conn)
    else:
        for f in await conn.execute(_FICHAS, {"o": ordenes}):
            fichas[f.orden, f.cod_sec].append(f)
        tomadas = {f.fis for f in await conn.execute(
            _TOMADAS, {"f": [x.fis for fs in fichas.values() for x in fs]})}

    salida, otros, en_envio, sin_ficha, con_algo = [], defaultdict(lambda: [0, 0]), 0, 0, set()
    for (orden, sector), gs in guias.items():
        sobres = sum(n for *_, n in gs)
        alguna, todas, otro = clasificar(d, cod_men, gs)
        ficha = fichas.get((orden, sector))
        if not alguna:
            if ficha or directa:
                otros[otro][0] += 1
                otros[otro][1] += sobres
            continue
        con_algo.add(orden)
        if not ficha and not directa:
            sin_ficha += sobres
        elif any(x.fis in tomadas for x in ficha or ()):
            en_envio += 1
        else:
            ciudades = Counter()
            for _, c, n in gs:
                ciudades[c or "(sin ciudad)"] += n
            salida.append((otro, FisOrden(
                fis=ficha[0].fis if ficha else "", cod_sec=sector, orden=orden,
                entidad=ficha[0].entidad if ficha else entidades.get(orden, ""), sobres=sobres,
                departamento=Counter(x[0] for x in gs).most_common(1)[0][0],
                ciudades=[f"{c} ({n})" for c, n in ciudades.most_common()], marcada=todas)))

    codigos = {o for o, _ in salida} | set(otros)
    nombres = {f.codigo: f.nombre_completo for f in await conn.execute(_NOMBRES, {"c": [c for c in codigos if c]})}
    for otro, f in salida:
        if not f.marcada:
            f.aviso = (f"Trae ciudades que suele llevar {nombres.get(otro, otro)}" if otro
                       else "Trae ciudades a las que no se ha mandado antes")
        if directa and (f.orden in revisar or f.cod_sec.startswith("*DEV_")):
            f.marcada = False
            f.aviso = ("La orden tiene devoluciones por revisar: no se puede planillar" if f.orden in revisar
                       else "Son devoluciones: no se mandan")
    return PorOrden(
        fis=sorted((f for _, f in salida), key=lambda f: (f.orden, f.departamento, f.cod_sec)),
        otros=[OtroCourier(cod_men=c, courier=nombres.get(c), fis=n, sobres=s)
               for c, (n, s) in sorted(otros.items(), key=lambda x: -x[1][1])],
        en_envio=en_envio, sin_ficha=sin_ficha, sin_pendientes=[o for o in ordenes if o not in con_algo])
