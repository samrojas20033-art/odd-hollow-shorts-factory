"""Revisión automática del render (sección 5.6) y de la zona segura, sin IA (Fase 2, paso 10).

Solo usa la librería estándar: lo importa también el script de Blender
(`produccion/blender/revisar.py`), que mide y llama a estas funciones para decidir.

Coordenadas de imagen como las da Blender (`world_to_camera_view`): x de 0 (izquierda) a 1
(derecha), y de 0 (abajo) a 1 (arriba) y z = distancia delante de la cámara.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

Vec = tuple[float, float, float]
Caja = tuple[Vec, Vec]
"""(mínimo, máximo) en x, y, z, en metros."""
Punto = tuple[float, float, float, bool]
"""(x, y, z, libre): dónde cae en la imagen y si el rayo desde la cámara llega sin obstáculos."""

VERSION = 1  # súbela si cambia cómo se mide: las revisiones guardadas se repiten
FILAS_CARA = (0.2, 0.5, 0.8)  # 3 x 3 = 9 puntos, sin tocar los bordes (pelo y orejas)


@dataclass(frozen=True)
class Umbrales:
    rayos_total: int = 9
    rayos_min: int = 6
    brillo_min: float = 0.18
    rosado_max: float = 0.02
    choque_m: float = 0.05

    @classmethod
    def de_config(cls, revision: Mapping[str, Any]) -> Umbrales:
        """Desde la sección `revision` de config.yaml."""
        return cls(
            rayos_total=int(revision["rayos_total"]),
            rayos_min=int(revision["rayos_min"]),
            brillo_min=float(revision["brillo_min"]),
            rosado_max=float(revision["rosado_max"]),
            choque_m=float(revision["choque_cm"]) / 100,
        )

    def como_dict(self) -> dict[str, float]:
        return {
            "rayos_total": self.rayos_total,
            "rayos_min": self.rayos_min,
            "brillo_min": self.brillo_min,
            "rosado_max": self.rosado_max,
            "choque_m": self.choque_m,
        }


@dataclass(frozen=True)
class Margen:
    """Fracción de la imagen que dejan libre los botones de YouTube en cada lado."""

    arriba: float
    abajo: float
    izquierda: float
    derecha: float

    def dentro(self, x: float, y: float) -> bool:
        return self.izquierda <= x <= 1 - self.derecha and self.abajo <= y <= 1 - self.arriba


# --- Caras ------------------------------------------------------------------------------------


def puntos_cara(esquinas: Sequence[Vec]) -> list[Vec]:
    """Los 9 puntos (3 x 3) de la placa de la cara, a partir de sus 4 esquinas en orden."""
    c0, c1, c2, c3 = esquinas
    puntos: list[Vec] = []
    for t in FILAS_CARA:
        for s in FILAS_CARA:
            puntos.append(
                tuple(  # type: ignore[arg-type]
                    (1 - t) * ((1 - s) * c0[i] + s * c1[i]) + t * ((1 - s) * c3[i] + s * c2[i])
                    for i in range(3)
                )
            )
    return puntos


def en_imagen(p: Punto) -> bool:
    return p[2] > 0 and 0 <= p[0] <= 1 and 0 <= p[1] <= 1


def contar_cara(puntos: Sequence[Punto], margen: Margen) -> tuple[int, int]:
    """(cuántos puntos se ven sin obstáculos, cuántos caen dentro de la zona segura)."""
    visibles = sum(1 for p in puntos if en_imagen(p) and p[3])
    seguros = sum(1 for p in puntos if p[2] > 0 and margen.dentro(p[0], p[1]))
    return visibles, seguros


# --- Imagen -----------------------------------------------------------------------------------


def estadisticas(pixeles: Sequence[float], canales: int = 4) -> tuple[float, float]:
    """(brillo promedio de 0 a 1, fracción de píxeles rosados de textura faltante).

    `pixeles` en orden RGB(A) con valores de 0 a 1, como los da Blender o Pillow / 255.
    """
    r, g, b = pixeles[0::canales], pixeles[1::canales], pixeles[2::canales]
    n = len(r)
    if n == 0:
        raise ValueError("La imagen de prueba está vacía.")
    brillo = (0.2126 * sum(r) + 0.7152 * sum(g) + 0.0722 * sum(b)) / n
    rosados = sum(1 for i, j, k in zip(r, g, b, strict=True) if i > 0.8 and j < 0.2 and k > 0.8)
    return brillo, rosados / n


# --- Choques ----------------------------------------------------------------------------------


def penetracion(a: Caja, b: Caja) -> float:
    """Cuánto se mete una caja en la otra (m). 0 si no se tocan.

    En cada eje, lo que habría que mover una caja para sacarla de la otra; se toma el menor.
    Sirve también con paredes y suelos planos (caja de grosor 0).
    """
    profundidad = float("inf")
    for i in range(3):
        d = min(a[1][i] - b[0][i], b[1][i] - a[0][i])
        if d <= 0:
            return 0.0
        profundidad = min(profundidad, d)
    return profundidad


def choques(
    personajes: Mapping[str, Sequence[Caja]], objetos: Mapping[str, Caja], umbrales: Umbrales
) -> list[str]:
    """Personajes que atraviesan un mueble, una pared o el suelo más de lo permitido."""
    salida: list[str] = []
    for pid, cajas in personajes.items():
        peor: dict[str, float] = {}
        for caja in cajas:
            for nombre, obj in objetos.items():
                d = penetracion(caja, obj)
                if d > umbrales.choque_m:
                    peor[nombre] = max(peor.get(nombre, 0.0), d)
        for nombre, d in sorted(peor.items(), key=lambda par: (-par[1], par[0])):  # el peor primero
            salida.append(f"{pid} atraviesa «{nombre}» {d * 100:.0f} cm")
    return salida


# --- Decisión ---------------------------------------------------------------------------------


def fallos_camara(
    caras: Mapping[str, Sequence[Sequence[Punto]]],
    importantes: Sequence[str],
    brillo: float,
    rosado: float,
    margen: Margen,
    umbrales: Umbrales,
) -> list[str]:
    """Qué falla con una cámara. `caras`: personaje → puntos de su cara en cada cuadro probado.

    Las caras importantes (quien habla y a quien menciona la narración) deben verse (6 de 9
    rayos) y estar en la zona segura en todos los cuadros probados.
    """
    f: list[str] = []
    for pid in importantes:
        cuadros = caras.get(pid)
        if not cuadros:
            f.append(f"no se midió la cara de {pid}")
            continue
        peor_visible = min(contar_cara(p, margen)[0] for p in cuadros)
        peor_seguro = min(contar_cara(p, margen)[1] for p in cuadros)
        if peor_visible < umbrales.rayos_min:
            f.append(f"cara de {pid} tapada o fuera de cuadro ({peor_visible} de {umbrales.rayos_total})")
        if peor_seguro < umbrales.rayos_min:
            f.append(f"cara de {pid} fuera de la zona segura ({peor_seguro} de {umbrales.rayos_total})")
    if brillo < umbrales.brillo_min:
        f.append(f"muy oscuro (brillo {brillo:.2f}, mínimo {umbrales.brillo_min:.2f})")
    if rosado > umbrales.rosado_max:
        f.append(f"textura faltante ({rosado:.1%} de píxeles rosados)")
    return f


def importantes(toma: Mapping[str, Any]) -> list[str]:
    """Quien habla y a quien menciona la narración; si no hay ninguno, todos los de la toma."""
    ids = [p for p in [toma.get("habla"), *toma.get("menciona", [])] if p]
    return list(dict.fromkeys(ids)) or list(toma["personajes"])


def orden_camaras(toma: Mapping[str, Any]) -> list[int]:
    """Primero la cámara del plan; después las demás posibles, en su orden."""
    primera = toma["camara"]
    return [primera, *(c for c in toma["camaras_posibles"] if c != primera)]


def decidir(probadas: Sequence[tuple[int, Sequence[str]]], choques_toma: Sequence[str]) -> dict[str, Any]:
    """Elige la cámara de una toma: la primera sin fallos. Si ninguna pasa (o alguien atraviesa
    un objeto, que no se arregla cambiando de cámara), la de menos fallos y la toma queda en
    «revisar»."""
    if not probadas:
        raise ValueError("No se probó ninguna cámara.")
    sin_fallos = next((n for n, f in probadas if not f), None)
    if sin_fallos is not None and not choques_toma:
        return {"elegida": sin_fallos, "estado": "ok"}
    mejor = sin_fallos if sin_fallos is not None else min(probadas, key=lambda p: len(p[1]))[0]
    return {"elegida": mejor, "estado": "revisar"}


def correccion_pies(pies: Sequence[float], cuerpo: float, en_el_aire: bool) -> float:
    """Cuánto subir (+) o bajar (−) a un personaje en un cuadro, en metros (prueba 39, «pies en el suelo»).

    pies: altura del punto más bajo de cada pie sobre el suelo que tiene debajo (negativa = hundido); cuerpo: la
    del punto más bajo de todo el cuerpo. Apoyado: el pie más bajo queda justo en el suelo (ni hundido ni
    flotando). En el aire (salto, vuelo, caída, tirado): solo se sube si algo se hunde."""
    if en_el_aire or not pies:
        bajo = min([*pies, cuerpo])
        return round(-bajo, 5) if bajo < 0 else 0.0
    return round(-min(pies), 5)
