"""Regla de memoria (usuario, 7 dic 2026): una sola tarea pesada a la vez y nunca con menos de 4 GB libres.

Tarea pesada = render, voz o preparación de modelos. `with tarea_pesada("render"):` toma un candado del proyecto
(si el programa se cae, Windows lo suelta solo) y espera a que haya memoria libre antes de empezar.
Se usa en el programa de afuera (el que lanza Blender o la voz), nunca dentro de lo que ese programa lanza.
"""

from __future__ import annotations

import ctypes
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Self

LIBRE_MIN_GB = 4.0
ESPERA_S = 15.0
ESPERA_MAX_S = 2 * 3600.0
VIGILADO = "RzDLLService"  # programa de Razer con fuga de identificadores (decisión 100): se mira, no se toca
CANDADO = Path(__file__).resolve().parents[2] / "runtime" / "tarea_pesada.lock"


class SinMemoria(RuntimeError):
    """Pasó el tiempo máximo y sigue sin haber memoria (u otra tarea pesada no termina)."""


class _Estado(ctypes.Structure):
    _fields_ = [
        ("largo", ctypes.c_ulong),
        ("carga", ctypes.c_ulong),
        ("total", ctypes.c_ulonglong),
        ("libre", ctypes.c_ulonglong),
        ("resto", ctypes.c_ulonglong * 5),
    ]


def libre_gb() -> float:
    """Memoria RAM libre del equipo, en GB."""
    if sys.platform != "win32":  # el proyecto solo corre en Windows
        raise SinMemoria("No sé medir la memoria libre en este sistema.")
    estado = _Estado()
    estado.largo = ctypes.sizeof(estado)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(estado)):
        raise SinMemoria("Windows no dijo cuánta memoria queda libre.")
    return estado.libre / 1024**3


def esperar_memoria(
    nombre: str,
    minimo_gb: float = LIBRE_MIN_GB,
    medir: Callable[[], float] = libre_gb,
    dormir: Callable[[float], None] = time.sleep,
    espera_max_s: float = ESPERA_MAX_S,
) -> float:
    """Espera hasta que haya `minimo_gb` libres y devuelve cuánta hay."""
    esperado = 0.0
    while (libre := medir()) < minimo_gb:
        if esperado >= espera_max_s:
            raise SinMemoria(
                f"«{nombre}» no empezó: solo hay {libre:.1f} GB libres (se piden {minimo_gb:g})."
            )
        if esperado % 120 == 0:
            print(f"Memoria libre {libre:.1f} GB (< {minimo_gb:g}): «{nombre}» espera.", flush=True)
        dormir(ESPERA_S)
        esperado += ESPERA_S
    return libre


class _Rendimiento(ctypes.Structure):
    _fields_ = [
        ("largo", ctypes.c_ulong),
        ("confirmada", ctypes.c_size_t),
        ("limite", ctypes.c_size_t),
        ("pico", ctypes.c_size_t),
        ("fisica", ctypes.c_size_t),
        ("disponible", ctypes.c_size_t),
        ("cache", ctypes.c_size_t),
        ("nucleo", ctypes.c_size_t),
        ("paginado", ctypes.c_size_t),
        ("no_paginado", ctypes.c_size_t),
        ("pagina", ctypes.c_size_t),
        ("resto", ctypes.c_ulong * 3),
    ]


def no_paginado_gb() -> float | None:
    """Memoria del sistema que no se puede mandar a disco («bloque no paginado»), en GB. None si no se pudo."""
    if sys.platform != "win32":
        return None
    datos = _Rendimiento()
    datos.largo = ctypes.sizeof(datos)
    try:
        if not ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(datos), datos.largo):
            return None
    except (OSError, AttributeError):
        return None
    return datos.no_paginado * datos.pagina / 1024**3


def identificadores(proceso: str = VIGILADO) -> int | None:
    """Cuántos identificadores tiene abiertos un programa (suma de sus procesos). None si no está abierto o no se
    pudo preguntar. Solo mira: nunca lo detiene (usuario, 10 dic 2026)."""
    import subprocess

    if sys.platform != "win32" or not proceso.replace("_", "").replace(".", "").isalnum():
        return None
    orden = f"(Get-Process -Name '{proceso}*' -ErrorAction SilentlyContinue | Measure-Object HandleCount -Sum).Sum"
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", orden],
            capture_output=True, text=True, timeout=30, check=False,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return None
    texto = r.stdout.strip()
    return int(texto) if texto.isdigit() and int(texto) > 0 else None


def sistema(no_paginado: Callable[[], float | None] = no_paginado_gb,
            contar: Callable[[], int | None] = identificadores) -> str:  # fmt: skip
    """«no paginado 1.8 GB, RzDLLService 314408 identificadores»: para ver si crecen de un video a otro."""
    partes = []
    if (gb := no_paginado()) is not None:
        partes.append(f"no paginado {gb:.2f} GB")
    cuantos = contar()
    partes.append(f"{VIGILADO} {cuantos} identificadores" if cuantos else f"{VIGILADO} cerrado")
    return ", ".join(partes)


class Vigia:
    """Mira la memoria libre cada pocos segundos mientras corre un paso y recuerda la más baja (usuario, 10 dic
    2026: saber cuánta memoria gasta de verdad cada video). `with Vigia() as v: …; v.minimo, v.final`."""

    def __init__(self, medir: Callable[[], float] = libre_gb, cada_s: float = 2.0) -> None:
        self.medir, self.cada_s = medir, cada_s
        self.minimo: float | None = None
        self.final: float | None = None
        self._fin = threading.Event()
        self._hilo = threading.Thread(target=self._mirar, daemon=True)

    def _una(self) -> float | None:
        try:
            libre = self.medir()
        except (SinMemoria, OSError):
            return None
        self.minimo = libre if self.minimo is None else min(self.minimo, libre)
        return libre

    def _mirar(self) -> None:
        while not self._fin.wait(self.cada_s):
            self._una()

    def __enter__(self) -> Self:
        self._una()
        self._hilo.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._fin.set()
        self._hilo.join(timeout=self.cada_s + 1)
        self.final = self._una()

    def nota(self) -> str:
        """«mínimo 9.8 GB, 15.2 GB al terminar», o vacío si no se pudo medir."""
        if self.minimo is None or self.final is None:
            return ""
        return f"mínimo {self.minimo:.1f} GB, {self.final:.1f} GB al terminar"


def _tomar(archivo: int) -> bool:
    import msvcrt

    try:
        msvcrt.locking(archivo, msvcrt.LK_NBLCK, 1)
    except OSError:
        return False
    return True


@contextmanager
def tarea_pesada(
    nombre: str,
    minimo_gb: float = LIBRE_MIN_GB,
    candado: Path = CANDADO,
    medir: Callable[[], float] = libre_gb,
    dormir: Callable[[float], None] = time.sleep,
    espera_max_s: float = ESPERA_MAX_S,
) -> Iterator[float]:
    """Turno único para una tarea pesada. Entrega la memoria libre (GB) medida justo antes de empezar."""
    import msvcrt
    import os

    candado.parent.mkdir(parents=True, exist_ok=True)
    archivo = os.open(candado, os.O_RDWR | os.O_CREAT)
    try:
        esperado = 0.0
        while not _tomar(archivo):
            if esperado >= espera_max_s:
                raise SinMemoria(f"«{nombre}» no empezó: otra tarea pesada sigue corriendo.")
            if esperado % 120 == 0:
                print(f"Hay otra tarea pesada corriendo: «{nombre}» espera su turno.", flush=True)
            dormir(ESPERA_S)
            esperado += ESPERA_S
        try:
            yield esperar_memoria(nombre, minimo_gb, medir, dormir, espera_max_s)
        finally:
            os.lseek(archivo, 0, os.SEEK_SET)
            msvcrt.locking(archivo, msvcrt.LK_UNLCK, 1)
    finally:
        os.close(archivo)


def main(argv: list[str]) -> int:
    """`python -m fabrica.ram nombre programa argumentos…`: corre el programa con el turno y la memoria."""
    import subprocess

    with tarea_pesada(argv[0]):
        return subprocess.run(argv[1:], check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
