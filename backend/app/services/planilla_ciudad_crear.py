"""Creación de planillas de ciudades desde el ERP: menú `plan` → 1 → Lotes del SCO (PLA_RET, KAR_LOT_FIS y
GEN_PLANI de datos/guias/salida2e.prg).

Se indica el courier, la transportadora, el número de guía y el Lote AJ, y se leen las FIS con la pistola.
El ERP solo manda eso: plan_ciu.prg busca las guías en el SCO en ese momento, las planilla y pone el número
(compania.cs_cajon). Así no importa que la réplica llegue con unos minutos de retraso.

- FIS: ficha de cajonera (legacy.cajon) en retorno 'i'. Es un sector de una orden.
- Lote AJ: lote de retorno 'k'. Es obligatorio, como en `plan`; entran las guías de ese lote que son del
  courier y siguen en 'k' (al cargarlas, el SCO les pone planilla = número del lote).

No lee datos personales. Ver actualizacion_programa/docs/puente_planilla_lleva.md.
"""
from __future__ import annotations

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.services.planilla_lleva import EnvioVacio, EnvioYaEnSco

# Anchos de lote_adm en plan_ciu.prg
ANCHO_TRANSPORTA = 10
ANCHO_GUIA = 15
MAX_FIS = 500


class NoSePuede(Exception):
    """Motivo, para mostrarlo tal cual."""


class Fis(BaseModel):
    fis: str
    cod_sec: str
    orden: str
    entidad: str
    sobres: int


class LoteAjuste(BaseModel):
    lote: str
    sobres: int       # del courier, que siguen en 'k'
    ya_salieron: int  # del courier, que ya no están en 'k': no se planillan


class EnvioCiudad(BaseModel):
    id: int
    cod_men: str
    courier: str | None
    transporta: str
    num_guia: str
    lote_aj: str
    fis: int
    sobres: int                  # lo que vio el ERP: FIS + Lote AJ
    creado_en: str
    estado: str                  # los mismos de la planilla-lleva
    directo: bool = False        # la escribió el ERP, sin pasar por el SCO
    planilla: str | None = None
    sobres_fis: int | None = None
    sobres_aj: int | None = None
    omitidas: int | None = None  # FIS que no se planillaron
    mensaje: str | None = None


_FIS = text("""
    SELECT btrim(serial) AS fis, btrim(coalesce(cod_sec, '')) AS cod_sec, btrim(coalesce(orden, '')) AS orden,
           btrim(coalesce(no_entidad, '')) AS entidad, coalesce(nro_imp_g, 0)::int AS sobres,
           btrim(coalesce(retorno, '')) AS retorno
      FROM legacy.cajon
     WHERE NOT _borrado AND btrim(serial) = ANY(:f)
     ORDER BY _recno DESC
""")

# Una FIS queda tomada mientras su envío no tenga resultado, y una hora después de aplicada: es lo que
# puede tardar la réplica en mostrarla procesada. Después manda legacy.cajon, por si en el SCO la sacaron
# de la planilla (Sacar_Fis). Un RECHAZADO no escribió nada.
_TOMADAS = text("""
    SELECT f.fis, e.id FROM operacion.ciudad_envio_fis f
      JOIN operacion.ciudad_envios e ON e.id = f.envio_id AND e.anulado_en IS NULL AND NOT e.directo
      LEFT JOIN puente.ciudad_resultado r ON r.id = e.id
     WHERE f.fis = ANY(:f)
       AND (r.id IS NULL OR (r.linea NOT LIKE 'RECHAZ%' AND r.leido_en > now() - interval '1 hour'))
""")

_LOTE_K = text("""
    SELECT 1 FROM legacy.lote_adm
     WHERE NOT _borrado AND btrim(lote::text) = :l AND btrim(retorno) = 'k' LIMIT 1
""")

_SOBRES_K = text("""
    WITH k AS (
        SELECT DISTINCT btrim(serial) AS serial FROM legacy.lote_apl
         WHERE NOT _borrado AND btrim(retorno) = 'k' AND btrim(lote) = :l AND btrim(cod_men) = :c)
    SELECT count(*) AS total,
           count(*) FILTER (WHERE EXISTS (
               SELECT 1 FROM operacion.guias g
                WHERE upper(trim(g.planilla)) = :l AND btrim(g.serial) = k.serial
                  AND (btrim(g.retorno) = 'k' OR btrim(g.ret_esc) = 'k'))) AS siguen
      FROM k
""")



async def leer_fis(conn: AsyncConnection, seriales: list[str]) -> list[Fis]:
    """Las FIS pedidas, si todas se pueden planillar. Si no, NoSePuede con el motivo de la primera."""
    seriales = [s.strip() for s in seriales]
    filas = {}
    for f in await conn.execute(_FIS, {"f": seriales}):
        filas.setdefault(f.fis, f)
    tomadas = {f.fis: f.id for f in await conn.execute(_TOMADAS, {"f": seriales})}
    salida = []
    for s in seriales:
        f = filas.get(s)
        if f is None:
            raise NoSePuede(f"La FIS {s} no existe. Si se acaba de imprimir, puede tardar unos 10 minutos en llegar.")
        if s in tomadas:
            raise NoSePuede(f"La FIS {s} ya va en el envío #{tomadas[s]}.")
        if f.retorno != "i":
            raise NoSePuede(f"La FIS {s} ya se procesó en el SCO.")
        salida.append(Fis(fis=f.fis, cod_sec=f.cod_sec, orden=f.orden, entidad=f.entidad, sobres=f.sobres))
    return salida


async def lote_ajuste(conn: AsyncConnection, lote: str, cod_men: str) -> LoteAjuste:
    lote = lote.strip()
    if not (await conn.execute(_LOTE_K, {"l": lote})).first():
        raise NoSePuede(f"El lote {lote} no existe como lote de ajustes (k) en el SCO.")
    f = (await conn.execute(_SOBRES_K, {"l": lote, "c": cod_men})).one()
    return LoteAjuste(lote=lote, sobres=f.siguen, ya_salieron=f.total - f.siguen)


def contenido_archivo(cod_men: str, transporta: str, num_guia: str, lote_aj: str, fis: list[str]) -> str:
    """Ancho fijo (SDF de FoxPro), CRLF: tipo(1) fis(10) cod_men(4) transporta(10) guía(15) lote_aj(6)
    cantidad(4). Primera línea C, el encabezado; después una F por FIS."""
    enc = (f"C{'':10}{cod_men:4}{transporta:{ANCHO_TRANSPORTA}}{num_guia:{ANCHO_GUIA}}"
           f"{lote_aj:>6}{len(fis):>4}")
    return "\r\n".join([enc, *(f"F{f:10}{'':39}" for f in fis)]) + "\r\n"


async def crear(
    conn: AsyncConnection, cod_men: str, transporta: str, num_guia: str, lote_aj: str, fis: list[str],
    usuario_id: int | None,
) -> EnvioCiudad:
    # Uno a la vez: dos personas no pueden mandar la misma FIS
    await conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('operacion.ciudad_envios'))"))
    if not (await conn.execute(text("SELECT 1 FROM personal WHERE codigo = :c"), {"c": cod_men})).first():
        raise NoSePuede(f"El courier {cod_men} no está en Personal.")
    filas = await leer_fis(conn, list(dict.fromkeys(f.strip() for f in fis)))
    aj = await lote_ajuste(conn, lote_aj, cod_men)
    if not filas and not aj.sobres:
        raise EnvioVacio
    eid = (await conn.execute(text("""
        INSERT INTO operacion.ciudad_envios (cod_men, transporta, num_guia, lote_aj, sobres_aj, creado_por)
        VALUES (:c, :t, :g, :l, :s, :u) RETURNING id
    """), {"c": cod_men, "t": transporta, "g": num_guia, "l": aj.lote, "s": aj.sobres,
           "u": usuario_id})).scalar_one()
    if filas:
        await conn.execute(text("""
            INSERT INTO operacion.ciudad_envio_fis (envio_id, fis, cod_sec, orden, sobres)
            VALUES (:e, :f, :s, :o, :n)
        """), [{"e": eid, "f": f.fis, "s": f.cod_sec, "o": f.orden, "n": f.sobres} for f in filas])
    await conn.execute(text("INSERT INTO puente.ciudad_salida (id, archivo) VALUES (:i, :a)"), {
        "i": eid, "a": contenido_archivo(cod_men, transporta, num_guia, aj.lote, [f.fis for f in filas])})
    return (await listar(conn, eid))[0]


_ENVIOS = text("""
    SELECT e.*, s.entregado_en, r.linea,
           (SELECT nombre_completo FROM personal p WHERE p.codigo = e.cod_men LIMIT 1) AS courier,
           (SELECT count(*) FROM operacion.ciudad_envio_fis f WHERE f.envio_id = e.id) AS fis,
           (SELECT coalesce(sum(f.sobres), 0) FROM operacion.ciudad_envio_fis f WHERE f.envio_id = e.id) AS sob
      FROM operacion.ciudad_envios e
      LEFT JOIN puente.ciudad_salida s ON s.id = e.id
      LEFT JOIN puente.ciudad_resultado r ON r.id = e.id
     WHERE (CAST(:id AS integer) IS NULL OR e.id = :id)
     ORDER BY e.id DESC LIMIT 20
""")


def leer_resultado(linea: str) -> dict:
    """'OK|351900|120|8|0|Planilla creada' → campos de EnvioCiudad."""
    est, plan, fis, aj, omi, msg = ([p.strip() for p in (linea or "").split("|", 5)] + [""] * 6)[:6]

    def num(x: str) -> int | None:
        return int(x) if x.isdigit() else None

    return {"estado": {"OK": "aplicado", "RECHAZADO": "rechazado"}.get(est.upper(), "error"),
            "planilla": plan if num(plan) else None, "sobres_fis": num(fis), "sobres_aj": num(aj),
            "omitidas": num(omi), "mensaje": msg or est}


async def listar(conn: AsyncConnection, envio_id: int | None = None) -> list[EnvioCiudad]:
    out = []
    for f in await conn.execute(_ENVIOS, {"id": envio_id}):
        if f.anulado_en is not None:
            res = {"estado": "anulado", "planilla": f.planilla}
        elif f.directo:
            res = {"estado": "aplicado", "planilla": f.planilla, "sobres_fis": f.sobres_fis, "sobres_aj": f.ajustes,
                   "omitidas": f.omitidas,
                   "mensaje": f"Sectores que ya no tenían guías: {f.omitidas}" if f.omitidas else "Planilla creada"}
        elif f.linea is not None:
            res = leer_resultado(f.linea)
        else:
            res = {"estado": "en_sco" if f.entregado_en is not None else "en_cola"}
        out.append(EnvioCiudad(
            id=f.id, cod_men=f.cod_men, courier=f.courier, transporta=f.transporta, num_guia=f.num_guia,
            lote_aj=f.lote_aj, fis=f.fis, sobres=f.sob + f.sobres_aj, creado_en=f.creado_en.isoformat(), directo=f.directo,
            **res))
    return out


async def es_directo(conn: AsyncConnection, envio_id: int) -> bool:
    return bool(await conn.scalar(text("SELECT directo FROM operacion.ciudad_envios WHERE id = :i"), {"i": envio_id}))


async def anular(conn: AsyncConnection, envio_id: int) -> bool:
    """Solo si el replicador todavía no lo subió al SCO."""
    e = (await conn.execute(text(
        "SELECT anulado_en FROM operacion.ciudad_envios WHERE id = :i FOR UPDATE"), {"i": envio_id})).first()
    if e is None or e.anulado_en is not None:
        return False
    if not (await conn.execute(text(
            "DELETE FROM puente.ciudad_salida WHERE id = :i AND entregado_en IS NULL"), {"i": envio_id})).rowcount:
        raise EnvioYaEnSco
    await conn.execute(text("UPDATE operacion.ciudad_envios SET anulado_en = now() WHERE id = :i"), {"i": envio_id})
    return True
