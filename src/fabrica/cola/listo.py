"""La carpeta «Listo» de un video (sección 7): el video, la portada y los textos para publicarlo a mano. Sin IA.

`salida/<fecha>_<número>_<título>/`; el título se limpia (solo letras, números y guiones) antes de usarlo como nombre.
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import subprocess
import unicodedata
from collections.abc import Collection, Mapping
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fabrica import calculos
from fabrica.cola import publicacion
from fabrica.config import ahora

HASHTAGS = ("#shorts", "#animation", "#inthistown", "#storytime", "#oddhollow")
ETIQUETAS = (
    "odd hollow",
    "in this town",
    "in this town everyone",
    "animated story",
    "funny animation",
    "storytime",
)
POR_FAMILIA = {
    "dinero": "money story",
    "presencia": "monster story",
    "ley": "crazy law",
    "poder": "superpower story",
    "fisica": "weird physics",
    "misterio": "mystery story",
}


def nombre_seguro(titulo: str) -> str:
    sin_tildes = unicodedata.normalize("NFKD", titulo).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", sin_tildes.lower()).strip("-")[:40] or "video"


def textos(guion: Mapping[str, Any], familia: str = "", anterior: str = "") -> dict[str, str]:
    """Nombre de archivo → contenido, para un guion."""
    titulo = " ".join(str(guion.get("titulo", "")).split())
    comentario = " ".join(str(guion.get("comentario_fijado", "")).split())
    pregunta = re.sub(r"\s*#\w+", "", comentario).strip()
    hashtags = " ".join(HASHTAGS)
    familia = familia or str(guion.get("familia", ""))
    etiquetas = [titulo.lower(), *ETIQUETAS, *([POR_FAMILIA[familia]] if familia in POR_FAMILIA else [])]
    resumen = " ".join(str(guion.get("resumen", "")).split())
    # nunca #roblox ni nombres de juegos en lo que se publica (usuario, 8 dic 2026)
    titulo, resumen = calculos.sin_marcas(titulo), calculos.sin_marcas(resumen)
    comentario, pregunta = calculos.sin_marcas(comentario), calculos.sin_marcas(pregunta)
    etiquetas = [e for x in etiquetas if (e := calculos.sin_marcas(x))]
    return {
        "titulo.txt": titulo + "\n",
        "descripcion.txt": f"{resumen}\n\n{pregunta}\n\n{hashtags}\n",
        "hashtags.txt": hashtags + "\n",
        "etiquetas.txt": ", ".join(dict.fromkeys(etiquetas)) + "\n",
        "comentario_fijado.txt": (comentario or "What would you do in this town?") + "\n",
        "video_relacionado.txt": (anterior or "Ninguno todavía: es el primero de la serie.") + "\n",
    }


def publicar_txt(dia: date | None, hora: str, mejor: int = 0) -> str:
    """`mejor`: 1 o 2 si es de los 2 mejores del día. Sin fecha: queda de reserva."""
    marca = f"*** DE LOS 2 MEJORES DEL DIA (el número {mejor}): publicar ***\n\n" if mejor else ""
    cuando = (
        f"Fecha y hora sugeridas: {dia.isoformat()} a las {hora}"
        if dia
        else "RESERVA: no está entre los 2 mejores del día. Súbelo solo si te gusta, sin fecha fija."
    )
    return (
        f"{marca}{cuando}\n\n"
        "Al subirlo a YouTube:\n"
        "1. Título, descripción y etiquetas: copiarlos de titulo.txt, descripcion.txt y etiquetas.txt.\n"
        "2. Audiencia: marcar «No, no es contenido para niños».\n"
        "3. «Contenido alterado»: responder «No» (es animación claramente irreal).\n"
        "4. Fijar el comentario de comentario_fijado.txt.\n"
        "5. Poner el video relacionado de video_relacionado.txt.\n"
        "6. Si otra red lo pide: es animación hecha con ayuda de IA.\n"
    )


def siguiente_fecha(salida: Path, hoy: date, sin: Collection[Path] = ()) -> date:
    """El primer día libre para publicar: el que sigue a la última fecha ya sugerida o usada (o a hoy)."""
    ultima = hoy
    for carpeta in salida.glob(f"{publicacion.PUBLICADOS}/*"):  # los ya subidos ocupan su día de verdad
        try:
            if subido := publicacion.leer_subido(carpeta):
                ultima = max(ultima, subido[1].date())
        except (OSError, ValueError):
            continue
    for archivo in salida.glob("*/publicar.txt"):
        if archivo.parent in sin or (archivo.parent / "NO_PUBLICAR.txt").is_file():
            continue
        if m := re.search(r"sugeridas: (\d{4}-\d{2}-\d{2})", archivo.read_text(encoding="utf-8")):
            ultima = max(ultima, date.fromisoformat(m.group(1)))
    return ultima + timedelta(days=1)


def marcar_mejores(
    carpetas: Mapping[Path, float], salida: Path, hoy: date, hora: str, cuantos: int = 2
) -> list[Path]:
    """Reescribe `publicar.txt` de los videos del día: los `cuantos` con más puntos llevan marca y fecha."""
    orden = sorted(carpetas, key=lambda c: (-carpetas[c], c.name))
    dia = siguiente_fecha(salida, hoy, set(orden))
    for i, carpeta in enumerate(orden):
        texto = (
            publicar_txt(dia + timedelta(days=i), hora, i + 1) if i < cuantos else publicar_txt(None, hora)
        )
        (carpeta / "publicar.txt").write_text(texto, encoding="utf-8")
    return orden[:cuantos]


def empacar(
    carpeta: Path,
    salida: Path,
    numero: int,
    ffmpeg: str | None,
    hora: str = "18:00",
    familia: str = "",
    anterior: str = "",
    hoy: date | None = None,
    puesto: int | None = None,
    segundo_portada: float = 1.0,
    letrero_portada: str = "",
    fuente: Path | None = None,
) -> Path:
    """Copia el video terminado de `carpeta` a `salida/` con sus textos. Devuelve la carpeta «Listo».
    `segundo_portada`: de qué momento del video sale la portada (el plano póster, si su interruptor está encendido).
    `letrero_portada`: texto que se escribe encima (variante del plano póster con gigante o poder)."""
    video = carpeta / "final.mp4"
    if not video.is_file():
        raise FileNotFoundError(f"No hay video final en {carpeta}.")
    guion = json.loads((carpeta / "guion.json").read_text(encoding="utf-8"))
    hoy = hoy or ahora().date()
    destino = salida / f"{hoy.isoformat()}_{numero:02d}_{nombre_seguro(str(guion.get('titulo', '')))}"
    base, n = destino.name, 2  # sin repetir el nombre de uno ya publicado o descartado
    while any(
        (salida / s / destino.name).exists() for s in (publicacion.PUBLICADOS, publicacion.DESCARTADOS)
    ):
        destino, n = salida / f"{base}_{n}", n + 1
    destino.mkdir(parents=True, exist_ok=True)
    shutil.copy2(video, destino / "video.mp4")
    for nombre, contenido in textos(guion, familia, anterior).items():
        (destino / nombre).write_text(contenido, encoding="utf-8")
    from fabrica.canal import retencion

    retencion.guardar_palabras(carpeta, destino)  # para decir después qué se decía donde se fue la gente
    # un video por día a la hora de siempre, empezando mañana
    (destino / "publicar.txt").write_text(
        publicar_txt(hoy + timedelta(days=puesto or numero), hora), encoding="utf-8"
    )
    if ffmpeg:
        subprocess.run(
            [ffmpeg, "-y", "-loglevel", "error", "-ss", f"{max(0.0, segundo_portada):.2f}", "-i", str(video), "-frames:v", "1",
             str(destino / "portada.png")],
            check=False,
            timeout=120,
        )  # fmt: skip
        if letrero_portada and fuente and (destino / "portada.png").is_file():
            from fabrica.produccion import poster

            poster.escribir_letrero(destino / "portada.png", letrero_portada, fuente)
    return destino


def anotar_listo(con: sqlite3.Connection, guion: Mapping[str, Any], carpeta: str | None = None) -> int:
    """Deja el video en la base de datos como «Listo» (lo muestra el panel). Rehacerlo no lo duplica."""
    titulo = str(guion.get("titulo", ""))
    ya = con.execute(
        "SELECT id FROM videos WHERE titulo=? AND estado IN ('Listo', 'Aprobado')", (titulo,)
    ).fetchone()
    if ya:
        con.execute("UPDATE videos SET carpeta=COALESCE(?, carpeta) WHERE id=?", (carpeta, ya["id"]))
        con.commit()
        return int(ya["id"])
    frases = guion.get("frases") or [{}]
    cursor = con.execute(
        "INSERT INTO videos(titulo, estado, paso, formato, tipo_final, personaje, escenario, creado, carpeta) "
        "VALUES (?, 'Listo', 'exportar', ?, ?, ?, ?, ?, ?)",
        (
            titulo,
            guion.get("formato"),
            guion.get("tipo_final"),
            frases[0].get("quien"),
            (guion.get("escenarios") or [None])[0],
            ahora().isoformat(timespec="seconds"),
            carpeta,
        ),
    )
    con.commit()
    return int(cursor.lastrowid or 0)
