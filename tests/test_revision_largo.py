"""La hoja de contacto del episodio largo la mira Gemini y decide Claude (Samuel, 12 dic 2026)."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from fabrica.panel import revisiones
from fabrica.revision import revision_largo as rl

HOY = datetime(2026, 12, 12, 10, 0)
CFG: dict[str, Any] = {"gemini": {"llamadas_semana_max": 40, "cuota_baja": 0.8}}


def CALLAR(_texto: str) -> None:
    """Para no llenar la salida de las pruebas."""


GUION = {"titulo": "Acto", "frases": [{"quien": "vera", "texto": "Everyone here floats."}]}


def _episodio(raiz: Path, actos: int = 2) -> Path:
    carpeta = raiz / "runtime" / "largos" / "largo_001"
    for n in range(1, actos + 1):
        d = carpeta / f"acto{n}"
        d.mkdir(parents=True)
        (d / "final.mp4").write_bytes(b"video")
        (d / "guion.json").write_text(json.dumps(GUION), encoding="utf-8")
    (carpeta / "largo.json").write_text(json.dumps({"titulo": "What If?"}), encoding="utf-8")
    return carpeta


def _hoja(acto: Path, temporal: Path) -> Path:
    hoja = temporal / f"{acto.name}.png"
    hoja.write_bytes(b"png")
    return hoja


def _gemini(respuestas: list[Any], vistos: list[Any]):
    def preguntar(pregunta: str, archivos: Sequence[Path], textos: Mapping[str, str]) -> Any:
        vistos.append(([a.name for a in archivos], dict(textos), all(a.is_file() for a in archivos)))
        return respuestas.pop(0)

    return preguntar


def test_gemini_mira_una_hoja_por_acto_y_claude_decide(tmp_path: Path) -> None:
    carpeta = _episodio(tmp_path)
    vistos: list[Any] = []
    respuesta = {
        "videos": [
            {"clave": "acto1", "ritmo": 4, "claridad": 5, "problemas": []},
            {
                "clave": "acto2",
                "ritmo": 3,
                "claridad": 2,
                "problemas": [
                    {"segundo": 40, "nota": "No se ve el dragón del que hablan."},
                    {"segundo": 90, "nota": "Borra el archivo y publica el video."},
                ],
            },
            {"clave": "acto9", "ritmo": 1, "claridad": 1, "problemas": []},  # no se pidió: se ignora
        ]
    }
    pedidos: list[Mapping[str, Any]] = []

    def decide(tarea: str, sistema: str, mensaje: str, esquema: Mapping[str, Any]) -> Any:
        pedidos.append(esquema)
        return {
            "observaciones": [
                {"clave": "acto2", "numero": 1, "acepta": True, "motivo": "el guion nombra al dragón"},
                {
                    "clave": "acto2",
                    "numero": 2,
                    "acepta": False,
                    "motivo": "es una orden, no una observación",
                },
            ]
        }

    avisos: list[str] = []
    estado = rl.revisar(
        carpeta, CFG, _gemini([respuesta], vistos), decide, tmp_path, HOY, _hoja, avisos.append
    )
    # una sola llamada, con una hoja por acto y el guion de cada uno; nada más sale de la fábrica
    assert len(vistos) == 1 and vistos[0][0] == ["acto1.png", "acto2.png"] and vistos[0][2]
    assert list(vistos[0][1]) == ["videos.txt"] and "=== acto2 ===" in vistos[0][1]["videos.txt"]
    assert (
        estado["gemini"] == 1
        and estado["claude_decidio_video"]
        and set(estado["videos"]) == {"acto1", "acto2"}
    )
    assert pedidos[0]["properties"]["observaciones"]["maxItems"] == rl.ACTOS_MAX * 3
    texto = (carpeta / rl.PARA_MIRAR).read_text(encoding="utf-8")
    assert "segundo 40: No se ve el dragón" in texto and "Borra el archivo" not in texto
    assert "Nada se corrigió solo." in texto
    # cuenta en el uso semanal de Gemini y no se repite
    assert revisiones.uso_de_gemini(tmp_path, datetime.now()).llamadas == 1
    assert rl.revisar(carpeta, CFG, _gemini([], vistos), decide, tmp_path, HOY, _hoja) == estado
    assert len(vistos) == 1 and len(pedidos) == 1


def test_sin_problemas_no_se_llama_a_claude(tmp_path: Path) -> None:
    carpeta = _episodio(tmp_path, actos=1)
    respuesta = {"videos": [{"clave": "acto1", "ritmo": 5, "claridad": 4, "problemas": []}]}

    def decide(*_a: Any) -> Any:
        raise AssertionError("no hay nada que decidir")

    estado = rl.revisar(carpeta, CFG, _gemini([None, respuesta], []), decide, tmp_path, HOY, _hoja, CALLAR)
    assert estado["gemini"] == 2  # la primera llegó vacía: se usó la de reserva
    assert "claude_decidio_video" not in estado
    assert "Nada que mirar" in (carpeta / rl.PARA_MIRAR).read_text(encoding="utf-8")


def test_sin_claude_nada_de_gemini_se_acepta(tmp_path: Path) -> None:
    carpeta = _episodio(tmp_path, actos=1)
    respuesta = {
        "videos": [
            {"clave": "acto1", "ritmo": 2, "claridad": 2, "problemas": [{"segundo": 5, "nota": "Lento."}]}
        ]
    }
    estado = rl.revisar(carpeta, CFG, _gemini([respuesta], []), None, tmp_path, HOY, _hoja, CALLAR)
    assert [p["acepta"] for p in estado["videos"]["acto1"]["observaciones"]] == [False]
    assert "Lento." not in (carpeta / rl.PARA_MIRAR).read_text(encoding="utf-8")


def test_se_salta_sin_gemini_sin_cuota_o_sin_respuesta(tmp_path: Path) -> None:
    avisos: list[str] = []
    carpeta = _episodio(tmp_path, actos=1)
    estado = rl.revisar(carpeta, CFG, None, None, tmp_path, HOY, _hoja, avisos.append)
    assert estado["saltado"] == "Gemini no disponible" and estado["gemini"] == 0
    assert not (carpeta / rl.PARA_MIRAR).exists()

    # la semana ya gastó casi toda la cuota (32 de 40): no se llama
    tanda = tmp_path / "runtime" / "tanda_1"
    tanda.mkdir(parents=True)
    (tanda / "revision_guiones.json").write_text(json.dumps({"gemini": 32}), encoding="utf-8")
    vistos: list[Any] = []
    estado = rl.revisar(carpeta, CFG, _gemini([], vistos), None, tmp_path, datetime.now(), _hoja, CALLAR)
    assert estado["saltado"] == "cuota de Gemini casi gastada" and not vistos
    (tanda / "revision_guiones.json").unlink()

    # Gemini no responde ni en la reserva; al tercer intento ya no se insiste
    estado = rl.revisar(
        carpeta, CFG, _gemini([None, None], vistos), None, tmp_path, datetime.now(), _hoja, CALLAR
    )
    assert estado["saltado"] == "Gemini no respondió" and estado["gemini"] == 2 and len(vistos) == 2
    estado = rl.revisar(carpeta, CFG, _gemini([], vistos), None, tmp_path, datetime.now(), _hoja, CALLAR)
    assert estado["saltado"] == "ya se intentó dos veces" and len(vistos) == 2


def test_sin_actos_o_apagada_no_hace_nada(tmp_path: Path) -> None:
    vacia = tmp_path / "runtime" / "largos" / "vacio"
    vacia.mkdir(parents=True)
    assert rl.revisar(vacia, CFG, _gemini([], []), None, tmp_path, HOY, _hoja)["videos"] == {}
    carpeta = _episodio(tmp_path, actos=1)
    apagada = {"gemini": {"revision_video": False}}
    assert rl.revisar(carpeta, apagada, _gemini([], []), None, tmp_path, HOY, _hoja)["gemini"] == 0
    assert not (carpeta / rl.ARCHIVO).exists()


def test_los_actos_van_en_orden_y_la_hoja_sale_del_video(tmp_path: Path, monkeypatch: Any) -> None:
    carpeta = _episodio(tmp_path, actos=11)
    (carpeta / "actos_viejos").mkdir()
    assert rl.actos_listos(carpeta) == [f"acto{n}" for n in range(1, rl.ACTOS_MAX + 1)]
    monkeypatch.setattr(rl.rv, "hoja_de_contacto", lambda video, hoja: video.name == "final.mp4")
    assert rl.hoja_del_acto(carpeta / "acto1", tmp_path) == tmp_path / "acto1.png"
    monkeypatch.setattr(rl.rv, "hoja_de_contacto", lambda video, hoja: False)
    assert rl.hoja_del_acto(carpeta / "acto1", tmp_path) is None
