"""Informe de tiempo de entrega iMile (/api/tiempo-entrega).

Verifica que:
  1. Tiempo real = horas seguidas entre la llegada a la estación y la entrega.
  2. Se descuentan 24 h por devolución (5 días si es reprogramación "Need after N days"),
     el tiempo ajustado no baja de 0, y cumple si queda en 48 h o menos.
  3. El rango filtra por el día de entrega en hora de Bogotá.
  4. Una guía sin tracking sale en el listado, pero no cuenta para el % ni los promedios.
  5. El Excel se descarga.
  6. Calidad de datos: alertas por guía; las de llegada posterior a la entrega no se miden.
  7. Línea base: mediana, percentil 90 y % que cumple sin descuento.
  8. Sin tracking y ≤ 2 días desde el escaneo en bodega (tula o, si no, f_esc a las 00:00):
     cumple 48 h, medida desde la bodega con 0 devoluciones. Con más de 2 días sigue sin tracking.
  9. Zona: la del despacho (paquetes_despacho) o, si no está, la de la tula; resumen por zona.
 10. ANS de 24 h (meta 90 %): mismos descuentos; sin tracking y > 24 h desde la bodega queda
     pendiente y no cuenta para el %.
"""
import json
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.database import AsyncSessionLocal
from app.services.tiempo_entrega_service import (
    _percentil,
    calcular,
    cumple_en_24h,
    detectar_alertas,
    necesita_tracking,
)

_BOG = timezone(timedelta(hours=-5))
_NOV = [{"hora": "2026-11-17T12:54:00-05:00", "motivo": "Uncontactable-No Answer/Switched off"}]
_REPROG = [{"hora": "2026-11-12T17:10:55-05:00", "motivo": "Need after 7 days"}]

# serial: (llegada a la estación, entrega, novedades)
_GUIAS = {
    # 2 h, sin devoluciones → cumple
    "TE-TEST-RAPIDA": (datetime(2026, 11, 18, 7, 6, tzinfo=_BOG), datetime(2026, 11, 18, 9, 6, tzinfo=_BOG), []),
    # 60 h con 1 devolución → 36 h ajustadas → cumple
    "TE-TEST-1DEV": (datetime(2026, 11, 16, 8, 0, tzinfo=_BOG), datetime(2026, 11, 18, 20, 0, tzinfo=_BOG), _NOV),
    # 50 h sin devoluciones → no cumple
    "TE-TEST-LENTA": (datetime(2026, 11, 16, 7, 0, tzinfo=_BOG), datetime(2026, 11, 18, 9, 0, tzinfo=_BOG), []),
    # Entregada, todavía sin tracking y con más de 2 días desde la bodega (f_esc del 15)
    "TE-TEST-SINTRK": (None, datetime(2026, 11, 18, 10, 0, tzinfo=_BOG), None),
    # Sin tracking, escaneada en tula 30 h antes de la entrega → cumple desde la bodega
    "TE-TEST-BODEGA": (None, datetime(2026, 11, 18, 16, 0, tzinfo=_BOG), None),
    # Sin tracking ni tula, f_esc del mismo día → 12 h desde las 00:00 → cumple
    "TE-TEST-FESC": (None, datetime(2026, 11, 19, 12, 0, tzinfo=_BOG), None),
    # Sin tracking, tula 60 h antes de la entrega (aunque f_esc sea del día): falta el tracking
    "TE-TEST-BODEGA60": (None, datetime(2026, 11, 19, 12, 0, tzinfo=_BOG), None),
    # Entregada el 19 a las 23:30 de Bogotá (ya es 20 en UTC): está dentro de un rango hasta el 19
    "TE-TEST-NOCHE": (datetime(2026, 11, 19, 20, 0, tzinfo=_BOG), datetime(2026, 11, 19, 23, 30, tzinfo=_BOG), []),
    # 146 h con 1 reprogramación → 146 − 120 = 26 h → cumple (con 24 h no cumpliría)
    "TE-TEST-REPROG": (datetime(2026, 11, 12, 8, 0, tzinfo=_BOG), datetime(2026, 11, 18, 10, 0, tzinfo=_BOG), _REPROG),
    # 9,7 h con 1 devolución → ajustado 0, no negativo
    "TE-TEST-MISMODIA": (datetime(2026, 11, 19, 6, 33, tzinfo=_BOG), datetime(2026, 11, 19, 16, 15, tzinfo=_BOG), _NOV),
    # Llegada a la estación DESPUÉS de la entrega: dato imposible → alerta y no se mide
    "TE-TEST-NEGATIVO": (datetime(2026, 11, 18, 12, 0, tzinfo=_BOG), datetime(2026, 11, 18, 10, 0, tzinfo=_BOG), []),
    # 200 h sin devoluciones → alerta de más de 7 días, pero sí se mide (no cumple)
    "TE-TEST-LARGA": (datetime(2026, 11, 10, 2, 0, tzinfo=_BOG), datetime(2026, 11, 18, 10, 0, tzinfo=_BOG), []),
    # Tracking sin hora de llegada, 40 h desde la bodega y 1 devolución: se mide desde la
    # bodega → 16 h ajustadas. Entregada el 25, fuera del rango de las demás pruebas
    "TE-TEST-SINLLEGADA": (None, datetime(2026, 11, 25, 16, 0, tzinfo=_BOG), _NOV),
    # Entregada fuera del rango
    "TE-TEST-FUERA": (datetime(2026, 11, 1, 8, 0, tzinfo=_BOG), datetime(2026, 11, 2, 8, 0, tzinfo=_BOG), []),
}
# f_esc distinto al del día por defecto (2026-11-18)
_F_ESC = {"TE-TEST-SINTRK": "2026-11-15", "TE-TEST-BODEGA": "2026-11-15", "TE-TEST-FESC": "2026-11-19",
          "TE-TEST-BODEGA60": "2026-11-19", "TE-TEST-SINLLEGADA": "2026-11-24"}
# Escaneo en bodega (tula_seriales.fecha_escaneo, zona)
_TULA = {"TE-TEST-BODEGA": (datetime(2026, 11, 17, 10, 0, tzinfo=_BOG), "TE-SUR"),
         "TE-TEST-BODEGA60": (datetime(2026, 11, 17, 0, 0, tzinfo=_BOG), "TE-SUR")}
# Zona del despacho sectorizado: gana a la de la tula (BODEGA60)
_DESPACHO = {"TE-TEST-RAPIDA": "TE-NORTE", "TE-TEST-1DEV": "TE-NORTE", "TE-TEST-LENTA": "TE-NORTE",
             "TE-TEST-BODEGA60": "TE-NORTE"}


def test_calcular():
    llegada = datetime(2026, 11, 16, 8, 0, tzinfo=_BOG)
    assert calcular(llegada, llegada + timedelta(hours=72), 1) == (72.0, 48.0, True)
    assert calcular(llegada, llegada + timedelta(hours=72.5), 1) == (72.5, 48.5, False)
    assert calcular(None, llegada, 0) == (None, None, None)
    # Reprogramación: 5 días en vez de 24 h; 2 devoluciones, 1 de ellas reprogramación
    assert calcular(llegada, llegada + timedelta(hours=170), 2, 1) == (170.0, 26.0, True)
    # Nunca negativo
    assert calcular(llegada, llegada + timedelta(hours=9.5), 1) == (9.5, 0.0, True)
    assert calcular(llegada, llegada, None) == (None, None, None)


def test_necesita_tracking():
    entrega = datetime(2026, 11, 18, 10, 0, tzinfo=_BOG)
    assert necesita_tracking(entrega - timedelta(hours=48), entrega) is False  # 48 h exactas cumplen
    assert necesita_tracking(entrega - timedelta(hours=48, minutes=1), entrega) is True
    assert necesita_tracking(None, entrega) is None


def test_cumple_en_24h():
    assert cumple_en_24h(24.0, False) is True  # 24 h exactas cumplen
    assert cumple_en_24h(24.0, True) is True
    assert cumple_en_24h(24.01, True) is False
    assert cumple_en_24h(24.01, False) is None  # falta el tracking: pendiente
    assert cumple_en_24h(None, True) is None


def test_detectar_alertas():
    assert detectar_alertas(None, None, None) == ("sin_tracking",)
    assert detectar_alertas(-2.0, 0.0, 0) == ("negativo",)
    assert detectar_alertas(200.0, 200.0, 0) == ("mas_7_dias",)
    # 7 días exactos no es alerta; una reprogramación descuenta antes de medir los 7 días
    assert detectar_alertas(168.0, 168.0, 0) == ()
    assert detectar_alertas(200.0, 80.0, 1, 1) == ()
    assert detectar_alertas(9.7, 0.0, 1) == ("ajuste_al_piso",)
    assert detectar_alertas(24.0, 0.0, 1) == ()  # exactamente igual al descuento: no hubo piso
    assert detectar_alertas(300.0, 276.0, 1) == ("mas_7_dias",)


def test_percentil():
    assert _percentil([], 0.5) is None
    assert _percentil([5.0], 0.9) == 5.0
    assert _percentil([1.0, 2.0, 3.0, 4.0], 0.5) == 2.5
    assert _percentil([float(i) for i in range(1, 11)], 0.9) == 9.1  # = PERCENTIL.INCLUIR


@pytest.fixture(scope="module")
async def auth_headers(client):
    import bcrypt
    pwd_hash = bcrypt.hashpw(b"te-test-pw", bcrypt.gensalt()).decode()
    async with AsyncSessionLocal() as db:
        await db.execute(text("DELETE FROM usuarios WHERE username = 'te_test_user'"))
        await db.execute(text("""
            INSERT INTO usuarios (username, password_hash, nombre_completo, rol, activo)
            VALUES ('te_test_user', :h, 'TE Test', 'administrador', TRUE)
        """), {"h": pwd_hash})
        await db.commit()
    r = await client.post("/api/auth/login", json={"username": "te_test_user", "password": "te-test-pw"})
    yield {"Authorization": f"Bearer {r.json()['access_token']}"}
    async with AsyncSessionLocal() as db:
        await db.execute(text("DELETE FROM usuarios WHERE username = 'te_test_user'"))
        await db.commit()


@pytest.fixture(scope="module")
async def guias():
    async def borrar(db):
        await db.execute(text("DELETE FROM seriales_gestion WHERE serial LIKE 'TE-TEST-%'"))
        await db.execute(text("DELETE FROM tulas WHERE codigo = 'TE-TEST-TULA'"))  # cascada a tula_seriales
        await db.execute(text("DELETE FROM paquetes_despacho WHERE serial LIKE 'TE-TEST-%'"))

    async with AsyncSessionLocal() as db:
        await borrar(db)
        for serial, (llegada, entrega, novedades) in _GUIAS.items():
            await db.execute(text("""
                INSERT INTO seriales_gestion
                    (serial, orden, planilla, f_esc, cod_men, tipo_gestion, tipo_envio, ambito,
                     estado, origen, fecha_llegada_ds, fecha_entrega, novedades_imile)
                VALUES (:s, 'IM20261118', 'IM20261118', :f, '0000', 'Entrega', 'paquete',
                        'bogota', 'pendiente', 'manual', :l, :e, CAST(:n AS JSONB))
            """), {"s": serial, "f": date.fromisoformat(_F_ESC.get(serial, "2026-11-18")),
                   "l": llegada, "e": entrega,
                   "n": None if novedades is None else json.dumps(novedades)})
        tula_id = (await db.execute(text("""
            INSERT INTO tulas (codigo, sin_etiqueta, estado, usuario, fecha)
            VALUES ('TE-TEST-TULA', FALSE, 'cerrada', 'te_test', '2026-11-17') RETURNING id
        """))).scalar()
        for serial, (escaneo, zona) in _TULA.items():
            await db.execute(text("""
                INSERT INTO tula_seriales (tula_id, serial, en_tabla, zona, fecha_escaneo)
                VALUES (:t, :s, TRUE, :z, :f)
            """), {"t": tula_id, "s": serial, "z": zona, "f": escaneo})
        for serial, zona in _DESPACHO.items():
            await db.execute(text(
                "INSERT INTO paquetes_despacho (serial, zona, f_emi) VALUES (:s, :z, '2026-11-17')"
            ), {"s": serial, "z": zona})
        await db.commit()
    yield
    async with AsyncSessionLocal() as db:
        await borrar(db)
        await db.commit()


async def test_informe_por_rango(client, auth_headers, guias):
    r = await client.get("/api/tiempo-entrega", params={"desde": "2026-11-18", "hasta": "2026-11-19"},
                         headers=auth_headers)
    assert r.status_code == 200, r.text
    data = r.json()
    por_guia = {g["serial"]: g for g in data["guias"] if g["serial"].startswith("TE-TEST-")}

    assert set(por_guia) == {"TE-TEST-RAPIDA", "TE-TEST-1DEV", "TE-TEST-LENTA", "TE-TEST-SINTRK", "TE-TEST-NOCHE",
                             "TE-TEST-REPROG", "TE-TEST-MISMODIA", "TE-TEST-NEGATIVO", "TE-TEST-LARGA",
                             "TE-TEST-BODEGA", "TE-TEST-FESC", "TE-TEST-BODEGA60"}

    # ≤ 2 días desde la bodega, sin tracking: cumple con 0 devoluciones (la tula gana a f_esc)
    bod = por_guia["TE-TEST-BODEGA"]
    assert (bod["fuente_inicio"], bod["devoluciones"], bod["horas_reales"], bod["cumple"], bod["alertas"]) \
        == ("bodega", 0, 30.0, True, [])
    fesc = por_guia["TE-TEST-FESC"]
    assert (fesc["fuente_inicio"], fesc["horas_reales"], fesc["cumple"]) == ("bodega", 12.0, True)
    b60 = por_guia["TE-TEST-BODEGA60"]
    assert (b60["fuente_inicio"], b60["cumple"], b60["alertas"]) == (None, None, ["sin_tracking"])
    assert por_guia["TE-TEST-1DEV"]["fuente_inicio"] == "tracking"

    # ANS de 24 h: > 24 h sin tracking queda pendiente, aunque cumpla 48 h
    assert (data["ans_24_horas"], data["meta_24_porcentaje"]) == (24, 90)
    assert {s.removeprefix("TE-TEST-"): g["cumple_24h"] for s, g in por_guia.items()
            if s != "TE-TEST-NEGATIVO"} == {
        "RAPIDA": True, "FESC": True, "NOCHE": True, "MISMODIA": True,
        "1DEV": False, "LENTA": False, "REPROG": False, "LARGA": False,
        "BODEGA": None, "BODEGA60": None, "SINTRK": None}

    # Zona: despacho primero, si no la de la tula, si no ninguna
    assert por_guia["TE-TEST-RAPIDA"]["zona"] == "TE-NORTE"
    assert por_guia["TE-TEST-BODEGA60"]["zona"] == "TE-NORTE"
    assert por_guia["TE-TEST-BODEGA"]["zona"] == "TE-SUR"
    assert por_guia["TE-TEST-NOCHE"]["zona"] is None

    dev = por_guia["TE-TEST-1DEV"]
    assert (dev["devoluciones"], dev["horas_reales"], dev["horas_ajustadas"], dev["cumple"]) == (1, 60.0, 36.0, True)
    assert por_guia["TE-TEST-RAPIDA"]["horas_reales"] == 2.0
    assert por_guia["TE-TEST-LENTA"]["cumple"] is False
    rep = por_guia["TE-TEST-REPROG"]
    assert (rep["devoluciones"], rep["reprogramaciones"], rep["horas_reales"], rep["horas_ajustadas"], rep["cumple"]) \
        == (1, 1, 146.0, 26.0, True)
    assert por_guia["TE-TEST-1DEV"]["reprogramaciones"] == 0
    assert por_guia["TE-TEST-MISMODIA"]["horas_ajustadas"] == 0.0
    assert por_guia["TE-TEST-MISMODIA"]["alertas"] == ["ajuste_al_piso"]
    assert por_guia["TE-TEST-NEGATIVO"]["alertas"] == ["negativo"]
    assert por_guia["TE-TEST-LARGA"]["alertas"] == ["mas_7_dias"]
    assert por_guia["TE-TEST-LARGA"]["cumple"] is False
    assert por_guia["TE-TEST-RAPIDA"]["alertas"] == []
    assert por_guia["TE-TEST-SINTRK"]["alertas"] == ["sin_tracking"]
    sin = por_guia["TE-TEST-SINTRK"]
    assert (sin["devoluciones"], sin["fecha_inicial"], sin["cumple"]) == (None, None, None)

    # La base de pruebas puede tener otras guías: el resumen se revisa solo si están las de la prueba
    if len(data["guias"]) == len(por_guia):
        res = data["resumen"]
        # NEGATIVO tiene tracking pero no se mide; LARGA sí se mide
        # con_tracking incluye las 2 medidas desde la bodega (BODEGA y FESC)
        assert (res["total"], res["con_tracking"], res["sin_tracking"], res["medidas"], res["cumplen"]) \
            == (12, 10, 2, 9, 7)
        assert res["sin_revisar_tracking"] == 2
        assert res["porcentaje_cumple"] == 77.8
        assert res["con_devoluciones"] == 3
        assert res["porcentaje_con_devoluciones"] == 33.3
        # Reales medidas: 2 · 3,5 · 9,7 · 12 · 30 · 50 · 60 · 146 · 200
        assert (res["mediana_horas_reales"], res["p90_horas_reales"]) == (30.0, 156.8)
        # Ajustadas medidas: 0 · 2 · 3,5 · 12 · 26 · 30 · 36 · 50 · 200
        assert (res["mediana_horas_ajustadas"], res["p90_horas_ajustadas"]) == (26.0, 80.0)
        assert (res["cumplen_sin_descuento"], res["porcentaje_cumple_sin_descuento"]) == (5, 55.6)
        assert res["alertas"] == {"sin_tracking": 2, "negativo": 1, "mas_7_dias": 1, "ajuste_al_piso": 1}

        assert (res["medidas_24h"], res["cumplen_24h"], res["porcentaje_cumple_24h"], res["pendientes_24h"]) \
            == (8, 4, 50.0, 3)
        assert res["porcentaje_cumple_24h_sin_descuento"] == 50.0
        assert [(z["medidas_24h"], z["cumplen_24h"], z["porcentaje_cumple_24h"], z["pendientes_24h"])
                for z in data["por_zona"][:2]] == [(3, 1, 33.3, 1), (0, 0, None, 1)]

        # Por zona: de la peor a la mejor, "Sin zona" al final
        zonas = [(z["zona"], z["total"], z["medidas"], z["cumplen"], z["porcentaje_cumple"], z["sin_tracking"])
                 for z in data["por_zona"]]
        assert zonas[:2] == [("TE-NORTE", 4, 3, 2, 66.7, 1), ("TE-SUR", 1, 1, 1, 100.0, 0)]
        assert zonas[2][0] == "Sin zona" and zonas[2][1] == 7


async def test_tracking_sin_llegada_se_mide_desde_la_bodega(client, auth_headers, guias):
    r = await client.get("/api/tiempo-entrega", params={"desde": "2026-11-25", "hasta": "2026-11-25"},
                         headers=auth_headers)
    g = next(g for g in r.json()["guias"] if g["serial"] == "TE-TEST-SINLLEGADA")
    assert (g["fuente_inicio"], g["devoluciones"], g["horas_reales"], g["horas_ajustadas"]) == ("bodega", 1, 40.0, 16.0)
    assert (g["cumple"], g["cumple_24h"]) == (True, True)


async def test_rango_invertido(client, auth_headers):
    r = await client.get("/api/tiempo-entrega", params={"desde": "2026-11-19", "hasta": "2026-11-18"},
                         headers=auth_headers)
    assert r.status_code == 400


async def test_excel(client, auth_headers, guias):
    r = await client.get("/api/tiempo-entrega/excel", params={"desde": "2026-11-18", "hasta": "2026-11-19"},
                         headers=auth_headers)
    assert r.status_code == 200
    assert r.content[:2] == b"PK"  # xlsx = zip
    import io

    from openpyxl import load_workbook
    libro = load_workbook(io.BytesIO(r.content))
    assert libro.sheetnames == ["Detalle", "Resumen", "Por zona"]
    assert libro["Detalle"].cell(row=3, column=2).value == "Zona"  # fila 1 título, 3 encabezados
    encabezados = [c.value for c in libro["Detalle"][3]]
    col = encabezados.index("Cumple ANS 24 h")
    valores = {f[0].value: f[col].value for f in libro["Detalle"].iter_rows(min_row=4)}
    assert (valores["TE-TEST-RAPIDA"], valores["TE-TEST-LENTA"], valores["TE-TEST-BODEGA"]) \
        == ("Sí", "No", "Pendiente")


# ── Botón "Consultar tracking pendiente" ─────────────────────────────────────

async def test_boton_tracking(client, auth_headers, guias, monkeypatch):
    import asyncio

    from app.config import settings
    from app.services import imile_tracking as trk

    rango = {"desde": "2026-11-18", "hasta": "2026-11-19"}
    r = await client.get("/api/tiempo-entrega/tracking/pendientes", params=rango, headers=auth_headers)
    assert r.status_code == 200 and r.json()["pendientes"] >= 1

    monkeypatch.setattr(settings, "imile_tracking_activo", False)
    r = await client.post("/api/tiempo-entrega/tracking", params=rango, headers=auth_headers)
    assert r.status_code == 503

    monkeypatch.setattr(settings, "imile_tracking_activo", True)
    llamadas, soltar = [], asyncio.Event()

    async def falsa(limite, desde, hasta):
        llamadas.append((desde, hasta))
        async with trk._en_curso:
            trk.ultima_corrida = trk.ResumenTracking(desde=desde, hasta=hasta, en_curso=True, total=4)
            await soltar.wait()
            trk.ultima_corrida.en_curso = False
    monkeypatch.setattr(trk, "completar_tracking_pendiente", falsa)

    r = await client.post("/api/tiempo-entrega/tracking", params=rango, headers=auth_headers)
    assert r.status_code == 202, r.text
    assert r.json()["en_curso"] and r.json()["total"] == 4
    assert llamadas == [(date(2026, 11, 18), date(2026, 11, 19))]
    # mientras corre, otro clic no arranca otra
    assert (await client.post("/api/tiempo-entrega/tracking", params=rango,
                              headers=auth_headers)).status_code == 409
    assert (await client.get("/api/tiempo-entrega/tracking/estado", headers=auth_headers)).json()["en_curso"]
    soltar.set()
    from app.routers import tiempo_entrega as router_te
    await router_te._tarea
    assert not (await client.get("/api/tiempo-entrega/tracking/estado", headers=auth_headers)).json()["en_curso"]
