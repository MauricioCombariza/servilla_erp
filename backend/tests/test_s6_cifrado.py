"""S6: cifrado de campos personales en operacion.guias (docs/diseno_ola1_replicador.md §7.3).

Usa las tablas sintéticas y los ayudantes de test_etl_guias.py.
"""
from datetime import date

import pytest
from sqlalchemy import text

from app.config import settings
from app.database import engine
from app.services import cifrado_s6, etl_guias
from tests.test_etl_guias import (  # noqa: F401
    A25,
    B25,
    LLAVES,
    _sql,
    correr,
    descifrado,
    fila,
    guias,
    limpio,
)

pytestmark = pytest.mark.skipif(settings.environment != "test", reason="borra tablas: solo en bases de prueba")


# ── Llaves ───────────────────────────────────────────────────────────────────────

def test_cargar_llaves(tmp_path):
    a, b = tmp_path / "s6.llave", tmp_path / "s6_indice.llave"
    a.write_text("a" * 64 + "\n")
    b.write_text("b" * 64)
    llaves = cifrado_s6.cargar(str(a), str(b))
    assert llaves.cifrado == "a" * 64 and llaves.indice == "b" * 64 and llaves.version == "s6v1"
    assert "aaaa" not in repr(llaves) and "bbbb" not in repr(llaves)  # no se filtra a los logs


def test_cargar_llaves_que_no_sirven(tmp_path):
    a, b = tmp_path / "s6.llave", tmp_path / "s6_indice.llave"
    with pytest.raises(cifrado_s6.SinLlaves):
        cifrado_s6.cargar(str(a), str(b))  # no existen
    a.write_text("corta")
    b.write_text("b" * 64)
    with pytest.raises(cifrado_s6.SinLlaves):
        cifrado_s6.cargar(str(a), str(b))
    a.write_text("b" * 64)
    with pytest.raises(cifrado_s6.SinLlaves):
        cifrado_s6.cargar(str(a), str(b))  # iguales


async def test_sin_llaves_el_etl_no_escribe(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "s6_llave_archivo", str(tmp_path / "no-existe"))
    await fila("guia9901", 1, "S1", A25, nombred="ANA")
    with pytest.raises(cifrado_s6.SinLlaves):
        await etl_guias.correr(engine)
    assert await guias() == {}


# ── Normalización e índice ciego ─────────────────────────────────────────────────

def test_normalizacion():
    assert cifrado_s6.norm_cedula(" 1.023.456-7 ") == "10234567"
    assert cifrado_s6.norm_cedula("C.C.") is None
    assert cifrado_s6.norm_telefono("+57 (310) 555-1234") == "3105551234"
    assert cifrado_s6.norm_telefono("555 12 34") == "5551234"


async def test_indice_ciego_igual_en_python_y_en_postgres():
    valor = "3105551234"
    async with engine.connect() as c:
        en_pg = await c.scalar(text("SELECT hmac(:v, :k, 'sha256')"), {"v": valor, "k": LLAVES.indice})
    assert bytes(en_pg) == cifrado_s6.indice_ciego(LLAVES, valor)


# ── ETL ──────────────────────────────────────────────────────────────────────────

async def test_campos_personales_cifrados_y_sin_claro():
    await fila("guia9901", 1, "S1", A25, nombred="MARÍA PÉREZ")
    await fila("guia9902", 1, "S2", B25, nombred="JOSÉ ROJAS", nom_bcs="JOSÉ ROJAS BCS")
    await correr()
    g = await guias()
    for serial, nombre in (("S1", "MARÍA PÉREZ"), ("S2", "JOSÉ ROJAS")):
        assert g[serial]["nombred"] is None
        assert g[serial]["llave_version"] == "s6v1"
        crudo = bytes(g[serial]["nombred_c"])
        assert nombre.encode() not in crudo and b"ROJAS" not in crudo
        assert (await descifrado(serial))["nombred"] == nombre
    assert "ROJAS" not in str(g["S2"]["datos_cliente"])
    assert (await descifrado("S2"))["nom_bcs"] == "JOSÉ ROJAS BCS"


async def test_conflictos_no_guardan_datos_en_claro():
    await fila("guia9901", 7, "S1", A25, nombred="CARLOS VIEJO")
    await fila("guia9902", 3, "S1", B25, nombred="CARLOS NUEVO")
    await fila("guia9901", 8, None, A25, nombred="SIN SERIAL GÓMEZ")
    await correr()
    datos = [str(d) for (d,) in await _sql("SELECT datos FROM operacion.guias_conflictos")]
    assert len(datos) == 3
    assert not any("CARLOS" in d or "GÓMEZ" in d for d in datos)
    # Se borra la ganadora: la otra versión vuelve desde guias_conflictos y sigue descifrable
    await fila("guia9902", 3, "S1", B25, nombred="CARLOS NUEVO", borrado=True)
    await correr()
    assert (await descifrado("S1"))["nombred"] == "CARLOS VIEJO"


async def test_busqueda_por_cedula_y_telefono():
    await fila("guia9901", 1, "S1", A25, nombred="ANA")
    await _sql("ALTER TABLE legacy.guia9901 ADD COLUMN identdes text, ADD COLUMN teled1 text")
    await _sql("UPDATE legacy.guia9901 SET identdes = '1.023.456-7', teled1 = '+57 310 555 1234', "
               "_hash = _hash + 1, _visto_en = clock_timestamp()")
    await fila("guia9901", 2, "S2", A25, nombred="LUIS")
    await correr()
    async with engine.connect() as c:
        assert await cifrado_s6.buscar_por_cedula(c, LLAVES, "10234567") == ["S1"]
        assert await cifrado_s6.buscar_por_cedula(c, LLAVES, "10.234.567") == ["S1"]
        assert await cifrado_s6.buscar_por_telefono(c, LLAVES, "(310) 555-1234") == ["S1"]
        assert await cifrado_s6.buscar_por_cedula(c, LLAVES, "999") == []
        otras = cifrado_s6.Llaves(cifrado=LLAVES.cifrado, indice="otra-llave-de-indice-" + "x" * 40)
        assert await cifrado_s6.buscar_por_cedula(c, otras, "10234567") == []
    d = await descifrado("S1")
    assert d["identdes"] == "1.023.456-7" and d["teled1"] == "+57 310 555 1234"


async def test_completa_reutiliza_el_cifrado_si_la_fila_no_cambio():
    await fila("guia9901", 1, "S1", A25, nombred="ANA")
    await fila("guia9901", 2, "S2", A25, nombred="LUIS")
    r = await correr()
    assert r.cifradas == 2
    antes = await guias()
    r = await correr(completa=True)
    assert r.cifradas == 0 and r.escritas == 0
    assert await guias() == antes  # mismos bytes cifrados
    await fila("guia9901", 2, "S2", A25, nombred="LUIS ALBERTO")
    r = await correr()
    assert r.cifradas == 1 and r.escritas == 1
    assert (await descifrado("S2"))["nombred"] == "LUIS ALBERTO"


async def test_otra_version_de_llave_recifra_todo():
    await fila("guia9901", 1, "S1", A25, nombred="ANA")
    await fila("guia9902", 1, "S2", B25, nombred="LUIS")
    await correr()
    nuevas = cifrado_s6.Llaves(cifrado="rotada-cifrado-" + "r" * 40, indice=LLAVES.indice, version="s6v2")
    r = await etl_guias.correr(engine, llaves=nuevas)  # incremental, sin cambios en legacy
    assert r.tablas == ["guia9901", "guia9902"] and r.cifradas == 2 and r.escritas == 2
    g = await guias()
    assert {x["llave_version"] for x in g.values()} == {"s6v2"}
    async with engine.connect() as c:
        assert (await cifrado_s6.descifrar_guia(c, nuevas, "S1"))["nombred"] == "ANA"
        with pytest.raises(cifrado_s6.SinLlaves):
            await cifrado_s6.descifrar_guia(c, LLAVES, "S1")
    versiones = {v for (v,) in await _sql("SELECT llave_version FROM operacion._etl")}
    assert versiones == {"s6v2"}


async def test_filas_de_antes_de_s6_se_cifran_y_se_vacia_el_claro():
    """Así queda producción tras la 067: filas en claro, sin llave_version ni _etl.llave_version."""
    await fila("guia9901", 1, "S1", A25, nombred="ANA")
    await correr()
    await _sql("UPDATE operacion.guias SET nombred = 'ANA', nombred_c = NULL, llave_version = NULL")
    await _sql("UPDATE operacion._etl SET llave_version = NULL")
    r = await correr()  # incremental: la versión distinta obliga a releer la tabla
    assert r.escritas == 1
    g = (await guias())["S1"]
    assert g["nombred"] is None and g["llave_version"] == "s6v1"
    assert (await descifrado("S1"))["nombred"] == "ANA"


async def test_fecha_fuera_de_retencion_sigue_igual():
    await fila("guia9901", 1, "S1", None, f_ret=date(2017, 5, 2), nombred="VIEJA")
    await correr()
    assert await guias() == {}


async def test_un_error_de_sql_no_muestra_la_llave():
    """hide_parameters: si una consulta con la llave falla, el mensaje no la trae."""
    await fila("guia9901", 1, "S1", A25, nombred="ANA")
    await correr()
    otra = cifrado_s6.Llaves(cifrado="llave-equivocada-" + "e" * 40, indice=LLAVES.indice)
    with pytest.raises(Exception) as e:
        async with engine.connect() as c:
            await cifrado_s6.descifrar_guia(c, otra, "S1")  # misma versión, llave mala
    assert "Wrong key" in str(e.value) and "eeee" not in str(e.value)


async def test_borradas_y_fuera_de_retencion_no_se_cifran():
    await fila("guia9901", 1, "S1", A25, nombred="ANA")
    await fila("guia9901", 2, "S2", A25, nombred="BORRADA", borrado=True)
    await fila("guia9901", 3, "S3", date(2024, 6, 1), nombred="VIEJA")
    r = await correr()
    assert r.cifradas == 1 and set(await guias()) == {"S1"}
    r = await correr(completa=True)
    assert r.cifradas == 0
