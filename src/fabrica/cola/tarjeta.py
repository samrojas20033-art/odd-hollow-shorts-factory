"""La tarjeta gráfica y los avisos de Windows durante una tanda (PROMPT, Fase 6).

- La tanda espera si otro programa está usando la tarjeta: más de 4 GB de memoria de video o más del 30% de la
  tarjeta durante 2 minutos, según `nvidia-smi`.
- Aviso en Windows cuando una tanda termina o un video necesita revisión. Si el aviso falla, no pasa nada."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from collections.abc import Callable

MEMORIA_MAX_MB = 4096
USO_MAX_PCT = 30
VENTANA_S = 120.0
CADA_S = 30.0
ESPERA_MAX_S = (
    6 * 3600.0
)  # pasado esto la tanda sigue: mejor un render lento que una tanda parada toda la noche

Lectura = tuple[int, int]  # (MB de memoria de video en uso, % de uso)
Medidor = Callable[[], Lectura | None]


def medir() -> Lectura | None:
    """Lo que marca `nvidia-smi` ahora. None si no se puede saber (sin driver, sin tarjeta, error)."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        r = subprocess.run(
            [exe, "--query-gpu=memory.used,utilization.gpu", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        memoria, uso = (int(float(x)) for x in r.stdout.strip().splitlines()[0].split(","))
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None
    return memoria, uso


def ocupada(lectura: Lectura | None) -> bool:
    """¿Otro programa la está usando? Sin lectura se da por libre (la tanda no se queda esperando a ciegas)."""
    if lectura is None:
        return False
    memoria, uso = lectura
    return memoria > MEMORIA_MAX_MB or uso > USO_MAX_PCT


def _callado(texto: str) -> None:
    del texto


def esperar_libre(
    medidor: Medidor = medir,
    dormir: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = _callado,
    ventana_s: float = VENTANA_S,
    cada_s: float = CADA_S,
    maximo_s: float = ESPERA_MAX_S,
) -> float:
    """Antes de dibujar un video: si la tarjeta lleva `ventana_s` ocupada sin parar, espera a que quede libre.
    Devuelve los segundos que esperó. Se llama cuando la fábrica no está renderizando, así que lo que se mide es
    de otros programas."""
    if not ocupada(medidor()):
        return 0.0
    seguido = 0.0
    while seguido < ventana_s:  # ¿es un pico o lleva 2 minutos así?
        dormir(cada_s)
        seguido += cada_s
        if not ocupada(medidor()):
            return seguido
    log("La tarjeta gráfica está ocupada por otro programa: espero a que quede libre")
    total = seguido
    while total < maximo_s:
        dormir(cada_s)
        total += cada_s
        if not ocupada(medidor()):
            log("La tarjeta gráfica quedó libre: sigo")
            return total
    log("La tarjeta gráfica sigue ocupada después de varias horas: sigo de todos modos")
    return total


GUION_AVISO = (
    "Add-Type -AssemblyName System.Windows.Forms;"
    "$n=New-Object System.Windows.Forms.NotifyIcon;"
    "$n.Icon=[System.Drawing.SystemIcons]::Information;$n.Visible=$true;"
    "$n.ShowBalloonTip(10000,$env:FABRICA_AVISO_TITULO,$env:FABRICA_AVISO_MENSAJE,"
    "[System.Windows.Forms.ToolTipIcon]::Info);"
    "Start-Sleep -Seconds 11;$n.Dispose()"
)
"""Guion fijo: el título y el mensaje nunca forman parte del comando, viajan como variables de entorno."""
COMANDO_AVISO = [
    "powershell.exe",
    "-NoProfile",
    "-NonInteractive",
    "-WindowStyle",
    "Hidden",
    "-Command",
    GUION_AVISO,
]


def _limpio(valor: str, largo: int = 200) -> str:
    return "".join(c if c.isprintable() else " " for c in valor)[:largo]


def entorno_aviso(titulo: str, mensaje: str) -> dict[str, str]:
    return {
        **os.environ,
        "FABRICA_AVISO_TITULO": _limpio(titulo, 60),
        "FABRICA_AVISO_MENSAJE": _limpio(mensaje),
    }


def avisar(
    titulo: str, mensaje: str, lanzar: Callable[[list[str], dict[str, str]], object] | None = None
) -> bool:
    """Aviso en Windows. Nunca detiene la tanda: si no se puede mostrar, devuelve False."""
    entorno = entorno_aviso(titulo, mensaje)
    try:
        if lanzar is not None:
            lanzar(list(COMANDO_AVISO), entorno)
        else:
            subprocess.Popen(
                COMANDO_AVISO,
                env=entorno,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
    except (OSError, ValueError):
        return False
    return True
