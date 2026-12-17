"""Pruebas 47 a 49 (huella de voz, huella de música, catálogo que crece), la muletilla y los medidores."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from fabrica import calculos as C
from fabrica.produccion import emocion as E
from fabrica.produccion import huella_voz as H
from fabrica.produccion import locucion as L
from fabrica.produccion.voz import FRECUENCIA, guardar_wav
from fabrica.revision import huella_musica as RM
from fabrica.revision import huella_voz as RV
from fabrica.salud import buscar_ffmpeg

FFMPEG = buscar_ffmpeg()
con_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="sin ffmpeg")

# ------------------------------------------------------------------ prueba 47


def test_prueba_47_huella_de_voz():
    # Vera desde el 8 dic 2026: 168-185 Hz, presencia 9-11 dB, agudos con 4 dB como mucho; rango de tono 12-23.
    assert C.huella_voz(176, "20.5", 10, 14).pasa
    aguda = C.huella_voz(193, "20.5", 10, 14)
    assert aguda.subir_st == Decimal("-1.6") and not aguda.pasa  # 12 × log2(176 ÷ 193)
    apagada = C.huella_voz(176, "20.5", "16.9", 14)
    assert apagada.realzar_db == Decimal("4.0")  # pediría 6,9: no pasa de 4
    plana = C.huella_voz(176, "11.8", 10, 14)
    assert plana.mas_emocion and not plana.subir_st and not plana.realzar_db


def test_huella_de_voz_bordes():
    assert C.huella_voz(168, 12, 9, 12, "0.9").pasa and C.huella_voz(185, 23, 11, 16).pasa
    a = C.huella_voz(220, 25, 7, "17.2", "0.8")
    assert a.subir_st < 0 and a.realzar_db == Decimal("-3.0")
    assert a.menos_emocion and a.comprimir and a.mas_voz and not a.soltar
    assert C.huella_voz(176, 20, 10, 10).soltar
    with pytest.raises(ValueError):
        C.huella_voz(0, 20, 8, 14)


# ------------------------------------------------------------------ prueba 48


def test_prueba_48_huella_de_musica():
    assert C.huella_musica("0.02", 96, "4.6", 16).pasa
    assert C.huella_musica("0.65", 96, "4.6", 16).descartar == ("bateria",)
    fuerte = C.huella_musica("0.02", 96, "4.6", 6)
    assert fuerte.descartar == () and fuerte.bajar_db == Decimal("10.0")


def test_huella_de_musica_bordes_y_distancia():
    assert C.huella_musica("0.02", 130, 2, 16).descartar == ("pulsos", "notas")
    assert C.huella_musica(0, 90, 4, 14).pasa and C.huella_musica("0.1", 112, 5, 18).pasa
    assert C.huella_musica("0.02", 96, "4.6", 20).bajar_db == Decimal("-4.0")
    with pytest.raises(ValueError):
        C.huella_musica("1.5", 96, 4, 16)
    centro = C.distancia_huella_musica("0.02", 96, "4.6", True, "0.05")
    assert centro == 0
    assert C.distancia_huella_musica("0.02", 96, "4.6", False, "0.05") > centro
    assert C.distancia_huella_musica("0.35", 96, "4.6", True, "0.05") > C.distancia_huella_musica(
        "0.02", 140, "4.6", True, "0.05"
    )  # la batería pesa más que el pulso


# ------------------------------------------------------------------ prueba 49


def test_prueba_49_catalogo_que_crece():
    catalogo = ["vaca", "perro", "gato"]
    assert C.catalogo_crece("Vaca", catalogo, None) == "pasa"
    assert C.catalogo_crece("pulpo", catalogo, "CC0") == "agregar"
    assert C.catalogo_crece("pulpo", catalogo, None) == "devolver"
    assert C.catalogo_crece("pulpo", catalogo, "CC-BY 4.0") == "devolver"  # otra licencia: no entra
    assert C.licencia_entra("cc0 1.0 universal") and C.licencia_entra("Public Domain")
    assert not C.licencia_entra("CC-BY-NC") and not C.licencia_entra("")
    with pytest.raises(ValueError):
        C.catalogo_crece("  ", catalogo, None)


# ------------------------------------------------------------------ medidor de voz


def _voz_falsa(hz_a: float, hz_b: float, segundos: float = 3.0, brillo: float = 0.02) -> Any:
    """Un «canto» que sube de `hz_a` a `hz_b`, con armónicos, y medio segundo de silencio en el medio."""
    t = np.arange(int(segundos * FRECUENCIA)) / FRECUENCIA
    f = np.linspace(hz_a, hz_b, len(t))
    fase = 2 * np.pi * np.cumsum(f) / FRECUENCIA
    onda = 0.4 * np.sin(fase) + 0.2 * np.sin(2 * fase) + brillo * np.sin(2 * np.pi * 3500 * t)
    onda *= 0.6 + 0.4 * np.sin(2 * np.pi * 1.5 * t)
    medio = len(t) // 2
    onda[medio : medio + FRECUENCIA // 2] = 0.0
    return onda


def test_el_medidor_de_voz_lee_tono_rango_y_silencios(tmp_path: Path):
    m = RV.medir_audio(_voz_falsa(150, 300), FRECUENCIA)
    assert 195 <= m.tono_hz <= 235  # la mediana de una subida de 150 a 300 Hz
    assert 9 <= m.rango_st <= 12.5  # una octava menos las puntas
    assert 0.75 <= m.activa <= 0.9  # medio segundo callado de tres
    brillante = RV.medir_audio(_voz_falsa(150, 300, brillo=0.2), FRECUENCIA)
    assert brillante.presencia_db < m.presencia_db - 10
    guardar_wav(_voz_falsa(190, 200).astype(np.float32), tmp_path / "voz" / "voz.wav")
    de_carpeta = RV.medir(tmp_path)
    assert 185 <= de_carpeta.tono_hz <= 205 and "más emoción" in " ".join(RV.que_falta(de_carpeta))
    assert RV.main([str(tmp_path)]) == 0 and RV.main([str(tmp_path / "no_hay")]) == 1
    with pytest.raises(ValueError):
        RV.medir_audio(np.zeros(100), FRECUENCIA)
    with pytest.raises(ValueError):
        RV.medir_audio(np.zeros(FRECUENCIA), FRECUENCIA)


def test_filtro_y_mascara_de_la_huella():
    cadena = H.filtro(1.8, 5.0, -22.0, {"corte_hz": 90, "compresion": 3.0, "deesser": 0.4})
    assert cadena.startswith("rubberband=pitch=1.109") and "formant=preserved" in cadena
    assert "highpass=f=90" in cadena and "g=5.00" in cadena and "deesser" in cadena and "ratio=3.00" in cadena
    sola = H.filtro(0.0, 0.0, -22.0, {"compresion": 1.0, "deesser": 0})
    assert sola == "highpass=f=90:poles=2"  # sin nada que corregir solo queda el corte de graves
    m = H.mascara(FRECUENCIA, FRECUENCIA, [(0.2, 0.5)])
    assert m[0] == 0 and m[int(0.35 * FRECUENCIA)] == 1 and m[-1] == 0
    assert 0 < m[int(0.2 * FRECUENCIA)] < 1  # rampa


@con_ffmpeg
def test_ajustar_corrige_solo_los_tramos_pedidos_sin_cambiar_la_duracion(tmp_path: Path):
    assert FFMPEG is not None
    audio = np.concatenate([_voz_falsa(150, 190, 2.0), _voz_falsa(150, 190, 2.0)])
    ruta = tmp_path / "voz.wav"
    guardar_wav(audio.astype(np.float32), ruta)
    informe = H.ajustar(ruta, [(0.0, 2.0)], {"vueltas": 2, "compresion": 3.0}, FFMPEG)
    despues, _ = RV.leer_wav(ruta)
    antes, _ = RV.leer_wav(tmp_path / "voz_sin_huella.wav")
    assert len(despues) == len(antes) == len(audio)
    lejos = slice(int(2.5 * FRECUENCIA), int(2.9 * FRECUENCIA))
    assert np.allclose(despues[lejos], antes[lejos], atol=2e-3)  # fuera del tramo no se toca
    assert informe["valores"]["subir_st"] > 0  # era grave: se sube
    assert RV.medir_audio(despues[: 2 * FRECUENCIA], FRECUENCIA).tono_hz > informe["antes"]["tono_hz"]
    vacio = H.ajustar(ruta, [], {}, FFMPEG)
    assert vacio["vueltas"] == 0


# ------------------------------------------------------------------ muletilla


def test_partir_la_muletilla():
    m = "Cool. Cool cool cool."
    assert L.partir_muletilla("I was fine. Cool. Cool cool cool. Until I hiccupped.", m) == [
        ("I was fine.", False),
        ("Cool. Cool cool cool.", True),
        ("Until I hiccupped.", False),
    ]
    assert L.partir_muletilla("Gus got flying. cool. cool cool cool", m)[-1] == ("cool. cool cool cool", True)
    assert L.partir_muletilla("Nothing here.", m) == [("Nothing here.", False)]
    assert L.partir_muletilla("Cool story.", "") == [("Cool story.", False)]
    assert L.silabas("Until I hiccupped.") == 6 and L.silabas("Hmm") == 1


def test_la_muletilla_sube_un_punto_cada_vez_y_el_remate_va_al_reves():
    exageraciones = [L.entrega_muletilla(i, 1.0, remate=False).exageracion for i in range(5)]
    assert exageraciones == sorted(exageraciones) and exageraciones[0] < exageraciones[3]
    assert exageraciones[3] == exageraciones[4]  # el tope es intensidad 5
    remate = L.entrega_muletilla(5, 1.0, remate=True)
    assert (
        remate == E.entrega("seria", 2)
        and remate.velocidad < 1 < L.entrega_muletilla(0, 1.0, False).velocidad
    )


class _Falsa:
    """Voz de mentira con control de emoción; un trozo marcado sale con «palabras inventadas» (dura el triple)."""

    def __init__(self) -> None:
        self.dicho: list[tuple[str, float]] = []

    def sintetizar(self, texto: str, voz: str, velocidad: float = 1.0) -> Any:
        return self.sintetizar_emocion(texto, voz, velocidad, 0.5, 0.5)

    def sintetizar_emocion(
        self, texto: str, voz: str, velocidad: float, exageracion: float, cfg: float
    ) -> Any:
        self.dicho.append((texto, exageracion))
        largo = 0.12 * L.silabas(texto) * (5 if texto == "Until I hiccupped." else 1)
        n = int(largo * FRECUENCIA / velocidad)
        return 0.5 * np.sin(np.arange(n) * 2 * np.pi * 220 / FRECUENCIA)


CFG: dict[str, Any] = {
    "voz": {"narrador": "af_heart", "personajes": {"vera": "vera_kore", "gus": "am_puck"}, "tono": 1.08},
    "guion": {"aceleracion": 1.5, "duracion_min_s": 1, "duracion_max_s": 50, "margen_s": 5},
}
GUION = {
    "gancho": "In this town",
    "frases": [
        {"quien": "vera", "texto": "In this town powers show up. Cool. Cool cool cool."},
        {"quien": "gus", "texto": "Cool. Cool cool cool. Up top!"},
        {
            "quien": "vera",
            "texto": "I was fine. Cool. Cool cool cool. Until I hiccupped.",
            "emocion": "alegre",
        },
        {
            "quien": "vera",
            "texto": "Gus is on fire. Cool. Cool cool cool.",
            "emocion": "sarcastica",
            "intensidad": 1,
        },
    ],
}


@con_ffmpeg
def test_la_voz_dice_la_muletilla_aparte_y_no_deja_palabras_inventadas(tmp_path: Path):
    assert FFMPEG is not None
    cfg = {**CFG, "voz": CFG["voz"] | {"muletillas": {"vera": "Cool. Cool cool cool."}}}
    falsa = _Falsa()
    r = L.producir_voz(L.leer_guion(GUION, {"vera", "gus"}), tmp_path / "a", falsa, FFMPEG, cfg)
    muletillas = [
        (t, e) for t, e in falsa.dicho if t.lower().startswith("cool. cool cool cool") and "Up" not in t
    ]
    assert len(muletillas) == 3 and len(r.tramos) == 4  # la frase no se parte en el guion: solo en la voz
    assert muletillas[0][1] < muletillas[1][1]  # más nerviosa la segunda vez
    assert muletillas[2][1] == E.entrega("seria", 2).exageracion  # remate: seca
    assert ("Cool. Cool cool cool. Up top!", 0.5) in falsa.dicho  # la de Gus no es muletilla: frase entera
    textos = [t for t, _ in falsa.dicho]
    assert "Until I hiccupped." in textos and "Until I hiccupped..." in textos  # salió larga: se repitió
    ajustes = json.loads((tmp_path / "a" / "voz" / "voz.json").read_text(encoding="utf-8"))["ajustes"]
    assert ajustes["muletillas"]["vera"] == "Cool. Cool cool cool."
    # sin muletillas en la configuración, la huella y el camino son los de siempre
    otra = _Falsa()
    L.producir_voz(L.leer_guion(GUION, {"vera", "gus"}), tmp_path / "b", otra, FFMPEG, CFG)
    sin = json.loads((tmp_path / "b" / "voz" / "voz.json").read_text(encoding="utf-8"))["ajustes"]
    assert "muletillas" not in sin and "huella" not in sin and len(otra.dicho) == 4


@con_ffmpeg
def test_la_huella_solo_toca_a_quien_figura_en_la_configuracion(tmp_path: Path):
    assert FFMPEG is not None
    cfg = {**CFG, "voz": CFG["voz"] | {"huella": {"quienes": ["vera", "rosa"], "vueltas": 1}}}
    L.producir_voz(L.leer_guion(GUION, {"vera", "gus"}), tmp_path / "a", _Falsa(), FFMPEG, cfg)
    datos = json.loads((tmp_path / "a" / "voz" / "voz.json").read_text(encoding="utf-8"))
    assert datos["ajustes"]["huella"]["quienes"] == ["vera"]  # rosa no habla en este guion
    assert set(datos["huella_voz"]) >= {"antes", "despues", "valores", "falta"}
    assert (tmp_path / "a" / "voz" / "voz_sin_huella.wav").is_file()


def test_la_muletilla_de_la_voz_es_la_de_la_biblia():
    from fabrica.config import cargar_config
    from fabrica.escritura import mensajes

    for quien, texto in cargar_config()["voz"]["muletillas"].items():
        assert texto.rstrip(".") == mensajes.muletilla_de(quien)


# ------------------------------------------------------------------ medidor de música


def _musica_falsa(con_bateria: bool) -> Any:
    """20 s de arpegio (4 notas por segundo, 120 por minuto ÷ … ) con o sin un golpe de ruido en cada pulso."""
    f = RM.FRECUENCIA
    t = np.arange(int(0.25 * f)) / f
    notas = [220.0, 261.6, 329.6, 440.0]
    trozos = [
        np.sin(2 * np.pi * notas[i % 4] * t) * np.exp(-6 * t) * np.minimum(1, t / 0.01) for i in range(80)
    ]
    pista = 0.5 * np.concatenate(trozos)
    if con_bateria:
        azar = np.random.default_rng(1)
        golpe = azar.standard_normal(int(0.03 * f)) * np.exp(-np.arange(int(0.03 * f)) / (0.006 * f))
        for i in range(0, len(pista) - len(golpe), int(0.5 * f)):
            pista[i : i + len(golpe)] += 0.9 * golpe
    return pista


def test_el_medidor_de_musica_distingue_bateria_y_cuenta_notas():
    limpia, con = RM.medir_audio(_musica_falsa(False)), RM.medir_audio(_musica_falsa(True))
    assert limpia.bateria < 0.05 < con.bateria
    assert 3.5 <= limpia.notas_s <= 4.5 and limpia.duracion_s == 20.0
    assert limpia.brillo < 0.05 and 60 <= limpia.pulsos <= 180
    assert con.distancia() > limpia.distancia()
    assert "bateria" in con.ajuste().descartar or con.bateria <= 0.1
    with pytest.raises(ValueError):
        RM.medir_audio(np.zeros(1000))


@con_ffmpeg
def test_el_medidor_de_musica_lee_un_archivo(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    ruta = tmp_path / "pista.wav"
    guardar_wav(_musica_falsa(False).astype(np.float32), ruta, RM.FRECUENCIA)
    assert RM.main([str(ruta)]) == 0 and '"pista": "pista.wav"' in capsys.readouterr().out
    assert RM.main([str(tmp_path / "no_hay.wav")]) == 1
