"""Los videos largos dentro de «Hacer todo» (PROMPT, Fases 6 y 7): cuántos se pidieron, cuáles quedaron a medias y
cuánto suman al tiempo y al uso de la tanda. No hay botón aparte: se hacen en la misma tanda, después de los Shorts.

Los pedidos viven en `runtime/largos/pedidos.json`; cada largo trabaja en `runtime/largos/<clave>/`."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fabrica.cola import control
from fabrica.config import RAIZ, ahora

# Encendido el 12 dic 2026 (decisión 143): el episodio completo y la antología se hicieron enteros y el revisor de fin
# de Fase 7 pasó. Apagado, la casilla de largos del panel se ve, pero no deja pedir.
DISPONIBLE = True
LARGOS_MAX = 6
SEGUNDOS_POR_LARGO = (
    3600  # medido el 12 dic 2026: 59 minutos el episodio completo; después manda el promedio propio
)
LLAMADAS = {"episodio": 4, "antologia": 5}  # PROMPT, sección 5, «Llamadas por tanda»
ESTADOS_ABIERTOS = ("pedido", "haciendo", "pausado")

Largo = dict[str, Any]


def _ruta(raiz: Path) -> Path:
    return raiz / "runtime" / "largos" / "pedidos.json"


def todos(raiz: Path = RAIZ) -> list[Largo]:
    """Del más viejo al más nuevo. Un archivo dañado cuenta como vacío: ante la duda, no producir."""
    try:
        datos = control.leer_json(_ruta(raiz))
    except (OSError, ValueError):
        return []
    return [p for p in datos if isinstance(p, dict) and p.get("clave")] if isinstance(datos, list) else []


def pendientes(raiz: Path = RAIZ) -> list[Largo]:
    """Los largos pedidos que no han llegado a «listo» ni a «error» (cuentan dentro del número que se pida)."""
    return [p for p in todos(raiz) if p.get("estado") in ESTADOS_ABIERTOS]


def listos(raiz: Path = RAIZ) -> list[Largo]:
    """Los largos terminados que todavía no se han publicado."""
    return [p for p in todos(raiz) if p.get("estado") == "listo" and not p.get("publicado")]


def pedir(cuantos: int, tanda: str, raiz: Path = RAIZ) -> list[Largo]:
    """Deja pedidos `cuantos` largos para esta tanda: primero los que quedaron a medias y, si faltan, nuevos.
    Devuelve los que entran."""
    if not 0 <= cuantos <= LARGOS_MAX:
        raise ValueError(f"Pide entre 0 y {LARGOS_MAX} videos largos.")
    lista = todos(raiz)
    entran = [p for p in lista if p.get("estado") in ESTADOS_ABIERTOS][:cuantos]
    for p in entran:
        p["tanda"] = tanda
    usadas = {p["clave"] for p in lista}
    n = len(lista)
    while len(entran) < cuantos:
        n += 1
        clave = f"largo_{n:03d}"
        if clave in usadas:
            continue
        nuevo: Largo = {
            "clave": clave,
            "tipo": "",  # lo decide el calendario al empezar: episodio, antologia o antologia_de_pueblos
            "estado": "pedido",
            "tanda": tanda,
            "pedido": ahora().isoformat(timespec="seconds"),
        }
        lista.append(nuevo)
        entran.append(nuevo)
    if cuantos:
        control.guardar_json(_ruta(raiz), lista)
    return entran


def cambiar(clave: str, raiz: Path = RAIZ, **campos: Any) -> None:
    lista = todos(raiz)
    for p in lista:
        if p["clave"] == clave:
            p.update(campos)
    control.guardar_json(_ruta(raiz), lista)


def segundos_por_largo(raiz: Path = RAIZ) -> float:
    """El promedio de los últimos largos terminados; sin ninguno, el valor de partida."""
    tiempos = [float(p["segundos"]) for p in todos(raiz) if p.get("estado") == "listo" and p.get("segundos")][
        -4:
    ]
    return sum(tiempos) / len(tiempos) if tiempos else SEGUNDOS_POR_LARGO


def llamadas_reservadas(cuantos: int, tipo: str = "antologia") -> int:
    """Lo que reserva cada largo (un episodio 4, una antología 5). Sin saber el tipo, se reserva lo más alto."""
    return max(cuantos, 0) * LLAMADAS.get(tipo, max(LLAMADAS.values()))
