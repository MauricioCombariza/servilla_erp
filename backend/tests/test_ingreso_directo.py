"""Ingreso directo en operacion.guias: sin puente, con arrastre y devoluciones por revisar. Datos inventados."""
from datetime import date

import pytest
from sqlalchemy import text

from app.config import settings
from app.services import arrastre as a
from app.services import cifrado_s6, impresion_guias, ingreso_directo, numeracion
from app.services.ingreso_reglas import digito_verificador
from tests.test_arrastre import BASE, ant
from tests.test_ingreso_api import api, crear, filas  # noqa: F401  (api es la fixture)

LLAVE = {"k": "c" * 40}
RUTA = "/api/ingreso-ordenes"
PRONTI = {"destino": "serial_cliente", "entidad": "PRONTICOURRIER", "servicio": "REVISTAS"}


@pytest.fixture
async def directo(api, monkeypatch):
    """Escritura directa encendida, con la serie del histórico general iniciada y las tablas del arrastre."""
    monkeypatch.setattr(settings, "escritura_directa", "si")
    db = api[2]
    await db.execute(text("DROP TABLE IF EXISTS legacy.guia9801, legacy.dir_esp, legacy.def_sect, legacy.tab_est, "
                          "legacy.bas_eje, legacy.empresas, legacy.sec_uni, legacy.ordenes, legacy.cod_pos"))
    for q in (
        """CREATE TABLE legacy.ordenes (_recno integer, _borrado boolean DEFAULT false, nro_orden numeric, entidad text,
               servicio text, cod_ser text, f_llego date, t_dir_cor text, imp_iden text, pes_vol numeric)""",
        "INSERT INTO legacy.ordenes VALUES (1, false, 900001, 'CLIENTE X', 'SOBRES', '0001', current_date, 'F', 'T', 200)",
        """CREATE TABLE legacy.sec_uni (_recno integer, _borrado boolean DEFAULT false, ciudad1 text, dpto1 text,
               cod_sec text, caja text, ciclo text, alias text)""",
        "CREATE TABLE legacy.empresas (_recno integer, _borrado boolean, no_entidad text)",
        "CREATE TABLE legacy.dir_esp (_recno integer, _borrado boolean, dirdes1 text, cod_sec text)",
        "CREATE TABLE legacy.def_sect (_recno integer, _borrado boolean, cod_sec text, arrastre boolean)",
        "CREATE TABLE legacy.tab_est (_recno integer, _borrado boolean, est_his text, codigo1 text, tipo text)",
        """CREATE TABLE legacy.guia9801 (_recno integer, _borrado boolean DEFAULT false, f_emi date, no_entidad text,
               identdes text, nombred text, retorno text, cod_mot text, ret_esc text, cod_esc text, dirdes1 text,
               dir_ori text, cod_sec text)"""):
        await db.execute(text(q))
    await numeracion.iniciar_serial(await db.connection(), settings.ingreso_historico_general, "1234567895")
    return api


async def _devuelta_dos_veces(db, nombre="ANA MUNOZ"):
    """La misma persona, devuelta por el motivo 1 en dos meses distintos."""
    for n, mes in enumerate((9, 11), start=1):
        await db.execute(text("""INSERT INTO legacy.guia9801 VALUES (:n, false, :f, 'CLIENTE X', '123', :d, 'D', '1',
            'D', '1', 'CL 10 20 30 SUR', 'CL 10 20 30 SUR', '')"""), {"n": n, "f": date(2025, mes, 3), "d": nombre})


    await db.execute(text(f"""
        INSERT INTO operacion.guias (serial, tabla_legacy, recno_legacy, hash_legacy, f_emi, no_entidad, retorno, cod_mot,
               ret_esc, cod_esc, dirdes1_c, dir_ori_c, cod_sec, llave_version, clave_arrastre)
        SELECT 'H' || _recno, 'guia9801', _recno, 0, f_emi, no_entidad, retorno, cod_mot, ret_esc, cod_esc,
               pgp_sym_encrypt(dirdes1, :k), pgp_sym_encrypt(dir_ori, :k), cod_sec, 's6v1',
               {cifrado_s6.sql_clave_arrastre('no_entidad', 'identdes', 'nombred')} FROM legacy.guia9801"""),
                     {**LLAVE, "llave_indice": cifrado_s6.cargar().indice})


async def _guias(db, orden="900100"):
    return (await db.execute(text("""SELECT *, pgp_sym_decrypt(nombred_c, :k) AS nombre,
        pgp_sym_decrypt(dirdes1_c, :k) AS direccion FROM operacion.guias WHERE orden = :o ORDER BY secuencia"""),
                             {**LLAVE, "o": orden})).all()


async def test_escribe_la_orden_sin_el_puente(directo):
    _, _, db = directo
    r = await crear(directo)
    assert r.status_code == 201, r.text
    r = r.json()
    assert (r["estado"], r["arrastre"], r["directa"], r["por_revisar"]) == ("ingresada", "hecho", True, 0)
    assert "bas_eje" in r["arrastre_mensaje"]  # sin rutas: se avisa
    g = await _guias(db)
    assert [x.nombre for x in g] == ["ANA MUNOZ", "LUIS"] and g[0].direccion == "CL 10 20 30 SUR"
    assert [x.secuencia for x in g] == [1, 2] and {x.origen for x in g} == {"erp"}
    assert (g[0].retorno, g[0].cod_mot, g[0].ret_esc, g[0].cod_esc) == ("i", "97", "i", "97")
    assert (g[0].no_entidad, g[0].servicio, g[0].tabla_legacy) == ("CLIENTE X", "0001", None)
    assert g[0].cod_sec and g[0].dir_num and g[0].identdes_ix and g[0].teled1_ix
    assert (r["serial_primero"], r["serial_ultimo"]) == (g[0].serial, g[1].serial) and g[0].serial > "1234567895"
    for tabla in ("orden_salida", "arrastre_salida"):
        assert not await db.scalar(text(f"SELECT count(*) FROM puente.{tabla} WHERE id = :i"), {"i": r["id"]})
    m = (await db.execute(text("SELECT * FROM operacion.movimientos_guia WHERE serial = :s"), {"s": g[0].serial})).one()
    assert (m.tipo, m.antes, m.despues["cod_mot"]) == ("ingreso", None, "97")
    assert "ANA" not in str(m.despues)


async def test_apagada_va_por_el_puente(api):
    r = await crear(api)
    assert (r.json()["estado"], r.json()["directa"]) == ("en_cola", False)
    assert not await _guias(api[2])
    r = await crear(api, numero=900101, directa=True)
    assert r.status_code == 422 and "no está encendido" in r.json()["detail"]


async def test_piloto_solo_las_marcadas_de_serial_del_cliente(directo, monkeypatch):
    monkeypatch.setattr(settings, "escritura_directa", "piloto")
    _, _, db = directo
    assert (await crear(directo)).json()["estado"] == "en_cola"
    r = await crear(directo, numero=900101, directa=True)
    assert r.status_code == 422 and "Pronticourrier" in r.json()["detail"]
    f = filas({"guia_cliente": "99000000000001"}, {"guia_cliente": "99000000000002"})
    r = await crear(directo, **PRONTI, numero=900102, directa=True, filas=f)
    assert r.status_code == 201, r.text
    assert [x.serial for x in await _guias(db, "900102")] == ["99000000000001", "99000000000002"]
    r = await crear(directo, **PRONTI, numero=900103, directa=True, filas=f)
    assert r.status_code == 422  # el serial ya se usó


async def test_modo_prueba_no_escribe_directo(directo, monkeypatch):
    monkeypatch.setattr(settings, "ingreso_ordenes_prueba", True)
    r = await crear(directo)
    assert r.status_code == 422 and "modo prueba" in r.json()["detail"]


async def test_sin_serie_no_deja_nada(directo):
    _, _, db = directo
    await db.execute(text("DELETE FROM operacion.contadores"))
    r = await crear(directo)
    assert r.status_code == 409, r.text


async def test_queda_con_clave_y_no_ingresa_si_faltan_claves(directo):
    _, _, db = directo
    assert (await crear(directo)).status_code == 201
    g = (await _guias(db))[0]
    assert g.clave_arrastre == cifrado_s6.clave_arrastre(cifrado_s6.cargar(), "CLIENTE X", "123", "ANA MUNOZ")
    assert g.dirdes1_ix == await db.scalar(text(f"SELECT {cifrado_s6.sql_indice_direccion("'cl 10  20 30 sur'")}"),
                                           {"llave_indice": cifrado_s6.cargar().indice})
    await db.execute(text("UPDATE operacion.guias SET clave_arrastre = NULL WHERE serial = :s"), {"s": g.serial})
    r = await crear(directo, numero=900101)
    assert r.status_code == 409 and "clave del arrastre" in r.json()["detail"]


async def test_devolucion_se_propone_y_no_se_imprime_sin_decidir(directo):
    client, cab, db = directo
    await _devuelta_dos_veces(db)
    r = (await crear(directo)).json()
    assert (r["propuestas"], r["por_revisar"]) == (1, 1)
    sector = (await _guias(db))[0].cod_sec
    assert sector and not sector.startswith("*")  # no se aplicó
    d = (await client.get(f"{RUTA}/{r['id']}/devoluciones", headers=cab)).json()
    assert [(x["secuencia"], x["sector"], x["propuesta"], x["devolver"]) for x in d] == [(1, sector, "*DEV_ 1", None)]
    assert d[0]["historia"].startswith("09D 1D 1")
    imp = (await client.get(f"{RUTA}/impresion/900100", headers=cab)).json()
    assert imp["por_revisar"] == 1 and "1 devoluciones por revisar" in imp["pendiente"]
    pdf = {"headers": cab, "params": {"formato": "prueba"}}
    assert (await client.get(f"{RUTA}/impresion/900100/pdf", **pdf)).status_code == 409

    async def decidir(devolver, secuencias=(1,)):
        return await client.post(f"{RUTA}/{r['id']}/devoluciones", headers=cab,
                                 json={"secuencias": list(secuencias), "devolver": devolver})
    assert (await decidir(True)).status_code == 204
    assert (await _guias(db))[0].cod_sec == "*DEV_ 1"
    assert (await decidir(False)).status_code == 204  # se puede cambiar de opinión
    assert (await _guias(db))[0].cod_sec == sector
    assert await db.scalar(text("SELECT count(*) FROM operacion.movimientos_guia WHERE tipo = 'devolucion'")) == 2
    r2 = await client.get(f"{RUTA}/impresion/900100/pdf", **pdf)
    assert r2.status_code == 200 and r2.content.startswith(b"%PDF")


async def test_decidir_rechaza_lo_que_no_se_propuso(directo):
    c = await directo[2].connection()
    await _devuelta_dos_veces(directo[2])
    i = (await crear(directo)).json()["id"]
    with pytest.raises(ingreso_directo.NoSePuede, match="no tiene devolución"):
        await ingreso_directo.decidir(c, i, [1, 2], devolver=True, usuario_id=None)
    await c.execute(text("UPDATE operacion.guias SET retorno = 'j' WHERE orden = '900100'"))
    with pytest.raises(ingreso_directo.NoSePuede, match="ya salieron"):
        await ingreso_directo.decidir(c, i, [1], devolver=True, usuario_id=None)


async def test_lo_que_se_imprime(directo):
    _, _, db = directo
    r = await crear(directo, numero=900100)
    sector = (await _guias(db))[0].cod_sec
    assert r.status_code == 201
    await db.execute(text("INSERT INTO legacy.sec_uni VALUES (1, false, 'BOGOTA', 'BOGOTA', :s, '7', '3', 'UNO')"), {"s": sector})
    assert (await crear(directo, numero=900101)).status_code == 201
    imp = await impresion_guias.leer(await db.connection(), 900101)
    g = imp.guias[0]
    assert (imp.periodo, imp.sin_arrastre, imp.pendiente) == (settings.ingreso_historico_general, 0, None)
    assert {k: g[k] for k in ("nombred", "dirdes1", "identdes", "n_servicio", "nro_guia", "barrd2", "secuencia")} == {
        "nombred": "ANA MUNOZ", "dirdes1": "CL 10 20 30 SUR", "identdes": "123", "n_servicio": "SOBRES",
        "nro_guia": "900101", "barrd2": "CJ:7  C3", "secuencia": "1"}
    assert (imp.encabezado["imp_iden"], imp.encabezado["f_radica"]) == ("T", "2026-12-16")


async def test_banco_guarda_completo_y_cifrado(directo):
    _, _, db = directo
    await numeracion.iniciar_serial(await db.connection(), settings.ingreso_historico_bcs,
                                    "223456789" + str(digito_verificador("223456789")))
    largo = "MARIA DE LOS ANGELES FERNANDEZ DE LA HOZ"
    r = await crear(directo, destino="bcs", filas=filas({"nombre": largo, "consecutivo": "77", "tipo_documento": "CC"}))
    assert r.status_code == 201, r.text
    g = (await _guias(db))[0]
    assert g.nombre == largo[:30].rstrip() and "MARIA" not in str(g.datos_cliente)
    assert (g.datos_cliente["consecut"], g.datos_cliente["niv_cor"]) == ("77", "CC")
    assert await db.scalar(text("SELECT pgp_sym_decrypt(decode(:v, 'base64'), :k)"),
                           {**LLAVE, "v": g.datos_cliente["nom_bcs_c"]}) == largo


async def test_anular(directo):
    client, cab, db = directo
    i = (await crear(directo)).json()["id"]
    await db.execute(text("UPDATE operacion.guias SET retorno = 'j' WHERE orden = '900100' AND secuencia = 1"))
    async with db.begin_nested() as s:
        r = await client.post(f"{RUTA}/{i}/anular", headers=cab)
        await s.rollback()
    assert r.status_code == 409 and "cajonera" in r.json()["detail"]
    await db.execute(text("UPDATE operacion.guias SET retorno = 'i' WHERE orden = '900100'"))
    assert (await client.post(f"{RUTA}/{i}/anular", headers=cab)).status_code == 204
    assert not await _guias(db)
    assert (await crear(directo)).status_code == 201  # el número queda libre


async def test_impresa_no_se_anula(directo):
    client, cab, _ = directo
    i = (await crear(directo)).json()["id"]
    r = await client.get(f"{RUTA}/impresion/900100/pdf", headers=cab, params={"formato": "chica"})
    assert r.status_code == 200, r.text
    r = await client.post(f"{RUTA}/{i}/anular", headers=cab)
    assert r.status_code == 409 and "ya se imprimió" in r.json()["detail"]


async def test_clientes_incluye_las_directas(directo):
    client, cab, _ = directo
    await crear(directo, entidad="CLIENTE NUEVO")
    r = (await client.get(f"{RUTA}/opciones", headers=cab)).json()
    assert r["directa"] == "si" and "CLIENTE NUEVO" in {x["entidad"] for x in r["clientes"]}


# ── proponer ─────────────────────────────────────────────────────────────────────

def test_proponer_conserva_el_resto_del_arrastre():
    dos = ant(9, "D 1D 1"), ant(11, "D 1D 1", cod_sec="A 7, 7")
    g, propuesta = a.proponer(BASE, *dos, a.Reglas(con_arrastre=frozenset({BASE.cod_sec})))
    assert (g.cod_sec, propuesta) == ("A 7, 7", "*DEV_ 1")  # si se envía, va al sector ajustado
    assert a.proponer(BASE, a.NADA, a.NADA, a.Reglas())[1] == ""


def test_proponer_no_hereda_el_sector_de_una_devolucion():
    reglas = a.Reglas(con_arrastre=frozenset({BASE.cod_sec}))
    g, propuesta = a.proponer(BASE, a.NADA, ant(11, cod_sec="*DEV_ 2"), reglas)
    assert (g.cod_sec, propuesta) == (BASE.cod_sec, "*DEV_ 2")


def test_proponer_por_tab_est():
    reglas = a.Reglas(por_historia={"D 3l75=D 3l75=": ("repl a.cod_Sec with wtipo next 1", "*DEV_3")})
    g, propuesta = a.proponer(BASE, ant(9, "D 3l75"), ant(11, "D 3l75"), reglas)
    assert (g.cod_sec, propuesta, g.dir_num) == (BASE.cod_sec, "*DEV_3", BASE.dir_num)
