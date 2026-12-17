"""«Apagar el PC cuando termine»: un aviso de 2 minutos con botón para cancelar y, si nadie lo cancela, se cierran
los programas de la fábrica y se apaga Windows.

La ventana la abre el mismo programa de la cola. Si la ventana no se puede abrir, no se apaga (lo más seguro). El
apagado va sin forzar: si otro programa tiene algo sin guardar, Windows no lo cierra a la fuerza.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from typing import Any

AVISO_S = 120

Aviso = Callable[[int, Callable[[], bool]], bool]
"""(segundos, cancelar_si) → True si hay que apagar."""
Correr = Callable[..., Any]


def ventana(segundos: int, cancelar_si: Callable[[], bool]) -> bool:  # pragma: no cover - abre una ventana
    """Cuenta atrás a la vista. False si se cancela, se cierra la ventana o `cancelar_si()` pasa a verdadero."""
    import tkinter as tk

    raiz = tk.Tk()
    raiz.title("Odd Hollow — apagar el PC")
    raiz.attributes("-topmost", True)
    respuesta = {"apagar": False}
    quedan = [segundos]
    texto = tk.Label(raiz, font=("Segoe UI", 14), padx=30, pady=20)
    texto.pack()
    tk.Button(
        raiz,
        text="Cancelar el apagado",
        font=("Segoe UI", 14, "bold"),
        padx=20,
        pady=10,
        command=raiz.destroy,
    ).pack(pady=(0, 20))

    def tic() -> None:
        if cancelar_si():
            raiz.destroy()
            return
        if quedan[0] <= 0:
            respuesta["apagar"] = True
            raiz.destroy()
            return
        m, s = divmod(quedan[0], 60)
        texto.config(text=f"La tanda terminó.\nEl PC se apaga en {m}:{s:02d}.")
        quedan[0] -= 1
        raiz.after(1000, tic)

    tic()
    raiz.mainloop()
    return respuesta["apagar"]


def cerrar_panel(correr: Correr = subprocess.run) -> None:
    """Cierra el panel de la fábrica (solo ese: no toca otros programas de Python)."""
    guion = (
        "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
        "Where-Object { $_.CommandLine -like '*streamlit*src\\fabrica\\panel\\app.py*' } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    correr(["powershell", "-NoProfile", "-NonInteractive", "-Command", guion], check=False, timeout=60)


def al_terminar(
    cancelar_si: Callable[[], bool],
    log: Callable[[str], None],
    aviso: Aviso = ventana,
    correr: Correr = subprocess.run,
) -> bool:
    """True si se mandó apagar."""
    try:
        seguir = aviso(AVISO_S, cancelar_si)
    except Exception as e:  # noqa: BLE001 - sin aviso a la vista no se apaga
        log(f"No pude mostrar el aviso de apagado ({e}): el PC queda encendido")
        return False
    if not seguir:
        log("Apagado cancelado: el PC queda encendido")
        return False
    try:
        cerrar_panel(correr)
    except (OSError, subprocess.SubprocessError) as e:
        log(f"No pude cerrar el panel antes de apagar: {e}")
    log("Apagando el PC")
    correr(["shutdown", "/s", "/t", "0"], check=False, timeout=60)
    return True
