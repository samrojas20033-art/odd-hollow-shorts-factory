"""Pantalla «Publicar» (PROMPT, Fase 6): qué video va cada día y a qué hora, sin IA.

De cada 4 Shorts producidos se publican los 2 mejores (por la nota combinada; los demás quedan de reserva). Dos
publicados seguidos no comparten narrador, familia ni forma de empezar cuando hay con qué evitarlo, y una parte 2
nunca sale antes que su parte 1. Los largos van miércoles y domingo (y viernes, si se subió a 3). Nada se publica
solo: esto solo ordena y sugiere."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

ARCHIVO = "ficha.json"
POR_DIA = 2
DE_CADA = 4  # producidos por cada día con 2 publicados
DIAS = 14  # hasta dónde se muestra el calendario


@dataclass(frozen=True)
class Ficha:
    """Lo que el calendario necesita saber de un video listo."""

    carpeta: str
    titulo: str
    nota: float = 0.0
    narra: str = ""
    familia: str = ""
    forma: str = ""
    comienzo: str = ""
    serie: str = ""  # clave de la historia cuando tiene parte 1 y parte 2
    parte: int = 0
    tipo: str = "short"  # short, episodio, antologia…


@dataclass(frozen=True)
class Entrada:
    dia: date
    hora: str
    ficha: Ficha


def comienzo_de(texto: str, palabras: int = 3) -> str:
    """Las primeras palabras de la primera frase, para no empezar dos seguidos igual."""
    return " ".join(re.findall(r"[a-z0-9']+", texto.lower())[:palabras])


def hacer_ficha(
    carpeta: str, guion: Mapping[str, Any], idea: Mapping[str, Any], nota: float, tipo: str = "short"
) -> Ficha:
    frases = guion.get("frases") or []
    primera = str(frases[0].get("texto", "")) if frases and isinstance(frases[0], Mapping) else ""
    return Ficha(
        carpeta=carpeta,
        titulo=str(guion.get("titulo", "")),
        nota=float(nota),
        narra=str(idea.get("narra", "")),
        familia=str(idea.get("familia", "")),
        forma=str(idea.get("forma", "")),
        comienzo=comienzo_de(primera),
        serie=str(idea.get("serie", "")),
        parte=int(idea.get("parte", 0) or 0),
        tipo=tipo,
    )


def guardar_ficha(destino: Path, ficha: Ficha) -> None:
    (destino / ARCHIVO).write_text(json.dumps(asdict(ficha), ensure_ascii=False, indent=1), encoding="utf-8")


def leer_ficha(carpeta: Path) -> Ficha:
    """La ficha de una carpeta de `salida/`. Los videos de antes del 9 dic 2026 no la tienen: valen con su título."""
    try:
        datos = json.loads((carpeta / ARCHIVO).read_text(encoding="utf-8"))
        campos = {k: datos[k] for k in Ficha.__dataclass_fields__ if k in datos}
        return Ficha(**{**campos, "carpeta": carpeta.name})
    except (OSError, ValueError, TypeError):
        try:
            titulo = (carpeta / "titulo.txt").read_text(encoding="utf-8").strip()
        except OSError:
            titulo = carpeta.name
        return Ficha(carpeta=carpeta.name, titulo=titulo)


def repartir(
    fichas: Sequence[Ficha], por_dia: int = POR_DIA, de_cada: int = DE_CADA
) -> tuple[list[Ficha], list[Ficha]]:
    """(los que se publican, la reserva): de cada 4 producidos, los 2 mejores. Una parte 1 o 2 arrastra a la otra."""
    if por_dia < 1 or de_cada < por_dia:
        raise ValueError("Se publican como mínimo 1 y como máximo todos los producidos")
    orden = sorted(fichas, key=lambda f: (-f.nota, f.carpeta))
    cupo = -(-len(orden) * por_dia // de_cada)  # hacia arriba
    publicar = orden[:cupo]
    series = {f.serie for f in publicar if f.serie}
    publicar += [f for f in orden[cupo:] if f.serie and f.serie in series]
    return publicar, [f for f in orden if f not in publicar]


def _choca(a: Ficha, b: Ficha) -> bool:
    return any(
        x and x == y for x, y in ((a.narra, b.narra), (a.familia, b.familia), (a.comienzo, b.comienzo))
    )


def ordenar(publicar: Sequence[Ficha], anterior: Ficha | None = None) -> list[Ficha]:
    """Los mejores primero, pero sin dos seguidos con el mismo narrador, familia o forma de empezar si hay otro que
    poner, y con la parte 1 antes que la parte 2."""
    quedan = sorted(publicar, key=lambda f: (-f.nota, f.carpeta))
    salida: list[Ficha] = []
    previo = anterior
    while quedan:
        puestas = {(f.serie, f.parte) for f in salida}
        libres = [
            f
            for f in quedan
            if not (f.serie and f.parte > 1 and (f.serie, f.parte - 1) not in puestas)
            or not any(o.serie == f.serie and o.parte == f.parte - 1 for o in quedan)
        ]
        candidatos = libres or quedan
        elegido = next((f for f in candidatos if previo is None or not _choca(previo, f)), candidatos[0])
        salida.append(elegido)
        quedan.remove(elegido)
        previo = elegido
    return salida


def dias_de_largos(tres_por_semana: bool = False, dias: Sequence[int] = (2, 6), tercero: int = 4) -> set[int]:
    return set(dias) | ({tercero} if tres_por_semana else set())


def calendario(
    shorts: Sequence[Ficha],
    largos: Sequence[Ficha],
    hoy: date,
    horas: Sequence[str] = ("12:00", "18:00"),
    hora_largos: str = "10:00",
    ocupados_hoy: int = 0,
    tres_largos: bool = False,
    anterior: Ficha | None = None,
    dias: int = DIAS,
) -> tuple[list[Entrada], list[Ficha]]:
    """(el calendario, la reserva). `shorts`: los Shorts listos sin publicar; `largos`: los largos listos, en el
    orden en que deben salir. `ocupados_hoy`: cuántos Shorts ya se publicaron o programaron para hoy."""
    if not horas:
        raise ValueError("Falta al menos una hora de publicación")
    publicar, reserva = repartir(shorts, por_dia=min(POR_DIA, len(horas)))
    cola = ordenar(publicar, anterior)
    entradas: list[Entrada] = []
    cola_largos = list(largos)
    tocan = dias_de_largos(tres_largos)
    for n in range(dias):
        dia = hoy + timedelta(days=n)
        libres = list(horas)[ocupados_hoy:] if n == 0 else list(horas)
        for hora in libres:
            if cola:
                entradas.append(Entrada(dia, hora, cola.pop(0)))
        if dia.weekday() in tocan and cola_largos:
            entradas.append(Entrada(dia, hora_largos, cola_largos.pop(0)))
    reserva = [*cola, *reserva]  # lo que no cupo en los días que se muestran también espera
    return sorted(entradas, key=lambda e: (e.dia, e.hora)), reserva
