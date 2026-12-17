"""La orden de «Hacer todo»: es la única cosa que pone a trabajar a la fábrica.

`runtime/ordenes.json` guarda cada vez que se pulsó el botón. La orden sin `terminada` es la que está en marcha: la
tarea de Windows solo trabaja si existe, así que al encender el PC no arranca nada salvo una tanda que quedó a medias.
Las ya terminadas guardan además el uso semanal del plan antes y después, para el medidor.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fabrica.cola import control
from fabrica.config import RAIZ, ahora

Orden = dict[str, Any]


def _ruta(raiz: Path) -> Path:
    return raiz / "runtime" / "ordenes.json"


def todas(raiz: Path = RAIZ) -> list[Orden]:
    """De la más vieja a la más nueva. Un archivo dañado cuenta como vacío: ante la duda, no producir."""
    try:
        datos = control.leer_json(_ruta(raiz))
    except (OSError, ValueError):
        return []
    return [o for o in datos if isinstance(o, dict) and o.get("tanda")] if isinstance(datos, list) else []


def activa(raiz: Path = RAIZ) -> Orden | None:
    ordenes = todas(raiz)
    return ordenes[-1] if ordenes and not ordenes[-1].get("terminada") else None


def crear(
    tanda: str,
    cuantos: int,
    apagar: bool,
    semana_antes: float | None,
    plan: str,
    raiz: Path = RAIZ,
    largos: int = 0,
) -> Orden:
    ordenes = todas(raiz)
    for vieja in ordenes:  # una medida que nadie contestó a tiempo ya no sirve
        vieja["medida_cerrada"] = True
        vieja["terminada"] = vieja.get("terminada") or ahora().isoformat(timespec="seconds")
    nueva: Orden = {
        "tanda": tanda,
        "cuantos": cuantos,
        "largos": largos,
        "apagar": apagar,
        "semana_antes": semana_antes,
        "plan": plan,
        "lanzada": ahora().isoformat(timespec="seconds"),
        "terminada": "",
        "listos": 0,
        "fallo": "",
        "semana_despues": None,
        "medida_cerrada": False,
    }
    control.guardar_json(_ruta(raiz), [*ordenes, nueva])
    return nueva


def _cambiar(raiz: Path, tanda: str, **campos: Any) -> None:
    ordenes = todas(raiz)
    for o in ordenes:
        if o["tanda"] == tanda:
            o.update(campos)
    control.guardar_json(_ruta(raiz), ordenes)


def poner_apagar(apagar: bool, raiz: Path = RAIZ) -> None:
    if o := activa(raiz):
        _cambiar(raiz, o["tanda"], apagar=apagar)


def terminar(tanda: str, listos: int, fallo: str = "", raiz: Path = RAIZ, largos_listos: int = 0) -> None:
    _cambiar(
        raiz,
        tanda,
        terminada=ahora().isoformat(timespec="seconds"),
        listos=listos,
        fallo=fallo,
        largos_listos=largos_listos,
    )


def medida_pendiente(raiz: Path = RAIZ) -> Orden | None:
    """La última tanda terminada a la que le falta el «Semana» de después (None si no hay nada que preguntar)."""
    ordenes = todas(raiz)
    if not ordenes:
        return None
    o = ordenes[-1]
    falta = o.get("terminada") and not o.get("medida_cerrada") and o.get("semana_antes") is not None
    return o if falta and o.get("listos") else None


def anotar_despues(tanda: str, semana: float | None, raiz: Path = RAIZ) -> None:
    """`None`: no se sabe (se salta la medida)."""
    _cambiar(raiz, tanda, semana_despues=semana, medida_cerrada=True)


def medidas(raiz: Path = RAIZ, tipo: str = "shorts") -> list[tuple[float, float, int, str]]:
    """Las tandas medidas de un solo tipo, para saber cuánto gasta cada Short o cada largo. Una tanda que mezcló
    Shorts y largos no sirve para medir ninguno de los dos y no cuenta."""
    salida: list[tuple[float, float, int, str]] = []
    for o in todas(raiz):
        if o.get("semana_antes") is None or o.get("semana_despues") is None:
            continue
        largos = int(o.get("largos", 0) or 0)
        if tipo == "shorts" and largos == 0:
            hechos = int(o.get("listos", 0))
        elif tipo == "largos" and largos > 0 and int(o.get("cuantos", 0) or 0) == 0:
            hechos = int(o.get("largos_listos", 0) or 0)
        else:
            continue
        salida.append((o["semana_antes"], o["semana_despues"], hechos, str(o.get("plan", ""))))
    return salida
