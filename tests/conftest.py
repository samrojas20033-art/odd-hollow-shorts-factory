"""Red de seguridad: ninguna prueba sale a internet ni lanza el buscador de tendencias de verdad."""

import urllib.request
from pathlib import Path

import pytest

from fabrica import mejoras
from fabrica.cola import dia, tarjeta


@pytest.fixture(autouse=True)
def _sin_internet(monkeypatch: pytest.MonkeyPatch) -> None:
    def prohibido(*_: object, **__: object) -> None:
        raise AssertionError("Una prueba intentó salir a internet")

    monkeypatch.setattr(urllib.request, "urlopen", prohibido)


@pytest.fixture(autouse=True)
def tendencias_de_la_cola(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """La cola no lanza el buscador; las pruebas pueden mirar a qué tandas se le pidió."""
    pedidas: list[Path] = []
    monkeypatch.setattr(dia, "buscar_tendencias", pedidas.append)
    monkeypatch.setattr(dia, "cuidar_de_verdad", dia.cuidar, raising=False)  # para probarla aparte
    monkeypatch.setattr(dia, "cuidar", lambda raiz, carpeta: None)  # ni canal ni Drive de verdad
    monkeypatch.setattr(dia, "mantenimiento_de_verdad", dia.mantenimiento_mensual, raising=False)
    monkeypatch.setattr(dia, "mantenimiento_mensual", lambda raiz: False)  # nunca instala nada en pruebas
    monkeypatch.setattr(dia, "lecciones_de_verdad", dia.lecciones_de_la_semana, raising=False)
    monkeypatch.setattr(dia, "lecciones_de_la_semana", lambda carpeta: None)  # sin llamadas a Claude
    return pedidas


@pytest.fixture(autouse=True)
def avisos_de_windows(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Ninguna prueba muestra un aviso de Windows de verdad; quedan anotados para mirarlos."""
    vistos: list[tuple[str, str]] = []
    real = tarjeta.avisar

    def anotar(titulo: str, mensaje: str, lanzar: object = None) -> bool:
        if lanzar is not None:
            return real(titulo, mensaje, lanzar)  # pyright: ignore[reportArgumentType]
        vistos.append((titulo, mensaje))
        return True

    monkeypatch.setattr(tarjeta, "avisar", anotar)
    return vistos


@pytest.fixture(autouse=True)
def _mejoras_de_prueba(monkeypatch: pytest.MonkeyPatch) -> None:
    """Las pruebas no dependen de qué mejoras estén encendidas de verdad en `memoria/mejoras.json`."""
    monkeypatch.setattr(mejoras, "ARCHIVO", Path("memoria") / "mejoras_de_prueba.json")
    monkeypatch.delenv(mejoras.VARIABLE, raising=False)
