"""Medidor del ritmo de «En este pueblo todos…» sobre un video hecho (prueba 46), con archivos de mentira."""

from __future__ import annotations

import itertools
import json
import wave
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from fabrica.revision import ritmo

SR = 24000


def _voz(silencios: list[tuple[float, float]], segundos: float = 64.0) -> np.ndarray:
    t = np.arange(int(segundos * SR)) / SR
    audio = 0.4 * np.sin(2 * np.pi * 220 * t)
    for inicio, largo in silencios:
        audio[int(inicio * SR) : int((inicio + largo) * SR)] = 0.0
    return audio


def _video(
    carpeta: Path, cortes: int = 39, palabras: int = 300, silencios: tuple[tuple[float, float], ...] = ((59.5, 0.5),),
    lufs: float = -13.0,
) -> Path:  # fmt: skip
    total, tomas = 64 * 30, cortes + 1
    bordes = [round(i * total / tomas) for i in range(tomas + 1)]
    (carpeta / "voz").mkdir(parents=True)
    (carpeta / "tiempos").mkdir()
    (carpeta / "sonido").mkdir()
    plan = {
        "fps": 30,
        "total": total,
        "tomas": [{"inicio": a, "fin": b} for a, b in itertools.pairwise(bordes)],
    }
    (carpeta / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    (carpeta / "tiempos" / "tiempos.json").write_text(
        json.dumps({"palabras": [{"texto": "word"}] * palabras}), encoding="utf-8"
    )
    tramos = [{"inicio_s": 0.0, "fin_s": 59.5}, {"inicio_s": 60.0, "fin_s": 64.0}]
    (carpeta / "voz" / "voz.json").write_text(
        json.dumps({"audio": "voz.wav", "tramos": tramos}), encoding="utf-8"
    )
    (carpeta / "sonido" / "mezcla.json").write_text(json.dumps({"lufs": lufs}), encoding="utf-8")
    with wave.open(str(carpeta / "voz" / "voz.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((_voz(list(silencios)) * 32767).astype("<i2").tobytes())
    return carpeta


def test_46_el_video_del_ejemplo_pasa(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    r = ritmo.medir(_video(tmp_path / "v"))
    assert r.pasa and (r.cortes, r.plano_medio_s, r.palabras_s, r.lufs) == (39, 1.6, 4.69, -13.0)
    assert (r.silabas, r.silabas_s) == (300, 4.69)
    assert r.silencios == ((59.5, 0.5, True),)  # la pausa antes del remate
    assert ritmo.main([str(tmp_path / "v")]) == 0
    assert "PASA la prueba 46" in capsys.readouterr().out
    assert json.loads((tmp_path / "v" / "ritmo.json").read_text(encoding="utf-8"))["pasa"] is True


@pytest.mark.parametrize(
    ("cambio", "que"),
    [
        ({"cortes": 20}, "montar"),
        ({"palabras": 220}, "escribir"),  # 3,4 sílabas por segundo
        ({"palabras": 352}, "recortar"),  # 5,5: muy rápida
        ({"silencios": ((30.0, 1.2),)}, "cortar_silencio"),
        ({"lufs": -14.2}, "mezclar"),
    ],
)
def test_46_lo_que_se_marca(
    tmp_path: Path, cambio: dict[str, Any], que: str, capsys: pytest.CaptureFixture[str]
) -> None:
    carpeta = _video(tmp_path / "v", **cambio)
    assert ritmo.medir(carpeta).que_hacer == (que,)
    assert ritmo.main([str(carpeta)]) == 1
    assert "NO pasa" in capsys.readouterr().out


def test_silencios_cortos_y_audio_vacio() -> None:
    assert ritmo.silencios_de(_voz([(1.0, 0.2)], 3.0), SR) == []  # una respiración no es un silencio
    assert ritmo.silencios_de(_voz([(1.0, 0.8)], 3.0), SR) == [(1.0, 0.8, False)]
    assert ritmo.silencios_de(np.zeros(SR), SR) == [(0.0, 1.0, False)]
    assert ritmo.silencios_de(np.zeros(0), SR) == []


def test_sin_archivos_dice_que_falta(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert ritmo.main([str(tmp_path)]) == 2
    assert "plan.json" in capsys.readouterr().err
    carpeta = _video(tmp_path / "v")
    (carpeta / "plan.json").write_text(json.dumps({"fps": 30, "total": 60, "tomas": []}), encoding="utf-8")
    assert ritmo.main([str(carpeta)]) == 2  # un plan sin tomas da el mensaje, no un error sin explicar
    (carpeta / "plan.json").write_text(json.dumps({"fps": 30}), encoding="utf-8")
    with pytest.raises(ritmo.ErrorRitmo, match="no cuadran"):
        ritmo.medir(carpeta)


def test_medidas_propias_del_formato() -> None:
    from fabrica.config import cargar_config, para_formato

    cfg = cargar_config()
    pueblo = para_formato(cfg, "en_este_pueblo")
    assert (pueblo["guion"]["duracion_min_s"], pueblo["guion"]["duracion_max_s"]) == (65, 90)
    assert pueblo["guion"]["aceleracion"] == cfg["guion"]["aceleracion"] == 1.43  # la aprobada, para todos
    assert pueblo["guion"]["silabas"] is True
    assert para_formato(cfg, "pov") is cfg and para_formato(cfg, "") is cfg
