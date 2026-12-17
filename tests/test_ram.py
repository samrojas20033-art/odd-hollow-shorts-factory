"""Regla de memoria: una tarea pesada a la vez y nunca con menos de 4 GB libres."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from fabrica import ram


def test_mide_memoria_real() -> None:
    assert 0 < ram.libre_gb() < 4096


def test_con_poca_memoria_espera() -> None:
    medidas = iter([2.0, 3.9, 4.0])
    esperas: list[float] = []
    assert ram.esperar_memoria("render", medir=lambda: next(medidas), dormir=esperas.append) == 4.0
    assert len(esperas) == 2


def test_si_nunca_hay_memoria_avisa() -> None:
    with pytest.raises(ram.SinMemoria, match="1.0 GB"):
        ram.esperar_memoria("render", medir=lambda: 1.0, dormir=lambda _: None, espera_max_s=30)


def test_una_sola_tarea_a_la_vez(tmp_path: Path) -> None:
    candado = tmp_path / "turno.lock"
    comun = {"candado": candado, "medir": lambda: 16.0, "dormir": lambda _: None, "espera_max_s": 30}
    esperando = pytest.raises(ram.SinMemoria, match="otra tarea")
    with ram.tarea_pesada("voz", **comun), esperando, ram.tarea_pesada("render", **comun):
        pass
    with ram.tarea_pesada("render", **comun) as libre:  # al terminar la primera, hay turno
        assert libre == 16.0


def test_correr_un_programa_con_turno(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import contextlib
    import sys

    pedidos: list[str] = []
    monkeypatch.setattr(ram, "tarea_pesada", lambda n: pedidos.append(n) or contextlib.nullcontext())
    assert ram.main(["poses", sys.executable, "-c", "raise SystemExit(3)"]) == 3 and pedidos == ["poses"]


def test_el_vigia_recuerda_la_memoria_mas_baja_y_la_del_final() -> None:
    medidas = iter([16.0, 9.5, 15.0])
    vigia = ram.Vigia(medir=lambda: next(medidas, 15.0), cada_s=0.01)
    with vigia:
        time.sleep(0.2)
    assert vigia.minimo == 9.5 and vigia.final == 15.0
    assert vigia.nota() == "mínimo 9.5 GB, 15.0 GB al terminar"


def test_el_vigia_no_rompe_el_paso_si_no_se_puede_medir() -> None:
    def falla() -> float:
        raise ram.SinMemoria("sin medida")

    with ram.Vigia(medir=falla, cada_s=0.01) as vigia:
        pass
    assert vigia.nota() == ""


def test_la_tanda_revisa_la_memoria_antes_de_cada_video(monkeypatch: pytest.MonkeyPatch) -> None:
    from fabrica.cola import tanda

    def sin_memoria(nombre: str) -> float:
        raise ram.SinMemoria(f"«{nombre}» no empezó: solo hay 1.0 GB libres")

    avisos: list[str] = []
    monkeypatch.setattr(tanda.ram, "esperar_memoria", sin_memoria)
    tanda._esperar_memoria("video x", avisos.append)  # se anota y no tumba la tanda
    assert avisos == ["Memoria: «video x» no empezó: solo hay 1.0 GB libres"]


def test_anota_el_bloque_no_paginado_y_los_identificadores_de_razer() -> None:
    assert (
        ram.sistema(lambda: 1.834, lambda: 314408)
        == "no paginado 1.83 GB, RzDLLService 314408 identificadores"
    )
    assert ram.sistema(lambda: None, lambda: None) == "RzDLLService cerrado"
    real = ram.no_paginado_gb()
    assert real is not None and 0 < real < 64
    assert ram.identificadores("nombre; raro") is None  # nunca se arma una orden con texto extraño
