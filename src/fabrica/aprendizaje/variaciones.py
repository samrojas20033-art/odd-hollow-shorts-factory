"""Variaciones controladas (PROMPT, Fase 8): se prueba una sola cosa a la vez, en dos lados (A y B), repartidos por
turnos entre los videos nuevos de «Hacer todo». Cuando hay al menos 5 videos publicados de cada lado con resultado,
el resumen semanal dice cuál ganó y la prueba se cierra. Sin IA y sin llamadas.

Una variación es una regla de escritura en una línea para cada lado (por ejemplo, dos tipos de gancho). La regla
viaja al escritor como una línea más de su mensaje; nada más cambia. Mientras no haya una variación activa, este
módulo no hace nada. Se guarda en `memoria/variaciones.json`.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from fabrica import calculos_cierre
from fabrica.config import RAIZ

ARCHIVO = Path("memoria") / "variaciones.json"
LADOS = ("a", "b")


class ErrorVariacion(Exception):
    """Mensaje para mostrar tal cual."""


def leer(raiz: Path = RAIZ) -> dict[str, Any]:
    try:
        datos = json.loads((raiz / ARCHIVO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        datos = {}
    datos = datos if isinstance(datos, dict) else {}
    return {"activa": datos.get("activa"), "terminadas": list(datos.get("terminadas") or [])}


def _guardar(raiz: Path, datos: Mapping[str, Any]) -> None:
    ruta = raiz / ARCHIVO
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")


def empezar(raiz: Path, nombre: str, regla_a: str, regla_b: str, desde: str) -> dict[str, Any]:
    """Abre una prueba. Solo una a la vez: con dos cosas cambiando no se sabría cuál movió el resultado."""
    datos = leer(raiz)
    if datos["activa"]:
        raise ErrorVariacion(f"Ya hay una prueba en marcha («{datos['activa']['nombre']}»): una a la vez.")
    if not nombre.strip() or not regla_a.strip() or not regla_b.strip() or regla_a.strip() == regla_b.strip():
        raise ErrorVariacion("La prueba necesita un nombre y dos reglas distintas.")
    datos["activa"] = {
        "nombre": nombre.strip(),
        "a": regla_a.strip(),
        "b": regla_b.strip(),
        "desde": desde,
        "asignados": {},
    }
    _guardar(raiz, datos)
    return datos["activa"]


def asignar(raiz: Path, tanda: str, claves: Sequence[str]) -> dict[str, str]:
    """Reparte los videos nuevos de una tanda entre A y B por turnos (el lado con menos videos va primero).
    Devuelve clave → lado; vacío si no hay prueba activa."""
    datos = leer(raiz)
    activa = datos["activa"]
    if not activa:
        return {}
    asignados: dict[str, str] = activa["asignados"]
    nuevos: dict[str, str] = {}
    for clave in claves:
        donde = f"{tanda}/{clave}"
        if donde not in asignados:
            cuenta = {lado: sum(1 for v in asignados.values() if v == lado) for lado in LADOS}
            asignados[donde] = "a" if cuenta["a"] <= cuenta["b"] else "b"
        nuevos[clave] = asignados[donde]
    _guardar(raiz, datos)
    return nuevos


def regla_para(raiz: Path, tanda: str, clave: str) -> str:
    """La regla que le toca a ese video (vacío si no está en la prueba). La lee el escritor de guiones."""
    activa = leer(raiz)["activa"]
    lado = (activa or {}).get("asignados", {}).get(f"{tanda}/{clave}")
    return str(activa[lado]) if activa and lado in LADOS else ""


def _titulo(raiz: Path, donde: str) -> str:
    try:
        guion = json.loads((raiz / "runtime" / donde / "guion.json").read_text(encoding="utf-8"))
        return str(guion.get("titulo", ""))
    except (OSError, ValueError, AttributeError):
        return ""


def resultados(con: sqlite3.Connection, raiz: Path = RAIZ) -> dict[str, list[float]]:
    """El porcentaje visto de los videos publicados de cada lado (se emparejan por el título del guion)."""
    activa = leer(raiz)["activa"]
    vistos: dict[str, list[float]] = {"a": [], "b": []}
    if not activa:
        return vistos
    por_titulo = {
        str(f[0]): float(f[1])
        for f in con.execute(
            "SELECT v.titulo, r.visto_pct FROM resultados r JOIN videos v ON v.id = r.video_id"
        )
    }
    for donde, lado in activa["asignados"].items():
        titulo = _titulo(raiz, donde)
        if titulo in por_titulo and lado in vistos:
            vistos[lado].append(por_titulo[titulo])
    return vistos


def revisar(con: sqlite3.Connection, raiz: Path = RAIZ, hoy: str = "") -> str:
    """Una línea para el resumen semanal. Si ya hay 5 videos con resultado de cada lado, dice cuál ganó y cierra
    la prueba (queda en `terminadas`). Vacío si no hay prueba activa."""
    datos = leer(raiz)
    activa = datos["activa"]
    if not activa:
        return ""
    vistos = resultados(con, raiz)
    gana = calculos_cierre.variacion_que_gana(vistos["a"], vistos["b"])
    if gana is None:
        return (
            f"Prueba «{activa['nombre']}»: van {len(vistos['a'])} videos publicados del lado A y "
            f"{len(vistos['b'])} del B (hacen falta {calculos_cierre.VARIACION_VIDEOS_MIN} de cada uno)."
        )
    medias = {lado: sum(v) / len(v) for lado, v in vistos.items()}
    if gana == "empate":
        veredicto = "no hay diferencia clara"
    else:
        veredicto = f"gana {gana.upper()} («{activa[gana]}»)"
    datos["terminadas"].append(
        {k: activa[k] for k in ("nombre", "a", "b", "desde")}
        | {"hasta": hoy, "gana": gana, "media_a": round(medias["a"], 1), "media_b": round(medias["b"], 1)}
    )
    datos["activa"] = None
    _guardar(raiz, datos)
    return (
        f"Prueba «{activa['nombre']}» terminada: {veredicto}. Porcentaje visto promedio: A {medias['a']:.1f}%, "
        f"B {medias['b']:.1f}% ({len(vistos['a'])} y {len(vistos['b'])} videos)."
    )
