"""Revisión de salud: no gasta uso de Claude. Cada revisión dice qué pasó y cómo arreglarlo."""

from __future__ import annotations

import glob
import hashlib
import importlib.util
import json
import logging
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fabrica.config import RAIZ, cargar_config, leer_env

log = logging.getLogger("fabrica")
Ejecutor = Callable[[list[str]], tuple[int, str]]
BLENDER_MINIMO = (5, 2)


@dataclass(frozen=True)
class Revision:
    nombre: str
    ok: bool
    detalle: str
    solucion: str = ""
    critica: bool = True

    def __post_init__(self) -> None:
        if not self.ok and not self.solucion:
            raise ValueError("Una revisión que falla debe explicar cómo arreglarla")


def ejecutar(cmd: list[str], espera: int = 20) -> tuple[int, str]:
    """Corre un comando fijo (sin shell). Devuelve (código, salida)."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=espera, check=False)
    except subprocess.TimeoutExpired:
        return 1, f"Se pasó de {espera} segundos sin responder"
    except OSError as e:
        return 1, str(e)
    return r.returncode, (r.stdout or r.stderr).strip()


def _version(texto: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", texto))


def buscar_blender() -> str | None:
    hallados = glob.glob(r"C:\Program Files\Blender Foundation\Blender *\blender.exe")
    if hallados:
        return max(hallados, key=lambda p: _version(Path(p).parent.name))
    return shutil.which("blender")


def buscar_ffmpeg() -> str | None:
    if p := shutil.which("ffmpeg"):
        return p
    base = os.environ.get("LOCALAPPDATA", "")
    patron = os.path.join(base, "Microsoft", "WinGet", "Packages", "Gyan.FFmpeg*", "*", "bin", "ffmpeg.exe")
    hallados = glob.glob(patron)
    return hallados[0] if hallados else None


def revisar_blender(run: Ejecutor = ejecutar) -> Revision:
    ruta = buscar_blender()
    if not ruta:
        return Revision(
            "Blender", False, "No encontrado", "Instala Blender con winget (BlenderFoundation.Blender)."
        )
    codigo, salida = run([ruta, "-b", "-Y", "--version"])
    if codigo != 0:
        return Revision("Blender", False, salida[:120] or "No responde", "Reinstala Blender.")
    version = _version(salida.splitlines()[0] if salida else "")
    if version[:2] < BLENDER_MINIMO:
        minimo = ".".join(map(str, BLENDER_MINIMO))
        return Revision(
            "Blender", False, f"Versión {salida.splitlines()[0]}", f"Instala Blender {minimo} o más nuevo."
        )
    return Revision("Blender", True, salida.splitlines()[0])


def revisar_ffmpeg(run: Ejecutor = ejecutar) -> Revision:
    ruta = buscar_ffmpeg()
    if not ruta:
        return Revision("ffmpeg", False, "No encontrado", "Instala con winget: Gyan.FFmpeg.")
    codigo, salida = run([ruta, "-hide_banner", "-encoders"])
    if codigo != 0:
        return Revision("ffmpeg", False, salida[:120] or "No responde", "Reinstala ffmpeg.")
    if "h264_nvenc" not in salida:
        return Revision(
            "ffmpeg", False, "Sin codificador NVENC", "Instala la versión completa (Gyan.FFmpeg)."
        )
    return Revision("ffmpeg", True, "Con codificador NVENC")


def revisar_gpu(run: Ejecutor = ejecutar) -> Revision:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return Revision(
            "Tarjeta gráfica", False, "nvidia-smi no encontrado", "Instala o actualiza el driver de NVIDIA."
        )
    codigo, salida = run([exe, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"])
    if codigo != 0:
        return Revision(
            "Tarjeta gráfica", False, salida[:120] or "No responde", "Reinicia el PC o actualiza el driver."
        )
    return Revision("Tarjeta gráfica", True, salida)


def revisar_disco(
    ruta: Path = RAIZ,
    minimo_gb: float = 50,
    usar: Callable[[Path], tuple[int, int, int]] = shutil.disk_usage,
) -> Revision:
    libres_gb = usar(ruta)[2] / 1024**3
    ok = libres_gb >= minimo_gb
    return Revision(
        "Espacio en disco",
        ok,
        f"{libres_gb:.0f} GB libres",
        "" if ok else f"Libera espacio: se necesitan al menos {minimo_gb:.0f} GB libres.",
    )


# La consulta más barata que prueba la llave (1 unidad de cuota; una búsqueda gasta de otro cupo, mucho menor).
URL_YOUTUBE = "https://www.googleapis.com/youtube/v3/videos?part=id&chart=mostPopular&maxResults=1"
Consulta = Callable[[str], tuple[int, str]]
"""llave → (código de la respuesta, motivo del error). Código 0 = no hubo respuesta."""


def consultar_youtube(llave: str) -> tuple[int, str]:
    """La llave viaja en un encabezado, nunca en la dirección: así no puede acabar en un registro de errores."""
    pedido = urllib.request.Request(URL_YOUTUBE, headers={"X-goog-api-key": llave})
    try:
        with urllib.request.urlopen(pedido, timeout=15) as r:
            return r.status, ""
    except urllib.error.HTTPError as e:
        try:
            error = json.loads(e.read())["error"]
            motivos = [
                str(x.get("reason", "")) for x in [*error.get("errors", []), *error.get("details", [])]
            ]
            return e.code, " ".join(m for m in motivos if m)[:200]
        except (ValueError, KeyError, TypeError, AttributeError):
            return e.code, ""
    except (OSError, ValueError):
        return 0, "sin respuesta"


def revisar_llave_youtube(
    env: dict[str, str] | None = None, consultar: Consulta | None = consultar_youtube
) -> Revision:
    """Prueba la llave de verdad. Sin llave o rechazada: no empieza ninguna tanda. Si el problema es pasajero
    (sin internet o cupo del día gastado) solo avisa. `consultar=None` (demostración) no sale a internet."""
    nombre = "Llave de YouTube"
    llave = (leer_env() if env is None else env).get("YOUTUBE_API_KEY", "")
    if not llave:
        return Revision(nombre, False, "Falta", "Pégala en Configuración → Llaves.")
    if consultar is None:
        return Revision(nombre, True, "Configurada (en demostración no se prueba)")
    codigo, motivo = consultar(llave)
    if codigo == 200:
        return Revision(nombre, True, "Funciona (probada con YouTube)")
    detalle = f"YouTube respondió {codigo} {motivo}".strip().replace(llave, "(llave)")
    if codigo in (0, 429) or codigo >= 500 or "quota" in motivo.lower() or "ratelimit" in motivo.lower():
        return Revision(
            nombre,
            False,
            "No se pudo probar ahora: " + (detalle if codigo else "sin conexión"),
            "Revisa internet; si es el cupo de YouTube, vuelve solo mañana.",
            critica=False,
        )
    return Revision(
        nombre,
        False,
        detalle,
        "Revisa en Google Cloud que la llave exista y permita «YouTube Data API v3», y pégala de nuevo.",
    )


def revisar_claude(run: Ejecutor = ejecutar) -> Revision:
    """Pregunta si hay sesión iniciada, sin llamar al modelo."""
    exe = shutil.which("claude")
    if not exe:
        return Revision(
            "Claude Code", False, "No está instalado o no está en el PATH", "Reinstala Claude Code."
        )
    codigo, salida = run([exe, "auth", "status"])
    if codigo != 0:
        return Revision(
            "Claude Code",
            False,
            salida[:120] or "Sin sesión",
            "Abre una terminal, escribe: claude  y luego /login.",
        )
    return Revision("Claude Code", True, "Sesión iniciada")


PAQUETES_VOZ = ("torch", "kokoro", "transformers", "en_core_web_sm")
BAJAR_VOZ = r"Corre: .venv\Scripts\python scripts\descargas\bajar_voz.py"


def _huella(ruta: Path) -> str:
    h = hashlib.sha256()
    with ruta.open("rb") as f:
        for bloque in iter(lambda: f.read(1 << 20), b""):
            h.update(bloque)
    return h.hexdigest()


def revisar_voces(
    voz: dict[str, Any],
    creditos: dict[str, Any],
    raiz: Path = RAIZ,
    run: Ejecutor = ejecutar,
    buscar_paquete: Callable[[str], object] = importlib.util.find_spec,
) -> Revision:
    """Voz, alineación y boca listas sin internet, sin cargar los modelos (rápido)."""
    problemas: list[tuple[str, str]] = []
    faltan = [p for p in PAQUETES_VOZ if buscar_paquete(p) is None]
    if faltan:
        problemas.append(
            (f"Faltan paquetes: {', '.join(faltan)}", r"Corre: .venv\Scripts\pip install -r requirements.txt")
        )
    exe, lib = Path(voz["espeak_exe"]), Path(voz["espeak_lib"])
    if not exe.exists() or not lib.exists():
        problemas.append(
            ("espeak-ng no está instalado", "Instala con winget: eSpeak-NG.eSpeak-NG --version 1.52.0")
        )
    elif run([str(exe), "--version"])[0] != 0:
        problemas.append(("espeak-ng no responde", "Reinstala espeak-ng con winget (eSpeak-NG.eSpeak-NG)."))
    rhubarb = raiz / voz["rhubarb"]
    esperada = creditos.get("programas", {}).get("rhubarb", {}).get("sha256_exe")
    if not rhubarb.exists() or not esperada:
        problemas.append(("Falta Rhubarb", BAJAR_VOZ))
    elif _huella(rhubarb) != esperada:
        problemas.append(
            ("Rhubarb cambió (su huella no coincide)", f"Borra {rhubarb.parent.name} y {BAJAR_VOZ[7:]}")
        )
    elif run([str(rhubarb), "--version"])[0] != 0:
        problemas.append(("Rhubarb no responde", BAJAR_VOZ))
    modelos = creditos.get("modelos", {})
    for nombre in ("kokoro-82m", "wav2vec2-base-960h"):
        datos = modelos.get(nombre)
        if not datos or not all((raiz / datos["carpeta"] / f).is_file() for f in datos["sha256"]):
            problemas.append((f"Falta el modelo {nombre}", BAJAR_VOZ))
    if voz.get("motor", "kokoro") == "chatterbox-turbo":
        from fabrica.produccion.chatterbox import problemas as faltas_chatterbox

        problemas.extend(faltas_chatterbox(voz, raiz))
    if problemas:
        return Revision("Voces", False, "; ".join(d for d, _ in problemas), problemas[0][1])
    motor = "Chatterbox" if voz.get("motor", "kokoro") == "chatterbox-turbo" else "Kokoro"
    return Revision("Voces", True, f"{motor}, alineación, espeak-ng y Rhubarb listos")


def leer_creditos(raiz: Path = RAIZ) -> dict[str, Any]:
    return json.loads((raiz / "biblioteca" / "creditos.json").read_text(encoding="utf-8"))


def _segura(nombre: str, fn: Callable[[], Revision]) -> Revision:
    """Una revisión que se rompe por sorpresa no tumba a las demás."""
    try:
        return fn()
    except Exception as e:
        log.exception("Falló la revisión de %s", nombre)
        return Revision(nombre, False, f"Error al revisar: {e}", "Mira logs/fabrica.log o pide ayuda.")


def diagnostico(minimo_gb: float = 50, en_linea: bool = True) -> list[Revision]:
    youtube = (
        (lambda: revisar_llave_youtube()) if en_linea else (lambda: revisar_llave_youtube(consultar=None))
    )
    return [
        _segura("Blender", revisar_blender),
        _segura("ffmpeg", revisar_ffmpeg),
        _segura("Tarjeta gráfica", revisar_gpu),
        _segura("Espacio en disco", lambda: revisar_disco(minimo_gb=minimo_gb)),
        _segura("Llave de YouTube", youtube),
        _segura("Claude Code", revisar_claude),
        _segura("Voces", lambda: revisar_voces(cargar_config()["voz"], leer_creditos())),
    ]


def puede_empezar_tanda(revisiones: list[Revision]) -> bool:
    """Sin revisiones no hay permiso: una lista vacía nunca deja empezar."""
    return bool(revisiones) and all(r.ok for r in revisiones if r.critica)
