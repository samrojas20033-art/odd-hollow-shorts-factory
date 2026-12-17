"""Análisis de retención (PROMPT, Fase 8): con la curva que ya llega por la API, en qué segundo se fue más gente,
qué se estaba diciendo en ese momento y qué cambiar en el próximo guion. También clasifica el gancho (prueba 15).
Sin IA y sin internet: solo lee lo que la lectura diaria guardó y `palabras.json` de la carpeta del video."""

from __future__ import annotations

import itertools
import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fabrica import calculos
from fabrica.canal import decisiones

GANCHO_S = 3.0  # los primeros segundos son el gancho: su caída se mide aparte
VENTANA_S = 2.5  # lo que se decía: desde 2,5 s antes del momento de la caída
ARRANQUE = 0.25  # primera parte del video
CIERRE = 0.85  # última parte del video
ARCHIVO_PALABRAS = "palabras.json"


@dataclass(frozen=True)
class Analisis:
    video: str
    titulo: str
    gancho: str  # excelente, bueno o débil («» si no hay curva)
    gancho_pct: float
    segundo: float  # donde se fue más gente después del gancho
    se_fue_pct: float  # puntos de retención perdidos ahí
    se_decia: str
    consejo: str


def gancho_pct(curva: Sequence[tuple[float, float]], duracion_s: float) -> float:
    """Sustituto de «visto vs. deslizado» cuando la API no lo trae: qué parte del público sigue mirando pasado el
    gancho (la retención en el segundo 3), de 0 a 100."""
    if not curva or duracion_s <= 0:
        return 0.0
    limite = GANCHO_S / duracion_s
    despues = [valor for parte, valor in curva if parte >= limite]
    valor = despues[0] if despues else curva[-1][1]
    return max(0.0, min(100.0, valor * 100))


def donde_se_van(curva: Sequence[tuple[float, float]], duracion_s: float) -> tuple[float, float]:
    """(segundo, puntos perdidos) de la mayor caída entre dos puntos seguidos de la curva, pasado el gancho.
    (0, 0) si la curva no baja o no alcanza."""
    mejor = (0.0, 0.0)
    for (parte_a, valor_a), (parte_b, valor_b) in itertools.pairwise(curva):
        if parte_b * duracion_s <= GANCHO_S:
            continue
        caida = (valor_a - valor_b) * 100
        if caida > mejor[1]:
            mejor = (round((parte_a + parte_b) / 2 * duracion_s, 1), round(caida, 1))
    return mejor


def que_se_decia(palabras: Sequence[Sequence[Any]], segundo: float) -> str:
    """Las palabras dichas justo antes y en el momento de la caída. `palabras`: pares (inicio en segundos, texto)."""
    dichas = [
        str(texto) for inicio, texto in palabras if segundo - VENTANA_S <= float(inicio) <= segundo + 0.5
    ]
    return " ".join(dichas)[:160]


def consejo(segundo: float, duracion_s: float, se_fue_pct: float, gancho: str) -> str:
    if gancho == "débil":
        return "El gancho no retiene: la primera frase debe decir la regla imposible y mostrarla en el primer cuadro."
    if se_fue_pct <= 0 or duracion_s <= 0:
        return "No hay una caída clara: la gente se va poco a poco."
    parte = segundo / duracion_s
    if parte < ARRANQUE:
        return "Se van al principio: el problema tarda en llegar; ponlo antes."
    if parte >= CIERRE:
        return "Se van antes del final: el cierre se anuncia; remata sin despedida."
    return "Se van a la mitad: ese tramo se alarga o repite; ahí debe pasar algo nuevo."


def guardar_palabras(trabajo: Path, destino: Path) -> bool:
    """Al entregar un video: deja en su carpeta de `salida/` cuándo se dice cada palabra, para este análisis."""
    try:
        tiempos = json.loads((trabajo / "tiempos" / "tiempos.json").read_text(encoding="utf-8"))
        pares = [[round(float(p["inicio_s"]), 2), str(p["texto"])[:40]] for p in tiempos["palabras"]]
    except (OSError, ValueError, KeyError, TypeError):
        return False
    (destino / ARCHIVO_PALABRAS).write_text(json.dumps(pares, ensure_ascii=False), encoding="utf-8")
    return True


def _palabras(salida: Path, carpeta: str) -> list[list[Any]]:
    for base in (salida, salida / "publicados"):
        try:
            datos = json.loads((base / carpeta / ARCHIVO_PALABRAS).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(datos, list):
            return [p for p in datos if isinstance(p, list) and len(p) == 2]
    return []


def analizar(con: sqlite3.Connection, salida: Path, maximo: int = 10) -> list[Analisis]:
    """Los últimos videos del canal con curva de retención, del más nuevo al más viejo."""
    salen: list[Analisis] = []
    for p in decisiones.publicados(con):
        try:
            curva = [(float(a), float(b)) for a, b in json.loads(p.cifras.get("retencion") or "[]")]
        except (ValueError, TypeError):
            curva = []
        if not curva or p.duracion_s <= 0:
            continue
        pct = gancho_pct(curva, p.duracion_s)
        gancho = calculos.clasificar_gancho(calculos.redondear(pct, 1))
        segundo, caida = donde_se_van(curva, p.duracion_s)
        dicho = que_se_decia(_palabras(salida, p.carpeta), segundo) if p.carpeta and caida > 0 else ""
        salen.append(
            Analisis(p.video, p.titulo, gancho, round(pct, 1), segundo, caida, dicho,
                     consejo(segundo, p.duracion_s, caida, gancho))
        )  # fmt: skip
        if len(salen) >= maximo:
            break
    return salen


def de_los_largos(con: sqlite3.Connection, maximo: int = 4) -> str:
    """Para el siguiente guion de episodio (PROMPT, Fase 8): cuánto se vio de los últimos largos del canal y en qué
    minuto se fue más gente. Texto corto, hecho con código; «» si todavía no hay largos con cifras."""
    lineas: list[str] = []
    for p in decisiones.publicados(con):
        if p.es_short:
            continue
        try:
            curva = [(float(a), float(b)) for a, b in json.loads(p.cifras.get("retencion") or "[]")]
        except (ValueError, TypeError):
            curva = []
        visto = float(p.cifras.get("visto_pct", 0) or 0)
        segundo, caida = donde_se_van(curva, p.duracion_s)
        linea = f"- Se vio en promedio el {visto:.0f}% del episodio de {p.duracion_s // 60} minutos."
        if caida > 0:
            linea += f" Donde más gente se fue: minuto {int(segundo // 60)}:{int(segundo % 60):02d}."
        lineas.append(linea)
        if len(lineas) >= maximo:
            break
    if not lineas:
        return ""
    return (
        "Cómo les fue a los últimos episodios del canal (del más nuevo al más viejo). Úsalo para el ritmo: si la "
        "gente se va en un minuto parecido, ahí tiene que pasar algo nuevo.\n" + "\n".join(lineas)
    )
