"""Arrastre calculado en el ERP: cada regla de arr_erp.prg, la historia y el comparador. Datos inventados."""
from dataclasses import replace
from datetime import date

import pytest
from sqlalchemy import text

from app.config import settings
from app.database import AsyncSessionLocal
from app.services import arrastre as a
from app.services import cifrado_s6
from scripts import comparar_arrastre
from tests.test_etl_guias import LLAVES

BASE = a.Guia(secuencia="1", no_entidad="BANCO X", identdes="123", nombred="ANA", dirdes1="CL 10 20 30",
              dir_ori="CLL 10 20 30", ciudad1="BOGOTA", cod_sec="A 5, 8", dir_num="1" * 18)


def ant(mes: int = 9, estado: str = "l75E50", **otros) -> a.Anterior:
    """estado: retorno, motivo, ret_esc y cod_esc."""
    return a.Anterior(**{"f_emi": date(2025, mes, 3), "retorno": estado[0], "cod_mot": estado[1:3].strip(),
                         "ret_esc": estado[3], "cod_esc": estado[4:6].strip(), "dirdes1": BASE.dirdes1,
                         "dir_ori": BASE.dir_ori, "cod_sec": BASE.cod_sec, **otros})


def correr(viejo=a.NADA, reciente=a.NADA, reglas=a.Reglas(), **cambios) -> a.Guia:
    return a.aplicar(replace(BASE, **cambios), viejo, reciente, reglas)


def test_estado_historico():
    g = correr(ant(9), ant(11, "D 1D 1", dirdes1="CR 1 2 3"))
    assert g.est_his == "09l75E50=11D 1D 1#" and len(g.est_his) == 18
    assert correr().est_his == " " * 18
    assert correr(ant(9, dirdes1="")).est_his == "09l75E50 " + " " * 9
    assert g.dir_num == "1" * 18 and g.cod_sec == BASE.cod_sec


@pytest.mark.parametrize("cod", a.CODIGOS_DEV)
def test_devolucion_repetida(cod):
    dos = ant(9, f"l75D{cod}"), ant(11, f"D{cod}l75")
    assert correr(*dos).cod_sec == f"*DEV_{cod}"
    assert correr(*dos, ret_esc="i", retorno="l").cod_sec == f"*DEV_{cod}"
    assert correr(*dos, retorno="p").cod_sec == BASE.cod_sec  # aliadas
    assert correr(ant(9, f"D{cod}E50"), dos[1]).cod_sec == BASE.cod_sec  # se entregó una vez
    assert correr(dos[0]).cod_sec == BASE.cod_sec  # solo una vez


def test_devoluciones_distintas_no_marcan():
    assert correr(ant(9, "D 1l75"), ant(11, "D17l75")).cod_sec == BASE.cod_sec


def test_sin_numero_no_es_devolucion():
    g = correr(dir_num="", cod_sec="")
    assert (g.cod_sec, g.dir_num) == ("", "")


def test_excluidas_solo_llevan_historia():
    r = a.Reglas(especiales=[("CL 10 20 30", "A 1, 1")])
    for sector in ("_VIP", "_EXCLUIR", "*DEV_INI"):
        g = correr(ant(9), reglas=r, cod_sec=sector)
        assert g.cod_sec == sector and g.est_his.startswith("09l75")
    assert correr(cod_sec="*DEV_INI").dir_num == ""  # las * no reciben número


def test_direccion_especial():
    r = a.Reglas(especiales=[("CL 10", "X"), ("cl 10 20 30", "A 1, 1")])  # la primera es muy corta
    g = correr(reglas=r, dirdes1="CL 10 20 30 APTO 1")
    assert (g.cod_sec, g.barrd2, g.entidad, g.marcas) == ("A 1, 1", "A 5, 8", "*VIP", ["ESP"])
    assert correr(mot_esp="VI").entidad == "*VIP"


def test_correccion():
    r = a.Reglas(correcciones={("BANCO X", "123", "ANA"): a.Correccion("CL 10 20 30", "CR 7 8 9 INT 2", "A 9, 9")},
                 rutas={("BOGOTA", "A 9, 9"): [("CR 7 8 9", "44")]})
    g = correr(reglas=r)
    assert (g.dirdes2, g.cod_sec, g.ruta, g.marcas) == ("CR 7 8 9 INT 2", "A 9, 9", "44", ["COR"])
    assert correr(reglas=r, dirdes1="CL 1 2 3").cod_sec == BASE.cod_sec  # la corrección era de otra dirección
    assert correr(reglas=r, ciudad1="CALI", retorno="p").cod_sec == BASE.cod_sec


def test_por_historia():
    macro = "repl a.cod_Sec with wtipo next 1"
    r = a.Reglas(por_historia={"D 3l75=D 3l75=": (macro, "*DEV_3"), " " * 7 + "l75E50=": (macro, "")})
    dos = ant(9, "D 3l75"), ant(11, "D 3l75")
    assert correr(*dos, reglas=r).cod_sec == "*DEV_3"
    assert correr(*dos, reglas=r, dpto2="OK").cod_sec == BASE.cod_sec
    assert correr(*dos, reglas=r, retorno="l").cod_sec == BASE.cod_sec
    g = correr(a.NADA, ant(), reglas=r)
    assert (g.cod_sec, g.marcas) == (BASE.cod_sec, [])  # sin tipo no hace nada, ni deja el sector vacío


def test_llave_historia_no_lleva_los_meses():
    assert a.llave_historia("12D 2D39=01D 2D39=") == a.llave_historia("11D 2D39=12D 2D39=") == "D 2D39=D 2D39="
    assert a.llave_historia(" " * 9 + "01B 1i97=") == " " * 7 + "B 1i97="
    assert a.llave_historia("12o81E58=") == "o81E58=" + " " * 7


def test_macros():
    assert a.leer_macro("REPLACE cod_sec WITH '*DEV_ 5', barrd2 with [X]") == {"cod_sec": "*DEV_ 5", "barrd2": "X"}
    assert a.leer_macro("repl a.cod_Sec with wtipo next 1", "*DEV_ 2") == {"cod_sec": "*DEV_ 2"}  # la real
    assert a.leer_macro("repl a.mot_esp with wtipo next 1", "X") == {"mot_esp": "X"}
    for mala in ("", "dele", "repl cod_sec with wtipo+wclase", "repl cod_sec with wtipos", "repl cod_sec with wclase", 'repl cod_sec with "a"+b', 'repl serial with "1"', 'repl cod_sec with "a"\ndele',
                 'repl cod_sec with "a", serial with "1"', 'repl all cod_sec with "a"'):
        with pytest.raises(a.MacroDesconocida):
            a.leer_macro(mala)


def test_ajuste_de_sector():
    r = a.Reglas(con_arrastre=frozenset({"A 5, 8"}))
    otro = {"cod_sec": "A 7, 7"}
    assert correr(ant(9, cod_sec="A 6, 6"), ant(11, **otro), reglas=r).cod_sec == "A 7, 7"  # manda el último
    assert correr(ant(9, **otro), ant(11), reglas=r).cod_sec == "A 7, 7"  # el último es igual: vale el anterior
    assert correr(a.NADA, ant(11, **otro)).cod_sec == BASE.cod_sec  # el sector no tiene arrastre
    assert correr(a.NADA, ant(11, dir_ori="OTRA", **otro), reglas=r).cod_sec == BASE.cod_sec
    assert correr(a.NADA, ant(11, dir_ori="OTRA", **otro), reglas=r, dir_ori="").cod_sec == "A 7, 7"  # por dirdes1
    assert correr(a.NADA, ant(11, cod_sec="_VIP"), reglas=r).cod_sec == BASE.cod_sec
    assert correr(a.NADA, ant(11, **otro), reglas=r, ciudad1="CALI", retorno="p").cod_sec == BASE.cod_sec


def test_ruta():
    rutas = {("BOGOTA", "A 5, 8"): [("CL 10 20", "1"), ("CL 10 20 30", "2")]}
    r = a.Reglas(con_arrastre=frozenset({"A 5, 8"}), rutas=rutas)
    assert correr(reglas=r).ruta == "1"  # "CL 10 20 " ya empata con el primer eje
    assert correr(reglas=r, dirdes1="CL 99 1 1", ruta="7").ruta == ""  # no está: el SCO la borra
    assert correr(reglas=a.Reglas(rutas=rutas), ruta="7").ruta == "7"  # sector sin arrastre: no la toca
    assert correr(reglas=replace(r, rutas=None), ruta="7").ruta == "7"
    assert a.tres_palabras("CL 10 20 30") == "CL 10 20 " and a.tres_palabras("CL 5") == "CL 5  "
    assert a.igual("BOGOTA D.C.", "BOGOT") and not a.igual("BOG", "BOGOT")


def test_no_cambia_la_original():
    g = replace(BASE)
    a.aplicar(g, ant(9, "D 1l75"), ant(11, "D 1l75"), a.Reglas())
    assert g == BASE


# ── Con la base ──────────────────────────────────────────────────────────────────

solo_pruebas = pytest.mark.skipif(settings.environment != "test", reason="crea tablas: solo en bases de prueba")
COLS = """_recno integer PRIMARY KEY, _borrado boolean NOT NULL DEFAULT false, orden text, secuencia text, serial text,
    no_entidad text, identdes text, nombred text, dirdes1 text, dir_ori text, ciudad1 text, cod_sec text, f_emi date,
    retorno text, cod_mot text, ret_esc text, cod_esc text, courrier text, est_his text, ruta text, dir_num text"""
TABLAS = ("guia2511", "guia2512", "guia2601", "guia8853", "tab_est", "def_sect", "dir_esp", "bas_eje", "ordenes")


@pytest.fixture
async def db():
    """Tablas del legado inventadas, dentro de una transacción que se deshace."""
    async with AsyncSessionLocal() as s:
        await s.execute(text(f"DROP TABLE IF EXISTS {', '.join('legacy.' + t for t in TABLAS)}"))
        for t in TABLAS[:4]:
            await s.execute(text(f"CREATE TABLE legacy.{t} ({COLS})"))
        await s.execute(text("""CREATE TABLE legacy.ordenes (nro_orden numeric, t_dir_cor text,
                                _borrado boolean NOT NULL DEFAULT false)"""))
        yield s
        await s.rollback()


async def a_guias(s) -> None:
    """Lo que hace el ETL con las tablas inventadas: cifradas y con la clave ciega."""
    await s.execute(text("DELETE FROM operacion.guias"))
    for t in TABLAS[:4]:
        await s.execute(text(f"""
            INSERT INTO operacion.guias (serial, tabla_legacy, recno_legacy, hash_legacy, no_entidad, f_emi, retorno,
                   cod_mot, ret_esc, cod_esc, cod_sec, dirdes1_c, dir_ori_c, llave_version, clave_arrastre)
            SELECT '{t}-' || _recno, '{t}', _recno, 0, no_entidad, f_emi, retorno, cod_mot, ret_esc, cod_esc, cod_sec,
                   pgp_sym_encrypt(dirdes1, :llave), pgp_sym_encrypt(dir_ori, :llave), :version,
                   {cifrado_s6.sql_clave_arrastre('no_entidad', 'identdes', 'nombred')}
              FROM legacy.{t} WHERE NOT _borrado"""),
                        {"llave": LLAVES.cifrado, "llave_indice": LLAVES.indice, "version": LLAVES.version})


async def poner(s, tabla: str, recno: int, f_emi: date, estado: str = "l75E50", **otros) -> None:
    fila = {"_recno": recno, "f_emi": f_emi, "retorno": estado[0], "cod_mot": estado[1:3].strip(), "ret_esc": estado[3],
            "cod_esc": estado[4:6].strip(), "no_entidad": BASE.no_entidad, "identdes": BASE.identdes,
            "nombred": BASE.nombred, "dirdes1": BASE.dirdes1, "dir_ori": BASE.dir_ori, "ciudad1": BASE.ciudad1,
            "cod_sec": BASE.cod_sec, **otros}
    await s.execute(text(f"INSERT INTO legacy.{tabla} ({', '.join(fila)}) VALUES ({', '.join(':' + k for k in fila)})"), fila)


async def hist(s, modo: str, historico: str = "8853", f_emi: date = date(2026, 1, 20)):
    if modo == "meses":
        await a_guias(s)
    h = await a.historia(s, [BASE, replace(BASE, secuencia="2")], modo=modo, historico=historico, f_emi=f_emi,
                         llaves=LLAVES)
    return tuple((x.f_emi, x.retorno) for x in h.get(BASE.llave, (a.NADA, a.NADA)))


@solo_pruebas
async def test_historia_sco_usa_periodos_fijos(db):
    await poner(db, "guia8853", 1, date(2025, 10, 5), "D 1l75")
    await poner(db, "guia8853", 2, date(2025, 9, 5))  # más vieja, pero seek encuentra la primera
    await poner(db, "guia8853", 6, date(2026, 5, 1), "D 5l75")  # desde mayo de 2026 no se mira
    assert await hist(db, "sco") == ((date(2025, 10, 5), "D"), (None, ""))
    await poner(db, "guia8853", 3, date(2025, 11, 5), "k75l75", _borrado=True)
    await poner(db, "guia8853", 4, date(2025, 12, 6))  # en guia8863, nov-dic va antes que sep-oct
    await poner(db, "guia8853", 5, date(2026, 4, 30), "D 2l75")
    assert await hist(db, "sco") == ((date(2025, 12, 6), "l"), (date(2026, 4, 30), "D"))
    await poner(db, "guia2512", 1, date(2025, 12, 9), "D 2l75")
    assert await hist(db, "sco", "2601") == ((None, ""), (date(2025, 12, 9), "D"))
    with pytest.raises(LookupError):
        await hist(db, "sco", "9999")


@solo_pruebas
async def test_historia_por_meses(db):
    assert await hist(db, "meses") == ((None, ""), (None, ""))
    await poner(db, "guia8853", 1, date(2025, 11, 5), "D 1l75")
    assert await hist(db, "meses") == ((None, ""), (date(2025, 11, 5), "D"))  # un solo mes
    await poner(db, "guia8853", 2, date(2025, 12, 5), "D 2l75")
    await poner(db, "guia2512", 1, date(2025, 12, 28))  # mismo mes, en otro histórico: vale la última
    await poner(db, "guia8853", 3, date(2026, 1, 3), "D 5l75")  # el mes de la orden no cuenta
    assert await hist(db, "meses") == ((date(2025, 11, 5), "D"), (date(2025, 12, 28), "l"))
    assert await hist(db, "meses", f_emi=date(2026, 2, 1)) == ((date(2025, 12, 28), "l"), (date(2026, 1, 3), "D"))


@solo_pruebas
async def test_historia_no_mezcla_personas(db):
    await poner(db, "guia8853", 1, date(2025, 12, 5), nombred="LUIS")
    await poner(db, "guia8853", 2, date(2025, 12, 5), identdes=None)
    assert await hist(db, "meses") == ((None, ""), (None, ""))


@solo_pruebas
async def test_historia_con_guias_del_erp(db):
    """La del ERP cuenta como cualquier otra y, el mismo día, va primero; se descifran sus direcciones."""
    await poner(db, "guia8853", 1, date(2025, 11, 5), "D 1l75", dirdes1="CR 1 2 3", dir_ori=None)
    await poner(db, "guia8853", 2, date(2025, 12, 5), "D 2l75")
    await a_guias(db)
    await db.execute(text("""INSERT INTO operacion.guias (serial, origen, f_emi, retorno, llave_version, clave_arrastre)
        VALUES ('E1', 'erp', '2025-12-05', 'j', :v, :c)"""),
                     {"v": LLAVES.version, "c": cifrado_s6.clave_arrastre(LLAVES, *BASE.llave)})
    async def leer():
        return (await a.historia(db, [BASE], modo="meses", historico="2601", f_emi=date(2026, 1, 20), llaves=LLAVES))[BASE.llave]
    viejo, reciente = await leer()
    assert (viejo.dirdes1, viejo.dir_ori, viejo.cod_mot) == ("CR 1 2 3", "", "1") and reciente.retorno == "j"
    await db.execute(text("UPDATE operacion.guias SET clave_arrastre = NULL WHERE serial = 'E1'"))
    with pytest.raises(a.SinClaves):  # no se calcula con la historia a medias
        await leer()


@solo_pruebas
async def test_reglas_que_faltan(db):
    reglas, faltan = await a.cargar_reglas(db, [BASE], corregir=False)
    assert reglas.rutas is None and [f.split(":")[0] for f in faltan] == ["dir_esp", "def_sect", "tab_est", "bas_eje"]


async def _tablas_de_reglas(s) -> None:
    resto = "_recno serial, _borrado boolean NOT NULL DEFAULT false"
    for sql in (f"CREATE TABLE legacy.tab_est (est_his text, tipo text, clase text, codigo1 text, {resto})",
                "INSERT INTO legacy.tab_est VALUES ('12D 3l75=01D 3l75=', '*DEV_3', 'DEV', 'repl a.cod_Sec with wtipo next 1')",
                f"CREATE TABLE legacy.def_sect (cod_sec text, arrastre boolean, {resto})",
                "INSERT INTO legacy.def_sect VALUES ('A 5, 8', true), ('A 5, 8', false), ('A 6, 6', false)",
                f"CREATE TABLE legacy.dir_esp (dirdes1 text, cod_sec text, {resto})",
                "INSERT INTO legacy.dir_esp VALUES ('CR 100 100 100', '_VIP')",
                f"CREATE TABLE legacy.bas_eje (ciudad1 text, cod_sec text, eje text, ruta text, {resto})",
                "INSERT INTO legacy.bas_eje VALUES ('BOGOTA', 'A 5, 8', 'CL 10 20 30', '12')"):
        await s.execute(text(sql.replace(":", "\\:")))


@solo_pruebas
async def test_comparador(db, tmp_path, capsys):
    await _tablas_de_reglas(db)
    ingreso = await db.scalar(text("""
        INSERT INTO operacion.ingreso_ordenes (destino, historico, prueba, entidad, servicio, cod_ser, comentario,
               llego_en, f_radica, f_vence, guias, orden, nro_guia)
        VALUES ('bcs', '8853', false, 'BANCO X', 'S', '1', '', now(), current_date, current_date, 4, 900777, 0)
        RETURNING id"""))
    await db.execute(text("""
        INSERT INTO operacion.ingreso_guias (ingreso_id, secuencia, nombre_c, direccion_c, llave_version, ciudad,
               departamento, cod_sec, peso, valor)
        SELECT :i, n, '', '', 'x', 'BOGOTA', 'BOGOTA', 'A 5, 8', 1, 1 FROM generate_series(1, 4) n"""), {"i": ingreso})
    hoy = date(2026, 12, 21)
    numero = a_dir_num()
    comun = {"orden": "900777", "dir_num": numero, "ruta": "12"}
    # 1: igual. 2: devuelta en los períodos fijos. 3: devuelta solo en 2026. 4: aliada
    await poner(db, "guia8853", 101, hoy, **comun, secuencia="1", serial="S1", identdes="1")
    await poner(db, "guia8853", 102, hoy, **{**comun, "dir_num": numero}, secuencia="2", serial="S2", identdes="2",
                est_his="09D 1l75=01D 1l75=", cod_sec="*DEV_ 1")
    await poner(db, "guia8853", 103, hoy, **comun, secuencia="3", serial="S3", identdes="3")
    await poner(db, "guia8853", 104, hoy, **comun, secuencia="4", serial="S4", identdes="4", courrier="LECTA")
    n = 0
    for quien, meses in (("2", ((2025, 9), (2026, 1))), ("3", ((2026, 10), (2026, 11))), ("4", ((2025, 9), (2026, 1)))):
        for anio, mes in meses:
            n += 1
            await poner(db, "guia8853", n, date(anio, mes, 1), "D 1l75", identdes=quien)
    await db.execute(text("UPDATE legacy.guia8853 SET est_his = '09D 1l75=01D 1l75=' WHERE _recno = 104"))

    await a_guias(db)
    r = await comparar_arrastre.comparar(db, 900777, LLAVES)
    assert r.guias == 4 and r.faltan == [] and r.campos == comparar_arrastre.CAMPOS
    assert {c: r.distintas(c) for c in r.campos} == {c: [] for c in r.campos}
    assert [g.cod_sec for g in r.sco] == ["A 5, 8", "*DEV_ 1", "A 5, 8", "A 5, 8"]
    assert [g.cod_sec for g in r.meses] == ["A 5, 8", "*DEV_ 1", "*DEV_ 1", "A 5, 8"] and r.cambian() == [2]

    comparar_arrastre.mostrar(900777, r, 5)
    salida = capsys.readouterr().out
    assert "pasan a devolución: 1" in salida
    assert BASE.nombred not in salida and "CL 10" not in salida and "CLL 10" not in salida
    assert comparar_arrastre.excel(r, str(tmp_path / "x.xlsx")) == 1
    await comparar_arrastre.estructura(db)
    assert "*DEV_3" in capsys.readouterr().out
    with pytest.raises(comparar_arrastre.NoSePuede):
        await comparar_arrastre.comparar(db, 900778, LLAVES)


def test_por_que_difiere_la_historia():
    p = comparar_arrastre.por_que
    assert p("01D 1l75=", " " * 18) == "solo el SCO tiene historia"
    assert p("", "01D 1l75=") == "solo el ERP tiene historia"
    assert p("01D 1l75=", "11D 1l75=01D 1l75=") == p("11D 1l75=01D 1l75=", "11D 1l75=02D 1l75=") == "otros meses"
    assert p("01D 1l75=", " " * 9 + "01D 1l75#") == "misma historia, otra dirección"
    assert p("01D 1l75=", " " * 9 + "01E50l75=") == "mismos meses, otro estado"


def a_dir_num() -> str:
    from app.services.ingreso_arrastre import dir_num
    return dir_num(BASE.dir_ori, "BOGOTA")


@solo_pruebas
async def test_tab_est_como_llega_del_replicador(db):
    await _tablas_de_reglas(db)
    await db.execute(text("""INSERT INTO legacy.tab_est (est_his, tipo, codigo1) VALUES
        ('11D 2i97=12D 2i97=', NULL, NULL),
        ('12D 2i97=01D 2i97=', '*DEV_ 2', 'repl a.cod_Sec with wtipo next 1'),
        ('01D 2D39=', NULL, 'repl a.cod_Sec with wtipo next 1')"""))
    reglas, faltan = await a.cargar_reglas(db, [BASE], corregir=False)
    assert faltan == []
    assert reglas.por_historia == {"D 3l75=D 3l75=": ("repl a.cod_Sec with wtipo next 1", "*DEV_3"),
                                   "D 2i97=D 2i97=": ("", "")}  # misma llave en otros meses: vale la primera
    # Otros meses que los de tab_est
    assert correr(ant(9, "D 3l75"), ant(11, "D 3l75"), reglas=reglas).cod_sec == "*DEV_3"
    # Con una sola guía no se sabe cuál es: si algún día trae tipo, se avisa
    await db.execute(text("UPDATE legacy.tab_est SET tipo = '*DEV_ 2' WHERE est_his = '01D 2D39='"))
    _, faltan = await a.cargar_reglas(db, [BASE], corregir=False)
    assert len(faltan) == 1 and faltan[0].startswith("tab_est: 1 ")
