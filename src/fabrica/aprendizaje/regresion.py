"""Prueba de regresión del crítico (PROMPT, Fase 8, punto 4): cuando cambian las lecciones o la guía de tono, el
crítico vuelve a calificar un conjunto de control de 10 guiones (5 buenos y 5 malos). Si ahora se equivoca en más de
1 de 10, el cambio se deshace solo. El conjunto vive en `memoria/control_critico.json` (en git): cada guion con su
formato y lo que se espera (pasa o no pasa)."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fabrica.config import RAIZ

ARCHIVO = Path("memoria") / "control_critico.json"
ERRORES_MAX = 1  # «más de 1 de 10» deshace el cambio
POR_LADO = 5

Calificar = Callable[[Mapping[str, Any], str], bool]  # (guion, formato) → ¿pasa?


@dataclass(frozen=True)
class Resultado:
    total: int
    errores: tuple[str, ...]  # claves de los guiones donde el crítico se equivocó

    @property
    def pasa(self) -> bool:
        return self.total > 0 and len(self.errores) <= ERRORES_MAX * max(1, self.total // 10)


def armar(buenos: Sequence[Mapping[str, Any]], malos: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """El conjunto de control: los 5 buenos de nota más alta y los 5 malos de nota más baja (los más claros, para
    que la variación normal del crítico no dé falsas alarmas). Cada candidato: clave, formato, promedio y datos."""

    def lado(
        candidatos: Sequence[Mapping[str, Any]], mayor_primero: bool, espera: bool
    ) -> list[dict[str, Any]]:
        orden = sorted(candidatos, key=lambda c: float(c["promedio"]), reverse=mayor_primero)
        return [
            {
                "clave": str(c["clave"]),
                "formato": str(c["formato"]),
                "pasa": espera,
                "datos": dict(c["datos"]),
            }
            for c in orden[:POR_LADO]
        ]

    return [*lado(buenos, True, True), *lado(malos, False, False)]


def leer(raiz: Path = RAIZ) -> list[dict[str, Any]]:
    try:
        datos = json.loads((raiz / ARCHIVO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [d for d in datos if isinstance(d, dict) and {"clave", "formato", "pasa", "datos"} <= set(d)]


def guardar(conjunto: Sequence[Mapping[str, Any]], raiz: Path = RAIZ) -> Path:
    ruta = raiz / ARCHIVO
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(list(conjunto), ensure_ascii=False, indent=1), encoding="utf-8")
    return ruta


def medir(conjunto: Sequence[Mapping[str, Any]], calificar: Calificar) -> Resultado:
    """Una llamada al crítico por guion. Un guion que el crítico no puede calificar cuenta como error."""
    errores: list[str] = []
    for caso in conjunto:
        try:
            paso = calificar(caso["datos"], str(caso["formato"]))
        except Exception:  # noqa: BLE001 - un guion que ya no se puede calificar es un fallo del cambio
            paso = not caso["pasa"]
        if paso != bool(caso["pasa"]):
            errores.append(str(caso["clave"]))
    return Resultado(len(conjunto), tuple(errores))


def con_el_critico(cfg: Mapping[str, Any], llamar: Callable[..., Any]) -> Calificar:
    """El crítico de verdad, sin plan de tomas (más barato) y sin historial: solo importa si pasa."""
    from fabrica.escritura import guiones, mensajes
    from fabrica.produccion.voz import quienes_con_invitados

    formatos = mensajes.leer_formatos()
    quienes = quienes_con_invitados(dict(cfg["voz"]))

    def calificar(datos: Mapping[str, Any], formato: str) -> bool:
        return guiones.criticar(datos, formatos[formato], cfg, quienes, llamar, con_lista=False).pasa

    return calificar
