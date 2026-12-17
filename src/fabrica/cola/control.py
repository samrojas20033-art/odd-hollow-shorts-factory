"""«Pausar» y «Reanudar», y qué está esperando la cola. No hay horario: la fábrica solo trabaja cuando se pulsa
«Hacer todo» en el panel, y entonces de inmediato.

Todo vive en `runtime/` y se vuelve a leer en cada consulta, así un botón del panel le llega a la cola que ya corre.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fabrica.config import RAIZ

PAUSA = "pausa"
USO = "uso"  # se alcanzó el límite del plan de Claude


@dataclass(frozen=True)
class Control:
    pausa: bool = False


def _ruta(raiz: Path, nombre: str) -> Path:
    return raiz / "runtime" / nombre


def leer_json(ruta: Path) -> Any:
    return json.loads(ruta.read_text(encoding="utf-8"))


def guardar_json(ruta: Path, datos: Any) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_suffix(".tmp")
    temporal.write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")
    for _ in range(20):  # Windows no deja reemplazar un archivo mientras otro lo está leyendo
        try:
            temporal.replace(ruta)
            return
        except PermissionError:
            time.sleep(0.05)
    temporal.replace(ruta)


def leer_control(raiz: Path = RAIZ) -> Control:
    try:
        return Control(bool(leer_json(_ruta(raiz, "control.json")).get("pausa")))
    except FileNotFoundError:
        return Control()
    except (OSError, ValueError, TypeError, AttributeError):
        return Control(pausa=True)  # ante la duda, no trabajar: se arregla con «Reanudar»


def pausar(raiz: Path = RAIZ) -> None:
    guardar_json(_ruta(raiz, "control.json"), {"pausa": True})


def reanudar(raiz: Path = RAIZ) -> None:
    guardar_json(_ruta(raiz, "control.json"), {"pausa": False})


def permiso(raiz: Path = RAIZ) -> str:
    """ "" si se puede trabajar; «pausa» si no."""
    return PAUSA if leer_control(raiz).pausa else ""


def anotar_espera(motivo: str, raiz: Path = RAIZ) -> None:
    """La cola dice si está detenida («pausa», «uso») o trabajando (""), para que el panel no adivine."""
    guardar_json(_ruta(raiz, "cola_estado.json"), {"espera": motivo})


def leer_espera(raiz: Path = RAIZ) -> str:
    try:
        return str(leer_json(_ruta(raiz, "cola_estado.json"))["espera"])
    except (OSError, ValueError, KeyError, TypeError):
        return ""
