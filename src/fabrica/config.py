"""Carga de configuración, rutas del proyecto y manejo seguro del archivo .env."""

from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

RAIZ = Path(__file__).resolve().parents[2]
BOGOTA = timezone(timedelta(hours=-5))  # Colombia no usa horario de verano

SECCIONES_OBLIGATORIAS = (
    "llamadas",
    "puntaje",
    "guion",
    "cortes",
    "gancho",
    "zona_segura",
    "revision",
    "video",
    "episodio",
    "render",
    "monetizacion",
)


class ConfigError(Exception):
    """Error de configuración con un mensaje pensado para mostrarse en pantalla."""


def ahora() -> datetime:
    return datetime.now(BOGOTA)


SIN_TOPE = "FABRICA_SIN_TOPE"  # la pone la tanda de «Hacer todo»: no tiene tope diario (usuario, 8 dic 2026)


def limite_diario(cfg: dict[str, Any], hoy: str | None = None, plan: str = "") -> int:
    """Tope de llamadas del día. Con el plan «Pro» vale `llamadas.limite_diario_pro` (modo Pro, Fase 9). `llamadas.limite_extra` (fecha + valor) sube el tope solo ese día. Dentro de una
    tanda lanzada con el botón no hay tope (las llamadas se siguen contando). Tampoco con
    `llamadas.sin_tope_cierre` (solo durante el cierre del motor; usuario, 9 dic 2026)."""
    llamadas = cfg["llamadas"]
    if os.environ.get(SIN_TOPE) == "1" or llamadas.get("sin_tope_cierre") is True:
        return 10**9
    extra = llamadas.get("limite_extra")
    hoy = hoy or ahora().date().isoformat()
    if isinstance(extra, dict) and str(extra.get("fecha")) == hoy:
        return max(int(llamadas["limite_diario"]), int(extra["valor"]))
    if plan == "Pro" and "limite_diario_pro" in llamadas:
        return int(llamadas["limite_diario_pro"])
    return int(llamadas["limite_diario"])


COMO_EL_PUEBLO = frozenset({"problema_que_escala", "poder_raro"})
"""Formatos narrados que miden y suenan igual que «En este pueblo» (misma duración, voz y volumen)."""


def formato_base(formato: str) -> str:
    """Un formato aprobado del detector (`tendencia_N`) mide y suena igual que el del pueblo; también los
    narrados de `COMO_EL_PUEBLO`."""
    return "en_este_pueblo" if formato.startswith("tendencia_") or formato in COMO_EL_PUEBLO else formato


def para_formato(cfg: dict[str, Any], formato: str) -> dict[str, Any]:
    """La configuración con las medidas propias de un formato (`guion.por_formato`: duración y velocidad de la
    voz; el acto de un episodio largo las tiene en `episodio.acto`). Sin medidas propias devuelve la misma. No
    cambia el original."""
    propio = dict(cfg["guion"].get("por_formato", {})).get(formato_base(formato))
    if not propio and formato in (
        "acto",
        "puente",
    ):  # los pedazos de un largo: acto de episodio o puente de antología
        propio = dict(cfg.get("episodio", {})).get(formato)
    if not propio:
        return cfg
    return {**cfg, "guion": {**cfg["guion"], **propio}}


def cargar_config(ruta: Path | None = None) -> dict[str, Any]:
    ruta = ruta or RAIZ / "config.yaml"
    try:
        with ruta.open(encoding="utf-8-sig") as f:
            datos = yaml.safe_load(f)
    except FileNotFoundError as e:
        raise ConfigError(f"No encuentro {ruta.name}. Restáurala desde las copias de seguridad.") from e
    except yaml.YAMLError as e:
        raise ConfigError(
            f"{ruta.name} tiene un error de escritura: {e}. Revisa los espacios y los dos puntos."
        ) from e
    except OSError as e:
        raise ConfigError(f"No puedo leer {ruta.name}: {e}") from e
    if not isinstance(datos, dict):
        raise ConfigError(f"{ruta.name} está vacío o mal escrito.")
    faltan = [s for s in SECCIONES_OBLIGATORIAS if not isinstance(datos.get(s), dict)]
    if faltan:
        raise ConfigError(f"A {ruta.name} le faltan estas secciones: {', '.join(faltan)}.")
    return datos


_CLAVE_OK = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")


def _parsear_linea(linea: str) -> tuple[str, str] | None:
    s = linea.strip()
    if not s or s.startswith("#") or "=" not in s:
        return None
    s = s.removeprefix("export ").strip()
    clave, _, valor = s.partition("=")
    valor = valor.strip()
    if len(valor) >= 2 and valor[0] == valor[-1] and valor[0] in "\"'":
        valor = valor[1:-1]
    return clave.strip(), valor


def leer_env(ruta: Path | None = None) -> dict[str, str]:
    ruta = ruta or RAIZ / ".env"
    if not ruta.exists():
        return {}
    salida: dict[str, str] = {}
    for linea in ruta.read_text(encoding="utf-8-sig").splitlines():
        par = _parsear_linea(linea)
        if par:
            salida[par[0]] = par[1]
    return salida


def guardar_env(clave: str, valor: str, ruta: Path | None = None) -> None:
    """Guarda una llave en .env sin perder comentarios ni otras llaves, y de forma atómica."""
    ruta = ruta or RAIZ / ".env"
    if not _CLAVE_OK.match(clave):
        raise ValueError("Nombre de llave no válido")
    if "\n" in valor or "\r" in valor:
        raise ValueError("El valor no puede tener saltos de línea")
    lineas = ruta.read_text(encoding="utf-8-sig").splitlines() if ruta.exists() else []
    nueva = f"{clave}={valor.strip()}"
    reemplazada = False
    for i, linea in enumerate(lineas):
        par = _parsear_linea(linea)
        if par and par[0] == clave:
            lineas[i] = nueva
            reemplazada = True
    if not reemplazada:
        lineas.append(nueva)
    tmp = ruta.with_name(ruta.name + ".tmp")
    tmp.write_text("\n".join(lineas) + "\n", encoding="utf-8")
    os.replace(tmp, ruta)


def ocultar(valor: str) -> str:
    """Muestra solo los últimos 4 caracteres, y nada si la llave es corta."""
    if not valor:
        return "(vacía)"
    if len(valor) < 12:
        return "•" * len(valor)
    return "•" * (len(valor) - 4) + valor[-4:]
