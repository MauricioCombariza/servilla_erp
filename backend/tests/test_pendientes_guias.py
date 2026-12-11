"""Paso 7 de la Ola 1, consumidor 2: /pendientes-entrega lee operacion.guias, con el mensajero de
/planillas primero, luego el del legado y al final el traído de histo, y registra en audit.accesos
lo que se entrega con nombre y dirección (S4)."""
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from itertools import count

import pytest
from openpyxl import load_workbook
from sqlalchemy import delete

from app.config import settings
from app.database import AsyncSessionLocal
from app.models.gestiones import SerialGestion
from app.models.personal import Personal
from app.services import cifrado_s6
from tests.test_etl_guias import LLAVES, _sql, limpio  # noqa: F401

pytestmark = pytest.mark.skipif(settings.environment != "test", reason="borra tablas: solo en bases de prueba")

URL = "/api/pendientes-entrega"
PERSONAS = {"9981": "courier_externo", "9982": "mensajero", "0000": "mensajero"}
_recno = count(1)
# Lo que debe salirle al courier 9981
COURIER = {"C-PEND", "C-NULO", "C-MAYUS", "C-120", "C-PLAN", "C-PLAN-DEV", "C-HISTO", "C-LEG-GANA", "C-NA"}


def _hace(dias: int) -> date:
    return date.today() - timedelta(days=dias)


async def guia(serial: str, cod_men: str, hace: int, *, orden: str = "123000", retorno: str | None = "",
               ret_esc: str | None = "i", nombre: str = "NOMBRE PRUEBA", direccion: str = "CL 1 # 2-3"):
    """Una guía como la deja el ETL: nombre y dirección solo cifrados."""
    await _sql("""
        INSERT INTO operacion.guias (serial, tabla_legacy, recno_legacy, hash_legacy, orden, cod_men, f_emi,
                                     retorno, ret_esc, ciudad1, planilla, nombred_c, dirdes1_c, llave_version)
        VALUES (:serial, 'guia9901', :recno, 0, :orden, :cod_men, :f_emi, :retorno, :ret_esc, 'BOGOTA', 'PL1',
                pgp_sym_encrypt(:nombre, :llave), pgp_sym_encrypt(:direccion, :llave), :version)
    """, serial=serial, recno=next(_recno), orden=orden, cod_men=cod_men, f_emi=_hace(hace), retorno=retorno,
               ret_esc=ret_esc, nombre=nombre, direccion=direccion, llave=LLAVES.cifrado, version=LLAVES.version)


async def planilla(serial: str, cod_men: str, tipo_gestion: str = "Entrega"):
    """La guía escaneada en /planillas con ese mensajero (seriales_gestion)."""
    async with AsyncSessionLocal() as db:
        ahora = datetime.now(timezone.utc)
        db.add(SerialGestion(serial=serial, f_esc=date.today(), planilla="PG-TEST", cod_men=cod_men,
                             tipo_gestion=tipo_gestion, fecha_creacion=ahora, fecha_modificacion=ahora))
        await db.commit()


async def copia_histo(serial: str, cod_men: str):
    await _sql("INSERT INTO operacion.guias_mensajero (serial, cod_men) VALUES (:s, :c)", s=serial, c=cod_men)


async def _limpiar_erp():
    async with AsyncSessionLocal() as db:
        await db.execute(delete(SerialGestion).where(SerialGestion.planilla == "PG-TEST"))
        await db.execute(delete(Personal).where(Personal.codigo.in_(list(PERSONAS))))
        await db.commit()
    await _sql("DELETE FROM audit.accesos WHERE recurso = 'pendientes_entrega'")
    await _sql("TRUNCATE operacion.guias_mensajero")


@pytest.fixture(scope="module")
async def headers(client):
    r = await client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(autouse=True)
async def preparar(limpio, monkeypatch):  # noqa: F811
    await _limpiar_erp()
    async with AsyncSessionLocal() as db:
        for i, (cod, tipo) in enumerate(PERSONAS.items()):
            db.add(Personal(codigo=cod, nombre_completo=f"Guias {tipo}", identificacion=f"TEST-PG-{i}",
                            tipo_personal=tipo, activo=True))
        await db.commit()

    await guia("C-PEND", "9981", 10, nombre="ANA GÓMEZ", direccion="CL 63 # 27-12")
    await guia("C-NULO", "9981", 10, retorno=None)            # retorno NULL también es pendiente
    await guia("C-MAYUS", "09981 ", 10, ret_esc=" P ")        # ceros, espacios y mayúsculas como en MySQL
    await guia("C-DEV-LEG", "9981", 10, retorno="D")          # devuelta en el legado
    await guia("C-ENT-LEG", "9981", 10, ret_esc="e")          # entregada en el legado
    await guia("C-FALTA", "9981", 10, retorno="F")            # faltante: aún no nos llega, no se le manda al courier
    await guia("C-OTRO-LOTE", "9981", 10, orden="999")
    await guia("C-ORDEN-TXT", "9981", 10, orden="IM20261203")  # no rompe el CAST
    await guia("C-200", "9981", 200)                          # fuera de los 180 días del courier
    await guia("C-120", "9981", 120)                          # dentro de los 180
    # De quién es: /planillas, luego el legado y al final la copia de histo
    await guia("C-PLAN", "", 10)
    await planilla("C-PLAN", "9981")                          # sin mensajero en el legado: lo da planillas
    await guia("C-PLAN-DEV", "", 10)
    await planilla("C-PLAN-DEV", "9981", "Devolucion")        # estar en planillas no cierra la guía
    await guia("C-A-MENS", "9981", 10)
    await planilla("C-A-MENS", "9982")                        # planillas lo pasó al mensajero: manda planillas
    await guia("C-HISTO", None, 10)
    await copia_histo("C-HISTO", "9981")                      # ni planillas ni legado: la copia de histo
    await guia("C-LEG-GANA", "9981", 10)
    await copia_histo("C-LEG-GANA", "9982")                   # el legado manda sobre la copia de histo
    await guia("C-NA", "NA", 10)
    await copia_histo("C-NA", "9981")                         # 'NA' en el legado no le gana a histo
    await guia("C-SIN-MEN", "", 10)                           # sin mensajero en ninguna fuente: no sale
    await guia("M-30", "9982", 30)
    await guia("M-90", "9982", 90)                            # fuera de los 60 días del mensajero
    await guia("S-0000", "", 10)
    await planilla("S-0000", "0000")                          # escaneada como sin asignar
    await guia("X-OTRO", "CE99", 10)                          # código no numérico: no rompe nada

    monkeypatch.setattr(cifrado_s6, "cargar", lambda *a: LLAVES)
    monkeypatch.setattr(settings, "pendientes_fuente", "guias")
    yield
    await _limpiar_erp()


async def _accesos() -> list[dict]:
    filas = await _sql("SELECT * FROM audit.accesos WHERE recurso = 'pendientes_entrega' ORDER BY id")
    return [dict(f._mapping) for f in filas]


def _mia(personas, cod):
    return next(p for p in personas if p["cod_men"] == cod)


def _valores(contenido: bytes) -> set:
    return {c.value for fila in load_workbook(BytesIO(contenido)).active.iter_rows() for c in fila}


async def test_resumen_con_las_reglas_de_histo_y_el_mensajero_de_planillas(client, headers):
    r = (await client.get(f"{URL}/resumen", params={"tipo": "courier_externo"}, headers=headers)).json()
    assert _mia(r["personas"], "9981")["pendientes"] == len(COURIER)

    r = (await client.get(f"{URL}/resumen", params={"tipo": "mensajero"}, headers=headers)).json()
    assert _mia(r["personas"], "9982")["pendientes"] == 2  # M-30 y C-A-MENS (planillas lo pasó a él)

    assert "0000" not in {p["cod_men"] for p in r["personas"]}  # sin asignar: no es una persona

    # los conteos no descifran nada, así que no se registran
    assert await _accesos() == []


async def test_resumen_mensual_recorta_cada_tipo(client, headers):
    r = (await client.get(f"{URL}/resumen-mensual", headers=headers)).json()
    mes_120 = _hace(120).strftime("%Y.%m")
    fila = next(m for m in r["meses"] if m["anomes"] == mes_120)
    assert fila["courier_externo"] >= 1 and fila["mensajero"] == 0


async def test_excel_descifra_y_registra(client, headers):
    r = await client.get(f"{URL}/9981/excel", params={"tipo": "courier_externo"}, headers=headers)
    assert r.status_code == 200
    valores = _valores(r.content)
    assert COURIER <= valores
    assert {"ANA GÓMEZ", "CL 63 # 27-12"} <= valores
    assert not valores & {"C-DEV-LEG", "C-ENT-LEG", "C-FALTA", "C-OTRO-LOTE", "C-200", "C-A-MENS", "C-SIN-MEN", "M-30"}
    assert all(not isinstance(v, bytes) for v in valores)

    [a] = await _accesos()
    assert (a["username"], a["canal"], a["resultados"]) == ("admin", "web", len(COURIER))
    assert a["detalle"]["modo"] == "excel_courier"
    assert a["detalle"]["termino"] == "courier_externo 9981"
    assert set(a["detalle"]["seriales"]) == COURIER


async def test_excel_mensual_registra_solo_ese_mes(client, headers):
    anomes = _hace(120).strftime("%Y.%m")
    r = await client.get(f"{URL}/excel-mensual", params={"anomes": anomes}, headers=headers)
    assert r.status_code == 200
    assert "C-120" in _valores(r.content)
    [a] = await _accesos()
    assert a["detalle"]["modo"] == "excel_mensual"
    # hace 10 y hace 120 días nunca caen en el mismo mes
    assert "C-120" in a["detalle"]["seriales"] and "C-PEND" not in a["detalle"]["seriales"]


async def test_sin_llaves_el_excel_no_sale_pero_el_resumen_si(client, headers, monkeypatch):
    def sin_llaves(*a):
        raise cifrado_s6.SinLlaves("no hay llaves")

    monkeypatch.setattr(cifrado_s6, "cargar", sin_llaves)
    r = await client.get(f"{URL}/9981/excel", params={"tipo": "courier_externo"}, headers=headers)
    assert r.status_code == 503
    r = await client.get(f"{URL}/resumen", params={"tipo": "courier_externo"}, headers=headers)
    assert r.status_code == 200
    assert await _accesos() == []


async def test_bandera_bases_web_lee_histo_tal_cual(client, headers, monkeypatch):
    import app.services.pendientes_entrega_service as svc

    async def histo_falso(codigos, dias_corte=60):
        return [{"serial": s, "orden": "123000", "cod_men": "9981", "f_emi": _hace(5).strftime("%Y.%m.%d"),
                 "planilla": "PL"} for s in ("H-1", "C-PLAN")]

    monkeypatch.setattr(svc, "fetch_pendientes_courier", histo_falso)
    monkeypatch.setattr(settings, "pendientes_fuente", "bases_web")
    r = (await client.get(f"{URL}/resumen", params={"tipo": "courier_externo"}, headers=headers)).json()
    assert _mia(r["personas"], "9981")["pendientes"] == 2  # histo tal cual: planillas no lo filtra
