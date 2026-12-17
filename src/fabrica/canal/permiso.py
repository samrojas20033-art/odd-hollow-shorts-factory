"""El clic de «Permitir» (Fase 8): abre el navegador en la pantalla de Google y espera la respuesta en
`127.0.0.1` (solo este PC, un puerto libre, una sola respuesta, 5 minutos como mucho)."""

from __future__ import annotations

import secrets
import webbrowser
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from fabrica.canal import oauth

ESPERA_S = 300
LISTO = "Listo: ya puedes cerrar esta pestaña y volver al panel de Odd Hollow."


def pedir(
    carpeta: Path,
    abrir: Callable[[str], object] = webbrowser.open,
    enviar: oauth.Enviar = oauth.enviar_http,
    espera_s: float = ESPERA_S,
) -> None:
    """Deja guardado el token. `ErrorConexion` si no hay archivo del cliente, si no se dio el permiso o si pasó
    el tiempo."""
    archivo = oauth.buscar_cliente(carpeta)
    if archivo is None:
        raise oauth.ErrorConexion(
            "Falta el archivo del cliente de Google (client_secret….json) junto al .env."
        )
    cliente = oauth.leer_cliente(archivo)
    secreto, reto = oauth.verificador()
    estado = secrets.token_urlsafe(24)
    recibido: list[str] = []

    class Respuesta(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            recibido.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(LISTO.encode())

        def log_message(self, format: str, *args: object) -> None:
            return  # la dirección trae el código del permiso: no va a ningún registro

    with HTTPServer(("127.0.0.1", 0), Respuesta) as servidor:
        servidor.timeout = espera_s
        puerto = servidor.server_address[1]
        abrir(oauth.direccion_de_permiso(cliente, puerto, reto, estado))
        servidor.handle_request()
    if not recibido:
        raise oauth.ErrorConexion("No llegó la respuesta de Google: vuelve a pulsar «Conectar mi canal».")
    codigo = oauth.codigo_de(recibido[0], estado)
    oauth.canjear(cliente, codigo, secreto, puerto, carpeta / oauth.ARCHIVO_TOKEN, enviar)
