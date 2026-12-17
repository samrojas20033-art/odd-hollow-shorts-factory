"""Logs rotados, copias de seguridad y limpieza de disco (sección 4)."""

from __future__ import annotations

import logging
import shutil
import sqlite3
import time
import zipfile
from collections.abc import Iterable
from logging.handlers import RotatingFileHandler
from pathlib import Path

from fabrica.config import RAIZ, ahora

log = logging.getLogger("fabrica")


def configurar_logs(carpeta: Path | None = None, dias: int = 14) -> logging.Logger:
    """Un archivo, máx. 10 MB, y se borran los rotados de más de `dias` días. Nunca tumba el arranque."""
    carpeta = carpeta or RAIZ / "logs"
    carpeta.mkdir(parents=True, exist_ok=True)
    limite = time.time() - dias * 86400
    for viejo in carpeta.glob("fabrica.log.*"):  # el log activo (fabrica.log) no se toca
        try:
            if viejo.stat().st_mtime < limite:
                viejo.unlink()
        except OSError as e:
            log.warning("No pude borrar el log viejo %s: %s", viejo.name, e)
    if not any(isinstance(h, RotatingFileHandler) for h in log.handlers):
        h = RotatingFileHandler(
            carpeta / "fabrica.log", maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8"
        )
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(h)
    log.setLevel(logging.INFO)
    return log


def _copiar_db(origen: Path, destino: Path) -> None:
    # `with sqlite3.connect()` no cierra la conexión (solo confirma); se cierran a mano.
    a = sqlite3.connect(origen)
    b = sqlite3.connect(destino)
    try:
        a.backup(b)
    finally:
        b.close()
        a.close()


def hacer_respaldo(
    raiz: Path = RAIZ,
    destino: Path | None = None,
    guardar: int = 14,
    extras: Iterable[str] = ("config.yaml",),
) -> Path:
    """Zip con la base de datos, config.yaml y prompts/. Se escribe aparte y solo se publica si quedó sano."""
    destino = destino or raiz / "respaldos"
    destino.mkdir(parents=True, exist_ok=True)
    db = raiz / "datos.db"
    if not db.exists():
        raise FileNotFoundError("No hay base de datos que respaldar (datos.db)")
    sello = ahora().strftime("%Y%m%d_%H%M%S_%f")
    salida = destino / f"respaldo_{sello}.zip"
    parcial = destino / f"_parcial_{sello}.zip"
    tmp_db = destino / f"_tmp_{sello}.db"
    try:
        _copiar_db(db, tmp_db)
        with zipfile.ZipFile(parcial, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(tmp_db, "datos.db")
            for nombre in extras:
                if (raiz / nombre).exists():
                    z.write(raiz / nombre, nombre)
            for carpeta in ("prompts", "banco"):  # el banco de reserva también (PROMPT, sección 4)
                for f in (raiz / carpeta).rglob("*") if (raiz / carpeta).exists() else ():
                    if f.is_file():
                        z.write(f, f.relative_to(raiz).as_posix())
        with zipfile.ZipFile(parcial) as z:
            if z.testzip() is not None:
                raise OSError("El respaldo quedó dañado")
        parcial.replace(salida)
    finally:
        tmp_db.unlink(missing_ok=True)
        parcial.unlink(missing_ok=True)
    for viejo in sorted(destino.glob("respaldo_*.zip"))[:-guardar]:
        viejo.unlink()
    log.info("Respaldo hecho: %s", salida.name)
    return salida


def _dentro_de(base: Path, ruta: Path) -> bool:
    return base.resolve() in ruta.resolve().parents


def borrar_cuadros(trabajo: Path, base: Path) -> int:
    """Borra las imágenes del render. Solo si el video final existe y no está vacío."""
    if not _dentro_de(base, trabajo):
        raise ValueError("Esa carpeta no está dentro de trabajos/")
    video = trabajo / "video.mp4"
    if not video.is_file() or video.stat().st_size == 0:
        raise FileNotFoundError("No borro los cuadros: todavía no existe el video final.")
    cuadros = trabajo / "cuadros"
    if not cuadros.is_dir():
        return 0
    n = sum(1 for _ in cuadros.iterdir())
    shutil.rmtree(cuadros)
    return n


def _ultima_modificacion(carpeta: Path) -> float:
    veces = [carpeta.stat().st_mtime]
    veces += [f.stat().st_mtime for f in carpeta.rglob("*")]
    return max(veces)


def limpiar_trabajos(base: Path, dias: int = 30, conservar: set[str] | None = None) -> list[str]:
    """Borra carpetas de trabajos sin cambios en `dias` días, salvo las marcadas. Un fallo no frena el resto."""
    if base.name != "trabajos":
        raise ValueError("La limpieza solo se permite sobre la carpeta trabajos/")
    conservar = conservar or set()
    borradas: list[str] = []
    if not base.is_dir():
        return borradas
    limite = time.time() - dias * 86400
    for carpeta in base.iterdir():
        if carpeta.is_symlink() or not carpeta.is_dir() or carpeta.name in conservar:
            continue
        try:
            if _ultima_modificacion(carpeta) < limite:
                shutil.rmtree(carpeta)
                borradas.append(carpeta.name)
        except OSError as e:
            log.warning("No pude limpiar %s: %s", carpeta.name, e)
    return borradas
