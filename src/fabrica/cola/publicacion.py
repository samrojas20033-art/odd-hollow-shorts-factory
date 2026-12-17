"""Seguimiento de publicación: Listo → Aprobado → Programado → Publicado, o Descartado.

El usuario deja `subido.txt` (`url=…` y `programado=…`) en la carpeta del video; `sincronizar` lo detecta, guarda el
enlace y mueve la carpeta. Aquí **nunca se borra** un video ni su carpeta: solo se cambia de sitio con un renombrado,
que o se hace entero o no se hace.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from fabrica import calculos
from fabrica.config import BOGOTA, ahora

LISTO, APROBADO, PROGRAMADO, PUBLICADO = "Listo", "Aprobado", "Programado", "Publicado"
RECHAZADO = "Rechazado"  # así se guarda; en pantalla se llama «Descartado»
ESTADOS = (LISTO, APROBADO, PROGRAMADO, PUBLICADO, RECHAZADO)
NOMBRES = {RECHAZADO: "Descartado"}
PUBLICADOS, DESCARTADOS = "publicados", "descartados"
ARCHIVOS_SUBIDO = ("subido.txt", "subido.txt.txt")  # el Bloc de notas a veces repite la terminación
DOMINIOS = ("youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "studio.youtube.com")


def nombre(estado: str) -> str:
    return NOMBRES.get(estado, estado)


def leer_fecha(texto: str) -> datetime:
    """«2026-12-09 18:00», «9/12/2026 6:00 p. m.»… siempre en hora de Colombia."""
    limpio = " ".join(texto.lower().replace("a las", " ").replace(",", " ").split())
    tarde = re.search(r"\s*([ap])\.?\s?m\.?$", limpio)
    if tarde:
        limpio = limpio[: tarde.start()]
    partes = re.fullmatch(
        r"(?:(\d{4})-(\d{1,2})-(\d{1,2})|(\d{1,2})[/-](\d{1,2})[/-](\d{4}))[ t](\d{1,2}):(\d{2})(?::\d{2})?",
        limpio,
    )
    if not partes:
        raise ValueError(f"No entiendo la fecha «{texto}»: escríbela así: 2026-12-09 18:00")
    a1, m1, d1, d2, m2, a2, hora, minuto = partes.groups()
    hora = int(hora)
    if tarde:
        hora = hora % 12 + (12 if tarde[1] == "p" else 0)
    return datetime(int(a1 or a2), int(m1 or m2), int(d1 or d2), hora, int(minuto), tzinfo=BOGOTA)


def leer_subido(carpeta: Path) -> tuple[str, datetime] | None:
    """(enlace, cuándo) de `subido.txt`; None si no existe. ValueError si está mal escrito."""
    ruta = next((carpeta / n for n in ARCHIVOS_SUBIDO if (carpeta / n).is_file()), None)
    if ruta is None:
        return None
    crudo = ruta.read_bytes()
    texto = crudo.decode("utf-16" if crudo[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig", "replace")
    datos = {}
    for linea in texto.splitlines():
        clave, igual, valor = linea.partition("=")
        if igual:
            datos[clave.strip().lower()] = valor.strip()
    url, cuando = datos.get("url", ""), datos.get("programado", "")
    partes = urlsplit(url)
    if partes.scheme != "https" or partes.netloc.lower() not in DOMINIOS or len(url) > 200:
        raise ValueError("Falta la línea url= con un enlace de YouTube que empiece por https://")
    if not cuando:
        raise ValueError("Falta la línea programado= con la fecha y la hora")
    return url, leer_fecha(cuando)


def ubicar(salida: Path, carpeta: str) -> Path | None:
    """Dónde está hoy la carpeta de un video (en `salida/`, en publicados o en descartados)."""
    if carpeta in ("", ".", "..") or Path(carpeta).name != carpeta:
        return None
    for base in (salida, salida / PUBLICADOS, salida / DESCARTADOS):
        if (base / carpeta).is_dir():
            return base / carpeta
    return None


def mover(origen: Path, destino_base: Path) -> Path:
    """Cambia la carpeta de sitio sin pisar nada. Si algo la tiene abierta, falla y queda donde estaba."""
    if origen.parent == destino_base:
        return origen
    destino_base.mkdir(parents=True, exist_ok=True)
    destino, n = destino_base / origen.name, 2
    while destino.exists():
        destino, n = destino_base / f"{origen.name}_{n}", n + 1
    origen.rename(destino)
    return destino


def _carpetas(salida: Path) -> list[Path]:
    bases = (salida, salida / PUBLICADOS, salida / DESCARTADOS)
    return [d for base in bases for d in sorted(base.glob("*")) if (d / "titulo.txt").is_file()]


def _completar_carpetas(con: sqlite3.Connection, salida: Path) -> None:
    """A los videos de antes les falta saber su carpeta: se busca por el título."""
    por_titulo: dict[str, list[str]] = {}
    for d in _carpetas(salida):
        por_titulo.setdefault((d / "titulo.txt").read_text(encoding="utf-8").strip(), []).append(d.name)
    usadas = {f["carpeta"] for f in con.execute("SELECT carpeta FROM videos WHERE carpeta IS NOT NULL")}
    filas = con.execute("SELECT id, titulo FROM videos WHERE carpeta IS NULL ORDER BY id DESC").fetchall()
    for f in filas:
        titulo = " ".join(str(f["titulo"]).split())
        libres = [
            c for t in (titulo, calculos.sin_marcas(titulo)) for c in por_titulo.get(t, []) if c not in usadas
        ]
        if libres:
            con.execute("UPDATE videos SET carpeta=? WHERE id=?", (libres[-1], f["id"]))
            usadas.add(libres[-1])


def sincronizar(con: sqlite3.Connection, salida: Path, momento: datetime | None = None) -> list[str]:
    """Pone al día estados y carpetas. Devuelve lo que no se pudo hacer, para mostrarlo. Se puede repetir."""
    momento = momento or ahora()
    avisos: list[str] = []
    _completar_carpetas(con, salida)
    # un 👍 dado antes de que existiera «Aprobado»
    con.execute(
        "UPDATE videos SET estado=? WHERE estado=? AND id IN "
        "(SELECT video_id FROM votos WHERE origen='usuario' AND bueno=1)",
        (APROBADO, LISTO),
    )
    marcas = ",".join("?" * len(ESTADOS))
    filas = con.execute(
        f"SELECT id, estado, carpeta FROM videos WHERE estado IN ({marcas})", ESTADOS
    ).fetchall()
    for f in filas:
        carpeta = ubicar(salida, f["carpeta"] or "")
        if carpeta is None:
            continue
        estado = str(f["estado"])
        try:
            subido = leer_subido(carpeta)
        except (OSError, ValueError) as e:
            avisos.append(f"{carpeta.name}/subido.txt: {e}")
            continue
        try:
            if subido:
                url, cuando = subido
                estado = PROGRAMADO if cuando > momento else PUBLICADO
                con.execute(
                    "UPDATE videos SET estado=?, link=?, programado=? WHERE id=?",
                    (estado, url, cuando.isoformat(timespec="minutes"), f["id"]),
                )
                nueva = mover(carpeta, salida / PUBLICADOS)
            elif estado == RECHAZADO:
                nueva = mover(carpeta, salida / DESCARTADOS)
            elif carpeta.parent.name == DESCARTADOS:  # le diste 👍 a uno descartado: vuelve
                nueva = mover(carpeta, salida)
                (nueva / "NO_PUBLICAR.txt").unlink(missing_ok=True)  # solo la marca que puso el 👎
            else:
                continue
        except OSError as e:
            avisos.append(f"No pude mover «{carpeta.name}» (¿tienes algo suyo abierto?): {e}")
            continue
        if nueva.name != carpeta.name:
            con.execute("UPDATE videos SET carpeta=? WHERE id=?", (nueva.name, f["id"]))
    con.commit()
    return avisos


def resumen(con: sqlite3.Connection) -> dict[str, int]:
    """Cuántos videos hay en cada estado."""
    cuenta: dict[str, int] = dict.fromkeys([str(e) for e in ESTADOS], 0)
    for f in con.execute("SELECT estado, COUNT(*) AS n FROM videos GROUP BY estado"):
        if f["estado"] in cuenta:
            cuenta[f["estado"]] = int(f["n"])
    return cuenta
