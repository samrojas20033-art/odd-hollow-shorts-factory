"""Por dónde va cada video de una tanda, para el panel. Solo lee archivos; no toca nada."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PASOS = ("guion", "voz", "tomas", "bocas", "render", "sonido", "subtitulos", "exportar", "ritmo", "variedad")
NOMBRES = {
    "guion": "Escribiendo el guion",
    "voz": "Grabando la voz",
    "tomas": "Armando las tomas",
    "bocas": "Moviendo las bocas",
    "render": "Dibujando el video (lo más largo)",
    "sonido": "Mezclando el sonido",
    "subtitulos": "Poniendo subtítulos",
    "exportar": "Guardando el video final",
    "ritmo": "Midiendo el ritmo",
    "variedad": "Midiendo la imagen",
}


@dataclass(frozen=True)
class Video:
    titulo: str
    estado: str  # listo, error, haciendo, en espera
    paso: str
    avance: float
    minutos: float
    salida: str
    avisos: tuple[str, ...]
    errores: tuple[str, ...]


def _leer(ruta: Path, vacio: Any) -> Any:
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return vacio


def ultima_linea(carpeta: Path) -> str:
    """Lo último que dijo la cola (por ejemplo, que espera el cupo de Claude)."""
    try:
        lineas = (carpeta / "registro.log").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return lineas[-1] if lineas else ""


def _en_curso(carpeta: Path) -> str:
    claves = re.findall(r"\[([\w-]+)\]", ultima_linea(carpeta))
    return claves[0] if claves else ""


def videos(carpeta: Path, corriendo: bool) -> list[Video]:
    estado = _leer(carpeta / "estado.json", {})
    actual = _en_curso(carpeta) if corriendo else ""
    salida = []
    for v in _leer(carpeta / "tanda.json", {}).get("videos", []):
        clave = v["clave"]
        e = estado.get(clave, {})
        d = carpeta / clave
        titulo = e.get("titulo") or _leer(carpeta / f"idea_{clave}.json", {}).get("titulo") or clave
        hecho = e.get("estado", "pendiente")
        avance, paso = 0.0, "En espera"
        if hecho == "listo":
            avance, paso = 1.0, "Listo"
        elif hecho == "error":
            paso = "Falló"
        else:
            if (d / "guion.json").is_file():
                dados = _leer(d / "relojes.json", {})
                siguiente = next((p for p in PASOS[1:] if p not in dados), PASOS[-1])
                avance = PASOS.index(siguiente) / len(PASOS)
                paso = NOMBRES[siguiente]
            else:
                paso = NOMBRES["guion"] if clave == actual else "En espera"
            hecho = "haciendo" if clave == actual else "en espera"
        salida.append(
            Video(
                titulo=str(titulo),
                estado=hecho,
                paso=paso,
                avance=avance,
                minutos=round(float(e.get("segundos", 0)) / 60, 1),
                salida=str(e.get("salida", "")),
                avisos=tuple(map(str, e.get("avisos", []))),
                errores=tuple(map(str, e.get("errores", []))),
            )
        )
    return salida
