"""ETL legacy.guiaNNNN → operacion.guias, con datos sintéticos en dos tablas de legacy.

guia9901 trae los tipos del replicador (C → text, D → date, N → numeric); guia9902 no tiene
f_grab, trae `valor` como texto (para probar la conversión) y un campo propio del cliente.
"""
import importlib.util
import json
import pathlib
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.config import settings
from app.database import engine
from app.services import cifrado_s6, etl_guias
from scripts import llenar_clave_arrastre, llenar_indice_direccion

# Llaves solo de prueba (S6): las reales viven en /run/secrets del VPS
LLAVES = cifrado_s6.Llaves(cifrado="prueba-cifrado-" + "c" * 40, indice="prueba-indice-" + "i" * 40)

pytestmark = pytest.mark.skipif(settings.environment != "test", reason="borra tablas: solo en bases de prueba")

_EXTRA = "_recno integer PRIMARY KEY, _hash bigint NOT NULL, _borrado boolean NOT NULL, _crudo jsonb, " \
         "_visto_en timestamptz NOT NULL DEFAULT now()"
_TABLAS = {
    "guia9901": "serial text, f_emi date, f_grab date, f_ret date, orden text, nombred text, "
                "valor numeric, entidad numeric, contenido text, dirdes1 text, dir_num text",
    "guia9902": "serial text, f_emi date, f_ret date, orden text, nombred text, valor text, nom_bcs text",
}


async def _sql(q: str, **p):
    async with engine.begin() as c:
        return await c.execute(text(q), p)


@pytest.fixture(autouse=True)
async def limpio():
    async def limpiar():
        for t in _TABLAS:
            await _sql(f"DROP TABLE IF EXISTS legacy.{t}")
        await _sql("TRUNCATE operacion.guias, operacion.guias_conflictos, operacion._etl")
        await _sql("DELETE FROM legacy._archivos WHERE tabla LIKE 'guia99%'")
    await limpiar()
    for t, cols in _TABLAS.items():
        await _sql(f"CREATE TABLE legacy.{t} ({_EXTRA}, {cols})")
    yield
    await limpiar()


async def fila(tabla: str, recno: int, serial: str | None, f_emi: date | None, *, f_ret: date | None = None,
               borrado: bool = False, orden: str = "OR1", **otros):
    """Escribe una fila como lo haría el replicador (hash nuevo, _visto_en ahora) y marca el archivo."""
    valores = {"serial": serial, "f_emi": f_emi, "f_ret": f_ret, "orden": orden, **otros}
    h = hash(json.dumps({k: str(v) for k, v in valores.items()} | {"b": borrado}, sort_keys=True)) % (2**62)
    cols = ", ".join(valores)
    marcas = ", ".join(f":{k}" for k in valores)
    sets = ", ".join(f"{k} = EXCLUDED.{k}" for k in valores)
    await _sql(f"""INSERT INTO legacy.{tabla} (_recno, _hash, _borrado, _visto_en, {cols})
                   VALUES (:recno, :h, :b, clock_timestamp(), {marcas})
                   ON CONFLICT (_recno) DO UPDATE SET _hash = EXCLUDED._hash, _borrado = EXCLUDED._borrado,
                     _visto_en = EXCLUDED._visto_en, {sets}""",
               recno=recno, h=h, b=borrado, **valores)
    await tocar(tabla)


async def tocar(tabla: str):
    """Como al final de una pasada buena del replicador."""
    await _sql("""INSERT INTO legacy._archivos (tabla, recurso, ruta, marca, registros, ultima_pasada, ultima_buena)
                  VALUES (:t, 'guias', :ruta, 'm', 0, clock_timestamp(), clock_timestamp())
                  ON CONFLICT (tabla) DO UPDATE SET ultima_buena = clock_timestamp()""", t=tabla, ruta=tabla + ".his")


async def correr(completa: bool = False) -> etl_guias.Resultado:
    r = await etl_guias.correr(engine, completa=completa, llaves=LLAVES)
    assert not r.omitida
    return r


async def guias() -> dict[str, dict]:
    filas = await _sql("SELECT * FROM operacion.guias")
    return {f.serial: dict(f._mapping) for f in filas}


async def descifrado(serial: str) -> dict:
    async with engine.connect() as c:
        return await cifrado_s6.descifrar_guia(c, LLAVES, serial)


async def conflictos() -> list[tuple]:
    filas = await _sql("SELECT motivo, serial, tabla_legacy, recno_legacy, gana FROM operacion.guias_conflictos "
                       "ORDER BY motivo, serial, tabla_legacy, recno_legacy")
    return [tuple(f) for f in filas]


A25, B25, C26 = date(2025, 3, 1), date(2025, 5, 1), date(2026, 1, 10)


async def test_fila_nueva_y_tipos():
    await fila("guia9901", 1, "S1", A25, nombred="PEÑA", valor=Decimal("1500.5"), entidad=Decimal(8853), contenido="DOCS")
    await fila("guia9902", 1, "S2", C26, valor="12.30", nom_bcs="JUAN")
    r = await correr()
    assert r.escritas == 2 and r.tablas == ["guia9901", "guia9902"]
    g = await guias()
    assert (await descifrado("S1"))["nombred"] == "PEÑA"
    assert g["S1"]["nombred"] is None  # en claro no queda nada (S6)
    assert g["S1"]["f_emi"] == A25 and float(g["S1"]["valor"]) == 1500.5
    assert g["S1"]["entidad"] == "8853"  # numeric en legacy → text en operacion
    assert g["S1"]["datos_cliente"] == {"contenido": "DOCS"}
    assert float(g["S2"]["valor"]) == 12.3  # text en legacy → numeric
    assert list(g["S2"]["datos_cliente"]) == ["nom_bcs_c"]  # cifrado, en base64
    assert (await descifrado("S2"))["nom_bcs"] == "JUAN"
    assert (g["S1"]["tabla_legacy"], g["S1"]["recno_legacy"]) == ("guia9901", 1)


async def test_fila_actualizada_conserva_id():
    await fila("guia9901", 1, "S1", A25, orden="OR1")
    await correr()
    antes = (await guias())["S1"]
    await fila("guia9901", 1, "S1", A25, orden="OR9")
    r = await correr()
    despues = (await guias())["S1"]
    assert r.escritas == 1 and despues["orden"] == "OR9" and despues["id"] == antes["id"]


async def test_fila_borrada_en_el_dbf_sale():
    await fila("guia9901", 1, "S1", A25)
    await fila("guia9901", 2, "S2", A25)
    await correr()
    await fila("guia9901", 1, "S1", A25, borrado=True)
    r = await correr()
    assert r.borradas == 1 and set(await guias()) == {"S2"}


async def test_fila_que_desaparece_de_legacy_sale():
    await fila("guia9901", 1, "S1", A25)
    await fila("guia9901", 2, "S2", A25)
    await correr()
    await _sql("DELETE FROM legacy.guia9901 WHERE _recno = 2")  # recorte, PACK o retención
    await tocar("guia9901")
    await correr()
    assert set(await guias()) == {"S1"}


async def test_serial_repetido_entre_archivos():
    await fila("guia9901", 7, "S1", A25, orden="VIEJA")
    await fila("guia9902", 3, "S1", B25, orden="NUEVA")
    await correr()
    assert (await guias())["S1"]["orden"] == "NUEVA"  # gana el f_emi más reciente
    assert await conflictos() == [("repetido", "S1", "guia9901", 7, False), ("repetido", "S1", "guia9902", 3, True)]
    # Se borra la ganadora: vuelve la otra versión aunque su tabla no cambió (sale de guias_conflictos)
    await fila("guia9902", 3, "S1", B25, orden="NUEVA", borrado=True)
    r = await correr()
    assert r.tablas == ["guia9902"]
    g = await guias()
    assert g["S1"]["orden"] == "VIEJA" and g["S1"]["tabla_legacy"] == "guia9901"
    assert await conflictos() == []  # queda una sola versión


async def test_empate_de_fecha_gana_el_recno_mayor():
    await fila("guia9901", 4, "S1", A25, orden="R4")
    await fila("guia9901", 9, "S1", A25, orden="R9")
    await correr()
    assert (await guias())["S1"]["orden"] == "R9"
    assert [c[4] for c in await conflictos()] == [False, True]


async def test_sin_serial_solo_va_a_conflictos():
    await fila("guia9901", 1, None, A25)
    await fila("guia9901", 2, "S2", A25)
    await correr()
    assert set(await guias()) == {"S2"}
    assert await conflictos() == [("sin_serial", None, "guia9901", 1, False)]
    # Le ponen serial: sale de conflictos y entra a guias
    await fila("guia9901", 1, "S1", A25)
    await correr()
    assert set(await guias()) == {"S1", "S2"} and await conflictos() == []


async def test_retencion():
    await fila("guia9901", 1, "S1", None, f_ret=date(2017, 5, 2))  # sin f_emi, f_ret de 2017
    await fila("guia9901", 2, "S2", None, f_ret=B25)  # sin f_emi, f_ret de 2025
    await fila("guia9901", 3, "S3", date(2024, 12, 31))
    await fila("guia9901", 4, "S4", None)  # sin ninguna fecha
    await correr()
    assert set(await guias()) == {"S2"}
    # Una que deja de cumplir sale
    await fila("guia9901", 2, "S2", None, f_ret=date(2024, 1, 1))
    await correr()
    assert await guias() == {}


async def test_cambio_de_serial_quita_el_viejo():
    await fila("guia9901", 1, "S1", A25)
    await correr()
    await fila("guia9901", 1, "S1X", A25)
    await correr()
    assert set(await guias()) == {"S1X"}


async def test_segunda_corrida_sin_cambios_no_toca_nada():
    await fila("guia9901", 1, "S1", A25)
    await fila("guia9902", 1, "S1", B25)
    await fila("guia9902", 2, None, B25)
    await correr()
    antes = (await guias(), await conflictos())
    r = await correr()
    assert r.tablas == [] and r.escritas == 0 and r.borradas == 0
    # La completa recalcula todo y llega a lo mismo sin escribir
    r = await correr(completa=True)
    assert r.tablas == ["guia9901", "guia9902"] and r.escritas == 0 and r.borradas == 0
    assert (await guias(), await conflictos()) == antes


async def test_incremental_igual_a_completa():
    """Después de varios cambios incrementales, una corrida completa no encuentra nada que corregir."""
    await fila("guia9901", 1, "S1", A25)
    await fila("guia9901", 2, "S2", A25)
    await fila("guia9902", 1, "S2", B25)
    await correr()
    await fila("guia9902", 1, "S2", date(2025, 1, 2))  # pierde contra la de 9901
    await fila("guia9901", 3, None, C26)
    await fila("guia9901", 1, "S1", A25, borrado=True)
    await correr()
    antes = (await guias(), await conflictos())
    r = await correr(completa=True)
    assert r.escritas == 0 and r.borradas == 0
    assert (await guias(), await conflictos()) == antes
    assert antes[0]["S2"]["tabla_legacy"] == "guia9901"


async def guia_erp(serial: str, orden: str = "OR-ERP", **otros):
    """Una guía que escribió el ERP (migración 079): sin fila en legacy."""
    cols = {"serial": serial, "orden": orden, "f_emi": C26, "origen": "erp", **otros}
    await _sql(f"INSERT INTO operacion.guias ({', '.join(cols)}) VALUES ({', '.join(':' + k for k in cols)})",
               **cols)


async def test_etl_no_toca_las_guias_del_erp():
    await guia_erp("E1")
    await fila("guia9901", 1, "S1", A25)
    await correr(completa=True)
    await fila("guia9901", 1, "S1", A25, borrado=True)  # el ETL borra S1, nunca E1
    await correr()
    await correr(completa=True)
    g = await guias()
    assert set(g) == {"E1"} and g["E1"]["origen"] == "erp" and g["E1"]["orden"] == "OR-ERP"
    assert g["E1"]["tabla_legacy"] is None


async def test_serial_del_sco_que_ya_es_del_erp_va_a_conflictos():
    await guia_erp("S1")
    await fila("guia9901", 1, "S1", A25, orden="DEL-SCO")
    await correr()
    g = await guias()
    assert g["S1"]["orden"] == "OR-ERP" and g["S1"]["origen"] == "erp"
    assert await conflictos() == [("erp", "S1", "guia9901", 1, False)]
    await fila("guia9901", 1, "S1", A25, borrado=True)  # si el SCO la quita, sale de conflictos
    await correr()
    assert await conflictos() == [] and (await guias())["S1"]["orden"] == "OR-ERP"


async def test_guia_que_paso_al_erp_en_el_corte_queda_congelada():
    await fila("guia9901", 1, "S1", A25, orden="OR1")
    await correr()
    await _sql("UPDATE operacion.guias SET origen = 'erp', orden = 'OR-CORTE' WHERE serial = 'S1'")
    await fila("guia9901", 1, "S1", A25, orden="OR2")  # alguien la cambió en el SCO después del corte
    await correr()
    await _sql("DELETE FROM legacy.guia9901 WHERE _recno = 1")
    await correr(completa=True)
    g = await guias()
    assert g["S1"]["orden"] == "OR-CORTE" and g["S1"]["tabla_legacy"] == "guia9901"


async def test_guia_sco_sin_fila_en_legacy_no_se_acepta():
    with pytest.raises(Exception, match="ck_guias_legacy"):
        await _sql("INSERT INTO operacion.guias (serial, origen) VALUES ('X1', 'sco')")


def test_columnas_iguales_a_la_migracion():
    ruta = pathlib.Path(__file__).parents[1] / "app/migrations/versions/066_operacion_guias.py"
    spec = importlib.util.spec_from_file_location("m066", ruta)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    en_migracion = [n for n, _ in m._NUCLEO + m._ADMINISTRATIVA + m._ESCANEO]
    assert en_migracion == list(etl_guias.COLUMNAS)


def test_cifradas_iguales_a_la_migracion_067():
    ruta = pathlib.Path(__file__).parents[1] / "app/migrations/versions/067_s6_cifrado_guias.py"
    spec = importlib.util.spec_from_file_location("m067", ruta)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert m._CIFRADAS == list(cifrado_s6.CIFRADAS) and m._INDICES == list(cifrado_s6.INDICES)
    assert set(cifrado_s6.CIFRADAS) <= set(etl_guias.COLUMNAS)


def test_espera_hasta_el_proximo_turno():
    from datetime import datetime
    assert etl_guias._espera(datetime(2026, 12, 2, 10, 3, 30, tzinfo=etl_guias.ZONA)) == 90
    assert etl_guias._espera(datetime(2026, 12, 2, 10, 5, 0, tzinfo=etl_guias.ZONA)) == 120
    assert etl_guias._espera(datetime(2026, 12, 2, 10, 58, 0, tzinfo=etl_guias.ZONA)) == 60


def test_corrida_completa_una_vez_al_dia():
    from datetime import datetime
    tres = datetime(2026, 12, 2, 3, 7, tzinfo=etl_guias.ZONA)  # aunque la de 03:01 se haya perdido
    assert etl_guias._toca_completa(tres, None)
    assert etl_guias._toca_completa(tres, date(2026, 12, 1))
    assert not etl_guias._toca_completa(tres, date(2026, 12, 2))
    assert not etl_guias._toca_completa(tres.replace(hour=10), date(2026, 12, 1))


async def test_ciclo_avisa_al_terminar_y_sigue_si_falla(monkeypatch):
    import asyncio
    corridas, avisos = [], []

    async def sin_espera(_):
        if len(corridas) >= 2:
            raise asyncio.CancelledError

    async def corrida(_engine, completa=False):
        corridas.append(completa)
        return etl_guias.Resultado(completa=completa, escritas=1)

    async def falla(r):
        avisos.append(r.escritas)
        raise RuntimeError("falla de prueba")

    monkeypatch.setattr(etl_guias.asyncio, "sleep", sin_espera)
    monkeypatch.setattr(etl_guias, "correr", corrida)
    with pytest.raises(asyncio.CancelledError):
        await etl_guias.ciclo(None, al_terminar=falla)
    assert len(corridas) == 2 and avisos == [1, 1]


# ── Clave del arrastre (migración 089) ───────────────────────────────────────────

def clave(*persona: str) -> bytes:
    return cifrado_s6.clave_arrastre(LLAVES, *persona)


async def test_clave_del_arrastre():
    await fila("guia9901", 1, "S1", A25, nombred="PEÑA")
    await fila("guia9902", 1, "S2", A25)
    await correr()
    g = await guias()
    assert (g["S1"]["clave_arrastre"], g["S2"]["clave_arrastre"]) == (clave("", "", "PEÑA"), clave("", "", ""))
    await fila("guia9901", 1, "S1", A25, nombred="PEÑA LUIS")
    await correr()
    assert (await guias())["S1"]["clave_arrastre"] == clave("", "", "PEÑA LUIS")


async def test_llenar_las_que_ya_estaban():
    for n in range(1, 8):
        await fila("guia9901", n, f"S{n}", A25, nombred=f"ANA {n}")
    await correr()
    antes = await guias()
    await _sql("UPDATE operacion.guias SET clave_arrastre = NULL WHERE serial <> 'S3'")
    # El ETL no las toca si la fila no cambió: las llena el script
    await correr(completa=True)
    assert await llenar_clave_arrastre.faltan(engine) == 6
    assert await llenar_clave_arrastre.llenar(engine, LLAVES, lote=4, pausa=0, vacuum_cada=4) == 6
    assert await guias() == antes  # ni `actualizado` cambia
    assert await llenar_clave_arrastre.llenar(engine, LLAVES, pausa=0) == 0


async def test_repetida_guardada_sin_clave_la_recibe_al_ganar():
    await fila("guia9901", 1, "S1", A25, nombred="VIEJA")
    await fila("guia9902", 1, "S1", B25, nombred="NUEVA")
    await correr()
    await _sql("UPDATE operacion.guias_conflictos SET datos = datos - 'clave_arrastre'")
    await fila("guia9902", 1, "S1", B25, nombred="NUEVA", borrado=True)
    await correr()
    g = (await guias())["S1"]
    assert (g["f_emi"], g["clave_arrastre"]) == (A25, clave("", "", "VIEJA"))


# ── Índice de la dirección (migración 090) ───────────────────────────────────────

async def _ix(direccion: str) -> bytes:
    return (await _sql(f"SELECT {cifrado_s6.sql_indice_direccion('CAST(:d AS text)')}", d=direccion,
                       llave_indice=LLAVES.indice)).scalar()


async def test_indice_de_la_direccion():
    await fila("guia9901", 1, "S1", A25, dirdes1="Av 1 de  Mayo 52 34 ")
    await fila("guia9901", 2, "S2", A25, dirdes1="  ")
    await correr()
    g = await guias()
    assert g["S1"]["dirdes1"] is None and g["S1"]["dirdes1_ix"] == await _ix("AV 1 DE MAYO 52 34") is not None
    assert g["S2"]["dirdes1_ix"] is None
    await fila("guia9901", 1, "S1", A25, dirdes1="CL 1 2 3")
    await correr()
    assert (await guias())["S1"]["dirdes1_ix"] == await _ix("CL 1 2 3")


async def test_llenar_el_indice_solo_en_las_que_se_consultan():
    hoy, n = date.today(), "1" * 18
    for i, (f, num) in enumerate([(hoy, n), (hoy, n), (hoy, "123"), (A25, n)], start=1):
        await fila("guia9901", i, f"S{i}", f, dirdes1=f"AV {i}", dir_num=num)
    await correr()
    antes = await guias()
    await _sql("UPDATE operacion.guias SET dirdes1_ix = NULL")
    assert await llenar_indice_direccion.faltan(engine) == 2
    assert await llenar_clave_arrastre.llenar(engine, LLAVES, lote=1, pausa=0, sql=llenar_indice_direccion.SQL_LOTE) == 2
    g = await guias()
    assert (g["S1"], g["S2"]) == (antes["S1"], antes["S2"])
    assert g["S3"]["dirdes1_ix"] is None and g["S4"]["dirdes1_ix"] is None
    assert await llenar_indice_direccion.faltan(engine) == 0


async def test_repetida_guardada_sin_indice_lo_recibe_al_ganar():
    await fila("guia9901", 1, "S1", A25, dirdes1="AV 1")
    await fila("guia9902", 1, "S1", B25)
    await correr()
    await _sql("UPDATE operacion.guias_conflictos SET datos = datos - 'dirdes1_ix'")
    await fila("guia9902", 1, "S1", B25, borrado=True)
    await correr()
    assert (await guias())["S1"]["dirdes1_ix"] == await _ix("AV 1")
