"""Claridad de la voz, línea por línea (PROMPT, sección 5, prueba 50). Sin IA de Claude y sin internet.

El reconocedor es el mismo modelo local que alinea las palabras (wav2vec2, Apache 2.0), leído letra a letra y
sin decirle qué texto esperar. Se compara lo que oyó con lo que había que decir: una palabra cuenta como entendida
si sale en orden y se escribe casi igual (el modelo escribe «GUSS» por «Gus»).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from difflib import SequenceMatcher
from typing import Any

PARECIDO_MIN = 0.7  # qué tan igual debe escribirse lo oído para contar la palabra


def palabras(texto: str) -> list[str]:
    """Las palabras de una línea, en mayúsculas y solo letras (los guiones separan palabras)."""
    trozos = re.split(r"[\s\-]+", texto.upper())
    return [p for p in (re.sub(r"[^A-Z]", "", t) for t in trozos) if p]


def leer_letras(emisiones: Any, vocabulario: Mapping[str, int], blanco: int = 0) -> list[str]:
    """Lectura directa de un modelo CTC: la letra más probable de cada cuadro, sin repetidas ni blancos."""
    import numpy as np

    letras = {v: k for k, v in vocabulario.items()}
    salida: list[str] = []
    antes = -1
    for i in np.asarray(emisiones).argmax(axis=1):
        if i not in (antes, blanco):
            salida.append(letras.get(int(i), ""))
        antes = i
    return palabras("".join(salida).replace("|", " "))


def entendidas(esperadas: Sequence[str], oidas: Sequence[str], parecido: float = PARECIDO_MIN) -> int:
    """Cuántas de las palabras esperadas aparecen, en orden, entre las oídas (subsecuencia común más larga)."""
    anterior = [0] * (len(oidas) + 1)
    for palabra in esperadas:
        actual = [0] * (len(oidas) + 1)
        for j, oida in enumerate(oidas, 1):
            vale = SequenceMatcher(None, palabra, oida, autojunk=False).ratio() >= parecido
            actual[j] = max(anterior[j], actual[j - 1], anterior[j - 1] + 1 if vale else 0)
        anterior = actual
    return anterior[-1]
