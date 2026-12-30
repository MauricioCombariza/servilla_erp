"""Entregas y devoluciones desde el ERP: lo que en el SCO hacen a_ret_51.prg (pistola) y el verificador de
imágenes con plan_esc.prg (escáner).

La guía queda en las dos pistas, `retorno` y `ret_esc`, con el mismo código, motivo, fecha y lote. El SCO llena una
u otra según por dónde entró, y por eso cada consulta tiene que mirar las dos; la carga de gestión lee el texto de la
devolución solo de `motivo`.

El lote importa para pagar: /planillas agrupa a los mensajeros por `lot_esc`. Con la pistola, si no se escribe, es la
planilla en que salió la guía. Con el escáner es el número de la carpeta de imágenes.

Durante el piloto solo entran las guías del ERP. El commit es de quien llama. No lee datos personales.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.services import cajonera, escritura_guias
from app.services.ingreso_ordenes import ahora
from app.services.planilla_lleva import NoSePuede, validar_operador

DIAS_ATRAS = 25  # como a_ret_51; hacia adelante no, porque la carga de gestión descarta las fechas futuras
MAX_ARCHIVO = 3000
MAX_BYTES = 5 * 1024 * 1024
CERRADAS = {"E": "entregada", "D": "devuelta"}


class Motivo(BaseModel):
    clase: Literal["E", "D"]
    cod_mot: str
    motivo: str


class Datos(BaseModel):
    """Lo que se escoge una vez y vale para todo lo que se lea después."""
    clase: Literal["E", "D"]
    cod_mot: str = Field(max_length=2)
    fecha: date
    lote: str = Field("", max_length=6, pattern=r"^\d*$")
    cod_men: str = Field("", max_length=4)
    corregir: bool = False  # escribir encima de una que ya estaba entregada o devuelta

    @field_validator("lote")
    @classmethod
    def _sin_ceros(cls, v: str) -> str:
        return v.lstrip("0")


class Leida(BaseModel):
    grupo: int
    serial: str
    orden: str
    entidad: str
    estado: str  # entregada | devuelta
    motivo: str
    lote: str
    cod_men: str
    avisos: list[str]


class YaCerrada(NoSePuede):
    """Ya estaba entregada o devuelta: se puede corregir a propósito."""


class ResultadoArchivo(BaseModel):
    aplicado: bool
    grupo: int | None = None
    guias: int  # las que se registran
    sin_codigo: int  # imágenes en las que el escáner no leyó nada
    repetidas: int
    no_existen: list[str]
    del_sco: list[str]
    ya_cerradas: list[str]
    sin_mensajero: list[str]


class Movimiento(BaseModel):
    grupo: int
    creado_en: datetime
    usuario: str | None
    guias: int
    serial: str  # la primera; con la pistola es la única
    estado: str
    motivo: str
    lote: str
    deshecho: bool


async def motivos(c: AsyncConnection) -> list[Motivo]:
    return [Motivo(**f._mapping) for f in await c.execute(text("""
        SELECT clase, cod_mot, motivo FROM operacion.motivos_retorno WHERE activo
         ORDER BY clase DESC, cod_mot::int"""))]


def codigos(leido: str) -> list[str]:
    """Los seriales que puede ser un código, en orden. Los prefijos son los de a_ret_51."""
    s = leido.strip()
    posibles = cajonera.codigos(s)
    if s.startswith("9464"):
        posibles.append("1" + s[1:])
    if s.startswith("301") and len(s) == 9 and s.isdigit():  # sin dígito de control: módulo 10, pesos 3 y 1
        posibles.append(s + str(-sum(int(x) * (3, 1)[i % 2] for i, x in enumerate(s)) % 10))
    return list(dict.fromkeys(posibles))


def leer_archivo(contenido: bytes) -> tuple[list[tuple[str, str]], int]:
    """[(código, imagen)] y cuántas imágenes venían sin código.

    Acepta los dos VCDEMO.LOG de los escáneres Kodak y una lista con un código por línea:
    - Kodak 3500: bloques "Full Path: …\\00001.tif" / "Bar Code Cnt: 1" / "1: Bar Code: 9100…";
    - Kodak i: una línea por imagen, separada por comas, con la ruta y el código.
    """
    if contenido[:2] == b"PK" or b"\x00" in contenido:
        raise NoSePuede("Ese archivo no es de texto: sube el VCDEMO.LOG o una lista en .txt o .csv")
    lineas = [x.strip() for x in contenido.decode("utf-8-sig", errors="replace").splitlines() if x.strip()]
    leidos: list[tuple[str, str]] = []
    sin_codigo = 0
    if any(re.match(r'"?Full Path:', x) for x in lineas):
        abierta: str | None = None  # la imagen de la que todavía no se ha visto el código
        for x in lineas:
            x = x.strip('"')
            if x.startswith("Full Path:"):
                sin_codigo += abierta is not None
                abierta = _imagen(x.removeprefix("Full Path:"))
            elif (m := re.match(r"1:\s*Bar Code:\W*(\w+)", x)) and abierta is not None:
                leidos.append((m[1], abierta))
                abierta = None
        return leidos, sin_codigo + (abierta is not None)
    for x in lineas:
        campos = [p.strip().strip('"').strip() for p in re.split(r"[,;\t]", x)]
        ruta = next((p for p in campos if "\\" in p or "/" in p), "")
        codigo = next((p for p in campos if re.fullmatch(r"\d{6,20}", p)), "")
        if codigo:
            leidos.append((codigo, _imagen(ruta)))
        elif ruta:
            sin_codigo += 1
    return leidos, sin_codigo


def _imagen(ruta: str) -> str:
    """'V:\\trab\\20261230\\507100\\00001.TIF' → '00001': así la guarda el SCO."""
    return re.sub(r"\.\w+$", "", re.split(r"[\\/]", ruta.strip())[-1])


async def _preparar(c: AsyncConnection, d: Datos) -> tuple[str, str]:
    """(texto del motivo, operador). Lanza NoSePuede si algo no vale."""
    hoy = ahora().date()
    if not hoy - timedelta(days=DIAS_ATRAS) <= d.fecha <= hoy:
        raise NoSePuede(f"La fecha tiene que ser de los últimos {DIAS_ATRAS} días")
    motivo = await c.scalar(text("""SELECT motivo FROM operacion.motivos_retorno
                                     WHERE activo AND clase = :c AND cod_mot = :m"""),
                            {"c": d.clase, "m": d.cod_mot.strip()})
    if motivo is None:
        raise NoSePuede("Escoge un motivo de la lista")
    return motivo, await validar_operador(c, d.cod_men) if d.cod_men.strip() else ""


# FOR UPDATE en orden de id: dos lotes a la vez no se traban, y el estado que se mira es el que se escribe
_GUIAS = text("""
    SELECT btrim(serial) AS serial, origen, btrim(coalesce(orden, '')) AS orden,
           btrim(coalesce(no_entidad, '')) AS entidad, btrim(coalesce(retorno, '')) AS retorno,
           btrim(coalesce(ret_esc, '')) AS ret_esc, btrim(coalesce(planilla, '')) AS planilla,
           btrim(coalesce(lot_esc, '')) AS lot_esc, btrim(coalesce(cod_men, '')) AS cod_men,
           coalesce(f_esc, f_ret) AS cerrada_en
      FROM operacion.guias WHERE serial = ANY(CAST(:s AS text[])) ORDER BY id FOR UPDATE""")


def _cerrada(f) -> str:
    """'E' o 'D' si ya se cerró, como planilla_estadisticas._clasificar; si no, ''."""
    return "E" if "E" in (f.retorno, f.ret_esc) else "D" if "D" in (f.retorno, f.ret_esc) else ""


def _valores(d: Datos, motivo: str, lote: str, cod: str) -> dict[str, str | date | None]:
    v: dict[str, str | date | None] = {
        "retorno": d.clase, "cod_mot": d.cod_mot.strip(), "motivo": motivo, "f_ret": d.fecha, "lote": lote or None,
        "ret_esc": d.clase, "cod_esc": d.cod_mot.strip(), "mot_esc": motivo, "f_esc": d.fecha, "lot_esc": lote or None}
    return v | {"cod_men": cod} if cod else v


async def _liquidadas(c: AsyncConnection, seriales: Sequence[str]) -> int:
    """Las que la carga de gestión no va a cambiar, porque ya se liquidaron o se editaron a mano."""
    return await c.scalar(text("""SELECT count(*) FROM seriales_gestion WHERE serial = ANY(CAST(:s AS text[]))
                                    AND (estado <> 'pendiente' OR editado_manualmente)"""), {"s": list(seriales)})


async def leer(c: AsyncConnection, codigo: str, d: Datos, *, usuario_id: int | None) -> Leida:
    """Una lectura de la pistola."""
    permitidos = escritura_guias.origenes()
    motivo, cod = await _preparar(c, d)
    posibles = codigos(codigo)
    guias = {f.serial: f for f in await c.execute(_GUIAS, {"s": posibles})}
    f = next((guias[s] for s in posibles if s in guias), None)
    if f is None:
        raise NoSePuede(f"La guía {codigo.strip()} no existe")
    if f.origen not in permitidos:
        raise NoSePuede(f"La guía {f.serial} es del SCO: se escanea allá")
    if (antes := _cerrada(f)) and not d.corregir:
        cuando = f" el {f.cerrada_en:%d/%m/%Y}" if f.cerrada_en else ""
        raise YaCerrada(f"La guía {f.serial} ya estaba {CERRADAS[antes]}{cuando}, lote {f.lot_esc or 'vacío'}")
    lote = d.lote or (f.lot_esc if antes else "") or f.planilla  # al corregir, sigue en el lote en que estaba
    mensajero = cod or f.cod_men
    if d.clase == "E" and not (lote and mensajero):
        raise NoSePuede(f"La guía {f.serial} no ha salido en una planilla: escribe el lote y el mensajero")
    r = await escritura_guias.cambiar(c, [f.serial], _valores(d, motivo, lote, cod), tipo="escaneo", espera={},
                                      usuario_id=usuario_id, lote=lote or None)
    avisos = []
    if antes:
        avisos.append(f"Antes estaba {CERRADAS[antes]}")
    if cod and f.cod_men and cod != f.cod_men:
        avisos.append(f"La llevaba el {f.cod_men}")
    if await _liquidadas(c, r.aplicadas):
        avisos.append("Ya está liquidada o editada a mano: en Gestiones no cambia")
    return Leida(grupo=r.grupo, serial=f.serial, orden=f.orden, entidad=f.entidad, estado=CERRADAS[d.clase],
                 motivo=motivo, lote=lote, cod_men=mensajero, avisos=avisos)


async def archivo(c: AsyncConnection, contenido: bytes, d: Datos, *, aplicar: bool,
                  usuario_id: int | None) -> tuple[ResultadoArchivo, list[str]]:
    """Un lote del escáner. Sin `aplicar` solo dice qué pasaría. Las que ya estaban cerradas no se tocan."""
    permitidos = escritura_guias.origenes()
    motivo, cod = await _preparar(c, d)
    if not d.lote:
        raise NoSePuede("Escribe el lote: es el número de la carpeta del escáner")
    leidos, sin_codigo = leer_archivo(contenido)
    if not leidos:
        raise NoSePuede("El archivo no trae ningún código")
    if len(leidos) > MAX_ARCHIVO:
        raise NoSePuede(f"El archivo trae más de {MAX_ARCHIVO} códigos")
    guias = {f.serial: f for f in await c.execute(_GUIAS, {"s": [x for s, _ in leidos for x in codigos(s)]})}
    r = ResultadoArchivo(aplicado=False, guias=0, sin_codigo=sin_codigo, repetidas=0, no_existen=[], del_sco=[],
                         ya_cerradas=[], sin_mensajero=[])
    imagenes: dict[str, str] = {}
    vistas: set[str] = set()
    for codigo, imagen in leidos:
        f = next((guias[s] for s in codigos(codigo) if s in guias), None)
        serial = f.serial if f else codigo
        if serial in vistas:
            r.repetidas += 1
            continue
        vistas.add(serial)
        if f is None:
            r.no_existen.append(codigo)
        elif f.origen not in permitidos:
            r.del_sco.append(serial)
        elif _cerrada(f):
            r.ya_cerradas.append(serial)
        elif d.clase == "E" and not (cod or f.cod_men):
            r.sin_mensajero.append(serial)
        else:
            imagenes[serial] = imagen
    r.guias = len(imagenes)
    if not aplicar:
        return r, []
    if not imagenes:
        raise NoSePuede("No hay guías por registrar en ese archivo")
    x = await escritura_guias.cambiar(c, list(imagenes), _valores(d, motivo, d.lote, cod), tipo="escaneo", espera={},
                                      usuario_id=usuario_id, lote=d.lote, imagenes=imagenes)
    r.aplicado, r.grupo = True, x.grupo
    return r, x.aplicadas


async def movimientos(c: AsyncConnection, limite: int = 50) -> list[Movimiento]:
    """Lo último que se registró, para revisarlo o deshacerlo."""
    return [Movimiento(estado=CERRADAS.get(f.clase, ""), **{k: v for k, v in f._mapping.items() if k != "clase"})
            for f in await c.execute(text("""
        SELECT m.grupo, min(m.creado_en) AS creado_en, max(us.username) AS usuario, count(*) AS guias,
               min(m.serial) AS serial, max(m.despues->>'retorno') AS clase,
               coalesce(max(m.despues->>'motivo'), '') AS motivo, coalesce(max(m.lote), '') AS lote,
               bool_and(m.deshecho_en IS NOT NULL) AS deshecho
          FROM operacion.movimientos_guia m LEFT JOIN usuarios us ON us.id = m.usuario_id
         WHERE m.tipo = 'escaneo' AND m.creado_en > now() - interval '3 days'
         GROUP BY m.grupo ORDER BY m.grupo DESC LIMIT :lim"""), {"lim": limite})]


async def deshacer(c: AsyncConnection, grupo: int, *, usuario_id: int | None) -> tuple[escritura_guias.Resultado, int]:
    """Devuelve la lectura o el archivo completo a como estaba. El segundo valor: cuántas no cambian en Gestiones."""
    if not await c.scalar(text("""SELECT EXISTS (SELECT 1 FROM operacion.movimientos_guia
                                   WHERE grupo = :g AND tipo = 'escaneo')"""), {"g": grupo}):
        raise NoSePuede("Ese escaneo no existe")
    r = await escritura_guias.deshacer(c, grupo, usuario_id=usuario_id)
    if not r.aplicadas:
        raise NoSePuede("No hay nada que deshacer: ya se deshizo o la guía cambió después")
    return r, await _liquidadas(c, r.aplicadas)
