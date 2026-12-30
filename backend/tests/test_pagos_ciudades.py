"""Tests de integración: módulo Pagos Ciudades (prefacturas + CxP couriers externos)."""
import pytest
from datetime import date, timedelta


@pytest.fixture(scope="module")
async def auth_headers(client):
    import bcrypt
    from app.database import AsyncSessionLocal
    from sqlalchemy import text

    pwd_hash = bcrypt.hashpw(b"test-pc-pw", bcrypt.gensalt()).decode()

    async with AsyncSessionLocal() as db:
        await db.execute(text("DELETE FROM usuarios WHERE username = 'test_pc_user'"))
        await db.execute(
            text("""
                INSERT INTO usuarios (username, password_hash, nombre_completo, rol, activo)
                VALUES ('test_pc_user', :h, 'Test Pagos Ciudades', 'administrador', TRUE)
            """),
            {"h": pwd_hash},
        )
        await db.commit()

    r = await client.post(
        "/api/auth/login",
        json={"username": "test_pc_user", "password": "test-pc-pw"},
    )
    token = r.json()["access_token"]
    yield {"Authorization": f"Bearer {token}"}

    async with AsyncSessionLocal() as db:
        await db.execute(text("DELETE FROM usuarios WHERE username = 'test_pc_user'"))
        await db.commit()


@pytest.fixture(scope="module")
async def pc_data():
    """Courier externo con 2 planillas (una bogota+nacional mezclada), precio_mensajero ya seteado."""
    from app.database import AsyncSessionLocal
    from sqlalchemy import text

    PLANILLA_A = "TEST-PC-A"
    PLANILLA_B = "TEST-PC-B"
    COD = "PC01"

    async def _cleanup(db):
        await db.execute(
            text("DELETE FROM facturas_courier_cxp WHERE cod_mensajero = :c"), {"c": COD}
        )
        await db.execute(
            text("""
                DELETE FROM prefactura_planillas WHERE planilla IN (:a, :b)
            """),
            {"a": PLANILLA_A, "b": PLANILLA_B},
        )
        await db.execute(
            text("DELETE FROM prefacturas_courier WHERE cod_mensajero = :c"), {"c": COD}
        )
        await db.execute(
            text("DELETE FROM seriales_gestion WHERE planilla IN (:a, :b)"),
            {"a": PLANILLA_A, "b": PLANILLA_B},
        )
        await db.execute(text("DELETE FROM personal WHERE codigo = :c"), {"c": COD})
        await db.execute(text("DELETE FROM operacion.guias WHERE serial IN ('PC-A-1', 'PC-A-2')"))
        await db.commit()

    async with AsyncSessionLocal() as db:
        await _cleanup(db)

        r = await db.execute(
            text("""
                INSERT INTO personal (codigo, nombre_completo, identificacion,
                                      tipo_personal, precio_local, precio_nacional, activo)
                VALUES (:cod, 'Courier Ciudades Test', '888888TEST',
                        'courier_externo', 500, 800, TRUE)
                RETURNING id
            """),
            {"cod": COD},
        )
        courier_id = r.scalar_one()
        await db.commit()

        seriales = [
            ("PC-A-1", PLANILLA_A, "bogota", 500),
            ("PC-A-2", PLANILLA_A, "nacional", 800),
            ("PC-B-1", PLANILLA_B, "bogota", 500),
            ("PC-B-2", PLANILLA_B, "bogota", 500),
        ]
        for serial, planilla, ambito, precio in seriales:
            await db.execute(
                text("""
                    INSERT INTO seriales_gestion
                        (serial, planilla, f_esc, cod_men, mensajero_id,
                         tipo_gestion, tipo_envio, ambito, estado,
                         precio_mensajero, precio_cliente, origen)
                    VALUES
                        (:serial, :planilla, '2026-06-10', :cod, :mid,
                         'Entrega', 'sobre', :ambito, 'pendiente', :precio, 0, 'manual')
                """),
                {"serial": serial, "planilla": planilla, "cod": COD, "mid": courier_id,
                 "ambito": ambito, "precio": precio},
            )
        # En el legado: PC-A-1 sigue abierta, PC-A-2 ya se entregó; las de B no están (cuentan 0)
        for recno, (serial, ret_esc) in enumerate([("PC-A-1", "i"), ("PC-A-2", "e")], start=990001):
            await db.execute(
                text("""
                    INSERT INTO operacion.guias (serial, tabla_legacy, recno_legacy, hash_legacy, orden,
                                                 retorno, ret_esc)
                    VALUES (:serial, 'guia9901', :recno, 0, '123000', '', :ret_esc)
                """),
                {"serial": serial, "recno": recno, "ret_esc": ret_esc},
            )
        await db.commit()

    yield {"cod_mensajero": COD, "planilla_a": PLANILLA_A, "planilla_b": PLANILLA_B}

    async with AsyncSessionLocal() as db:
        await _cleanup(db)


@pytest.mark.asyncio
async def test_planillas_disponibles_calcula_local_nacional(client, auth_headers, pc_data):
    r = await client.get(
        "/api/pagos-ciudades/planillas",
        params={"cod_mensajero": pc_data["cod_mensajero"], "desde": "2026-06-01", "hasta": "2026-06-30"},
        headers=auth_headers,
    )
    assert r.status_code == 200
    rows = {row["planilla"]: row for row in r.json()}
    assert pc_data["planilla_a"] in rows
    assert pc_data["planilla_b"] in rows

    a = rows[pc_data["planilla_a"]]
    assert a["cantidad_local"] == 1
    assert a["cantidad_nacional"] == 1
    assert a["valor_total"] == 1300.0
    assert a["ya_incluida"] is False
    assert a["pendientes"] == 1  # PC-A-1 sigue abierta en el legado

    b = rows[pc_data["planilla_b"]]
    assert b["cantidad_local"] == 2
    assert b["cantidad_nacional"] == 0
    assert b["valor_total"] == 1000.0
    assert b["pendientes"] == 0


@pytest.mark.asyncio
async def test_crear_prefactura_y_marca_planillas_incluidas(client, auth_headers, pc_data):
    r = await client.post(
        "/api/pagos-ciudades/prefacturas",
        json={
            "cod_mensajero": pc_data["cod_mensajero"],
            "periodo_desde": "2026-06-01",
            "periodo_hasta": "2026-06-30",
            "planillas": [pc_data["planilla_a"]],
            "notas": "prefactura de prueba",
        },
        headers=auth_headers,
    )
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["estado"] == "borrador"
    assert data["cantidad_planillas"] == 1
    assert data["valor_total"] == 1300.0
    assert len(data["planillas"]) == 1
    pc_data["prefactura_id"] = data["id"]

    # Duplicado -> 409
    r2 = await client.post(
        "/api/pagos-ciudades/prefacturas",
        json={
            "cod_mensajero": pc_data["cod_mensajero"],
            "periodo_desde": "2026-06-01",
            "periodo_hasta": "2026-06-30",
            "planillas": [pc_data["planilla_a"]],
        },
        headers=auth_headers,
    )
    assert r2.status_code == 409

    # ya_incluida debe reflejarse
    r3 = await client.get(
        "/api/pagos-ciudades/planillas",
        params={"cod_mensajero": pc_data["cod_mensajero"], "desde": "2026-06-01", "hasta": "2026-06-30"},
        headers=auth_headers,
    )
    rows = {row["planilla"]: row for row in r3.json()}
    assert rows[pc_data["planilla_a"]]["ya_incluida"] is True
    assert rows[pc_data["planilla_b"]]["ya_incluida"] is False


@pytest.mark.asyncio
async def test_ajustar_monto_prefactura(client, auth_headers, pc_data):
    prefactura_id = pc_data["prefactura_id"]

    r = await client.put(
        f"/api/pagos-ciudades/prefacturas/{prefactura_id}/ajuste",
        json={"valor_ajustado": 1100.0, "notas_ajuste": "Descuento acordado con el proveedor"},
        headers=auth_headers,
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["valor_total"] == 1300.0  # el calculado no cambia
    assert data["valor_ajustado"] == 1100.0
    assert data["valor_a_pagar"] == 1100.0
    assert data["notas_ajuste"] == "Descuento acordado con el proveedor"

    # Se refleja en el listado
    r2 = await client.get("/api/pagos-ciudades/prefacturas", params={"cod_mensajero": pc_data["cod_mensajero"]}, headers=auth_headers)
    fila = next(p for p in r2.json() if p["id"] == prefactura_id)
    assert fila["valor_a_pagar"] == 1100.0

    # Revertir al monto calculado
    r3 = await client.put(
        f"/api/pagos-ciudades/prefacturas/{prefactura_id}/ajuste",
        json={"valor_ajustado": None, "notas_ajuste": None},
        headers=auth_headers,
    )
    assert r3.status_code == 200
    assert r3.json()["valor_ajustado"] is None
    assert r3.json()["valor_a_pagar"] == 1300.0


@pytest.mark.asyncio
async def test_flujo_aprobar_facturar_pagar(client, auth_headers, pc_data):
    prefactura_id = pc_data["prefactura_id"]

    # Eliminar en borrador está permitido, pero aquí seguimos el flujo de aprobación
    r = await client.post(f"/api/pagos-ciudades/prefacturas/{prefactura_id}/aprobar", headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["estado"] == "aprobada"

    # Aprobar de nuevo -> 400
    r_dup = await client.post(f"/api/pagos-ciudades/prefacturas/{prefactura_id}/aprobar", headers=auth_headers)
    assert r_dup.status_code == 400

    # Ya aprobada -> ya no se puede ajustar el monto
    r_ajuste = await client.put(
        f"/api/pagos-ciudades/prefacturas/{prefactura_id}/ajuste",
        json={"valor_ajustado": 999.0, "notas_ajuste": None},
        headers=auth_headers,
    )
    assert r_ajuste.status_code == 400

    vencida = (date.today() - timedelta(days=1)).isoformat()
    r2 = await client.post(
        f"/api/pagos-ciudades/prefacturas/{prefactura_id}/registrar-factura",
        json={
            "numero_factura": "FAC-PC-001",
            "fecha_vencimiento": vencida,
            "valor_total": 1300.0,
        },
        headers=auth_headers,
    )
    assert r2.status_code == 200, r2.text
    cxp = r2.json()
    assert cxp["estado"] == "pendiente"
    cxp_id = cxp["id"]

    r3 = await client.get(f"/api/pagos-ciudades/prefacturas", params={"estado": "facturada"}, headers=auth_headers)
    assert any(p["id"] == prefactura_id for p in r3.json())

    # GET /cxp debe marcarla vencida automáticamente (fecha_vencimiento en el pasado)
    r4 = await client.get("/api/pagos-ciudades/cxp", headers=auth_headers)
    assert r4.status_code == 200
    cxp_row = next(c for c in r4.json() if c["id"] == cxp_id)
    assert cxp_row["estado"] == "vencida"

    hoy = date.today().isoformat()
    r5 = await client.post(
        f"/api/pagos-ciudades/cxp/{cxp_id}/pagar",
        json={"fecha_pago": hoy},
        headers=auth_headers,
    )
    assert r5.status_code == 200
    assert r5.json()["estado"] == "pagada"
    assert r5.json()["fecha_pago"] == hoy

    # Pagar de nuevo -> 400
    r6 = await client.post(
        f"/api/pagos-ciudades/cxp/{cxp_id}/pagar",
        json={"fecha_pago": hoy},
        headers=auth_headers,
    )
    assert r6.status_code == 400


@pytest.mark.asyncio
async def test_crear_prefactura_con_ajuste_inicial(client, auth_headers, pc_data):
    r = await client.post(
        "/api/pagos-ciudades/prefacturas",
        json={
            "cod_mensajero": pc_data["cod_mensajero"],
            "periodo_desde": "2026-06-01",
            "periodo_hasta": "2026-06-30",
            "planillas": [pc_data["planilla_b"]],
            "valor_ajustado": 900.0,
            "notas_ajuste": "Ajuste definido al generar",
        },
        headers=auth_headers,
    )
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["valor_total"] == 1000.0
    assert data["valor_ajustado"] == 900.0
    assert data["valor_a_pagar"] == 900.0
    assert data["notas_ajuste"] == "Ajuste definido al generar"

    r2 = await client.delete(f"/api/pagos-ciudades/prefacturas/{data['id']}", headers=auth_headers)
    assert r2.status_code == 204


@pytest.mark.asyncio
async def test_eliminar_prefactura_no_borrador_falla(client, auth_headers, pc_data):
    # La prefactura del test anterior ya está "facturada"
    r = await client.delete(f"/api/pagos-ciudades/prefacturas/{pc_data['prefactura_id']}", headers=auth_headers)
    assert r.status_code == 400


@pytest.mark.asyncio
async def test_eliminar_prefactura_en_borrador_ok(client, auth_headers, pc_data):
    r = await client.post(
        "/api/pagos-ciudades/prefacturas",
        json={
            "cod_mensajero": pc_data["cod_mensajero"],
            "periodo_desde": "2026-06-01",
            "periodo_hasta": "2026-06-30",
            "planillas": [pc_data["planilla_b"]],
        },
        headers=auth_headers,
    )
    assert r.status_code == 201
    new_id = r.json()["id"]

    r2 = await client.delete(f"/api/pagos-ciudades/prefacturas/{new_id}", headers=auth_headers)
    assert r2.status_code == 204


# ── Courier con varias sucursales (mismo nombre, varios códigos) ──────────────

RANGO = {"desde": "2026-06-01", "hasta": "2026-06-30"}
PERIODO = {"periodo_desde": "2026-06-01", "periodo_hasta": "2026-06-30"}
BASE = "/api/pagos-ciudades"


@pytest.fixture
async def sucursales():
    """PC11 y PC12 son el mismo courier; PC13 es otro. TEST-PU-X tiene guías de PC11 y de PC12."""
    from app.database import AsyncSessionLocal
    from sqlalchemy import text

    async def _cleanup(db):
        await db.execute(text("DELETE FROM facturas_courier_cxp WHERE cod_mensajero LIKE 'PC1_'"))
        await db.execute(text("DELETE FROM prefacturas_courier WHERE cod_mensajero LIKE 'PC1_'"))
        await db.execute(text("DELETE FROM seriales_gestion WHERE planilla LIKE 'TEST-PU-%'"))
        await db.execute(text("DELETE FROM operacion.guias WHERE serial = 'PU-3'"))
        await db.execute(text("DELETE FROM personal WHERE codigo LIKE 'PC1_'"))
        await db.commit()

    async with AsyncSessionLocal() as db:
        await _cleanup(db)
        for cod, nombre in (("PC11", "Sucursales Test"), ("PC12", "sucursales test "), ("PC13", "Otro Courier Test")):
            await db.execute(
                text("""INSERT INTO personal (codigo, nombre_completo, identificacion, tipo_personal, activo)
                        VALUES (:c, :n, :i, 'courier_externo', TRUE)"""),
                {"c": cod, "n": nombre, "i": f"{cod}TEST"},
            )
        for serial, planilla, cod, ambito, precio in (
            ("PU-1", "TEST-PU-A", "PC11", "bogota", 500),
            ("PU-2", "TEST-PU-X", "PC11", "nacional", 800),
            ("PU-3", "TEST-PU-X", "PC12", "nacional", 900),
            ("PU-4", "TEST-PU-B", "PC12", "nacional", 900),
            ("PU-5", "TEST-PU-C", "PC13", "nacional", 700),
        ):
            await db.execute(
                text("""INSERT INTO seriales_gestion
                            (serial, planilla, f_esc, cod_men, mensajero_id, tipo_gestion, tipo_envio, ambito,
                             estado, precio_mensajero, precio_cliente, origen)
                        SELECT :s, :p, '2026-06-10', codigo, id, 'Entrega', 'sobre', :a, 'pendiente', :v, 0, 'manual'
                          FROM personal WHERE codigo = :c"""),
                {"s": serial, "p": planilla, "c": cod, "a": ambito, "v": precio},
            )
        await db.execute(text("""
            INSERT INTO operacion.guias (serial, tabla_legacy, recno_legacy, hash_legacy, orden, retorno, ret_esc)
            VALUES ('PU-3', 'guia9901', 990011, 0, '123000', '', 'i')"""))
        await db.commit()
    yield
    async with AsyncSessionLocal() as db:
        await _cleanup(db)


async def _crear(client, headers, cod, planillas, **extra):
    r = await client.post(f"{BASE}/prefacturas", headers=headers,
                          json={"cod_mensajero": cod, "planillas": planillas, **PERIODO, **extra})
    assert r.status_code == 201, r.text
    return r.json()


@pytest.mark.asyncio
async def test_planillas_por_sucursal_y_unificadas(client, auth_headers, sucursales):
    async def listar(**extra):
        r = await client.get(f"{BASE}/planillas", headers=auth_headers,
                             params={"cod_mensajero": "PC12", **RANGO, **extra})
        assert r.status_code == 200, r.text
        return {(p["planilla"], p["cod_mensajero"]): p for p in r.json()}

    assert set(await listar()) == {("TEST-PU-X", "PC12"), ("TEST-PU-B", "PC12")}

    filas = await listar(unificar=True)
    assert set(filas) == {("TEST-PU-A", "PC11"), ("TEST-PU-X", "PC11"), ("TEST-PU-X", "PC12"), ("TEST-PU-B", "PC12")}
    # La guía abierta es de PC12: no se le carga a la otra sucursal de la misma planilla
    assert filas[("TEST-PU-X", "PC12")]["pendientes"] == 1
    assert filas[("TEST-PU-X", "PC11")]["pendientes"] == 0


@pytest.mark.asyncio
async def test_prefactura_unificada_una_sola_factura(client, auth_headers, sucursales):
    pf = await _crear(client, auth_headers, "PC12", ["TEST-PU-A", "TEST-PU-X", "TEST-PU-B"], unificar=True)
    assert pf["cod_mensajero"] == "PC11"
    assert pf["codigos"] == ["PC11", "PC12"]
    assert pf["cantidad_planillas"] == 3  # TEST-PU-X tiene dos líneas pero es una planilla
    assert (pf["cantidad_local"], pf["cantidad_nacional"], pf["valor_total"]) == (1, 3, 3100.0)
    assert {(p["planilla"], p["cod_mensajero"], p["valor_total"]) for p in pf["planillas"]} == {
        ("TEST-PU-A", "PC11", 500.0), ("TEST-PU-X", "PC11", 800.0),
        ("TEST-PU-X", "PC12", 900.0), ("TEST-PU-B", "PC12", 900.0),
    }

    assert (await client.post(f"{BASE}/prefacturas/{pf['id']}/aprobar", headers=auth_headers)).status_code == 200
    r = await client.post(
        f"{BASE}/prefacturas/{pf['id']}/registrar-factura", headers=auth_headers,
        json={"numero_factura": "FAC-PU-1", "fecha_vencimiento": "2099-01-01", "valor_total": 3100.0},
    )
    assert r.status_code == 200, r.text
    assert r.json()["codigos"] == ["PC11", "PC12"]

    # Se encuentra buscando por cualquiera de sus sucursales
    for cod in ("PC11", "PC12"):
        for ruta in ("prefacturas", "cxp"):
            r = await client.get(f"{BASE}/{ruta}", params={"cod_mensajero": cod}, headers=auth_headers)
            assert len(r.json()) == 1, (cod, ruta)


@pytest.mark.asyncio
async def test_unificar_borradores(client, auth_headers, sucursales):
    a = await _crear(client, auth_headers, "PC12", ["TEST-PU-B"], notas="nota b", valor_ajustado=850.0,
                     notas_ajuste="descuento", periodo_desde="2026-05-01")
    b = await _crear(client, auth_headers, "PC11", ["TEST-PU-A", "TEST-PU-X"], notas="nota a")

    r = await client.post(f"{BASE}/prefacturas/unificar", json={"ids": [b["id"], a["id"]]}, headers=auth_headers)
    assert r.status_code == 200, r.text
    pf = r.json()
    assert pf["id"] == a["id"]
    assert pf["cod_mensajero"] == "PC11"
    assert pf["codigos"] == ["PC11", "PC12"]
    assert (pf["periodo_desde"], pf["periodo_hasta"]) == ("2026-05-01", "2026-06-30")
    assert (pf["cantidad_planillas"], pf["cantidad_local"], pf["cantidad_nacional"]) == (3, 1, 2)
    assert (pf["valor_local"], pf["valor_nacional"], pf["valor_total"]) == (500.0, 1700.0, 2200.0)
    assert pf["valor_a_pagar"] == 850.0 + 1300.0
    assert pf["notas"] == "nota b\nnota a"
    assert {(p["planilla"], p["cod_mensajero"]) for p in pf["planillas"]} == {
        ("TEST-PU-B", "PC12"), ("TEST-PU-A", "PC11"), ("TEST-PU-X", "PC11"),
    }

    r = await client.get(f"{BASE}/prefacturas", params={"cod_mensajero": "PC11"}, headers=auth_headers)
    assert [p["id"] for p in r.json()] == [a["id"]]


@pytest.mark.asyncio
async def test_unificar_rechaza_lo_que_no_corresponde(client, auth_headers, sucursales):
    a = await _crear(client, auth_headers, "PC11", ["TEST-PU-A"])
    b = await _crear(client, auth_headers, "PC12", ["TEST-PU-B"])
    otro = await _crear(client, auth_headers, "PC13", ["TEST-PU-C"])

    async def unificar(*ids):
        r = await client.post(f"{BASE}/prefacturas/unificar", json={"ids": list(ids)}, headers=auth_headers)
        return r.status_code

    assert await unificar(a["id"], a["id"]) == 400
    assert await unificar(a["id"], otro["id"]) == 400
    assert await unificar(a["id"], 999999999) == 404
    await client.post(f"{BASE}/prefacturas/{b['id']}/aprobar", headers=auth_headers)
    assert await unificar(a["id"], b["id"]) == 400
