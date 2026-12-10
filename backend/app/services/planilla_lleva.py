"""Vista previa de la planilla-lleva: opción 4 del menú `plan` del SCO ("Planilla-LLevas
Operadores", datos/guias/plan_fis.prg, "Generación de planillas de Operadores de Ruta").

Hace la parte de consulta de plan_fis.prg, sin escribir nada:
1. Los sectores que se digitan van como números de 3 dígitos (`val(cod_sec) > 0`, rellenos con
   ceros). Los que no son numéricos se descartan, igual que en el legado.
2. Cada sector se reemplaza por sus homólogos de /u/admin2/sec_uni.dbf (legacy.sec_uni): las
   filas cuyo `sec_hom` empieza por ese sector. El legado borra el sector digitado y agrega los
   homólogos; si no tiene ninguno, el sector desaparece sin aviso. Aquí se reporta en
   `sin_homologos` para que se vea.
3. Busca en operacion.guias las guías en cajonera (retorno 'j' y ret_esc 'i') cuyo cod_sec
   empieza por cada homólogo (los primeros 6 caracteres, como `subs(cod_sec,1,6)`) y las cuenta
   por cod_sec, como `tota on cod_sec`.

La planilla se sigue generando en el SCO (plan → 4) con esos mismos sectores: el SCO es todavía
el maestro de la cajonera y de las planillas. Este módulo solo deja ver antes qué se va a llevar
cada operador. Cuando el ERP sea el maestro (Ola 2, ver
actualizacion_programa/docs/diseno_ola2_planillas.md), aquí va la generación.

`ANT` entre los sectores trae los guardados para el operador en /datos/guias/sec_gru.dbf
(legacy.sec_gru, replicada desde el 2026-12-10), como `appe from sec_gru for cod_men=wcod_ope`.
Pasan por la misma regla: los no numéricos (_NORTE, _VIP, *DEV_18…) se descartan.

Diferencias con el legado:
- Cuenta guías (una fila por serial) en vez de sumar nro_imp_g.
- Se puede filtrar por órdenes. El legado las pide pero no las usa al buscar.

No lee columnas personales: no descifra nada ni se registra en audit.accesos.
"""
from __future__ import annotations

import re
from collections import defaultdict

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


class SectorLleva(BaseModel):
    cod_sec: str
    sector_digitado: str
    guias: int
    ordenes: list[str]


class VistaPreviaLleva(BaseModel):
    cod_men: str
    operador: str | None
    sectores_ant: list[str]
    sectores_digitados: list[str]
    descartados: list[str]
    sin_homologos: list[str]
    homologos: dict[str, list[str]]
    sectores: list[SectorLleva]
    total_guias: int


class SinTabla(Exception):
    """Una tabla de legacy que se necesita (sec_uni, sec_gru) no está replicada en esta base."""


_SQL_HOMOLOGOS = text("""
    SELECT left(btrim(sec_hom), 3) AS sector, btrim(cod_sec) AS cod_sec
      FROM legacy.sec_uni
     WHERE NOT _borrado AND left(btrim(sec_hom), 3) = ANY(:s) AND btrim(cod_sec) <> ''
""")

_SQL_GUIAS = text("""
    SELECT btrim(cod_sec) AS cod_sec, btrim(orden) AS orden, count(*) AS n
      FROM operacion.guias
     WHERE btrim(retorno) = 'j' AND btrim(ret_esc) = 'i'
       AND btrim(cod_sec) LIKE ANY(:patrones)
       AND (cardinality(CAST(:ordenes AS text[])) = 0 OR btrim(orden) = ANY(:ordenes))
     GROUP BY 1, 2
""")

_SQL_SEC_GRU = text("""
    SELECT btrim(cod_sec) AS cod_sec FROM legacy.sec_gru
     WHERE NOT _borrado AND ltrim(btrim(cod_men), '0') = ltrim(:c, '0') AND btrim(cod_sec) <> ''
     ORDER BY _recno
""")

_SQL_OPERADOR = text("SELECT nombre_completo FROM personal WHERE codigo = :c LIMIT 1")


def normalizar_sectores(digitados: list[str]) -> tuple[list[str], list[str]]:
    """('12', ' 7 ', 'A1', '0') → (['012', '007'], ['A1', '0']), sin repetidos y en orden."""
    validos: list[str] = []
    descartados: list[str] = []
    for s in digitados:
        s = (s or "").strip().upper()
        if not s:
            continue
        if s.isdigit() and int(s) > 0:
            v = str(int(s)).zfill(3)[-3:]
            if v not in validos:
                validos.append(v)
        else:
            descartados.append(s)
    return validos, descartados


async def _leer(conn: AsyncConnection, sql, params: dict, tabla: str) -> list:
    try:
        async with conn.begin_nested():
            return (await conn.execute(sql, params)).all()
    except Exception as e:  # tabla no replicada (UndefinedTable)
        if f"legacy.{tabla}" in str(e) or f'"{tabla}"' in str(e):
            raise SinTabla(tabla) from e
        raise


def _like(prefijo: str) -> str:
    return re.sub(r"([\\%_])", r"\\\1", prefijo[:6]) + "%"


async def vista_previa(
    conn: AsyncConnection, cod_men: str, sectores: list[str], ordenes: list[str] | None = None,
) -> VistaPreviaLleva:
    cod = (cod_men or "").strip()
    ant: list[str] = []
    if any((s or "").strip().upper() == "ANT" for s in sectores):
        ant = [f.cod_sec for f in await _leer(conn, _SQL_SEC_GRU, {"c": cod}, "sec_gru")]
    pedidos = [s for s in sectores if (s or "").strip().upper() != "ANT"] + ant
    validos, descartados = normalizar_sectores(pedidos)
    ords = sorted({o.strip() for o in (ordenes or []) if o and o.strip()})

    homologos: dict[str, list[str]] = {s: [] for s in validos}
    if validos:
        filas = await _leer(conn, _SQL_HOMOLOGOS, {"s": validos}, "sec_uni")
        for f in filas:
            if f.cod_sec not in homologos[f.sector]:
                homologos[f.sector].append(f.cod_sec)
    for lista in homologos.values():
        lista.sort()
    sin_homologos = [s for s, h in homologos.items() if not h]

    # Cada homólogo con el sector digitado del que salió (el primero, si se repite).
    origen: dict[str, str] = {}
    for s, hs in homologos.items():
        for h in hs:
            origen.setdefault(h, s)

    por_sec: dict[str, dict] = defaultdict(lambda: {"guias": 0, "ordenes": set()})
    if origen:
        patrones = sorted({_like(h) for h in origen})
        for f in await conn.execute(_SQL_GUIAS, {"patrones": patrones, "ordenes": ords}):
            d = por_sec[f.cod_sec]
            d["guias"] += f.n
            d["ordenes"].add(f.orden)

    def sector_de(cod_sec: str) -> str:
        # El homólogo más largo que sea prefijo (comparando los primeros 6 caracteres).
        candidatos = [h for h in origen if cod_sec.startswith(h[:6])]
        return origen[max(candidatos, key=len)] if candidatos else ""

    filas_sec = [
        SectorLleva(cod_sec=c, sector_digitado=sector_de(c), guias=d["guias"],
                    ordenes=sorted(d["ordenes"]))
        for c, d in sorted(por_sec.items())
    ]
    operador = (await conn.execute(_SQL_OPERADOR, {"c": cod})).scalar() if cod else None
    return VistaPreviaLleva(
        cod_men=cod, operador=operador, sectores_ant=ant, sectores_digitados=validos, descartados=descartados,
        sin_homologos=sin_homologos, homologos=homologos, sectores=filas_sec,
        total_guias=sum(s.guias for s in filas_sec),
    )
