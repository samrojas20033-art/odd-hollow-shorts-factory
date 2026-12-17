"""El medidor de uso del plan: qué plan es, cuánto marca «Semana» y cuánto gasta cada video. Nada de aquí llama a
Claude.

El «Semana» que se propone sale de `runtime/uso_plan.json`, que escribe la línea de estado de Claude Code
(`.claude/statusline.py`) mientras haya una sesión abierta. Puede estar atrasado: el panel lo muestra para confirmar.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from fractions import Fraction
from pathlib import Path

from fabrica import calculos
from fabrica.cola import control, orden
from fabrica.config import RAIZ, ahora

CLAVE_PLAN = "plan_claude"
LECTURA_VALE = timedelta(hours=1)


def leer_plan(con: sqlite3.Connection) -> str:
    """ "" si todavía no se ha elegido."""
    fila = con.execute("SELECT valor FROM meta WHERE clave=?", (CLAVE_PLAN,)).fetchone()
    return str(fila["valor"]) if fila and fila["valor"] in calculos.PLANES else ""


def guardar_plan(con: sqlite3.Connection, plan: str) -> None:
    if plan not in calculos.PLANES:
        raise ValueError("El plan es Pro, Max 5x o Max 20x.")
    con.execute(
        "INSERT INTO meta(clave, valor) VALUES(?, ?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
        (CLAVE_PLAN, plan),
    )
    con.commit()


def lectura_de_claude_code(raiz: Path = RAIZ, momento: datetime | None = None) -> float | None:
    """El «Semana» que mostró Claude Code hace menos de una hora."""
    momento = momento or ahora()
    try:
        datos = control.leer_json(raiz / "runtime" / "uso_plan.json")
        semana = float(datos["semana"])
        edad = momento - datetime.fromisoformat(datos["cuando"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return round(semana, 1) if 0 <= semana <= 100 and edad <= LECTURA_VALE else None


def por_video(raiz: Path = RAIZ) -> Fraction | None:
    """% de una semana de Pro por video, con las últimas tandas medidas."""
    return calculos.uso_por_video(orden.medidas(raiz))


def por_largo(raiz: Path = RAIZ) -> Fraction | None:
    """% de una semana de Pro por video largo, con las tandas que solo hicieron largos."""
    return calculos.uso_por_video(orden.medidas(raiz, "largos"))
