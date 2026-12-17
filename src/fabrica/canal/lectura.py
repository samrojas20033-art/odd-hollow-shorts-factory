"""Lectura diaria de mi canal (Fase 8): como máximo una vez al día, al empezar «Hacer todo» y al abrir el panel.

Nunca detiene nada: si el canal no está conectado, si el permiso caducó o si YouTube no responde, devuelve un aviso
y la fábrica sigue con el crítico y los 👍/👎.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from fabrica.aprendizaje import automatico
from fabrica.canal import (
    decisiones,
    estadisticas,
    monetizacion,
    oauth,
)

CLAVE = "canal_leido"
DIAS_CON_CIFRAS = 60  # se actualizan las cifras de lo publicado en los últimos 60 días
VIDEOS_POR_LECTURA = 40
SIN_CONECTAR = "sin_conectar"
RECONECTAR = "reconectar"
LEIDO = "leido"
YA_LEIDO = "ya_leido"
FALLO = "fallo"


@dataclass
class Lectura:
    estado: str
    aviso: str = ""
    publicados: int = 0
    programados: int = 0
    con_cifras: int = 0
    parejas: dict[str, str] = field(default_factory=dict)


def _meta(con: sqlite3.Connection, clave: str) -> str:
    con.execute("CREATE TABLE IF NOT EXISTS meta(clave TEXT PRIMARY KEY, valor TEXT NOT NULL)")
    fila = con.execute("SELECT valor FROM meta WHERE clave = ?", (clave,)).fetchone()
    return str(fila[0]) if fila else ""


def _poner_meta(con: sqlite3.Connection, clave: str, valor: str) -> None:
    con.execute("INSERT OR REPLACE INTO meta(clave, valor) VALUES(?, ?)", (clave, valor))
    con.commit()


def registrar_resultados(con: sqlite3.Connection, ahora: datetime) -> int:
    """Los resultados votan (Fase 8, punto 9). Si el creador copió «visto vs. deslizado» de YouTube Studio, manda
    ese número con sus cortes de siempre (80 y 60); si no, vota el sustituto (porcentaje promedio visto) con los
    cortes calibrados con los primeros 20 publicados, y sin calibrar no vota. Devuelve cuántos votaron."""
    umbrales = decisiones.umbrales_del_sustituto(con)
    copiados = decisiones.manuales(con)
    votaron = 0
    hechos: set[int] = set()
    for video_id, visto_pct, vistas, publicado in decisiones.para_el_aprendizaje(con):
        hechos.add(video_id)
        if video_id in copiados:
            real = copiados[video_id]["visto_vs_deslizado"]
            voto = automatico.registrar_resultado(con, video_id, real, publicado, vistas, ahora)
        else:
            voto = automatico.registrar_resultado(
                con, video_id, visto_pct, publicado, vistas, ahora, sustituto=True, umbrales=umbrales
            )
        votaron += voto is not None
    return votaron


def ya_se_leyo(con: sqlite3.Connection, hoy: date) -> bool:
    return _meta(con, CLAVE) == hoy.isoformat()


def carpetas_de_salida(salida: Path) -> dict[str, tuple[str, float]]:
    """nombre de carpeta → (título, segundos) de cada video listo. La duración sale de `ficha.json` o
    `publicar.json` si la traen; sin duración no se empareja."""
    carpetas: dict[str, tuple[str, float]] = {}
    if not salida.is_dir():
        return carpetas
    for c in sorted(salida.iterdir()):
        titulo = c / "titulo.txt"
        if not c.is_dir() or not titulo.is_file():
            continue
        duracion = 0.0
        for nombre in ("ficha.json", "duracion.json"):
            try:
                duracion = float(
                    json.loads((c / nombre).read_text(encoding="utf-8")).get("duracion_s", 0) or 0
                )
            except (OSError, ValueError, AttributeError, TypeError):
                continue
            if duracion:
                break
        if not duracion:
            duracion = decisiones.duracion_mp4(
                c / "video.mp4"
            )  # las carpetas de antes no guardaron la duración
        if duracion:
            carpetas[c.name] = (titulo.read_text(encoding="utf-8").strip(), duracion)
    return carpetas


def leer(
    con: sqlite3.Connection,
    carpeta_llaves: Path,
    salida: Path,
    ahora: datetime,
    pedir: estadisticas.Pedir = estadisticas.http,
    enviar: oauth.Enviar = oauth.enviar_http,
    carpetas: Callable[[Path], Mapping[str, tuple[str, float]]] = carpetas_de_salida,
) -> Lectura:
    hoy = ahora.date()
    if not oauth.conectado(carpeta_llaves):
        return Lectura(SIN_CONECTAR, "El canal no está conectado: el aprendizaje usa el crítico y tus 👍/👎.")
    if ya_se_leyo(con, hoy):
        return Lectura(YA_LEIDO)
    try:
        token = oauth.token_de_acceso(carpeta_llaves, enviar)
        lista = estadisticas.subidas(token, pedir)
        parejas = estadisticas.emparejar(lista, carpetas(salida))
        estadisticas.guardar_subidas(con, lista, parejas, ahora)
        desde = hoy - timedelta(days=DIAS_CON_CIFRAS)
        con_cifras = 0
        # solo se piden cifras de videos de la fábrica: los que coinciden con una carpeta de `salida/`
        propios = {
            str(f[0])
            for f in con.execute("SELECT video FROM canal_videos WHERE carpeta IS NOT NULL AND carpeta != ''")
        }
        recientes = [
            s for s in lista if s.video in propios and s.publicado and s.publicado[:10] >= desde.isoformat()
        ]
        for s in recientes[:VIDEOS_POR_LECTURA]:
            publicado = date.fromisoformat(s.publicado[:10])
            cifras = estadisticas.de_un_video(s.video, publicado, hoy, token, pedir)
            if cifras is None:
                continue  # Analytics llega con 2 a 3 días de retraso: todavía no cuenta
            curva = estadisticas.retencion(s.video, publicado, hoy, token, pedir)
            parte_2 = estadisticas.piden_parte_2(s.video, token, pedir)
            estadisticas.guardar_cifras(con, s.video, cifras, curva, parte_2, ahora)
            con_cifras += 1
        # un año de días: las horas de los largos para monetizar se cuentan en 12 meses
        estadisticas.guardar_dias(
            con, estadisticas.por_tipo(hoy - timedelta(days=monetizacion.DIAS_HORAS), hoy, token, pedir)
        )
        cuantos = estadisticas.suscriptores(token, pedir)
        if cuantos is not None:
            monetizacion.guardar_dato(con, "suscriptores", cuantos)
        registrar_resultados(con, ahora)
    except oauth.Reconectar as e:
        return Lectura(RECONECTAR, str(e))
    except (oauth.ErrorConexion, estadisticas.ErrorCanal, automatico.ErrorAutomatico) as e:
        return Lectura(FALLO, f"Hoy no se pudieron leer las estadísticas: {e}")
    _poner_meta(con, CLAVE, hoy.isoformat())
    return Lectura(
        LEIDO,
        publicados=sum(1 for s in lista if s.publicado),
        programados=sum(1 for s in lista if s.programado and not s.publicado),
        con_cifras=con_cifras,
        parejas=parejas,
    )


def publicados_por_carpeta(con: sqlite3.Connection) -> dict[str, datetime]:
    """Carpeta de `salida` → cuándo salió en el canal (para el archivo en Drive)."""
    estadisticas.preparar(con)
    salen: dict[str, datetime] = {}
    for carpeta, publicado in con.execute(
        "SELECT carpeta, publicado FROM canal_videos WHERE carpeta IS NOT NULL AND publicado IS NOT NULL"
    ):
        try:
            salen[str(carpeta)] = datetime.fromisoformat(str(publicado)[:19])
        except ValueError:
            continue
    return salen
