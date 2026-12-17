from fabrica.revision import celular
from fabrica.revision.celular import FONDO, OTRO, PRINCIPAL


def _rejilla(valor, filas=12, columnas=12):
    return [[valor] * columnas for _ in range(filas)]


def _cuadro(mascara, desde, hasta, valor):
    for f in range(desde, hasta):
        for c in range(desde, hasta):
            mascara[f][c] = valor


def test_luminancia_pesa_mas_el_verde():
    assert celular.luminancia(1, 1, 1) == 1.0
    assert celular.luminancia(0, 1, 0) > celular.luminancia(1, 0, 0) > celular.luminancia(0, 0, 1)


def test_separar_da_los_numeros_de_la_prueba_68():
    mascara = _rejilla(FONDO)
    _cuadro(mascara, 4, 8, PRINCIPAL)
    luces = [[0.62 if v == PRINCIPAL else 0.40 for v in fila] for fila in mascara]
    medida = celular.separar(mascara, luces)
    assert medida == {"personaje": 0.62, "fondo": 0.4, "contraste": 0.3548, "celdas": 16}


def test_el_fondo_es_solo_el_cercano_y_no_cuenta_a_otros_personajes():
    mascara = _rejilla(FONDO, 20, 20)
    _cuadro(mascara, 8, 12, PRINCIPAL)
    luces = _rejilla(0.9, 20, 20)  # lejos del personaje todo es muy claro
    for f in range(5, 15):
        for c in range(5, 15):
            luces[f][c] = 0.5  # el fondo inmediato
    _cuadro(luces, 8, 12, 0.5)
    mascara[8][12] = OTRO  # otro personaje pegado, muy oscuro: no es fondo
    luces[8][12] = 0.0
    medida = celular.separar(mascara, luces)
    assert medida is not None and medida["contraste"] == 0.0 and medida["fondo"] == 0.5


def test_no_se_mide_un_personaje_que_casi_no_se_ve_ni_uno_sin_fondo():
    mascara = _rejilla(FONDO)
    _cuadro(mascara, 5, 7, PRINCIPAL)  # 4 celdas
    assert celular.separar(mascara, _rejilla(0.5)) is None
    assert celular.separar(_rejilla(PRINCIPAL), _rejilla(0.5)) is None
    assert celular.separar([], []) is None


def test_resumen_cuenta_las_que_pasan():
    tomas = [{"contraste": 0.1}, {"contraste": 0.3}, {"contraste": 0.5}, {"contraste": 0.4}, {"n": 9}]
    assert celular.resumen(tomas, 0.3) == {"medidas": 4, "pasan": 3, "mediana": 0.35, "peor": 0.1}
    assert celular.resumen([], 0.3) == {"medidas": 0, "pasan": 0, "mediana": 0.0, "peor": 0.0}


def test_borde_se_distingue_por_luz_o_por_color():
    assert celular.distintas((0.6, 0.6, 0.6), (0.4, 0.4, 0.4))  # 33% de luz
    assert not celular.distintas((0.5, 0.5, 0.5), (0.45, 0.45, 0.45))
    assert celular.distintas((0.8, 0.4, 0.4), (0.4, 0.55, 0.5))  # casi la misma luz, otro color
    mascara = _rejilla(FONDO)
    _cuadro(mascara, 4, 8, PRINCIPAL)
    gris, rojo = (0.5, 0.5, 0.5), (0.9, 0.3, 0.3)
    iguales = [[gris] * 12 for _ in range(12)]
    assert celular.borde(mascara, iguales) == 0.0
    mitad = [[(rojo if mascara[f][c] == PRINCIPAL and f < 6 else gris) for c in range(12)] for f in range(12)]
    assert celular.borde(mascara, mitad) == 0.5
    assert celular.borde(_rejilla(PRINCIPAL), iguales) is None
    assert celular.resumen([{"borde": 0.9}, {"borde": 0.4}], 0.5, "borde")["pasan"] == 1
