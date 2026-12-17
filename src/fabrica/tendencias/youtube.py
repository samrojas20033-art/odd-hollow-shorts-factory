"""La API oficial de YouTube (YouTube Data API v3), y solo ella: nada de páginas ni descargas.

La llave viaja en un encabezado, nunca en la dirección. Cada consulta se cuenta en su bolsa de cuota (las búsquedas
tienen su propio cupo diario y todo lo demás comparte otro), también las que fallan, porque YouTube las cobra igual.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any

BASE = "https://www.googleapis.com/youtube/v3/"
LOTE = 50  # máximo de identificadores o resultados por consulta
INTENTOS = 3  # una consulta sin respuesta (o con un 500 de YouTube) se repite
_ID_CANAL = re.compile(r"^UC[\w-]{10,40}$")
_ID_LISTA = re.compile(r"^[A-Z]{2}[\w-]{10,60}$")
_ID_VIDEO = re.compile(r"^[\w-]{11}$")
_DURACION = re.compile(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")

Pedir = Callable[[str, Mapping[str, str], str], tuple[int, Any]]
"""(recurso, parámetros, llave) → (código de la respuesta, JSON). Código 0 = no hubo respuesta."""


class ErrorYouTube(Exception):
    """La consulta falló (mensaje en español, sin la llave)."""


class SinCuota(ErrorYouTube):
    """Se acabó el cupo del día: se usa lo que ya está guardado."""


def http(recurso: str, parametros: Mapping[str, str], llave: str) -> tuple[int, Any]:
    direccion = BASE + recurso + "?" + urllib.parse.urlencode(parametros)
    pedido = urllib.request.Request(direccion, headers={"X-goog-api-key": llave})
    try:
        with urllib.request.urlopen(pedido, timeout=30) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read())
        except (OSError, ValueError):
            return e.code, {}
    except (OSError, ValueError):
        return 0, {}


def dia_de_cuota(momento: datetime) -> str:
    """El cupo vuelve a medianoche en la hora del Pacífico (con horario de verano de Estados Unidos)."""
    utc = momento.astimezone(UTC)

    def domingo(mes: int, cual: int) -> date:
        primero = date(utc.year, mes, 1)
        return primero + timedelta(days=(6 - primero.weekday()) % 7 + 7 * (cual - 1))

    verano = domingo(3, 2) <= (utc - timedelta(hours=8)).date() < domingo(11, 1)
    return (utc - timedelta(hours=7 if verano else 8)).date().isoformat()


def segundos_de(duracion: str) -> int:
    """«PT1M5S» → 65. Un directo o un texto raro → 0."""
    m = _DURACION.match(duracion or "")
    if not m:
        return 0
    dias, horas, minutos, segundos = (int(x or 0) for x in m.groups())
    return dias * 86400 + horas * 3600 + minutos * 60 + segundos


def momento_de(texto: str) -> datetime | None:
    try:
        return datetime.fromisoformat(texto).astimezone(UTC)
    except (TypeError, ValueError):
        return None


class Cliente:
    """`anotar(bolsa)` se llama una vez por consulta enviada: bolsa = «busquedas» o «unidades».
    `max_busquedas` y `max_unidades` son topes de seguridad de esta corrida."""

    def __init__(
        self,
        llave: str,
        pedir: Pedir = http,
        anotar: Callable[[str], None] = lambda _: None,
        max_busquedas: int = 30,
        max_unidades: int = 3000,
        dormir: Callable[[float], None] = time.sleep,
    ) -> None:
        if not llave:
            raise ErrorYouTube("Falta la llave de YouTube. Pégala en Configuración → Llaves.")
        self._llave = llave
        self._pedir = pedir
        self._dormir = dormir
        self._anotar = anotar
        self.max = {"busquedas": max_busquedas, "unidades": max_unidades}
        self.gastado = {"busquedas": 0, "unidades": 0}

    def _consultar(self, recurso: str, parametros: Mapping[str, str]) -> dict[str, Any]:
        bolsa = "busquedas" if recurso == "search" else "unidades"
        codigo, datos = 0, {}
        for intento in range(1, INTENTOS + 1):
            if self.gastado[bolsa] >= self.max[bolsa]:
                raise SinCuota(f"Se llegó al tope de seguridad de {bolsa} de esta búsqueda.")
            codigo, datos = self._pedir(recurso, parametros, self._llave)
            if codigo != 0:  # sin respuesta no hay cobro
                self.gastado[bolsa] += 1
                self._anotar(bolsa)
            if (codigo != 0 and codigo < 500) or intento == INTENTOS:
                break
            self._dormir(5.0 * intento)
        if codigo == 0:
            raise ErrorYouTube("YouTube no respondió: revisa la conexión a internet.")
        if codigo == 200 and isinstance(datos, dict):
            return datos
        error = datos.get("error", {}) if isinstance(datos, dict) else {}
        motivos = " ".join(
            str(x.get("reason", "")) for x in [*error.get("errors", []), *error.get("details", [])]
        )
        if codigo == 429 or "quota" in motivos.lower() or "ratelimit" in motivos.lower():
            raise SinCuota("Se acabó el cupo de YouTube de hoy.")
        detalle = f"YouTube respondió {codigo} {motivos}".strip().replace(self._llave, "(llave)")
        if codigo in (403, 404):
            raise NoEncontrado(detalle[:200])
        raise ErrorYouTube(detalle[:200])

    def buscar(
        self, consulta: str, desde: datetime, idioma: str = "en", maximo: int = LOTE, duracion: str = "short"
    ) -> list[str]:
        """Los identificadores de los videos más vistos publicados desde `desde`. `duracion`: `short` (menos de 4
        minutos; los Shorts se separan después por duración) o `medium` (de 4 a 20 minutos, para los largos)."""
        if duracion not in ("short", "medium"):
            raise ValueError("duracion: short o medium")
        datos = self._consultar(
            "search",
            {
                "part": "id",
                "q": consulta,
                "type": "video",
                "videoDuration": duracion,
                "order": "viewCount",
                "publishedAfter": desde.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "relevanceLanguage": idioma,
                "safeSearch": "moderate",
                "maxResults": str(min(maximo, LOTE)),
            },
        )
        ids = [str(i.get("id", {}).get("videoId", "")) for i in datos.get("items", [])]
        return [i for i in ids if _ID_VIDEO.match(i)]

    def videos(self, ids: Sequence[str]) -> list[dict[str, Any]]:
        salida: list[dict[str, Any]] = []
        for n in range(0, len(ids), LOTE):
            datos = self._consultar(
                "videos",
                {"part": "snippet,contentDetails,statistics", "id": ",".join(ids[n : n + LOTE])},
            )
            salida += datos.get("items", [])
        return salida

    def listas_de_subidas(self, canales: Sequence[str]) -> dict[str, str]:
        """canal → su lista de videos subidos."""
        validos = [c for c in canales if _ID_CANAL.match(c)]
        salida: dict[str, str] = {}
        for n in range(0, len(validos), LOTE):
            datos = self._consultar(
                "channels",
                {"part": "contentDetails", "id": ",".join(validos[n : n + LOTE]), "maxResults": str(LOTE)},
            )
            for item in datos.get("items", []):
                lista = item.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads", "")
                if _ID_LISTA.match(str(lista)):
                    salida[str(item.get("id"))] = str(lista)
        return salida

    def subidas(self, lista: str) -> list[str]:
        """Los últimos videos subidos (hasta 50, del más nuevo al más viejo)."""
        try:
            datos = self._consultar(
                "playlistItems", {"part": "contentDetails", "playlistId": lista, "maxResults": str(LOTE)}
            )
        except NoEncontrado:  # canal con la lista vacía, oculta o prohibida: ese canal no se puntúa
            return []
        ids = [str(i.get("contentDetails", {}).get("videoId", "")) for i in datos.get("items", [])]
        return [i for i in ids if _ID_VIDEO.match(i)]


class NoEncontrado(ErrorYouTube):
    """403 o 404 (no por cupo): lo pedido no existe o no se deja ver."""
