"""Conexión de solo lectura con el canal (Fase 8): OAuth de «aplicación de escritorio» con PKCE, sin librerías nuevas.

El archivo del cliente (`client_secret*.json`) y el token (`token_youtube.json`) viven junto al `.env`, fuera de git.
El único paso humano es el clic de «Permitir» en el navegador. Nada de aquí escribe en el canal: los dos permisos
son de solo lectura. Si el token caduca (pantalla de consentimiento «En prueba»: 7 días), el panel muestra
«Reconectar mi canal» y todo lo demás sigue funcionando.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

AUTORIZAR = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
PERMISOS = (
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
)
ARCHIVO_TOKEN = "token_youtube.json"
MARGEN_S = 120  # el token de acceso se renueva dos minutos antes de vencer

Enviar = Callable[[str, Mapping[str, str]], tuple[int, Any]]
"""(dirección, formulario) → (código, JSON). Código 0 = no hubo respuesta."""


class ErrorConexion(Exception):
    """No hay conexión con el canal (mensaje en español, sin llaves)."""


class Reconectar(ErrorConexion):
    """El permiso caducó o fue retirado: hay que pulsar «Reconectar mi canal»."""


def enviar_http(direccion: str, formulario: Mapping[str, str]) -> tuple[int, Any]:
    datos = urllib.parse.urlencode(formulario).encode()
    pedido = urllib.request.Request(direccion, data=datos, method="POST")
    try:
        with urllib.request.urlopen(pedido, timeout=30) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read())
        except (OSError, ValueError):
            return e.code, {}
    except (OSError, ValueError):
        return 0, {}


@dataclass(frozen=True)
class Cliente:
    client_id: str
    client_secret: str


def buscar_cliente(carpeta: Path) -> Path | None:
    """El archivo que se descarga de Google Cloud (cliente de escritorio), junto al `.env`."""
    archivos = sorted(carpeta.glob("client_secret*.json"))
    return archivos[0] if archivos else None


def leer_cliente(ruta: Path) -> Cliente:
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        dentro = datos["installed"]
        return Cliente(str(dentro["client_id"]), str(dentro.get("client_secret", "")))
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise ErrorConexion(
            "El archivo del cliente de Google no sirve: tiene que ser de tipo «Aplicación de escritorio»."
        ) from e


def verificador() -> tuple[str, str]:
    """(verificador, reto) de PKCE con S256."""
    secreto = secrets.token_urlsafe(64)[:96]
    reto = base64.urlsafe_b64encode(hashlib.sha256(secreto.encode()).digest()).rstrip(b"=").decode()
    return secreto, reto


def direccion_de_permiso(cliente: Cliente, puerto: int, reto: str, estado: str) -> str:
    return (
        AUTORIZAR
        + "?"
        + urllib.parse.urlencode(
            {
                "client_id": cliente.client_id,
                "redirect_uri": f"http://127.0.0.1:{puerto}",
                "response_type": "code",
                "scope": " ".join(PERMISOS),
                "code_challenge": reto,
                "code_challenge_method": "S256",
                "state": estado,
                "access_type": "offline",
                "prompt": "consent",
            }
        )
    )


def codigo_de(consulta: str, estado: str) -> str:
    """El código que Google devuelve a `http://127.0.0.1:puerto/?state=…&code=…`. Lo que llega es dato: se
    comprueba el estado y no se usa para nada más."""
    datos = urllib.parse.parse_qs(consulta.partition("?")[2])
    if datos.get("state", [""])[0] != estado:
        raise ErrorConexion("La respuesta de Google no corresponde a este permiso: vuelve a intentarlo.")
    if "error" in datos:
        raise ErrorConexion("No se dio el permiso en la pantalla de Google.")
    codigo = datos.get("code", [""])[0]
    if not codigo:
        raise ErrorConexion("Google no devolvió el código del permiso.")
    return codigo


def _guardar(
    ruta: Path, respuesta: Mapping[str, Any], previo: Mapping[str, Any], ahora: float
) -> dict[str, Any]:
    token = {
        "access_token": str(respuesta["access_token"]),
        "vence": ahora + float(respuesta.get("expires_in", 3600)),
        "refresh_token": str(respuesta.get("refresh_token") or previo.get("refresh_token", "")),
        "conectado": previo.get("conectado") or ahora,
    }
    ruta.write_text(json.dumps(token), encoding="utf-8")
    return token


def canjear(
    cliente: Cliente, codigo: str, secreto: str, puerto: int, ruta: Path, enviar: Enviar = enviar_http
) -> dict[str, Any]:
    estado, datos = enviar(
        TOKEN,
        {
            "client_id": cliente.client_id,
            "client_secret": cliente.client_secret,
            "code": codigo,
            "code_verifier": secreto,
            "grant_type": "authorization_code",
            "redirect_uri": f"http://127.0.0.1:{puerto}",
        },
    )
    if estado != 200 or "access_token" not in datos:
        raise ErrorConexion(f"Google no aceptó el permiso (código {estado}).")
    return _guardar(ruta, datos, {}, time.time())


def leer_token(ruta: Path) -> dict[str, Any] | None:
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return datos if isinstance(datos, dict) and datos.get("refresh_token") else None


def conectado(carpeta: Path) -> bool:
    return leer_token(carpeta / ARCHIVO_TOKEN) is not None


def token_de_acceso(
    carpeta: Path, enviar: Enviar = enviar_http, ahora: Callable[[], float] = time.time
) -> str:
    """El token de acceso vigente; lo renueva si hace falta. `Reconectar` si Google ya no acepta el permiso."""
    ruta = carpeta / ARCHIVO_TOKEN
    token = leer_token(ruta)
    archivo = buscar_cliente(carpeta)
    if token is None or archivo is None:
        raise ErrorConexion("El canal todavía no está conectado.")
    if float(token.get("vence", 0)) - MARGEN_S > ahora():
        return str(token["access_token"])
    cliente = leer_cliente(archivo)
    estado, datos = enviar(
        TOKEN,
        {
            "client_id": cliente.client_id,
            "client_secret": cliente.client_secret,
            "grant_type": "refresh_token",
            "refresh_token": str(token["refresh_token"]),
        },
    )
    if estado in (400, 401):  # invalid_grant: caducó (7 días «En prueba») o se retiró el permiso
        raise Reconectar("El permiso del canal caducó: pulsa «Reconectar mi canal».")
    if estado != 200 or "access_token" not in datos:
        raise ErrorConexion(f"Google no respondió al renovar el permiso (código {estado}).")
    return str(_guardar(ruta, datos, token, ahora())["access_token"])
