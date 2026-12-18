"""Nombre, teléfono y dirección de una lista de guías, desde la "Consulta de la Carta central
de porte" de iMile. SOLO CONSULTA.

Para las bases de despacho que solo traen el serial ("DESPACHO SERVILLA 1712.xlsx": columnas
de escaneo con "Waybill No.", sin destinatario). A mano se pegan las guías en
#/DSOperation/DSWaybillManagementNew/CentralWaybillQuery y se exporta el informe; por dentro,
la página hace POST /saastms/v1/biz/waybillInfo/searchWaybill con {"waybillNos": [...]} y
recibe las mismas filas en JSON. Visto en iMile real (2026-12-18, 137 guías en una sola
consulta, sin filtro de fechas): consigneeContact, consigneePhone y consigneeAddress son
idénticos a "El nombre del destinatario", "Teléfono entrante" y "Dirección detallada del
destinatario" del Excel exportado, en las 137.

Como la consulta de seguimiento (imile_tracking.py), con solo el token iMile responde
"Unauthorized data access": hay que mandar los encabezados de la página (resource-code,
front-sec, hubcode...). front-sec y hubcode se copian de los pedidos que hace la propia
página al abrirse.
"""
import asyncio
import json
import logging
from collections.abc import Callable

from app.services.imile_sesion import ImileSesion, imile_sesion
from app.services.imile_tula import ImileConsultaError, encabezados_api
from app.services.paquetes_despacho_service import PaqueteEntrada

logger = logging.getLogger(__name__)

RUTA_PAGINA = "/DSOperation/DSWaybillManagementNew/CentralWaybillQuery"
RECURSO_PAGINA = "CentralWaybillQuery"
RUTA_API = "/saastms/v1/biz/waybillInfo/searchWaybill"
_ENCABEZADOS_PAGINA = ("front-sec", "hubcode", "lang", "sys-name", "sys-portal")

# Guías por consulta (iMile devolvió 137 de una vez con showCount 200)
_TAM_LOTE = 200
_MAX_PAGINAS = 20  # por lote; tope de seguridad
_ESPERA_MS = 60_000
_NAV_MS = 30_000
_ESPERA_ENCABEZADOS_MS = 10_000
# Esperas (s) antes de reintentar si iMile dice que está ocupado
_ESPERAS_OCUPADO_S = (5.0, 15.0, 30.0)


class ImileConsultaCentralError(ImileConsultaError):
    pass


def _es_ocupado(mensaje: str) -> bool:
    return "busy" in mensaje.lower()


def _es_token_vencido(mensaje: str) -> bool:
    return "access token" in mensaje.lower()


def leer_fila(fila: dict) -> PaqueteEntrada:
    return PaqueteEntrada(
        serial=str(fila.get("waybillNo") or "").strip(),
        nombre=fila.get("consigneeContact"),
        telefono=fila.get("consigneePhone"),
        direccion=fila.get("consigneeAddress"),
    )


class ImileConsultaCentral:
    def __init__(
        self,
        sesion: ImileSesion = imile_sesion,
        tam_lote: int = _TAM_LOTE,
        esperas_ocupado_s: tuple[float, ...] = _ESPERAS_OCUPADO_S,
        espera_encabezados_ms: int = _ESPERA_ENCABEZADOS_MS,
    ):
        self._sesion = sesion
        self._tam_lote = tam_lote
        self._esperas_ocupado_s = esperas_ocupado_s
        self._espera_encabezados_ms = espera_encabezados_ms

    async def consultar(
        self, seriales: list[str], avance: Callable[[int], None] | None = None
    ) -> list[PaqueteEntrada]:
        """Datos del destinatario de cada guía que iMile conoce (las que no conoce no salen).
        `avance(n)`: cuántas guías van consultadas. Lanza ImileConsultaCentralError."""
        pendientes = list(dict.fromkeys(s.strip() for s in seriales if s and s.strip()))
        encontrados: dict[str, PaqueteEntrada] = {}
        reconectado = False
        ocupado = 0
        i = 0
        while i < len(pendientes):
            lote = pendientes[i:i + self._tam_lote]
            try:
                async with self._sesion.usar() as page:
                    headers = await self._encabezados(page)
                    for fila in await self._lote(page, headers, lote):
                        p = leer_fila(fila)
                        if p.serial:
                            encontrados[p.serial] = p
            except ImileConsultaCentralError as exc:
                mensaje = str(exc)
                if _es_token_vencido(mensaje) and not reconectado:
                    reconectado = True
                    logger.warning("Consulta central iMile: token vencido, se vuelve a entrar")
                    await self._sesion.conectar(forzar=True)
                    continue
                if _es_ocupado(mensaje) and ocupado < len(self._esperas_ocupado_s):
                    await asyncio.sleep(self._esperas_ocupado_s[ocupado])
                    ocupado += 1
                    continue
                raise
            i += len(lote)
            if avance:
                avance(i)
        return list(encontrados.values())

    async def _lote(self, page, headers: dict, lote: list[str]) -> list[dict]:
        filas: list[dict] = []
        for pagina in range(1, _MAX_PAGINAS + 1):
            cuerpo = {
                "currentPage": pagina, "showCount": self._tam_lote, "waybillNos": lote,
                "referenceNos": [], "labelOrderCodes": [], "mainWaybillNos": [], "platformNos": [],
            }
            r = await page.request.post(
                f"{self._sesion.base_url}{RUTA_API}",
                headers=headers, data=json.dumps(cuerpo), timeout=_ESPERA_MS,
            )
            try:
                body = await r.json()
            except ValueError as exc:
                raise ImileConsultaCentralError(f"iMile respondió HTTP {r.status} sin JSON") from exc
            if body.get("status") != "success":
                raise ImileConsultaCentralError(body.get("message") or f"iMile respondió HTTP {r.status}")
            ro = body.get("resultObject") or {}
            filas.extend(ro.get("results") or [])
            total_paginas = (ro.get("pagination") or {}).get("totalPage") or 1
            if pagina >= total_paginas:
                break
        return filas

    async def _encabezados(self, page) -> dict[str, str]:
        """Encabezados como los que manda la página de la consulta central. front-sec y
        hubcode se copian del primer pedido que hace la página al abrirse."""
        vistos: dict[str, str] = {}

        def copiar(request) -> None:
            h = request.headers
            if not vistos and "front-sec" in h:
                vistos.update({k: h[k] for k in _ENCABEZADOS_PAGINA if k in h})

        url_pagina = f"{self._sesion.base_url}/#{RUTA_PAGINA}"
        page.on("request", copiar)
        try:
            await page.goto(url_pagina, timeout=_NAV_MS)
            if not await self._esperar(lambda: bool(vistos)):
                # Cambiar solo el #... puede no disparar pedidos: se recarga la página
                await page.reload(timeout=_NAV_MS)
                await self._esperar(lambda: bool(vistos))
        finally:
            page.remove_listener("request", copiar)
        if not vistos:
            logger.warning("Consulta central iMile: la página no hizo pedidos con front-sec")

        headers = await encabezados_api(page)
        headers.update({"lang": "es_MX", "sys-name": "DS", "sys-portal": "DS"})
        headers.update(vistos)
        headers.update({
            "accept": "application/json, text/plain, */*",
            "resource-code": RECURSO_PAGINA,
            "path": RUTA_PAGINA,
            "x-page-path": url_pagina,
            "timezone": "-5",
        })
        return headers

    async def _esperar(self, listo) -> bool:
        fin = asyncio.get_running_loop().time() + self._espera_encabezados_ms / 1000
        while not listo():
            if asyncio.get_running_loop().time() >= fin:
                return False
            await asyncio.sleep(0.1)
        return True


imile_consulta_central = ImileConsultaCentral()
