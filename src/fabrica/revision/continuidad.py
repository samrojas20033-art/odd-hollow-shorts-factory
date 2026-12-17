"""Continuidad entre tomas (PROMPT 5.6 y prueba 41), sin IA y solo con la librería estándar.

El código lleva el estado de cada personaje de una toma a otra: lo que tiene puesto (guantes) o en la mano
(`sostiene`) y la hora del día (`ambiente`). Nada aparece ni desaparece entre dos tomas seguidas del mismo
escenario sin algo que lo explique: una acción (`lanzar`, `atrapar`), decirlo en la toma (`"guantes": false` = se
los quita a la vista, `"suelta": true` = suelta lo que tenía) o un salto de tiempo marcado (texto de tiempo).

`llevar` corrige (la usa la lista de tomas hecha por la fábrica) y `revisar` solo avisa (cualquier lista)."""

from __future__ import annotations

import copy
import itertools
from collections.abc import Mapping, Sequence
from typing import Any

from fabrica.calculos import continuidad_ok, paso_de_hora_ok

Toma = Mapping[str, Any]
TEXTOS_DE_SALTO = {"noche": "THAT NIGHT", "atardecer": "LATER THAT DAY", "dia": "THE NEXT DAY"}
ACCIONES_QUE_EXPLICAN = ("lanzar", "atrapar")
LUCES_SIN_HORA = ("color", "fiesta")  # luz de interior: no es un cambio de hora


def _hora(toma: Toma, antes: str) -> str:
    """La hora de la toma. Con luz de color o de fiesta sigue siendo la que era (`antes`)."""
    ambiente = str(toma.get("ambiente", "dia"))
    if ambiente == "manana":  # la mañana y el día son el mismo día que avanza: no es un salto de tiempo
        return "dia"
    return antes if ambiente in LUCES_SIN_HORA else ambiente


def _salto(toma: Toma) -> bool:
    """¿La toma marca un salto de tiempo con un texto en pantalla?"""
    return any(x.get("tipo") == "texto_de_tiempo" for x in toma.get("pantalla", ()))


def _cosas(p: Mapping[str, Any]) -> list[str]:
    """Lo que el personaje lleva en esta toma, como etiquetas (`vera:guantes`, `gus:pizza`)."""
    cosas = [f"{p['id']}:guantes"] if p.get("guantes") else []
    if p.get("sostiene"):
        cosas.append(f"{p['id']}:{p['sostiene']}")
    return cosas


def _explicado(
    antes: Toma, toma: Toma, pid: str, previo: Mapping[str, Any], p: Mapping[str, Any]
) -> list[str]:
    """Qué cambios de `pid` entre las dos tomas tienen una acción que los explique."""
    explicado: list[str] = []
    if "guantes" in p and bool(p["guantes"]) != bool(previo.get("guantes")):
        explicado.append(f"{pid}:guantes")  # la toma lo dice: se los pone o se los quita a la vista
    accion = any(
        a.get("id") in ACCIONES_QUE_EXPLICAN and a.get("quien") == pid
        for t in (antes, toma)
        for a in t.get("acciones", ())
    )
    if accion or p.get("suelta"):
        explicado += [f"{pid}:{x['sostiene']}" for x in (previo, p) if x.get("sostiene")]
    return explicado


def revisar(tomas: Sequence[Toma]) -> list[str]:
    """Problemas de continuidad entre tomas seguidas (lista vacía = bien)."""
    problemas: list[str] = []
    hora = _hora(tomas[0], "dia") if tomas else "dia"
    for n, (antes, toma) in enumerate(itertools.pairwise(tomas), start=2):
        salto = _salto(toma)
        previa, hora = hora, _hora(toma, hora)
        if not paso_de_hora_ok(previa, hora, salto):
            problemas.append(
                f"Toma {n}: pasa de «{antes.get('ambiente', 'dia')}» a «{toma.get('ambiente', 'dia')}» de un corte "
                'a otro; falta un texto de tiempo (por ejemplo "That night…").'
            )
        if salto or antes.get("escenario") != toma.get("escenario"):
            continue
        previos = {p["id"]: p for p in antes.get("personajes", ())}
        for p in toma.get("personajes", ()):
            previo = previos.get(p["id"])
            if previo is None:
                continue  # no estaba en la toma anterior: llega como llegue
            explicado = _explicado(antes, toma, p["id"], previo, p)
            if not continuidad_ok(_cosas(previo), _cosas(p), explicado):
                cambia = sorted((set(_cosas(previo)) ^ set(_cosas(p))) - set(explicado))
                problemas.append(
                    f"Toma {n}: cambia sin explicación ({', '.join(cambia)}): falta la acción que lo pone, lo quita "
                    "o lo suelta, o un salto de tiempo."
                )
    return problemas


def llevar(
    tomas: Sequence[Toma], tomas_que_sostienen: Sequence[str] = ()
) -> tuple[list[dict[str, Any]], list[str]]:
    """Copia de las tomas con el estado llevado de una a la siguiente, y lo que se corrigió.

    Un personaje conserva los guantes y lo que tiene en la mano hasta que una toma diga otra cosa, él lo lance o
    cambie el escenario. Un cambio de hora sin marca recibe su texto de tiempo. `tomas_que_sostienen`: tipos de toma
    donde un objeto en la mano se ve (en las demás solo se lleva si la toma es de acción)."""
    salida = [copy.deepcopy(dict(t)) for t in tomas]
    cambios: list[str] = []
    estado: dict[str, dict[str, Any]] = {}
    escenario, ambiente = None, "dia"
    for n, toma in enumerate(salida, start=1):
        ahora = _hora(toma, ambiente)
        if n > 1 and ahora != ambiente and not _salto(toma):
            toma.setdefault("pantalla", []).append(
                {"tipo": "texto_de_tiempo", "texto": TEXTOS_DE_SALTO.get(ahora, "LATER"), "en_s": 0.0}
            )
            cambios.append(f"Toma {n}: se agregó el texto de tiempo «{TEXTOS_DE_SALTO.get(ahora, 'LATER')}».")
        if toma.get("escenario") != escenario or _salto(toma):
            estado = {}
        escenario, ambiente = toma.get("escenario"), ahora
        de_accion = bool(toma.get("acciones") or toma.get("efectos") or toma.get("camara_mov")) or any(
            "en" in p for p in toma.get("personajes", ())
        )
        cabe = de_accion or not tomas_que_sostienen or toma.get("tipo") in tomas_que_sostienen
        for p in toma.get("personajes", ()):
            previo = estado.get(p["id"], {})
            if "guantes" not in p and previo.get("guantes"):
                p["guantes"] = True
                cambios.append(f"Toma {n}: {p['id']} sigue con los guantes puestos.")
            suelta = bool(p.get("suelta"))
            if not suelta and "sostiene" not in p and previo.get("sostiene") == "letrero":
                p["suelta"] = suelta = True  # el letrero en la mano se muestra una sola vez
            if not suelta and "sostiene" not in p and previo.get("sostiene") and cabe:
                p["sostiene"] = previo["sostiene"]
                if previo.get("letrero"):
                    p["letrero"] = previo["letrero"]
                cambios.append(f"Toma {n}: {p['id']} sigue con «{previo['sostiene']}» en la mano.")
            lanza = any(
                a.get("id") == "lanzar" and a.get("quien") == p["id"] for a in toma.get("acciones", ())
            )
            estado[p["id"]] = {
                "guantes": bool(p.get("guantes")),
                "sostiene": None if lanza or suelta else p.get("sostiene", previo.get("sostiene")),
                "letrero": None if lanza or suelta else p.get("letrero", previo.get("letrero")),
            }
    return salida, cambios
