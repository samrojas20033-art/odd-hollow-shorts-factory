"""Prueba 50: claridad de la voz línea por línea y cortes pegados a la voz."""

from __future__ import annotations

from collections.abc import Sequence
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from fabrica import calculos
from fabrica.produccion import guion_a_tomas as G
from fabrica.produccion import locucion as L
from fabrica.produccion.voz import FRECUENCIA
from fabrica.revision import claridad
from fabrica.salud import buscar_ffmpeg

FFMPEG = buscar_ffmpeg()
con_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="sin ffmpeg")


def test_50_claridad_4_de_10_se_regenera_y_6_pasa() -> None:
    assert not calculos.linea_se_entiende(4, 10)
    assert calculos.linea_se_entiende(6, 10)
    assert calculos.linea_se_entiende(5, 10)  # la mitad exacta pasa
    assert calculos.intensidad_menor(4) == 3 and calculos.intensidad_menor(1) == 1
    assert calculos.intensidad_menor(0) == 0
    with pytest.raises(ValueError):
        calculos.linea_se_entiende(11, 10)


def test_50_un_corte_0_6_antes_se_mueve_y_uno_0_15_pasa() -> None:
    assert calculos.corte_pegado("9.4", 10) == 10
    assert calculos.corte_pegado("9.85", 10) == Fraction("9.85")
    assert calculos.corte_pegado("10.2", 10) == Fraction("10.2")
    assert calculos.corte_pegado("10.21", 10) == 10


def test_cuantas_palabras_entiende() -> None:
    esperadas = claridad.palabras("My best friend Gus got flying. Cool-cool.")
    assert esperadas == ["MY", "BEST", "FRIEND", "GUS", "GOT", "FLYING", "COOL", "COOL"]
    assert (
        claridad.entendidas(esperadas, ["MY", "DES", "RAN", "GUSS", "GAT", "FLYING"]) == 3
    )  # MY, GUSS y FLYING
    assert claridad.entendidas(esperadas, []) == 0
    assert claridad.entendidas(["A", "B"], ["B", "A"]) == 1  # en orden


def test_lectura_directa_de_las_letras() -> None:
    vocabulario = {"<pad>": 0, "|": 1, "G": 2, "O": 3}
    ids = [2, 2, 0, 3, 1, 2, 0, 3]
    emisiones = np.eye(4)[ids]
    assert claridad.leer_letras(emisiones, vocabulario) == ["GO", "GO"]


class Falsa:
    def __init__(self) -> None:
        self.exageraciones: list[tuple[str, float]] = []

    def sintetizar(self, texto: str, voz: str, velocidad: float = 1.0) -> Any:
        return np.full(FRECUENCIA // 2, 0.2, dtype=np.float32)

    def sintetizar_emocion(
        self, texto: str, voz: str, velocidad: float, exageracion: float, cfg: float
    ) -> Any:
        self.exageraciones.append((texto, exageracion))
        return self.sintetizar(texto, voz, velocidad)


CFG: dict[str, Any] = {
    "voz": {
        "narrador": "af_heart",
        "personajes": {"vera": "vera_kore"},
        "tono": 1.08,
        "claridad": {"minimo": 0.5, "intentos": 2},
    },
    "guion": {"aceleracion": 1.5, "duracion_min_s": 1, "duracion_max_s": 50, "margen_s": 5},
}


def _guion() -> L.Guion:
    return L.leer_guion(
        {
            "gancho": "My town has rules",
            "texto_gancho": "RULES",
            "frases": [
                {"quien": "vera", "texto": "My town has rules.", "emocion": "alegre", "intensidad": 4},
                {
                    "quien": "vera",
                    "texto": "Nobody follows them today.",
                    "emocion": "asustada",
                    "intensidad": 5,
                },
            ],
        },
        {"vera"},
    )


def _oidor(por_intento: Sequence[Sequence[int]]) -> L.Oidor:
    vueltas = iter(por_intento)

    def oir(wav: Path, lineas: Sequence[tuple[float, float, str]]) -> list[tuple[int, int]]:
        assert wav.is_file()
        return [(n, 4) for n in next(vueltas)]

    return oir


@con_ffmpeg
def test_la_linea_que_no_se_entiende_se_regenera_con_menos_intensidad(tmp_path: Path) -> None:
    assert FFMPEG
    voz = Falsa()
    res = L.producir_voz(_guion(), tmp_path, voz, FFMPEG, CFG, oidor=_oidor([[4, 1], [4, 3]]))
    assert res.duracion_s > 0
    textos = [t for t, _ in voz.exageraciones]
    assert textos.count("My town has rules.") == 1  # la que se entendió no se vuelve a hacer
    assert textos.count("Nobody follows them today.") == 2
    antes, despues = [e for t, e in voz.exageraciones if t.startswith("Nobody")]
    assert despues < antes
    informe = __import__("json").loads((tmp_path / "voz" / "voz.json").read_text(encoding="utf-8"))[
        "claridad"
    ]
    assert informe["regeneradas"][0]["frase"] == 2 and informe["para_revisar"] == []


@con_ffmpeg
def test_si_sigue_sin_entenderse_se_marca(tmp_path: Path) -> None:
    assert FFMPEG
    voz = Falsa()
    L.producir_voz(_guion(), tmp_path, voz, FFMPEG, CFG, oidor=_oidor([[4, 0], [4, 1], [4, 0]]))
    assert sum(1 for t, _ in voz.exageraciones if t.startswith("Nobody")) == 3  # 2 intentos más
    informe = __import__("json").loads((tmp_path / "voz" / "voz.json").read_text(encoding="utf-8"))[
        "claridad"
    ]
    assert [x["frase"] for x in informe["para_revisar"]] == [2]
    assert informe["regeneradas"][0]["puntos_menos"] == 1  # queda la toma que mejor se entendió


@con_ffmpeg
def test_sin_reconocedor_no_se_produce(tmp_path: Path) -> None:
    assert FFMPEG
    with pytest.raises(L.VozError, match="reconocedor"):
        L.producir_voz(_guion(), tmp_path, Falsa(), FFMPEG, CFG)


def _tramo(inicio: float, fin: float, frase: int) -> Any:
    return G._Tramo(inicio, fin, {"frase": frase, "parte": "voz", "tipo": "primer_plano"})


def test_al_juntar_tomas_no_entra_antes_la_imagen_de_otra_frase() -> None:
    corta, larga = _tramo(0.0, 0.6, 1), _tramo(0.6, 2.0, 2)
    assert G._quien_gana(corta, larga) is corta  # la imagen de la frase 2 no puede entrar 0,6 s antes
    apenas = _tramo(0.0, 0.15, 1)
    assert G._quien_gana(apenas, larga) is larga
    assert G._quien_gana(_tramo(0.0, 0.6, 1), _tramo(0.6, 2.0, 1)).inicio == 0.6  # misma frase: la más larga
    assert G.PRESTAMO_MAX_S == 0.2


def test_al_juntar_las_dos_primeras_tomas_el_video_abre_cerca_del_personaje() -> None:
    cerca, grupo = _tramo(0.0, 0.6, 1), G._Tramo(0.6, 2.0, {"frase": 1, "parte": "voz", "tipo": "grupo"})
    assert G._quien_gana(cerca, grupo) is grupo  # en medio del video gana la más larga
    assert G._quien_gana(cerca, grupo, abre=True) is cerca  # al abrir, la que sirve de primer cuadro
    assert G._quien_gana(_tramo(0.0, 0.6, 1), _tramo(0.6, 2.0, 1), abre=True).inicio == 0.6  # las dos sirven
