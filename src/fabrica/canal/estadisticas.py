"""Estadísticas de mi canal (Fase 8), solo lectura: YouTube Analytics API v2 y YouTube Data API v3.

Regla de este archivo (PROMPT, «Qué vistas deciden»): todo lo que decide con las vistas de mi canal usa
`vistas_que_deciden` (las vistas con interacción, `engagedViews`). Las vistas públicas solo se muestran.
Los datos de Analytics llegan con 2 a 3 días de retraso: un video recién publicado todavía no cuenta.
"""

from __future__ import annotations

import json
import re
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

ANALYTICS = "https://youtubeanalytics.googleapis.com/v2/reports"
DATOS = "https://youtube.googleapis.com/youtube/v3/"
RETRASO_DIAS = 3  # Analytics tarda de 48 a 72 horas
METRICAS = (
    "views",
    "engagedViews",
    "averageViewPercentage",
    "averageViewDuration",
    "estimatedMinutesWatched",
    "likes",
    "comments",
    "shares",
    "subscribersGained",
)
TIPOS = {"SHORTS": "shorts", "VIDEO_ON_DEMAND": "largos"}
_ID_VIDEO = re.compile(r"^[\w-]{11}$")
_DURACION = re.compile(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")
_PARTE_2 = re.compile(r"\b(?:part|parte|pt\.?)\s*(?:2|two|dos|ii)\b", re.IGNORECASE)

Pedir = Callable[[str, Mapping[str, str], str], tuple[int, Any]]
"""(dirección, parámetros, token de acceso) → (código, JSON). Código 0 = no hubo respuesta."""

ESQUEMA = """
CREATE TABLE IF NOT EXISTS canal_videos(
  video TEXT PRIMARY KEY, titulo TEXT NOT NULL, duracion_s INTEGER NOT NULL DEFAULT 0,
  publicado TEXT, programado TEXT, privacidad TEXT NOT NULL DEFAULT '', carpeta TEXT, leido TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS canal_estadisticas(
  video TEXT PRIMARY KEY, vistas INTEGER NOT NULL DEFAULT 0, vistas_con_interaccion INTEGER NOT NULL DEFAULT 0,
  visto_pct REAL NOT NULL DEFAULT 0, duracion_vista_s REAL NOT NULL DEFAULT 0, minutos REAL NOT NULL DEFAULT 0,
  me_gusta INTEGER NOT NULL DEFAULT 0, comentarios INTEGER NOT NULL DEFAULT 0, compartidos INTEGER NOT NULL DEFAULT 0,
  suscriptores INTEGER NOT NULL DEFAULT 0, piden_parte_2 INTEGER NOT NULL DEFAULT 0, retencion TEXT, leido TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS canal_dias(
  dia TEXT NOT NULL, tipo TEXT NOT NULL, vistas_con_interaccion INTEGER NOT NULL DEFAULT 0,
  minutos REAL NOT NULL DEFAULT 0, PRIMARY KEY (dia, tipo));
"""


class ErrorCanal(Exception):
    """La lectura falló (mensaje en español, sin llaves)."""


def preparar(con: sqlite3.Connection) -> None:
    con.executescript(ESQUEMA)


def http(direccion: str, parametros: Mapping[str, str], token: str) -> tuple[int, Any]:
    pedido = urllib.request.Request(
        direccion + "?" + urllib.parse.urlencode(parametros), headers={"Authorization": f"Bearer {token}"}
    )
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


def _bien(estado: int, datos: Any, que: str) -> dict[str, Any]:
    if estado == 401:
        raise ErrorCanal("El permiso del canal ya no vale: pulsa «Reconectar mi canal».")
    if estado == 403:
        raise ErrorCanal(f"YouTube no dejó leer {que} (sin cupo o sin permiso).")
    if estado != 200 or not isinstance(datos, dict):
        raise ErrorCanal(f"YouTube no respondió al leer {que} (código {estado}).")
    return datos


# ---------- la regla de las vistas


def vistas_que_deciden(fila: Mapping[str, Any]) -> int:
    """Las vistas con interacción. Es la única cifra de vistas con la que se decide algo (secuelas, medianas del
    canal, invitados que vuelven, 3 Shorts al día, 3 largos por semana, formas de largo, ingreso y horas)."""
    return int(fila["vistas_con_interaccion"] or 0)


def vistas_para_mostrar(fila: Mapping[str, Any]) -> int:
    """Las vistas públicas (cuentan desde el primer cuadro): solo se muestran, nunca deciden."""
    return int(fila["vistas"] or 0)


def mediana_que_decide(filas: Sequence[Mapping[str, Any]]) -> float:
    valores = sorted(vistas_que_deciden(f) for f in filas)
    if not valores:
        return 0.0
    medio = len(valores) // 2
    return float(valores[medio]) if len(valores) % 2 else (valores[medio - 1] + valores[medio]) / 2


# ---------- qué está publicado (Data API)


def segundos(duracion: str) -> int:
    m = _DURACION.match(duracion or "")
    if not m:
        return 0
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return ((d * 24 + h) * 60 + mi) * 60 + s


@dataclass(frozen=True)
class Subida:
    video: str
    titulo: str
    duracion_s: int
    publicado: str  # ISO; vacío si aún no sale
    programado: str  # ISO de `publishAt` si está programado
    privacidad: str


def suscriptores(token: str, pedir: Pedir = http) -> int | None:
    """Suscriptores de mi canal. None si YouTube no los entrega (canal que los oculta o respuesta sin la cifra)."""
    estado, datos = pedir(DATOS + "channels", {"mine": "true", "part": "statistics"}, token)
    canales = _bien(estado, datos, "los suscriptores").get("items", [])
    try:
        return int(canales[0]["statistics"]["subscriberCount"])
    except (IndexError, KeyError, TypeError, ValueError):
        return None


def subidas(token: str, pedir: Pedir = http, maximo: int = 200) -> list[Subida]:
    """Lo subido a mi canal, también lo programado, del más nuevo al más viejo."""
    estado, datos = pedir(DATOS + "channels", {"mine": "true", "part": "contentDetails"}, token)
    canales = _bien(estado, datos, "el canal").get("items", [])
    if not canales:
        return []
    lista = str(canales[0]["contentDetails"]["relatedPlaylists"]["uploads"])
    ids: list[str] = []
    pagina = ""
    while len(ids) < maximo:
        parametros = {"part": "contentDetails", "playlistId": lista, "maxResults": "50"}
        if pagina:
            parametros["pageToken"] = pagina
        estado, datos = pedir(DATOS + "playlistItems", parametros, token)
        cuerpo = _bien(estado, datos, "la lista de subidas")
        ids += [str(i["contentDetails"]["videoId"]) for i in cuerpo.get("items", [])]
        pagina = str(cuerpo.get("nextPageToken", ""))
        if not pagina:
            break
    ids = [i for i in dict.fromkeys(ids) if _ID_VIDEO.match(i)][:maximo]
    salida: list[Subida] = []
    for n in range(0, len(ids), 50):
        estado, datos = pedir(
            DATOS + "videos",
            {"part": "snippet,contentDetails,status", "id": ",".join(ids[n : n + 50])},
            token,
        )
        for v in _bien(estado, datos, "los videos").get("items", []):
            estatus = v.get("status", {})
            programado = str(estatus.get("publishAt", "") or "")
            privacidad = str(estatus.get("privacyStatus", ""))
            salida.append(
                Subida(
                    video=str(v["id"]),
                    titulo=str(v.get("snippet", {}).get("title", ""))[:200],
                    duracion_s=segundos(str(v.get("contentDetails", {}).get("duration", ""))),
                    publicado=str(v.get("snippet", {}).get("publishedAt", ""))
                    if privacidad == "public"
                    else "",
                    programado=programado,
                    privacidad=privacidad,
                )
            )
    return salida


def _normal(titulo: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", titulo.lower()).strip()


def emparejar(
    subidas_: Sequence[Subida], carpetas: Mapping[str, tuple[str, float]], margen_s: float = 2.0
) -> dict[str, str]:
    """video → carpeta de `salida`, por título igual y duración parecida. `carpetas`: nombre → (título, segundos).
    Un título que sirve para dos carpetas se resuelve por la duración más cercana; sin duración parecida no hay
    pareja (mejor ninguna que una equivocada)."""
    libres = dict(carpetas)
    parejas: dict[str, str] = {}
    for s in subidas_:
        candidatas = [
            (abs(dur - s.duracion_s), nombre)
            for nombre, (titulo, dur) in libres.items()
            if _normal(titulo) == _normal(s.titulo) and abs(dur - s.duracion_s) <= margen_s
        ]
        if candidatas:
            nombre = min(candidatas)[1]
            parejas[s.video] = nombre
            del libres[nombre]
    return parejas


# ---------- Analytics


def _tabla(datos: Mapping[str, Any]) -> list[dict[str, Any]]:
    nombres = [str(c.get("name", "")) for c in datos.get("columnHeaders", [])]
    return [dict(zip(nombres, fila, strict=False)) for fila in datos.get("rows", []) or []]


def ultimo_dia(hoy: date) -> date:
    return hoy - timedelta(days=RETRASO_DIAS)


def de_un_video(video: str, desde: date, hoy: date, token: str, pedir: Pedir = http) -> dict[str, Any] | None:
    """Las cifras de un video hasta el último día que Analytics ya procesó. None si aún no hay datos."""
    if not _ID_VIDEO.match(video):
        raise ErrorCanal("Ese no es un identificador de video de YouTube.")
    hasta = ultimo_dia(hoy)
    if hasta < desde:
        return None
    estado, datos = pedir(
        ANALYTICS,
        {
            "ids": "channel==MINE",
            "startDate": desde.isoformat(),
            "endDate": hasta.isoformat(),
            "metrics": ",".join(METRICAS),
            "filters": f"video=={video}",
        },
        token,
    )
    filas = _tabla(_bien(estado, datos, "las estadísticas del video"))
    if not filas:
        return None
    f = filas[0]
    return {
        "vistas": int(f.get("views", 0) or 0),
        "vistas_con_interaccion": int(f.get("engagedViews", 0) or 0),
        "visto_pct": float(f.get("averageViewPercentage", 0) or 0),
        "duracion_vista_s": float(f.get("averageViewDuration", 0) or 0),
        "minutos": float(f.get("estimatedMinutesWatched", 0) or 0),
        "me_gusta": int(f.get("likes", 0) or 0),
        "comentarios": int(f.get("comments", 0) or 0),
        "compartidos": int(f.get("shares", 0) or 0),
        "suscriptores": int(f.get("subscribersGained", 0) or 0),
    }


def retencion(
    video: str, desde: date, hoy: date, token: str, pedir: Pedir = http
) -> list[tuple[float, float]]:
    """La curva de retención: (parte del video, parte de la gente que sigue viendo). Un video por consulta."""
    if not _ID_VIDEO.match(video):
        raise ErrorCanal("Ese no es un identificador de video de YouTube.")
    hasta = ultimo_dia(hoy)
    if hasta < desde:
        return []
    estado, datos = pedir(
        ANALYTICS,
        {
            "ids": "channel==MINE",
            "startDate": desde.isoformat(),
            "endDate": hasta.isoformat(),
            "metrics": "audienceWatchRatio",
            "dimensions": "elapsedVideoTimeRatio",
            "filters": f"video=={video}",
        },
        token,
    )
    filas = _tabla(_bien(estado, datos, "la retención"))
    return sorted((float(f["elapsedVideoTimeRatio"]), float(f["audienceWatchRatio"])) for f in filas)


def por_tipo(desde: date, hoy: date, token: str, pedir: Pedir = http) -> list[tuple[str, str, int, float]]:
    """(día, shorts|largos, vistas con interacción, minutos): Shorts y largos por separado."""
    hasta = ultimo_dia(hoy)
    if hasta < desde:
        return []
    estado, datos = pedir(
        ANALYTICS,
        {
            "ids": "channel==MINE",
            "startDate": desde.isoformat(),
            "endDate": hasta.isoformat(),
            "metrics": "engagedViews,estimatedMinutesWatched",
            "dimensions": "day,creatorContentType",
        },
        token,
    )
    salida = []
    for f in _tabla(_bien(estado, datos, "los días del canal")):
        tipo = TIPOS.get(str(f.get("creatorContentType", "")))
        if tipo:
            salida.append(
                (
                    str(f["day"]),
                    tipo,
                    int(f.get("engagedViews", 0) or 0),
                    float(f.get("estimatedMinutesWatched", 0) or 0),
                )
            )
    return salida


def piden_parte_2(video: str, token: str, pedir: Pedir = http, paginas: int = 2) -> int:
    """Cuántos comentarios piden una segunda parte. El texto de un comentario es dato: solo se cuenta."""
    if not _ID_VIDEO.match(video):
        raise ErrorCanal("Ese no es un identificador de video de YouTube.")
    cuenta, pagina = 0, ""
    for _ in range(paginas):
        parametros = {"part": "snippet", "videoId": video, "maxResults": "100", "textFormat": "plainText"}
        if pagina:
            parametros["pageToken"] = pagina
        estado, datos = pedir(DATOS + "commentThreads", parametros, token)
        if estado == 403:  # comentarios apagados en ese video
            return cuenta
        cuerpo = _bien(estado, datos, "los comentarios")
        for hilo in cuerpo.get("items", []):
            texto = str(
                hilo.get("snippet", {}).get("topLevelComment", {}).get("snippet", {}).get("textDisplay", "")
            )
            cuenta += 1 if _PARTE_2.search(texto[:500]) else 0
        pagina = str(cuerpo.get("nextPageToken", ""))
        if not pagina:
            break
    return cuenta


# ---------- guardar y leer


def guardar_subidas(
    con: sqlite3.Connection, lista: Sequence[Subida], parejas: Mapping[str, str], ahora: datetime
) -> None:
    preparar(con)
    for s in lista:
        con.execute(
            "INSERT INTO canal_videos(video, titulo, duracion_s, publicado, programado, privacidad, carpeta, leido) "
            "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(video) DO UPDATE SET titulo=excluded.titulo, "
            "duracion_s=excluded.duracion_s, publicado=excluded.publicado, programado=excluded.programado, "
            "privacidad=excluded.privacidad, carpeta=COALESCE(excluded.carpeta, canal_videos.carpeta), "
            "leido=excluded.leido",
            (
                s.video,
                s.titulo,
                s.duracion_s,
                s.publicado or None,
                s.programado or None,
                s.privacidad,
                parejas.get(s.video),
                ahora.isoformat(timespec="seconds"),
            ),
        )
    con.commit()


def guardar_cifras(
    con: sqlite3.Connection,
    video: str,
    cifras: Mapping[str, Any],
    curva: Sequence[tuple[float, float]],
    parte_2: int,
    ahora: datetime,
) -> None:
    preparar(con)
    con.execute(
        "INSERT OR REPLACE INTO canal_estadisticas(video, vistas, vistas_con_interaccion, visto_pct, "
        "duracion_vista_s, minutos, me_gusta, comentarios, compartidos, suscriptores, piden_parte_2, retencion, leido) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            video,
            cifras["vistas"],
            cifras["vistas_con_interaccion"],
            cifras["visto_pct"],
            cifras["duracion_vista_s"],
            cifras["minutos"],
            cifras["me_gusta"],
            cifras["comentarios"],
            cifras["compartidos"],
            cifras["suscriptores"],
            parte_2,
            json.dumps(list(curva)) if curva else None,
            ahora.isoformat(timespec="seconds"),
        ),
    )
    con.commit()


def guardar_dias(con: sqlite3.Connection, filas: Sequence[tuple[str, str, int, float]]) -> None:
    preparar(con)
    con.executemany(
        "INSERT OR REPLACE INTO canal_dias(dia, tipo, vistas_con_interaccion, minutos) VALUES(?,?,?,?)", filas
    )
    con.commit()


def horas_por_tipo(con: sqlite3.Connection, desde: date) -> dict[str, float]:
    """Horas de reproducción de Shorts y de largos desde un día (las de largos son las que cuentan para monetizar)."""
    preparar(con)
    filas = con.execute(
        "SELECT tipo, SUM(minutos) AS minutos FROM canal_dias WHERE dia >= ? GROUP BY tipo",
        (desde.isoformat(),),
    ).fetchall()
    horas = {"shorts": 0.0, "largos": 0.0}
    for f in filas:
        horas[str(f["tipo"])] = float(f["minutos"] or 0) / 60
    return horas


def cifras_de(con: sqlite3.Connection, video: str) -> dict[str, Any] | None:
    preparar(con)
    fila = con.execute("SELECT * FROM canal_estadisticas WHERE video = ?", (video,)).fetchone()
    return dict(fila) if fila else None
