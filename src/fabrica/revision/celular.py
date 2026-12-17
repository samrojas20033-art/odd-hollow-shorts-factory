"""«Se lee en el celular» (prueba 68): cuánto se distingue el personaje principal de su fondo inmediato.

Sin IA y solo con la librería estándar (lo importa Blender). La máscara del personaje sale de rayos lanzados desde
la cámara sobre una rejilla (`scripts/video/blender/medir_contraste.py`); la luz, de la foto de revisión de la toma.
No cambia el dibujo: solo mide.
"""

from __future__ import annotations

from collections.abc import Sequence

COLUMNAS = 36  # rejilla de rayos sobre la imagen vertical (36 x 64 celdas)
FILAS = 64
BORDE = 3  # el «fondo inmediato» son las celdas a 3 o menos de distancia del personaje
CELDAS_MIN = 12  # con menos celdas el personaje es un punto: no se mide
FONDO = 0  # lo que no es un personaje
PRINCIPAL = 1
OTRO = 2  # otro personaje: ni es el principal ni es fondo


def luminancia(r: float, g: float, b: float) -> float:
    """Luz de un punto de la foto (0 a 1), con los pesos de siempre para rojo, verde y azul."""
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def separar(mascara: Sequence[Sequence[int]], luces: Sequence[Sequence[float]]) -> dict[str, float] | None:
    """Luz media del personaje principal y de su fondo inmediato. `mascara[fila][columna]` dice qué hay en cada
    celda (FONDO, PRINCIPAL u OTRO) y `luces`, su luz. None si el personaje casi no se ve o no tiene fondo cerca."""
    filas, columnas = len(mascara), len(mascara[0]) if mascara else 0
    suyas = [(f, c) for f in range(filas) for c in range(columnas) if mascara[f][c] == PRINCIPAL]
    if len(suyas) < CELDAS_MIN:
        return None
    cerca: set[tuple[int, int]] = set()
    for f, c in suyas:
        for df in range(-BORDE, BORDE + 1):
            for dc in range(-BORDE, BORDE + 1):
                ff, cc = f + df, c + dc
                if 0 <= ff < filas and 0 <= cc < columnas and mascara[ff][cc] == FONDO:
                    cerca.add((ff, cc))
    if not cerca:
        return None
    personaje = sum(luces[f][c] for f, c in suyas) / len(suyas)
    fondo = sum(luces[f][c] for f, c in cerca) / len(cerca)
    mayor = max(personaje, fondo)
    return {
        "personaje": round(personaje, 4),
        "fondo": round(fondo, 4),
        "contraste": round(abs(personaje - fondo) / mayor, 4) if mayor > 0 else 0.0,
        "celdas": len(suyas),
    }


COLOR_MIN = 0.25  # diferencia en rojo, verde o azul desde la que dos celdas vecinas se ven de otro color
LUZ_MIN = 0.3  # la de la prueba 68


def distintas(a: Sequence[float], b: Sequence[float]) -> bool:
    """Dos colores (r, g, b) se distinguen «por luz o color»: 30% de luz o un canal que cambia de sobra."""
    la, lb = luminancia(*a[:3]), luminancia(*b[:3])
    mayor = max(la, lb)
    por_luz = mayor > 0 and abs(la - lb) / mayor >= LUZ_MIN
    return por_luz or max(abs(x - y) for x, y in zip(a[:3], b[:3], strict=True)) >= COLOR_MIN


def borde(mascara: Sequence[Sequence[int]], colores: Sequence[Sequence[Sequence[float]]]) -> float | None:
    """Qué parte del contorno del personaje principal se distingue del fondo que toca, por luz o color (0 a 1).
    El promedio de luz de un personaje de varios colores (pelo, camisa, piel) puede igualar al del fondo aunque
    se vea de sobra: por eso se mira celda por celda del contorno. None si no hay contorno contra el fondo."""
    filas, columnas = len(mascara), len(mascara[0]) if mascara else 0
    pares = se_ven = 0
    for f in range(filas):
        for c in range(columnas):
            if mascara[f][c] != PRINCIPAL:
                continue
            for ff, cc in ((f + 1, c), (f - 1, c), (f, c + 1), (f, c - 1)):
                if 0 <= ff < filas and 0 <= cc < columnas and mascara[ff][cc] == FONDO:
                    pares += 1
                    se_ven += distintas(colores[f][c], colores[ff][cc])
    return round(se_ven / pares, 4) if pares else None


def resumen(tomas: Sequence[dict], minimo: float, clave: str = "contraste") -> dict[str, float | int]:
    """De las tomas medidas, cuántas pasan el mínimo y el contraste del medio."""
    medidas = sorted(t[clave] for t in tomas if t.get(clave) is not None)
    if not medidas:
        return {"medidas": 0, "pasan": 0, "mediana": 0.0, "peor": 0.0}
    medio = len(medidas) // 2
    mediana = medidas[medio] if len(medidas) % 2 else (medidas[medio - 1] + medidas[medio]) / 2
    return {
        "medidas": len(medidas),
        "pasan": sum(1 for m in medidas if m >= minimo),
        "mediana": round(mediana, 4),
        "peor": medidas[0],
    }
