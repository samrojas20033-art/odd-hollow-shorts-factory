"""La puerta de Gemini (prueba 73): carpeta temporal fuera del proyecto, sin aprobación automática, nunca obligatorio."""

from collections.abc import Mapping
from pathlib import Path

import pytest

from fabrica import calculos_cierre, gemini
from fabrica.config import RAIZ


def test_llamada_aislada_y_carpeta_quitada(tmp_path: Path) -> None:
    visto: dict[str, object] = {}
    hoja = tmp_path / "hoja.png"
    hoja.write_bytes(b"png")

    def corredor(
        args: list[str], carpeta: Path, entorno: Mapping[str, str], tiempo_s: float
    ) -> tuple[int, str]:
        visto.update(
            args=args,
            carpeta=carpeta,
            entorno=dict(entorno),
            dentro=sorted(p.name for p in carpeta.iterdir()),
        )
        return 0, ' ok {"nota": 4} \n'

    r = gemini.llamar("Lee guion.txt", [hoja], {"guion.txt": "In this town…"}, corredor=corredor, exe="agy")
    assert r == 'ok {"nota": 4}' and gemini.json_de(r) == {"nota": 4}
    carpeta = visto["carpeta"]
    assert isinstance(carpeta, Path) and not carpeta.exists()  # se quita al terminar
    assert visto["dentro"] == ["guion.txt", "hoja.png"]  # solo lo de esta llamada
    args = visto["args"]
    assert isinstance(args, list)
    assert calculos_cierre.gemini_aislado(str(carpeta), str(RAIZ), args[1:])
    assert RAIZ.resolve() not in carpeta.resolve().parents and carpeta.resolve() != RAIZ.resolve()
    assert not any("skip-permissions" in a or a == "--mode" for a in args)


def test_el_entorno_no_lleva_llaves() -> None:
    limpio = gemini.entorno_limpio(
        {"PATH": "x", "YOUTUBE_API_KEY": "secreta", "Temp": "t", "ANTHROPIC_API_KEY": "k"}
    )
    assert limpio == {"PATH": "x", "Temp": "t"}


@pytest.mark.parametrize(
    "nombre", [".env", "token.json", "datos.db", "client_secret.json", "guion.exe", "llaves.txt"]
)
def test_nunca_recibe_llaves_ni_la_base(tmp_path: Path, nombre: str) -> None:
    ruta = tmp_path / nombre
    ruta.write_text("x", encoding="utf-8")
    with pytest.raises(gemini.ErrorGemini):
        gemini.llamar("hola", [ruta], exe="agy", corredor=lambda *a: (0, "no"))
    with pytest.raises(gemini.ErrorGemini):
        gemini.llamar("hola", textos={nombre: "x"}, exe="agy", corredor=lambda *a: (0, "no"))


def test_errores_del_que_llama(tmp_path: Path) -> None:
    for mensaje in ("  ", "x" * (gemini.MENSAJE_MAX + 1)):
        with pytest.raises(gemini.ErrorGemini):
            gemini.llamar(mensaje, exe="agy")
    with pytest.raises(gemini.ErrorGemini):
        gemini.llamar("hola", [tmp_path / "no_esta.txt"], exe="agy")
    with pytest.raises(gemini.ErrorGemini):
        gemini.llamar("hola", textos={"sub/guion.txt": "x"}, exe="agy")
    with pytest.raises(gemini.ErrorGemini):  # nunca desde el proyecto
        gemini.llamar(
            "hola", exe="agy", proyecto=Path(gemini.tempfile.gettempdir()), corredor=lambda *a: (0, "x")
        )


def test_nunca_es_obligatorio(monkeypatch: pytest.MonkeyPatch) -> None:
    dichos: list[str] = []
    monkeypatch.setattr(gemini, "ejecutable", lambda: None)
    assert gemini.llamar("hola", log=dichos.append) is None and not gemini.disponible()
    assert gemini.llamar("hola", exe="agy", corredor=lambda *a: (1, "sin cuota"), log=dichos.append) is None
    assert gemini.llamar("hola", exe="agy", corredor=lambda *a: (0, "  "), log=dichos.append) is None

    def colgado(*_: object) -> tuple[int, str]:
        raise OSError("no arranca")

    assert gemini.llamar("hola", exe="agy", corredor=colgado, log=dichos.append) is None
    assert len(dichos) == 4 and all("se salta" in d for d in dichos)


def test_json_de_es_dato() -> None:
    assert gemini.json_de(None) is None and gemini.json_de("sin llaves") is None
    assert gemini.json_de("{roto}") is None and gemini.json_de("[1, 2]") is None
    assert gemini.json_de('Claro:\n```json\n{"a": 1}\n```') == {"a": 1}


def test_ejecutable_y_corredor_real(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(gemini.shutil, "which", lambda _: None)
    assert gemini.ejecutable() is None
    exe = tmp_path / "agy" / "bin" / "agy.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    assert gemini.ejecutable() == str(exe)
    codigo, salida = gemini._correr(  # pyright: ignore[reportPrivateUsage]
        [sys.executable, "-c", "print('hola')"], tmp_path, gemini.entorno_limpio(), 30
    )
    assert codigo == 0 and salida.strip() == "hola"
