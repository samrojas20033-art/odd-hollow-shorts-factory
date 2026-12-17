"""Panel «Aprendizaje», semana a semana (PROMPT, Fase 8, puntos 7 y 8; sin IA): qué parte de los guiones pasa el
crítico a la primera, reescrituras y llamadas por video, mi tasa de aprobación, cuánto coincide el crítico conmigo y
qué cambió la fábrica esa semana (para decir qué pudo causar un empeoramiento). Y la reserva de llamadas para
reescrituras, que baja cuando casi todo pasa a la primera."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from fractions import Fraction
from typing import Any

from fabrica.aprendizaje import automatico

ULTIMOS_GUIONES = 20
BAJA_DESDE = Fraction(90, 100)  # 90% o más a la primera: 1 reescritura reservada por cada 2 videos
SUBE_BAJO = Fraction(80, 100)  # menos de 80%: vuelve a 1 por video
EMPEORA_PUNTOS = 10  # caída de «a la primera» que se avisa, en puntos


@dataclass(frozen=True)
class Semana:
    lunes: date
    guiones: int
    a_la_primera_pct: float | None
    reescrituras_por_video: float | None
    llamadas_por_video: float | None
    aprobacion_pct: float | None  # 👍 del usuario sobre sus votos
    coincide_pct: float | None  # el crítico lo pasó y el usuario también lo aprobó
    cambios: tuple[str, ...]


def reserva_por_video(a_la_primera: int, guiones: int, actual: Fraction = Fraction(1)) -> Fraction:
    """Reescrituras reservadas por video. Con los últimos 20 guiones: 90% o más a la primera → 1 por cada 2 videos;
    menos de 80% → 1 por video; en medio se queda como estaba. Con menos de 20 guiones no cambia."""
    if guiones < ULTIMOS_GUIONES:
        return actual
    parte = Fraction(a_la_primera, guiones)
    if parte >= BAJA_DESDE:
        return Fraction(1, 2)
    if parte < SUBE_BAJO:
        return Fraction(1)
    return actual


def _ultimos(con: sqlite3.Connection, cuantos: int = ULTIMOS_GUIONES) -> list[sqlite3.Row]:
    return con.execute(
        "SELECT m.clave, m.reescrituras, m.creado FROM memoria_guiones m WHERE m.version = "
        "(SELECT MAX(version) FROM memoria_guiones x WHERE x.clave = m.clave) ORDER BY m.id DESC LIMIT ?",
        (cuantos,),
    ).fetchall()


def reserva_vigente(con: sqlite3.Connection) -> Fraction:
    ultimos = _ultimos(con)
    return reserva_por_video(sum(1 for g in ultimos if not g["reescrituras"]), len(ultimos))


def _pct(parte: int, total: int) -> float | None:
    return round(parte * 100 / total, 1) if total else None


def semanas(con: sqlite3.Connection, hoy: date, cuantas: int = 8) -> list[Semana]:
    """De la semana más nueva a la más vieja; solo las que tienen guiones o votos."""
    salen: list[Semana] = []
    lunes = automatico.lunes_de(hoy)
    for n in range(cuantas):
        desde = lunes - timedelta(weeks=n)
        rango = (desde.isoformat(), (desde + timedelta(days=7)).isoformat())
        guiones = con.execute(
            "SELECT m.reescrituras FROM memoria_guiones m WHERE m.creado >= ? AND m.creado < ? AND m.version = "
            "(SELECT MAX(version) FROM memoria_guiones x WHERE x.clave = m.clave)",
            rango,
        ).fetchall()
        votos = con.execute(
            "SELECT bueno FROM votos WHERE origen = 'usuario' AND fecha >= ? AND fecha < ?", rango
        ).fetchall()
        if not guiones and not votos:
            continue
        llamadas = int(
            con.execute("SELECT COUNT(*) FROM llamadas WHERE fecha >= ? AND fecha < ?", rango).fetchone()[0]
        )
        cambios = con.execute(
            "SELECT motivo FROM cambios WHERE fecha >= ? AND fecha < ? ORDER BY id", rango
        ).fetchall()
        buenos = sum(1 for v in votos if v["bueno"])
        total = len(guiones)
        salen.append(
            Semana(
                desde,
                total,
                _pct(sum(1 for g in guiones if not g["reescrituras"]), total),
                round(sum(int(g["reescrituras"] or 0) for g in guiones) / total, 2) if total else None,
                round(llamadas / total, 1) if total else None,
                _pct(buenos, len(votos)),
                # todo video que llega a votarse ya pasó el crítico: coinciden cuando el usuario también lo aprueba
                _pct(buenos, len(votos)),
                tuple(str(c["motivo"]) for c in cambios),
            )
        )
    return salen


def que_empeoro(lista: list[Semana]) -> str:
    """Si la semana más nueva pasa a la primera 10 puntos menos que la anterior, dice qué cambió la fábrica entonces."""
    con_dato = [s for s in lista if s.a_la_primera_pct is not None]
    if len(con_dato) < 2:
        return ""
    nueva, anterior = con_dato[0], con_dato[1]
    caida = (anterior.a_la_primera_pct or 0) - (nueva.a_la_primera_pct or 0)
    if caida < EMPEORA_PUNTOS:
        return ""
    sospechosos = [*nueva.cambios, *anterior.cambios]
    causa = (
        "Cambios de esas dos semanas que pudieron causarlo: " + "; ".join(sospechosos[:4]) + "."
        if sospechosos
        else "La fábrica no cambió nada por su cuenta en esas dos semanas."
    )
    return (
        f"Esta semana pasó a la primera el {nueva.a_la_primera_pct:g}% de los guiones; "
        f"la anterior, el {anterior.a_la_primera_pct:g}%. {causa}"
    )


def tabla(lista: list[Semana], lecciones_activas: int) -> list[dict[str, Any]]:
    return [
        {
            "Semana del": s.lunes.isoformat(),
            "Guiones": s.guiones,
            "A la primera (%)": s.a_la_primera_pct,
            "Reescrituras por video": s.reescrituras_por_video,
            "Llamadas por video": s.llamadas_por_video,
            "Tus 👍 (%)": s.aprobacion_pct,
            "Crítico coincide contigo (%)": s.coincide_pct,
            "Lecciones activas": lecciones_activas if n == 0 else None,
        }
        for n, s in enumerate(lista)
    ]
