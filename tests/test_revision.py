"""Reglas de la revisión automática del render (sección 5.6) y de la zona segura (Fase 2, paso 10)."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from fabrica.config import cargar_config
from fabrica.revision import render as rv

MARGEN = rv.Margen(arriba=0.08, abajo=0.2, izquierda=0.05, derecha=0.12)
U = rv.Umbrales()


def _cara(visibles: int, x: float = 0.5, y: float = 0.5) -> list[rv.Punto]:
    """9 puntos en (x, y); los primeros `visibles` sin obstáculos."""
    return [(x, y, 3.0, i < visibles) for i in range(9)]


def test_umbrales_de_config() -> None:
    u = rv.Umbrales.de_config(cargar_config()["revision"])
    assert u == rv.Umbrales(9, 6, 0.18, 0.02, 0.05)
    assert u.como_dict()["choque_m"] == pytest.approx(0.05)


def test_zona_segura_de_youtube() -> None:
    assert MARGEN.dentro(0.5, 0.5)
    assert MARGEN.dentro(0.05, 0.2) and MARGEN.dentro(0.88, 0.92)  # justo en el borde
    assert not MARGEN.dentro(0.04, 0.5)  # izquierda: 5 %
    assert not MARGEN.dentro(0.89, 0.5)  # derecha: 12 % (botones)
    assert not MARGEN.dentro(0.5, 0.19)  # abajo: 20 % (título y descripción)
    assert not MARGEN.dentro(0.5, 0.93)  # arriba: 8 %


def test_puntos_cara_rejilla_3x3() -> None:
    esquinas = [(1.0, 0.0, 0.0), (0.0, 0.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 1.0)]
    puntos = rv.puntos_cara(esquinas)
    assert len(puntos) == 9 and len(set(puntos)) == 9
    assert puntos[4] == pytest.approx((0.5, 0.0, 0.5))  # el del medio
    assert all(0.2 - 1e-9 <= p[0] <= 0.8 + 1e-9 and 0.2 - 1e-9 <= p[2] <= 0.8 + 1e-9 for p in puntos)


def test_contar_cara() -> None:
    assert rv.contar_cara(_cara(9), MARGEN) == (9, 9)
    assert rv.contar_cara(_cara(5), MARGEN) == (5, 9)
    assert rv.contar_cara(_cara(9, x=0.95), MARGEN) == (9, 0)  # en la imagen pero bajo los botones
    assert rv.contar_cara(_cara(9, x=1.2), MARGEN) == (0, 0)  # fuera de cuadro
    detras = [(0.5, 0.5, -1.0, True)] * 9  # detrás de la cámara
    assert rv.contar_cara(detras, MARGEN) == (0, 0)


def test_estadisticas_brillo_y_rosado() -> None:
    blanco = [1.0, 1.0, 1.0, 1.0] * 100
    assert rv.estadisticas(blanco) == pytest.approx((1.0, 0.0))
    negro = [0.0, 0.0, 0.0] * 10
    assert rv.estadisticas(negro, canales=3) == (0.0, 0.0)
    rosado = [0.95, 0.05, 0.95, 1.0]
    gris = [0.5, 0.5, 0.5, 1.0]
    brillo, fraccion = rv.estadisticas(rosado * 3 + gris * 97)
    assert fraccion == pytest.approx(0.03)
    assert 0.4 < brillo < 0.6
    # El rosado suavizado por AgX ya no cuenta (por eso se mide con colores estándar).
    assert rv.estadisticas([0.79, 0.46, 0.79, 1.0] * 10)[1] == 0.0
    with pytest.raises(ValueError, match="vacía"):
        rv.estadisticas([])


def test_penetracion() -> None:
    a: rv.Caja = ((0.0, 0.0, 0.0), (1.0, 1.0, 2.0))
    assert rv.penetracion(a, ((2.0, 0.0, 0.0), (3.0, 1.0, 1.0))) == 0.0  # separadas
    assert rv.penetracion(a, ((1.0, 0.0, 0.0), (2.0, 1.0, 1.0))) == 0.0  # solo se tocan
    assert rv.penetracion(a, ((0.9, 0.0, 0.0), (3.0, 1.0, 1.0))) == pytest.approx(0.1)
    pared: rv.Caja = ((-5.0, 0.8, 0.0), (5.0, 0.8, 5.0))  # plana, grosor 0
    assert rv.penetracion(a, pared) == pytest.approx(0.2)
    suelo: rv.Caja = ((-5.0, -5.0, 0.0), (5.0, 5.0, 0.0))
    assert rv.penetracion(a, suelo) == 0.0  # parado encima


@given(
    st.tuples(*[st.floats(-5, 5)] * 3),
    st.tuples(*[st.floats(0, 3)] * 3),
    st.tuples(*[st.floats(-5, 5)] * 3),
    st.tuples(*[st.floats(0, 3)] * 3),
)
def test_penetracion_simetrica_y_no_negativa(
    p: tuple[float, float, float],
    t: tuple[float, float, float],
    q: tuple[float, float, float],
    s: tuple[float, float, float],
) -> None:
    a: rv.Caja = (p, (p[0] + t[0], p[1] + t[1], p[2] + t[2]))
    b: rv.Caja = (q, (q[0] + s[0], q[1] + s[1], q[2] + s[2]))
    assert rv.penetracion(a, b) == pytest.approx(rv.penetracion(b, a))
    assert rv.penetracion(a, b) >= 0


def test_choques() -> None:
    caja: rv.Caja = ((0.0, -1.0, 0.0), (1.5, 1.0, 3.0))
    objetos = {
        "mesa": ((1.4, 0.0, 0.0), (3.0, 1.0, 1.0)),  # se mete 10 cm
        "pared": ((-5.0, 0.7, 0.0), (5.0, 0.7, 5.0)),  # se mete 30 cm
        "silla": ((1.47, 0.0, 0.0), (2.0, 1.0, 1.0)),  # 3 cm: se permite
    }
    salida = rv.choques({"vera": [caja, caja]}, objetos, U)
    assert salida == ["vera atraviesa «pared» 30 cm", "vera atraviesa «mesa» 10 cm"]  # el peor primero
    assert rv.choques({"vera": [((10.0, 10.0, 0.0), (11.0, 11.0, 2.0))]}, objetos, U) == []


def test_fallos_camara() -> None:
    bien = {"marlo": [_cara(9), _cara(6)], "gus": [_cara(0)]}
    assert rv.fallos_camara(bien, ["marlo"], 0.5, 0.0, MARGEN, U) == []  # gus no es importante
    f = rv.fallos_camara(bien, ["marlo", "gus"], 0.5, 0.0, MARGEN, U)
    assert f == ["cara de gus tapada o fuera de cuadro (0 de 9)"]
    tapada_un_cuadro = {"marlo": [_cara(9), _cara(5)]}  # basta un cuadro de prueba malo
    assert "tapada" in rv.fallos_camara(tapada_un_cuadro, ["marlo"], 0.5, 0.0, MARGEN, U)[0]
    fuera = {"marlo": [_cara(9, x=0.95)]}
    assert "zona segura" in rv.fallos_camara(fuera, ["marlo"], 0.5, 0.0, MARGEN, U)[0]
    f = rv.fallos_camara(bien, ["marlo"], 0.1, 0.03, MARGEN, U)
    assert [x.split(" (")[0] for x in f] == ["muy oscuro", "textura faltante"]
    assert rv.fallos_camara({}, ["rosa"], 0.5, 0.0, MARGEN, U) == ["no se midió la cara de rosa"]
    # En el borde exacto de los umbrales: pasa.
    assert rv.fallos_camara(bien, ["marlo"], 0.18, 0.02, MARGEN, U) == []


def test_importantes_y_orden() -> None:
    assert rv.importantes({"habla": "gus", "menciona": ["vera", "gus"], "personajes": ["a"]}) == [
        "gus",
        "vera",
    ]
    assert rv.importantes({"habla": None, "menciona": [], "personajes": ["marlo", "gus"]}) == ["marlo", "gus"]
    assert rv.orden_camaras({"camara": 3, "camaras_posibles": [1, 2, 3, 4]}) == [3, 1, 2, 4]


def test_decidir() -> None:
    assert rv.decidir([(1, ["x"]), (2, []), (3, [])], []) == {"elegida": 2, "estado": "ok"}
    assert rv.decidir([(1, ["x", "y"]), (2, ["x"])], []) == {"elegida": 2, "estado": "revisar"}
    assert rv.decidir([(1, ["x"]), (2, ["y"])], []) == {
        "elegida": 1,
        "estado": "revisar",
    }  # empate: la primera
    # Si alguien atraviesa un mueble, cambiar de cámara no lo arregla.
    assert rv.decidir([(1, [])], ["vera atraviesa «pared» 30 cm"]) == {"elegida": 1, "estado": "revisar"}
    with pytest.raises(ValueError, match="ninguna"):
        rv.decidir([], [])
