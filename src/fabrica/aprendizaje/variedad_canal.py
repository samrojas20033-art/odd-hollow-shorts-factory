"""Informe de variedad del canal (PROMPT, Fase 8; sin IA): cuántas veces se usó cada formato, tipo de final, forma
del remate, narrador, mundo y forma de empezar título y guion en los últimos 30 videos, con alertas si algo se
repite, y la «vista de revisor»: los últimos títulos y portadas lado a lado, como los vería quien revisa el canal
entero antes de aceptar la monetización."""

from __future__ import annotations

import sqlite3
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from fabrica import calculos_cierre
from fabrica.config import RAIZ
from fabrica.escritura import variedad

ULTIMOS = 30
PARTE_MAX = 0.4  # un mismo valor en más del 40% de los videos ya se nota como patrón
VIDEOS_MIN = 10  # con menos videos no se avisa: cualquier cosa parece repetida
DIMENSIONES = {
    "formato": "Formato",
    "tipo_final": "Tipo de final",
    "forma_remate": "Forma del remate",
    "narra": "Quién narra",
    "forma": "Forma de la historia",
    "mundo": "Mundo",
    "titulo_empieza": "Cómo empieza el título",
    "empieza": "Cómo empieza el guion",
}


def _valores(ficha: variedad.Ficha) -> dict[str, str]:
    return {
        "formato": ficha.formato,
        "tipo_final": ficha.tipo_final,
        "forma_remate": ficha.forma_remate,
        "narra": ficha.narra,
        "forma": ficha.forma,
        "mundo": ficha.mundo,
        "titulo_empieza": " ".join(ficha.titulo.lower().split()[:2]),
        "empieza": ficha.empieza,
    }


def informe(fichas: Sequence[variedad.Ficha]) -> dict[str, Any]:
    """`fichas`: del más reciente al más viejo (como las da `variedad.fichas_previas`)."""
    ultimas = list(fichas)[:ULTIMOS]
    cuentas: dict[str, Counter[str]] = {d: Counter() for d in DIMENSIONES}
    for ficha in ultimas:
        for dimension, valor in _valores(ficha).items():
            if valor:
                cuentas[dimension][valor] += 1
    alertas: list[str] = []
    if len(ultimas) >= VIDEOS_MIN:
        for dimension, cuenta in cuentas.items():
            if dimension == "narra" or not cuenta:
                continue  # los narradores son pocos por diseño: su turno lo cuida la rotación
            valor, veces = cuenta.most_common(1)[0]
            if veces / len(ultimas) > PARTE_MAX:
                alertas.append(
                    f"{DIMENSIONES[dimension]}: «{valor}» sale en {veces} de los últimos {len(ultimas)} videos."
                )
    seguidos = [{"narra": f.narra, "forma": f.forma, "familia": f.familia} for f in reversed(ultimas)]
    if calculos_cierre.alerta_de_repeticion(seguidos):
        alertas.append("3 de los últimos 5 videos comparten narrador, forma de historia y mundo.")
    return {"videos": len(ultimas), "cuentas": cuentas, "alertas": alertas}


def del_canal(con: sqlite3.Connection, raiz: Path = RAIZ) -> dict[str, Any]:
    return informe(variedad.fichas_previas(con, limite=ULTIMOS, raiz=raiz))


def vista_de_revisor(salida: Path, maximo: int = ULTIMOS) -> list[tuple[str, Path | None]]:
    """(título, portada) de los últimos videos listos o publicados, del más nuevo al más viejo."""
    carpetas: list[Path] = []
    for base in (salida, salida / "publicados"):
        if base.is_dir():
            carpetas += [c for c in base.iterdir() if c.is_dir() and (c / "titulo.txt").is_file()]
    salen: list[tuple[str, Path | None]] = []
    for carpeta in sorted(carpetas, key=lambda c: c.name, reverse=True)[:maximo]:
        try:
            titulo = (carpeta / "titulo.txt").read_text(encoding="utf-8").strip().splitlines()[0]
        except (OSError, IndexError):
            continue
        portada = next(
            (carpeta / n for n in ("portada.png", "miniatura_1.png") if (carpeta / n).is_file()), None
        )
        salen.append((titulo, portada))
    return salen
