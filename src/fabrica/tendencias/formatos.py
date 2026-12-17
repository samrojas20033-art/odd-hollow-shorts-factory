"""Detector de formatos nuevos (sin IA): si 5 o más títulos empiezan igual, se propone un formato.

detectado (lo vio el código) → escrito (Opus lo describe en la siguiente llamada de ideas, sin llamada extra) →
aprobado o descartado por el usuario. Solo un formato aprobado se usa. Los textos de YouTube y de Claude son datos:
el nombre del archivo lo arma el código y el texto se limpia antes de guardarlo.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

import yaml

from fabrica import calculos
from fabrica.escritura import mensajes

PREFIJO = "tendencia_"
CARPETA = mensajes.PROMPTS / "formatos"
COMIENZO_MAX = 60
NOMBRE_MAX = 60
TEXTO_MIN, TEXTO_MAX = 100, 1500


def detectar(
    con: sqlite3.Connection, titulos: Sequence[str], conocidos: Sequence[str], momento: datetime
) -> list[str]:
    """Guarda los comienzos nuevos y devuelve cuáles son."""
    nuevos: list[str] = []
    for comienzo, cuantos in calculos.comienzos_repetidos(titulos):
        comienzo = comienzo[:COMIENZO_MAX]
        if any(comienzo.startswith(c) or c.startswith(comienzo) for c in conocidos):
            continue
        antes = con.execute("SELECT id FROM formatos_propuestos WHERE comienzo=?", (comienzo,)).fetchone()
        if antes:
            con.execute("UPDATE formatos_propuestos SET cuantos=? WHERE id=?", (cuantos, antes["id"]))
            continue
        con.execute(
            "INSERT INTO formatos_propuestos(comienzo, cuantos, fecha) VALUES(?,?,?)",
            (comienzo, cuantos, momento.isoformat(timespec="seconds")),
        )
        nuevos.append(comienzo)
    con.commit()
    return nuevos


def propuestas(con: sqlite3.Connection, *estados: str) -> list[sqlite3.Row]:
    marcas = ",".join("?" * len(estados))
    return con.execute(
        f"SELECT * FROM formatos_propuestos WHERE estado IN ({marcas}) ORDER BY cuantos DESC, id",
        estados,
    ).fetchall()


def _limpio(texto: str, maximo: int) -> str:
    """Sin renglones «---» (partirían el encabezado del archivo) ni marcas."""
    renglones = [re.sub(r"[<>`]", "", r).rstrip() for r in str(texto).splitlines()]
    limpio = "\n".join(r for r in renglones if not r.strip().startswith("---"))
    return re.sub(r"-{3,}", "-", limpio).strip()[:maximo]


def guardar_escrito(con: sqlite3.Connection, ident: int, nombre: str, texto: str) -> None:
    if len(str(texto).strip()) < TEXTO_MIN:  # muy pobre: sigue «detectado» y se pide otra vez
        return
    con.execute(
        "UPDATE formatos_propuestos SET estado='escrito', nombre=?, texto=? WHERE id=? AND estado='detectado'",
        (" ".join(_limpio(nombre, NOMBRE_MAX).split()), _limpio(texto, TEXTO_MAX), ident),
    )
    con.commit()


def aprobar(con: sqlite3.Connection, ident: int, carpeta: Path = CARPETA) -> Path:
    """Crea `prompts/formatos/tendencia_N.md` (marcado «en tendencia») con las medidas del formato del pueblo."""
    fila = con.execute(
        "SELECT * FROM formatos_propuestos WHERE id=? AND estado='escrito'", (ident,)
    ).fetchone()
    if fila is None:
        raise ValueError("Ese formato todavía no está escrito: se escribe en la próxima tanda de ideas.")
    base = mensajes.leer_formato(carpeta / "en_este_pueblo.md")
    nombre = f"{PREFIJO}{int(ident)}"
    cabeza = {
        "id": nombre,
        "nombre": fila["nombre"] or nombre,
        "duracion": base.duracion,
        "ritmo": base.ritmo,
        "palabras": list(base.palabras or (240, 310)),
        "en_tendencia": True,
        "finales": list(base.finales),
    }
    ruta = carpeta / f"{nombre}.md"
    ruta.write_text(
        "---\n"
        + yaml.safe_dump(cabeza, allow_unicode=True, sort_keys=False)
        + "---\n"
        + f"# {cabeza['nombre']}\n\nLa primera frase empieza como: «{fila['comienzo']}».\n\n{fila['texto']}\n",
        encoding="utf-8",
    )
    try:
        mensajes.leer_formato(ruta)  # mal escrito, rompería las ideas y los guiones de todas las tandas
    except mensajes.ErrorMensaje:
        ruta.unlink()
        raise
    con.execute("UPDATE formatos_propuestos SET estado='aprobado' WHERE id=?", (ident,))
    con.commit()
    return ruta


def descartar(con: sqlite3.Connection, ident: int) -> None:
    con.execute("UPDATE formatos_propuestos SET estado='descartado' WHERE id=?", (ident,))
    con.commit()


def aprobados(carpeta: Path = CARPETA) -> list[str]:
    return sorted(r.stem for r in carpeta.glob(f"{PREFIJO}*.md"))
