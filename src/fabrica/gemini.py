"""La única puerta hacia Gemini (CLI `agy` de Antigravity). PROMPT, Fase 10, paso 4; prueba 73.

Gemini es un ayudante: solo responde en texto y lo que devuelve es dato, nunca orden. Reglas que este archivo hace
cumplir:
- Se llama siempre desde una carpeta temporal que solo contiene lo que se le manda en esa llamada, nunca desde el
  proyecto, y la carpeta se quita al terminar.
- Sin aprobación automática de herramientas.
- Nunca recibe `.env`, llaves, tokens, la base de datos ni nada que no sea guiones, hojas de contacto, videos
  terminados y descripciones de piezas.
- Nunca es paso obligatorio: si no está, no responde o no tiene cuota, devuelve None y quien llama sigue sin él."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from fabrica import calculos_cierre
from fabrica.config import RAIZ

TIEMPO_S = 600
MENSAJE_MAX = 6000  # lo largo va en archivos de la carpeta, no en la línea de comandos
EXTENSIONES = frozenset({".txt", ".md", ".json", ".png", ".jpg", ".jpeg", ".mp4", ".srt"})
NOMBRES_PROHIBIDOS = re.compile(
    r"(\.env|token|secret|credential|client_secret|llave|\.db|\.sqlite|oauth)", re.IGNORECASE
)
ENTORNO = ("PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "USERPROFILE", "HOMEDRIVE",
           "HOMEPATH", "HOME", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "TEMP", "TMP", "USERNAME")  # fmt: skip

Corredor = Callable[[list[str], Path, Mapping[str, str], float], tuple[int, str]]


class ErrorGemini(ValueError):
    """Se intentó mandar algo que Gemini nunca recibe. Es un error del código, no de Gemini."""


def ejecutable() -> str | None:
    local = Path(os.environ.get("LOCALAPPDATA", "")) / "agy" / "bin" / "agy.exe"
    return str(local) if local.is_file() else shutil.which("agy")


def disponible() -> bool:
    return ejecutable() is not None


def entorno_limpio(origen: Mapping[str, str] | None = None) -> dict[str, str]:
    """Solo lo que Windows necesita para arrancar un programa: ninguna llave del proyecto viaja en el entorno."""
    origen = os.environ if origen is None else origen
    return {k: v for k, v in origen.items() if k.upper() in ENTORNO}


def argumentos(exe: str, mensaje: str, tiempo_s: float = TIEMPO_S) -> list[str]:
    return [exe, "-p", mensaje, "--print-timeout", f"{int(tiempo_s)}s"]


def _permitido(ruta: Path) -> None:
    if NOMBRES_PROHIBIDOS.search(ruta.name) or ruta.suffix.lower() not in EXTENSIONES:
        raise ErrorGemini(f"«{ruta.name}» no es algo que Gemini pueda recibir.")
    if not ruta.is_file():
        raise ErrorGemini(f"No existe «{ruta.name}».")


def _correr(args: list[str], carpeta: Path, entorno: Mapping[str, str], tiempo_s: float) -> tuple[int, str]:
    r = subprocess.run(
        args,
        cwd=carpeta,
        env=dict(entorno),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=tiempo_s + 60,
        stdin=subprocess.DEVNULL,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    global ultimo_error
    ultimo_error = " ".join((r.stderr or "").split())[:300]
    return r.returncode, r.stdout


ultimo_error = ""
"""Lo que Gemini escribió por la salida de errores en la última llamada real (recortado). Sirve para saber por
qué no respondió (cuota, sesión, archivo muy grande): antes solo quedaba el número del código."""
REINTENTO_ESPERA_S = 30.0  # un fallo suelto de Gemini se reintenta una sola vez (solo en llamadas reales)


def llamar(
    mensaje: str,
    archivos: Sequence[Path] = (),
    textos: Mapping[str, str] | None = None,
    *,
    tiempo_s: float = TIEMPO_S,
    corredor: Corredor | None = None,
    exe: str | None = None,
    proyecto: Path = RAIZ,
    log: Callable[[str], None] | None = None,
) -> str | None:
    """Una pregunta a Gemini. `archivos` se copian a la carpeta temporal; `textos` ({nombre: contenido}) se
    escriben ahí. Devuelve su respuesta en texto, o None si no se pudo (y entonces el paso se salta)."""
    decir = log or (lambda _texto: None)
    if not mensaje.strip() or len(mensaje) > MENSAJE_MAX:
        raise ErrorGemini("El mensaje para Gemini está vacío o es demasiado largo: lo largo va en archivos.")
    for ruta in archivos:
        _permitido(ruta)
    for nombre in textos or {}:
        if (
            Path(nombre).name != nombre
            or NOMBRES_PROHIBIDOS.search(nombre)
            or Path(nombre).suffix not in EXTENSIONES
        ):
            raise ErrorGemini(f"«{nombre}» no es un nombre de archivo que Gemini pueda recibir.")
    exe = exe or ejecutable()
    if exe is None:
        decir("Gemini no está instalado: el paso se salta")
        return None
    carpeta = Path(tempfile.mkdtemp(prefix="oddhollow_gemini_"))
    try:
        args = argumentos(exe, mensaje, tiempo_s)
        if not calculos_cierre.gemini_aislado(str(carpeta.resolve()), str(proyecto.resolve()), args[1:]):
            raise ErrorGemini("La llamada a Gemini no quedó aislada del proyecto.")
        for ruta in archivos:
            shutil.copy2(ruta, carpeta / ruta.name)
        for nombre, contenido in (textos or {}).items():
            (carpeta / nombre).write_text(contenido, encoding="utf-8")
        try:
            codigo, salida = (corredor or _correr)(args, carpeta, entorno_limpio(), tiempo_s)
            if corredor is None and (codigo != 0 or not salida.strip()):
                decir(
                    f"Gemini falló (código {codigo}; {ultimo_error or 'sin mensaje'}): se reintenta una vez"
                )
                time.sleep(REINTENTO_ESPERA_S)
                codigo, salida = _correr(args, carpeta, entorno_limpio(), tiempo_s)
        except (OSError, subprocess.SubprocessError) as e:
            decir(f"Gemini no respondió ({type(e).__name__}): el paso se salta")
            return None
        if codigo != 0 or not salida.strip():
            motivo = f"; {ultimo_error}" if corredor is None and ultimo_error else ""
            decir(f"Gemini no respondió (código {codigo}{motivo}): el paso se salta")
            return None
        return salida.strip()
    finally:
        shutil.rmtree(carpeta, ignore_errors=True)  # la carpeta temporal de esta llamada, nada más


def json_de(texto: str | None) -> dict[str, Any] | None:
    """El objeto JSON de una respuesta de Gemini, o None. Es dato: quien llama lo valida campo por campo."""
    if not texto:
        return None
    inicio, fin = texto.find("{"), texto.rfind("}")
    if inicio < 0 or fin <= inicio:
        return None
    try:
        datos = json.loads(texto[inicio : fin + 1])
    except ValueError:
        return None
    return datos if isinstance(datos, dict) else None
