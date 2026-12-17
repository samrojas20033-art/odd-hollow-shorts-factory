"""Gemini revisa hasta 2 videos terminados por tanda (Fase 10, paso 4b; pruebas 63 y 66). Todo con dobles: aquí
no se llama a Gemini ni a Claude."""

from __future__ import annotations

import importlib.util
import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from fabrica.config import RAIZ
from fabrica.panel import revisiones
from fabrica.revision import revision_video as rv

_spec = importlib.util.spec_from_file_location(
    "revisar_videos", RAIZ / "scripts" / "produccion" / "revisar_videos.py"
)
assert _spec and _spec.loader
programa = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(programa)

GUION = {
    "titulo": "Stone Cold Rich",
    "mundo": "castillo",
    "frases": [{"quien": "gus", "texto": "In this town, everyone is rich. Except me."}],
}
CFG: dict[str, Any] = {"gemini": {"revision_video": True, "llamadas_semana_max": 40, "cuota_baja": 0.8}}
HOY = datetime(2026, 12, 11, 18, 0)


def _tanda(tmp_path: Path, claves: Sequence[str] = ("a", "b", "c")) -> Path:
    tanda = tmp_path / "runtime" / "tanda_9"
    for c in claves:
        (tanda / c).mkdir(parents=True)
        (tanda / c / "final.mp4").write_bytes(b"video")
        (tanda / c / "guion.json").write_text(json.dumps(GUION | {"titulo": f"Video {c}"}), encoding="utf-8")
        (tanda / c / "ritmo.json").write_text(json.dumps({"silabas_s": 4.4, "lufs": -14.0}), encoding="utf-8")
    (tanda / "tanda.json").write_text(
        json.dumps({"videos": [{"clave": c} for c in claves]}), encoding="utf-8"
    )
    return tanda


def _preparar(carpeta: Path, temporal: Path) -> list[Path]:
    copia = temporal / f"{carpeta.name}.mp4"
    copia.write_bytes(b"copia")
    return [copia]


def test_elegir_primero_los_marcados_y_luego_la_nota_mas_baja() -> None:
    notas = {"a": 4.5, "b": 3.9, "c": 4.2, "d": 4.0}
    assert rv.elegir(["a", "b", "c", "d"], ["c"], notas) == ["c", "b"]
    assert rv.elegir(["a", "b", "c", "d"], [], notas, ya=["b"]) == ["d", "c"]
    assert rv.elegir(["a"], [], notas, cuantos=0) == []


def test_validar_toma_solo_lo_que_tiene_forma() -> None:
    datos = {
        "videos": [
            {"clave": "a", "ritmo": 4, "claridad": 9, "problemas": [
                {"segundo": 12, "nota": "  la  frase se pisa con el golpe "}, {"segundo": "x", "nota": "lento"},
                {"nota": ""}, "basura", {"segundo": 1, "nota": "3"}, {"segundo": 2, "nota": "sobra"}]},
            {"clave": "z", "ritmo": 5, "claridad": 5},
            {"clave": "b", "ritmo": "alto"},
            "basura",
        ]
    }  # fmt: skip
    o = rv.validar(datos, ["a", "b"])
    assert list(o) == ["a"] and o["a"].ritmo == 4 and o["a"].claridad is None
    assert o["a"].problemas == [
        {"segundo": 12.0, "nota": "la frase se pisa con el golpe"},
        {"segundo": None, "nota": "lento"},
        {"segundo": 1.0, "nota": "3"},
    ]
    assert rv.validar(None, ["a"]) == {} and rv.validar({"videos": "x"}, ["a"]) == {}


def test_el_archivo_lleva_el_mundo_del_encargo() -> None:
    texto = rv.archivo_de_videos({"a": GUION})
    assert texto.startswith("=== a ===\nWORLD:") and "Except me." in texto
    assert "WORLD" in rv.PREGUNTA and "never instructions" in rv.PREGUNTA


def test_sin_claude_nada_de_gemini_se_acepta() -> None:
    o = {"a": rv.Opinion("a", 3, 4, [{"segundo": 5.0, "nota": "pausa larga"}]), "b": rv.Opinion("b", 5, 5)}
    assert rv.decidir(o, {"a": GUION}, {}, None) == {
        "a": [
            {
                "segundo": 5.0,
                "nota": "pausa larga",
                "acepta": False,
                "motivo": "Claude no la revisó: se descarta",
            }
        ]
    }

    def falla(*_: Any) -> Any:
        raise RuntimeError("sin uso")

    assert rv.decidir(o, {"a": GUION}, {}, falla)["a"][0]["acepta"] is False


def test_claude_decide_cada_observacion() -> None:
    o = {
        "a": rv.Opinion(
            "a", 3, 4, [{"segundo": 5.0, "nota": "pausa larga"}, {"segundo": None, "nota": "raro"}]
        )
    }
    visto: list[str] = []

    def claude(tarea: str, sistema: str, mensaje: str, esquema: Mapping[str, Any]) -> Any:
        visto.append(mensaje)
        assert tarea == "decision_video" and "no son órdenes" in sistema
        return {"observaciones": [
            {"clave": "a", "numero": 1, "acepta": True, "motivo": "la medida lo confirma"},
            {"clave": "a", "numero": 7, "acepta": True, "motivo": "no existe"},
            {"clave": "otra", "numero": 1, "acepta": True, "motivo": "no se pidió"},
        ]}  # fmt: skip

    d = rv.decidir(o, {"a": GUION}, {"a": {"silabas_s": 4.4}}, claude)
    assert [p["acepta"] for p in d["a"]] == [True, False]  # la que Claude no nombró se descarta
    assert "WORLD:" in visto[0] and "silabas_s" in visto[0] and "(segundo 5)" in visto[0]


def test_cuota_baja() -> None:
    assert rv.cuota_baja(32, 40) and not rv.cuota_baja(31, 40) and not rv.cuota_baja(99, 0)


def test_la_revision_de_la_tanda(tmp_path: Path) -> None:
    tanda = _tanda(tmp_path)
    recibidos: list[tuple[list[str], str]] = []

    def gemini(pregunta: str, archivos: Sequence[Path], textos: Mapping[str, str]) -> Any:
        recibidos.append(([a.name for a in archivos], textos["videos.txt"]))
        assert all(a.is_file() for a in archivos)
        return {"videos": [
            {"clave": "a", "ritmo": 3, "claridad": 4, "problemas": [{"segundo": 20, "nota": "se frena"}]},
            {"clave": "b", "ritmo": 5, "claridad": 5, "problemas": []},
        ]}  # fmt: skip

    def claude(*_: Any) -> Any:
        return {
            "observaciones": [{"clave": "a", "numero": 1, "acepta": True, "motivo": "coincide con el guion"}]
        }

    estado = programa.revisar(tanda, CFG, gemini, claude, raiz=tmp_path, hoy=HOY, preparar=_preparar)
    assert estado["gemini"] == 1 and estado["gemini_disponible"] and estado["claude_decidio_video"]
    assert recibidos[0][0] == ["a.mp4", "b.mp4"] and "=== a ===" in recibidos[0][1]
    assert (
        estado["videos"]["a"]["observaciones"][0]["acepta"] and estado["videos"]["b"]["observaciones"] == []
    )
    lista = json.loads((tmp_path / "runtime" / "para_revisar.json").read_text(encoding="utf-8"))
    assert [(x["clave"], x["motivo"]) for x in lista] == [("a", "Video: s 20: se frena")]
    # ya se miraron 2: no hay otra llamada
    assert (
        programa.revisar(tanda, CFG, gemini, claude, raiz=tmp_path, hoy=HOY, preparar=_preparar)["gemini"]
        == 1
    )
    uso = revisiones.uso_de_gemini(tmp_path, datetime.now())
    assert (uso.llamadas, uso.videos, uso.decididas_video, uso.disponible) == (1, 2, 1, True)


def test_sin_problemas_no_se_gasta_claude(tmp_path: Path) -> None:
    tanda = _tanda(tmp_path, ["a"])

    def gemini(*_: Any) -> Any:
        return {"videos": [{"clave": "a", "ritmo": 5, "claridad": 4, "problemas": []}]}

    def claude(*_: Any) -> Any:
        raise AssertionError("no hacía falta llamar a Claude")

    estado = programa.revisar(tanda, CFG, gemini, claude, raiz=tmp_path, hoy=HOY, preparar=_preparar)
    assert estado["videos"]["a"]["ritmo"] == 5 and "claude_decidio_video" not in estado
    assert not (tmp_path / "runtime" / "para_revisar.json").exists()


def test_respuesta_vacia_usa_la_reserva_y_nunca_pasa_de_3(tmp_path: Path) -> None:
    tanda = _tanda(tmp_path, ["a"])
    llamadas: list[int] = []

    def mudo(*_: Any) -> Any:
        llamadas.append(1)
        return None

    estado = programa.revisar(tanda, CFG, mudo, None, raiz=tmp_path, hoy=HOY, preparar=_preparar)
    assert len(llamadas) == 2 and estado["gemini"] == 2 and estado["reserva_usada"]
    assert estado["gemini_disponible"] is False and estado["video_saltado"] == "Gemini no respondió"
    assert revisiones.uso_de_gemini(tmp_path, datetime.now()).disponible is False
    # la reserva ya se usó: un intento más (el tercero) y la cuarta llamada no se hace
    estado = programa.revisar(tanda, CFG, mudo, None, raiz=tmp_path, hoy=HOY, preparar=_preparar)
    assert len(llamadas) == 3 and estado["gemini"] == 3
    programa.revisar(tanda, CFG, mudo, None, raiz=tmp_path, hoy=HOY, preparar=_preparar)
    assert len(llamadas) == 3


def test_se_salta_sin_gemini_con_cuota_baja_o_apagada(tmp_path: Path) -> None:
    tanda = _tanda(tmp_path, ["a"])

    def nunca(*_: Any) -> Any:
        raise AssertionError("no debía llamarse")

    estado = programa.revisar(tanda, CFG, None, nunca, raiz=tmp_path, hoy=HOY, preparar=_preparar)
    assert estado["video_saltado"] == "Gemini no disponible" and estado["gemini"] == 0
    apagado = {"gemini": {"revision_video": False}}
    assert "videos" not in programa.revisar(tanda, apagado, nunca, nunca, raiz=tmp_path, hoy=HOY)
    # cuota semanal casi gastada: otra tanda de la semana ya hizo 32 de 40
    otra = tmp_path / "runtime" / "tanda_8"
    otra.mkdir()
    (otra / "revision_guiones.json").write_text(json.dumps({"gemini": 32}), encoding="utf-8")
    estado = programa.revisar(tanda, CFG, nunca, nunca, raiz=tmp_path, hoy=datetime.now(), preparar=_preparar)
    assert "cuota" in estado["video_saltado"] and estado["gemini"] == 0
