"""Crear una tanda y la tarea de Windows que la corre (sigue aunque se cierre el panel; si el PC se reinicia a mitad,
retoma). La tarea queda desactivada cuando no hay nada lanzado desde el panel."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from fabrica.config import RAIZ

TAREA = "FabricaShorts_Produccion"  # la del botón «Hacer todo»
# Familias y lugares que van rotando en las ideas nuevas; la hermana pequeña no entra (máximo 2 de cada 10).
FAMILIAS = ("dinero", "ley", "fisica", "misterio", "poder", "presencia")
LUGARES = ("parque", "muelle", "granja", "avenida", "casa", "salon", "oficina", "cocina")


def pedidos_nuevos(cuantos: int, narradores: Sequence[str], desde: int = 0) -> list[dict[str, Any]]:
    salida = []
    for i in range(cuantos):
        n = desde + i
        salida.append(
            {
                "clave": f"nuevo_{i + 1}",
                "pedido": {
                    "formato": "en_este_pueblo",
                    "narra": narradores[n % len(narradores)],
                    "escenario": LUGARES[n % len(LUGARES)],
                    "con": f"una regla de la familia `{FAMILIAS[n % len(FAMILIAS)]}` y ninguna hermana en la historia",
                },
            }
        )
    return salida


def crear(
    videos: list[dict[str, Any]], raiz: Path = RAIZ, boton: bool = False, porcentaje: int = 100
) -> Path:
    """Escribe `runtime/tanda_N/tanda.json` con el siguiente número libre. `porcentaje`: resolución del
    dibujo (50 en las pruebas de mundos y formatos)."""
    n = 1
    while (raiz / "runtime" / f"tanda_{n}" / "tanda.json").is_file():
        n += 1
    carpeta = raiz / "runtime" / f"tanda_{n}"
    carpeta.mkdir(parents=True, exist_ok=True)
    # la clave es el nombre de la carpeta del video y de su ficha en la memoria: no se repite entre tandas
    videos = [v | {"clave": f"t{n}_{v['clave']}"} for v in videos]
    (carpeta / "tanda.json").write_text(
        json.dumps(
            {"boton": boton, "videos": videos} | ({"porcentaje": porcentaje} if porcentaje != 100 else {}),
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    return carpeta


def comando_tarea(raiz: Path = RAIZ) -> list[str]:
    """PowerShell que registra la tarea (sesión del usuario, por la tarjeta gráfica) y la arranca."""

    def texto(valor: object) -> str:
        return "'" + str(valor).replace("'", "''") + "'"

    pythonw = raiz / ".venv" / "Scripts" / "pythonw.exe"
    argumentos = f'"{raiz / "scripts" / "produccion" / "cola.py"}" --boton'
    guion = (
        "$ErrorActionPreference='Stop';"
        f"$t=Get-ScheduledTask -TaskName {TAREA} -ErrorAction SilentlyContinue;"
        f"if ($t -and $t.State -eq 'Running') {{ Enable-ScheduledTask -TaskName {TAREA} | Out-Null; "
        "'ya estaba corriendo'; exit 0 };"
        f"$a=New-ScheduledTaskAction -Execute {texto(pythonw)} -Argument {texto(argumentos)} "
        f"-WorkingDirectory {texto(raiz)};"
        "$s=New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries "
        "-DontStopIfGoingOnBatteries -StartWhenAvailable -Priority 5;"
        '$u="$env:USERDOMAIN\\$env:USERNAME";'
        "$p=New-ScheduledTaskPrincipal -UserId $u -LogonType Interactive;"
        f"try {{ Register-ScheduledTask -TaskName {TAREA} -Action $a -Settings $s -Principal $p "
        "-Trigger (New-ScheduledTaskTrigger -AtLogOn -User $u) -Force | Out-Null; 'con arranque al iniciar sesion' }"
        f" catch {{ Register-ScheduledTask -TaskName {TAREA} -Action $a -Settings $s -Principal $p -Force "
        "| Out-Null; 'sin arranque al iniciar sesion' };"
        f"Start-ScheduledTask -TaskName {TAREA}"
    )
    return ["powershell", "-NoProfile", "-NonInteractive", "-Command", guion]


def lanzar() -> str:
    r = subprocess.run(comando_tarea(), capture_output=True, text=True, timeout=120, check=False)
    if r.returncode != 0:
        raise RuntimeError(f"Windows no creó la tarea: {(r.stderr or r.stdout).strip()[-400:]}")
    return r.stdout.strip()


def desactivar() -> None:
    """Sin nada lanzado, la tarea queda apagada: al encender el PC no corre nada."""
    subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command",
         f"Disable-ScheduledTask -TaskName {TAREA} -ErrorAction SilentlyContinue | Out-Null"],
        capture_output=True, timeout=120, check=False,
    )  # fmt: skip
