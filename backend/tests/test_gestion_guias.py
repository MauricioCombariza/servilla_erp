"""gestion_guias.transformar_dashboard: port de updateDashboard.py (paridad y modo corregido)."""
from datetime import date

import pandas as pd

from app.services import gestion_guias, ordenes_service

HOY = pd.Timestamp("2026-12-10")


def _fila(**kw):
    base = {
        "serial": "1234567890", "orden": "125001", "no_entidad": "BANCO CAJA SOCIAL",
        "f_emi": date(2026, 12, 1), "f_esc": date(2026, 12, 2), "ciudad1": "BOGOTA",
        "cod_sec": "A01", "planilla": "400100", "lot_esc": "500200", "cod_men": "0123",
        "retorno": "l", "ret_esc": "i", "motivo": "", "courrier": None,
    }
    base.update(kw)
    return base


def _t(filas, courier_externo=frozenset(), corregir=False):
    df = pd.DataFrame(filas)
    out = gestion_guias.transformar_dashboard(df, set(courier_externo), corregir=corregir, hoy=HOY)
    return gestion_guias.a_csv(out)


def _tipo_gestion(csv: pd.DataFrame) -> list[str]:
    df = ordenes_service._preparar_columnas(csv, False)
    return list(ordenes_service._derivar_valores(df, False)["k_tipo_gestion"])


def test_columnas_y_texto_como_dashboard_csv():
    out = _t([_fila()])
    assert tuple(out.columns) == gestion_guias.COLUMNAS_SALIDA
    r = out.iloc[0]
    assert r["f_emi"] == "2026-12-01" and r["f_esc"] == "2026-12-02"
    assert r["cod_men"] == "123"  # entero, sin ceros a la izquierda, como el script
    assert r["estado"] == "0"


def test_planilla_courier_externo_usa_planilla_y_mensajero_lot_esc():
    out = _t([_fila(cod_men="0591"), _fila(serial="2", cod_men="0123")], courier_externo={591})
    assert list(out["planilla"]) == ["400100", "500200"]


def test_colum_ciudad_nacional_por_codigo():
    cods = ["300", "591", "730", "1000", "1500", "0123", "", "CE99"]
    out = _t([_fila(serial=str(i), cod_men=c) for i, c in enumerate(cods)])
    assert list(out["colum_ciudad"]) == ["nacional"] * 5 + ["local"] * 3
    assert list(out["cod_men"])[-2:] == ["0", "0"]  # vacío y no numérico → 0


def test_estado_entrega_y_devolucion():
    out = _t([
        _fila(serial="1", retorno="E"),
        _fila(serial="2", ret_esc="E"),
        _fila(serial="3", retorno="D", motivo="Traslado"),
        _fila(serial="4", ret_esc="D", motivo="Rehusado"),
    ])
    assert list(out["estado"]) == ["Entrega", "Entrega", "Traslado", "Rehusado"]
    assert _tipo_gestion(out) == ["Entrega", "Entrega", "Devolucion", "Devolucion"]


def test_paridad_reproduce_los_tres_errores():
    """En paridad, retorno 'o' y cod_sec *DEV_ quedan con estado '0' → Entrega (como hoy)."""
    out = _t([
        _fila(serial="1", retorno="o"),
        _fila(serial="2", cod_sec="*DEV_ 1"),
        _fila(serial="3", cod_sec="*DEV_1"),
    ])
    assert list(out["estado"]) == ["0", "0", "0"]
    assert _tipo_gestion(out) == ["Entrega", "Entrega", "Entrega"]


def test_corregir_aplica_dir_errada_y_mapeo_dev_con_o_sin_espacio():
    out = _t([
        _fila(serial="1", retorno="o"),
        _fila(serial="2", cod_sec="*DEV_ 1"),
        _fila(serial="3", cod_sec="*dev_48"),
        _fila(serial="4", cod_sec="*DEV_ 99"),  # código fuera del mapeo
        _fila(serial="5", retorno="0"),  # el cero ya no es dirección errada
    ], corregir=True)
    assert list(out["estado"]) == ["Dirección Errada", "Traslado", "No Cubrimiento", "0", "0"]
    assert _tipo_gestion(out) == ["Devolucion", "Devolucion", "Devolucion", "Entrega", "Entrega"]


def test_fechas_futuras_f_emi_hereda_la_anterior_f_esc_queda_vacia():
    out = _t([
        _fila(serial="1", f_emi=date(2026, 11, 30)),
        _fila(serial="2", f_emi=date(2201, 8, 12), f_esc=date(2201, 8, 12)),
        _fila(serial="3", f_emi=None, f_esc=None),
    ])
    assert list(out["f_emi"]) == ["2026-11-30", "2026-11-30", "2026-11-30"]
    assert out["f_esc"].isna().tolist() == [False, True, True]


def test_fechas_de_histo_con_puntos():
    out = _t([_fila(f_emi="2026.12.01", f_esc=". .")])
    assert out.iloc[0]["f_emi"] == "2026-12-01"
    assert pd.isna(out.iloc[0]["f_esc"])


def test_courrier_pasa_para_la_exclusion_lecta_prindel():
    out = _t([_fila(courrier="LECTA"), _fila(serial="2")])
    assert out.iloc[0]["courrier"] == "LECTA" and pd.isna(out.iloc[1]["courrier"])


# ── De punta a punta: operacion.guias → seriales_gestion (solo en bases de prueba) ──────────────
import pytest  # noqa: E402
from datetime import timedelta  # noqa: E402

from sqlalchemy import text  # noqa: E402

from app.config import settings  # noqa: E402
from app.database import AsyncSessionLocal  # noqa: E402

_NIT = "GG-PRUEBA-1"
_CLIENTE = "GUIAS PRUEBA SA"
_CE = "0591"


async def _sql_db(q: str, **p):
    async with AsyncSessionLocal() as db:
        r = await db.execute(text(q), p)
        await db.commit()
        return r


@pytest.fixture
async def guias_y_maestros():
    async def limpiar():
        await _sql_db("DELETE FROM seriales_gestion WHERE serial LIKE 'GG%'")
        await _sql_db("DELETE FROM ordenes WHERE cliente_id IN (SELECT id FROM clientes WHERE nit = :n)", n=_NIT)
        await _sql_db("DELETE FROM precios_cliente WHERE cliente_id IN (SELECT id FROM clientes WHERE nit = :n)", n=_NIT)
        await _sql_db("DELETE FROM clientes WHERE nit = :n", n=_NIT)
        await _sql_db("DELETE FROM personal WHERE codigo = :c", c=_CE)
        await _sql_db("TRUNCATE operacion.guias")

    await limpiar()
    cid = (await _sql_db(
        "INSERT INTO clientes (nombre_empresa, nit, ciudad, activo) VALUES (:n, :nit, 'Bogotá', TRUE) RETURNING id",
        n=_CLIENTE, nit=_NIT)).scalar_one()
    for ambito in ("bogota", "nacional"):
        await _sql_db("""
            INSERT INTO precios_cliente (cliente_id, tipo_servicio, ambito, precio_entrega, precio_devolucion,
                                         costo_mensajero_entrega, costo_mensajero_devolucion, vigencia_desde, activo)
            VALUES (:cid, 'sobre', :a, 4000, 2500, 900, 700, '2026-01-01', TRUE)""", cid=cid, a=ambito)
    await _sql_db("""
        INSERT INTO personal (codigo, nombre_completo, identificacion, tipo_personal, precio_local, precio_nacional, activo)
        VALUES (:c, 'Courier Externo GG', '0000GGTEST', 'courier_externo', 1200, 1800, TRUE)""", c=_CE)

    hoy = date.today()
    filas = [
        # serial, cod_men, retorno, ret_esc, cod_sec, f_emi, f_esc, courrier
        ("GG01", "0123", "l", "E", "A01", hoy - timedelta(days=5), hoy - timedelta(days=3), None),
        ("GG02", "0591", "l", "i", "A01", hoy - timedelta(days=5), hoy - timedelta(days=2), None),
        ("GG03", "0123", "D", "i", "A01", hoy - timedelta(days=5), hoy - timedelta(days=2), None),
        ("GG04", "0123", "o", "i", "*DEV_ 1", hoy - timedelta(days=5), hoy - timedelta(days=2), None),
        ("GG05", "0123", "l", "E", "A01", hoy - timedelta(days=5), hoy - timedelta(days=2), "LECTA"),
        ("GG06", "0123", "l", "E", "A01", hoy - timedelta(days=400), hoy - timedelta(days=300), None),
    ]
    for i, (s, cm, ret, esc, sec, fe, fs, cou) in enumerate(filas, 1):
        await _sql_db("""
            INSERT INTO operacion.guias (serial, tabla_legacy, recno_legacy, hash_legacy, orden, no_entidad,
                                         ciudad1, cod_sec, planilla, lot_esc, cod_men, retorno, ret_esc, motivo,
                                         f_emi, f_esc, datos_cliente)
            VALUES (:s, 'guia9901', :i, 0, '125001', :cli, 'BOGOTA', :sec, '400100', '500200', :cm, :ret, :esc,
                    :mot, :fe, :fs, CASE WHEN CAST(:cou AS text) IS NULL THEN NULL ELSE jsonb_build_object('courrier', CAST(:cou AS text)) END)
        """, s=s, i=i, cli=_CLIENTE, sec=sec, cm=cm, ret=ret, esc=esc,
             mot="Traslado" if ret == "D" else "", fe=fe, fs=fs, cou=cou)
    yield
    await limpiar()


@pytest.mark.skipif(settings.environment != "test", reason="borra tablas: solo en bases de prueba")
async def test_actualizar_desde_guias_llena_seriales_gestion(guias_y_maestros):
    async with AsyncSessionLocal() as db:
        r = await gestion_guias.actualizar_desde_guias(db, dias=60)
    assert r.seriales_nuevos == 4, r  # GG05 (LECTA) excluida y GG06 fuera de la ventana
    assert any("Lecta/Prindel" in e for e in r.errores)

    filas = {s: (p, cm, tg, amb) for s, p, cm, tg, amb in (await _sql_db(
        "SELECT serial, planilla, cod_men, tipo_gestion, ambito FROM seriales_gestion WHERE serial LIKE 'GG%'"
    )).all()}
    assert set(filas) == {"GG01", "GG02", "GG03", "GG04"}
    assert filas["GG01"] == ("500200", "0123", "Entrega", "bogota")     # mensajero → lot_esc
    assert filas["GG02"] == ("400100", "0591", "Entrega", "nacional")   # courier externo → planilla; 591 nacional
    assert filas["GG03"][2] == "Devolucion"
    assert filas["GG04"][2] == "Entrega"  # paridad con updateDashboard.py (error 1 y 2): hoy entra como Entrega


@pytest.mark.skipif(settings.environment != "test", reason="usa el cliente de pruebas")
async def test_endpoint_rechaza_si_la_fuente_es_csv(client):
    r = await client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    antes = settings.gestion_fuente
    settings.gestion_fuente = "csv"
    try:
        r = await client.post("/api/ordenes/actualizar-desde-guias", headers=h)
    finally:
        settings.gestion_fuente = antes
    assert r.status_code == 409


def test_corregir_devolucion_sin_texto_de_motivo_toma_el_asignado():
    """Devolución inicial (*DEV_ n) escaneada como devuelta con retorno i: cod_mot 97 y motivo
    vacío. El estado quedaba vacío en la consulta de órdenes (2026-12-14)."""
    filas = [
        _fila(serial="1", cod_sec="*DEV_ 2", retorno="i", ret_esc="D", motivo=""),
        _fila(serial="2", cod_sec="*DEV_21", retorno="i", ret_esc="D", motivo=None),
        _fila(serial="3", cod_sec="012A", retorno="D", ret_esc="i", motivo="  "),
        _fila(serial="4", cod_sec="*DEV_ 99", retorno="i", ret_esc="D", motivo=""),
        _fila(serial="5", cod_sec="*DEV_ 5", retorno="D", ret_esc="D", motivo="Direccion Incompleta"),
    ]
    for f, cod in zip(filas, ["97", "97", "05", "97", "5"]):
        f["cod_mot"] = cod
    out = _t(filas, corregir=True)
    assert list(out["estado"]) == [
        "Direccion Errad", "Inconsistente", "Dir Incompleta", "Devolución", "Direccion Incompleta"]
    # Sin corregir se deja como updateDashboard.py (paridad de la carga)
    assert _t(filas)["estado"].isna().tolist()[:2] == [True, True]


# ── Incremental: lo que cambió en operacion.guias pasa a la gestión durante el día ──────────────
from app.services.etl_guias import Resultado  # noqa: E402

_solo_test = pytest.mark.skipif(settings.environment != "test", reason="borra tablas: solo en bases de prueba")


async def _gestion() -> dict[str, tuple]:
    return {f[0]: tuple(f[1:]) for f in (await _sql_db(
        "SELECT serial, planilla, tipo_gestion, estado FROM seriales_gestion WHERE serial LIKE 'GG%'")).all()}


@pytest.fixture
def incremental(monkeypatch):
    monkeypatch.setattr(settings, "gestion_fuente", "guias")
    monkeypatch.setattr(settings, "gestion_incremental", True)
    monkeypatch.setattr(gestion_guias, "_marca", None)
    monkeypatch.setattr(gestion_guias, "_pendiente", True)


@_solo_test
async def test_incremental_pasa_lo_cambiado_sin_tocar_lo_protegido_ni_ordenes(guias_y_maestros, incremental):
    async with AsyncSessionLocal() as db:
        await gestion_guias.actualizar_desde_guias(db, dias=60)
    total = "SELECT cantidad_total, valor_total FROM ordenes WHERE numero_orden = '125001'"
    antes = (await _sql_db(total)).one()
    assert antes[0] == 4
    await gestion_guias.despues_del_etl(Resultado(completa=False))  # arranque: deja la marca puesta

    await _sql_db("UPDATE seriales_gestion SET estado = 'liquidado' WHERE serial = 'GG03'")
    await _sql_db("UPDATE seriales_gestion SET editado_manualmente = TRUE WHERE serial = 'GG04'")
    # Se escanean tres en la planilla 401620; el ETL deja `actualizado` nuevo
    await _sql_db("""UPDATE operacion.guias SET lot_esc = '401620', ret_esc = 'D', motivo = 'Traslado',
                            actualizado = clock_timestamp() WHERE serial IN ('GG01', 'GG03', 'GG04')""")
    await gestion_guias.despues_del_etl(Resultado(completa=False, escritas=3))

    g = await _gestion()
    assert g["GG01"] == ("401620", "Devolucion", "pendiente")
    assert g["GG03"] == ("500200", "Devolucion", "liquidado")
    assert g["GG04"][0] == "500200"
    assert (await _sql_db(total)).one() == antes  # un lote parcial no cambia los totales de la orden


@_solo_test
async def test_incremental_inserta_nuevas_y_deja_las_de_f_emi_invalida(guias_y_maestros, incremental):
    await _sql_db("UPDATE operacion.guias SET f_emi = NULL WHERE serial = 'GG01'")
    await _sql_db("UPDATE operacion.guias SET f_emi = '2201-08-12' WHERE serial = 'GG03'")
    await gestion_guias.despues_del_etl(Resultado(completa=False, escritas=6))
    assert set(await _gestion()) == {"GG02", "GG04"}


@_solo_test
async def test_incremental_si_falla_no_avanza_la_marca(guias_y_maestros, incremental, monkeypatch):
    bueno = ordenes_service._SERIAL_UPSERT
    monkeypatch.setattr(ordenes_service, "_SERIAL_UPSERT", text("INSERT INTO no_existe VALUES (:serial)"))
    with pytest.raises(RuntimeError):
        await gestion_guias.despues_del_etl(Resultado(completa=False, escritas=6))
    assert gestion_guias._marca is None and gestion_guias._pendiente
    monkeypatch.setattr(ordenes_service, "_SERIAL_UPSERT", bueno)
    await gestion_guias.despues_del_etl(Resultado(completa=False))  # sin cambios nuevos: reintenta
    assert len(await _gestion()) == 4 and not gestion_guias._pendiente


@_solo_test
@pytest.mark.parametrize("bandera,valor", [("gestion_fuente", "csv"), ("gestion_incremental", False)])
async def test_incremental_apagada_no_escribe(guias_y_maestros, incremental, monkeypatch, bandera, valor):
    monkeypatch.setattr(settings, bandera, valor)
    await gestion_guias.despues_del_etl(Resultado(completa=False, escritas=6))
    assert await _gestion() == {}


@_solo_test
async def test_planilla_sco_dice_que_falta_y_por_que(guias_y_maestros, client):
    r = await client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    async def sco(p):
        r = await client.get(f"/api/gestiones/planillas/{p}/sco", headers=h)
        assert r.status_code == 200, r.text
        return r.json()

    await _sql_db("UPDATE operacion.guias SET no_entidad = 'NADIE GG' WHERE serial = 'GG04'")
    d = await sco("500200")  # nada en la gestión todavía
    assert (d["guias"], d["entregas"], d["devoluciones"], d["pendientes"]) == (6, 3, 2, 1)
    assert (d["en_gestion"], d["en_espera"], d["courier_excluido"], d["sin_cliente"], d["fuera_de_fecha"]) \
        == (0, 3, 1, 1, 1)
    assert d["clientes_sin_mapear"] == ["NADIE GG"]

    async with AsyncSessionLocal() as db:
        await gestion_guias.actualizar_desde_guias(db, dias=60)
    d = await sco("500200")
    # GG02 es de courier externo: en el ERP queda con la planilla-lleva 400100
    assert (d["en_gestion"], d["otra_planilla"], d["en_espera"]) == (2, 1, 0)
    assert (await sco("400100"))["en_gestion"] == 1
    assert (await sco("999999"))["guias"] == 0
