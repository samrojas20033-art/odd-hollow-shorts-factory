"""«Qué está funcionando» (PROMPT, Fase 8; sin IA): cruza lo que tenía cada video publicado (formato, quién narra,
técnicas de comedia) con cuánto se vio, y deja un resumen corto en `prompts/que_funciona.md`, que entra como un dato
más al mensaje de las ideas. Con pocos videos no dice nada: tres casos no son una tendencia."""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from pathlib import Path

from fabrica.config import RAIZ

RUTA = RAIZ / "prompts" / "que_funciona.md"
VIDEOS_MIN = 10  # publicados con resultados antes de decir algo
POR_VALOR_MIN = 3  # videos con ese valor para que cuente
DIFERENCIA_MIN = 5.0  # puntos de porcentaje visto sobre o bajo el promedio del canal
NOMBRES = {"formato": "formato", "narra": "narrador", "tecnica": "técnica de comedia"}


def cruces(con: sqlite3.Connection) -> tuple[float, dict[str, dict[str, list[float]]]]:
    """(promedio del canal, {dimensión: {valor: [porcentajes vistos]}}) de los videos publicados con resultados."""
    filas = con.execute(
        "SELECT r.visto_pct AS visto, m.formato AS formato, m.narra AS narra, m.tecnicas AS tecnicas "
        "FROM resultados r JOIN videos v ON v.id = r.video_id JOIN memoria_guiones m ON m.titulo = v.titulo "
        "WHERE m.version = (SELECT MAX(version) FROM memoria_guiones x WHERE x.clave = m.clave)"
    ).fetchall()
    por: dict[str, dict[str, list[float]]] = {d: defaultdict(list) for d in NOMBRES}
    vistos: list[float] = []
    for f in filas:
        visto = float(f["visto"])
        vistos.append(visto)
        for dimension in ("formato", "narra"):
            if f[dimension]:
                por[dimension][str(f[dimension])].append(visto)
        try:
            tecnicas = json.loads(f["tecnicas"] or "[]")
        except ValueError:
            tecnicas = []
        for tecnica in tecnicas:
            por["tecnica"][str(tecnica)].append(visto)
    return (sum(vistos) / len(vistos) if vistos else 0.0), {d: dict(v) for d, v in por.items()}


def resumen(con: sqlite3.Connection) -> str:
    """Hasta 6 renglones: lo que retiene más y menos que el promedio del canal. «» si aún no hay datos."""
    promedio, por = cruces(con)
    total = max(
        (sum(len(v) for v in valores.values()) for valores in (por["formato"], por["narra"])), default=0
    )
    if total < VIDEOS_MIN:
        return ""
    arriba: list[tuple[float, str]] = []
    abajo: list[tuple[float, str]] = []
    for dimension, valores in por.items():
        for valor, vistos in valores.items():
            if len(vistos) < POR_VALOR_MIN:
                continue
            diferencia = sum(vistos) / len(vistos) - promedio
            texto = f"{NOMBRES[dimension]} «{valor}» ({len(vistos)} videos, {sum(vistos) / len(vistos):.0f}% visto)"
            if diferencia >= DIFERENCIA_MIN:
                arriba.append((diferencia, texto))
            elif diferencia <= -DIFERENCIA_MIN:
                abajo.append((diferencia, texto))
    if not arriba and not abajo:
        return ""
    lineas = [f"En el canal, el video promedio se ve hasta el {promedio:.0f}%. Con los videos ya publicados:"]
    lineas += [f"- Retiene más: {texto}." for _, texto in sorted(arriba, reverse=True)[:3]]
    lineas += [f"- Retiene menos: {texto}." for _, texto in sorted(abajo)[:3]]
    return "\n".join(lineas)


def escribir(con: sqlite3.Connection, ruta: Path = RUTA) -> str:
    texto = resumen(con)
    if texto or ruta.is_file():
        ruta.write_text(texto + ("\n" if texto else ""), encoding="utf-8")
    return texto
