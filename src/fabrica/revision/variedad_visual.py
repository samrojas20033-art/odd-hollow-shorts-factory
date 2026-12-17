"""Variedad visual y cuadro lleno, medidos sobre el video ya hecho (pruebas 51 y 52). Sin IA.

Se mira 1 cuadro por segundo reducido a 90×160, igual que se midieron los virales:

- **imagen nueva**: histograma de color HSV de 8×3×3 normalizado; un cuadro cuenta si su distancia (suma de
  diferencias absolutas) a todas las imágenes anteriores es de 0,5 o más;
- **mitad baja vacía**: en el 40% inferior, el cambio medio de brillo entre píxeles vecinos es menor de 3,0.

Si en la carpeta está `plan.json`, además anota los lugares, el fondo que más dura y el narrador mirando a la cámara.

Uso: python -m fabrica.revision.variedad_visual carpeta   (o un archivo .mp4)
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fabrica import calculos

ANCHO, ALTO = 90, 160
CUBOS = (8, 3, 3)  # tono, saturación, brillo
DISTANCIA_NUEVA = 0.5
PARTE_BAJA = 0.4
CAMBIO_LISO = 3.0


class ErrorVariedad(Exception):
    pass


@dataclass(frozen=True)
class Variedad:
    duracion_s: float
    imagenes: int
    imagenes_min: float
    cuadros: int
    vacios: tuple[int, ...]  # segundos con la mitad de abajo vacía
    parte_vacia: float
    lugares: int = 0
    fondo_dominante: float = 0.0
    narrador_a_camara: float = 0.0
    fallos: tuple[str, ...] = ()
    narrador_solo: float = 0.0

    @property
    def pasa(self) -> bool:
        return not self.fallos


def leer_cuadros(video: Path, ffmpeg: str = "ffmpeg") -> Any:
    """Un cuadro por segundo, como arreglo (n, 160, 90, 3) en RGB."""
    import numpy as np

    orden = [
        ffmpeg, "-v", "error", "-i", str(video),
        "-vf", f"fps=1,scale={ANCHO}:{ALTO}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]  # fmt: skip
    try:
        r = subprocess.run(orden, capture_output=True, check=False, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ErrorVariedad(f"No pude usar ffmpeg para leer {video.name}.") from e
    tam = ANCHO * ALTO * 3
    if r.returncode != 0 or len(r.stdout) < tam:
        raise ErrorVariedad(f"ffmpeg no pudo leer {video.name}.")
    n = len(r.stdout) // tam
    return np.frombuffer(r.stdout[: n * tam], dtype=np.uint8).reshape(n, ALTO, ANCHO, 3)


def histograma(cuadro: Any) -> Any:
    import numpy as np
    from PIL import Image

    hsv = np.asarray(Image.fromarray(np.ascontiguousarray(cuadro), "RGB").convert("HSV"), dtype=np.int64)
    h, s, v = (hsv[..., i] * CUBOS[i] // 256 for i in range(3))
    cubo = (h * CUBOS[1] + s) * CUBOS[2] + v
    cuenta = np.bincount(cubo.ravel(), minlength=CUBOS[0] * CUBOS[1] * CUBOS[2])
    return cuenta / cuenta.sum()


def imagenes_distintas(cuadros: Any) -> list[int]:
    """Segundos donde aparece una imagen que no se había visto."""
    vistas: list[Any] = []
    donde: list[int] = []
    for i, cuadro in enumerate(cuadros):
        h = histograma(cuadro)
        if all(float(abs(h - otra).sum()) >= DISTANCIA_NUEVA for otra in vistas):
            vistas.append(h)
            donde.append(i)
    return donde


def mitad_baja_vacia(cuadro: Any) -> bool:
    import numpy as np

    bajo = np.asarray(cuadro, dtype=np.float64)[int(ALTO * (1 - PARTE_BAJA)) :]
    brillo = bajo @ np.array([0.299, 0.587, 0.114])
    a_lo_ancho = np.abs(np.diff(brillo, axis=1))
    a_lo_alto = np.abs(np.diff(brillo, axis=0))
    cambio = (a_lo_ancho.sum() + a_lo_alto.sum()) / (a_lo_ancho.size + a_lo_alto.size)
    return bool(cambio < CAMBIO_LISO)


def narrador_a_camara(toma: Mapping[str, Any], narra: str | None) -> bool:
    """Cabeza parlante: solo el narrador, de cerca y sin hacer nada."""
    if narra is None or toma.get("personajes") != [narra] or toma.get("hace"):
        return False
    return toma.get("tipo") in ("primer_plano", "plano_medio", "detalle")


def lugar_de(escenario: str) -> str:
    """El contraplano de un rincón (nombre terminado en _b) es el mismo lugar con otro fondo."""
    return escenario.removesuffix("_b")


def narrador_solo(plan: Mapping[str, Any]) -> float:
    """Parte del video con el narrador como único personaje (sin multitud ni monstruo gigante al lado)."""
    total = float(plan.get("total", 0))
    narra = plan.get("narra")
    if not total or narra is None:
        return 0.0
    return (
        sum(
            int(t["fin"]) - int(t["inicio"])
            for t in plan.get("tomas", [])
            if t.get("personajes") == [narra] and not t.get("multitud") and not t.get("gigante")
        )
        / total
    )


def del_plan(plan: Mapping[str, Any]) -> tuple[int, float, float]:
    """(lugares distintos, parte del video del fondo que más dura, parte con el narrador a cámara)."""
    total = float(plan.get("total", 0))
    tomas = plan.get("tomas", [])
    if not total or not tomas:
        return 0, 0.0, 0.0
    fondos: dict[str, int] = {}
    cabeza = 0
    for t in tomas:
        dura = int(t["fin"]) - int(t["inicio"])
        fondo = str(t.get("escenario", ""))
        fondos[fondo] = fondos.get(fondo, 0) + dura
        cabeza += dura if narrador_a_camara(t, plan.get("narra")) else 0
    lugares = len({lugar_de(f) for f in fondos})
    return lugares, max(fondos.values()) / total, cabeza / total


def medir(video: Path, plan: Mapping[str, Any] | None = None, ffmpeg: str = "ffmpeg") -> Variedad:
    cuadros = leer_cuadros(video, ffmpeg)
    n = len(cuadros)
    nuevas = imagenes_distintas(cuadros)
    vacios = tuple(i for i, c in enumerate(cuadros) if mitad_baja_vacia(c))
    lugares, fondo, cabeza = del_plan(plan) if plan else (0, 0.0, 0.0)
    fallos: list[str] = []
    if not calculos.variedad_visual_ok(len(nuevas), n):
        fallos.append("variedad")
    if not calculos.cuadro_lleno_ok(len(vacios), n):
        fallos.append("cuadro_vacio")
    if plan and lugares:
        if lugares < calculos.LUGARES_MINIMOS:
            fallos.append("lugares")
        if fondo > float(calculos.FONDO_MAXIMO) + 1e-9:
            fallos.append("fondo_repetido")
        if cabeza > float(calculos.NARRADOR_A_CAMARA_MAXIMO) + 1e-9:
            fallos.append("narrador_a_camara")
    solo = narrador_solo(plan) if plan else 0.0
    if solo > float(calculos.NARRADOR_SOLO_MAXIMO) + 1e-9:
        fallos.append("narrador_solo")
    return Variedad(
        float(n),
        len(nuevas),
        round(len(nuevas) * 60 / n, 1),
        n,
        vacios,
        round(len(vacios) / n, 3),
        lugares,
        round(fondo, 3),
        round(cabeza, 3),
        tuple(fallos),
        round(solo, 3),
    )


QUE_HACER = {
    "variedad": "menos de 25 imágenes distintas por minuto: cambiar fondos y encuadres",
    "cuadro_vacio": "más del 10% de los cuadros con la mitad baja vacía: bajar o acercar la cámara",
    "lugares": "menos de 5 lugares",
    "fondo_repetido": "un mismo fondo pasa del 30% del video",
    "narrador_a_camara": "el narrador mirando a la cámara pasa del 20% del video",
    "narrador_solo": "el narrador solo en pantalla pasa del 35% del video",
}


def informe(v: Variedad) -> str:
    lineas = [
        f"Imágenes distintas: {v.imagenes} en {v.duracion_s:g} s = {v.imagenes_min:g} por minuto.",
        f"Mitad baja vacía: {len(v.vacios)} de {v.cuadros} cuadros ({v.parte_vacia:.0%}).",
    ]
    if v.lugares:
        lineas.append(
            f"Lugares: {v.lugares}. Fondo que más dura: {v.fondo_dominante:.0%}. "
            f"Narrador a cámara: {v.narrador_a_camara:.0%}. Narrador solo: {v.narrador_solo:.0%}."
        )
    lineas.append("PASA." if v.pasa else "NO pasa: " + "; ".join(QUE_HACER[f] for f in v.fallos) + ".")
    return "\n".join(lineas)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="Variedad visual y cuadro lleno (pruebas 51 y 52) de un video hecho"
    )
    p.add_argument("donde", type=Path, help="carpeta del trabajo o archivo .mp4")
    a = p.parse_args(argv)
    video = a.donde / "final.mp4" if a.donde.is_dir() else a.donde
    ruta_plan = video.parent / "plan.json"
    try:
        plan = json.loads(ruta_plan.read_text(encoding="utf-8")) if ruta_plan.is_file() else None
        v = medir(video, plan)
    except (ErrorVariedad, OSError, ValueError, KeyError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    print(informe(v))
    if a.donde.is_dir():
        (a.donde / "variedad.json").write_text(
            json.dumps(v.__dict__ | {"pasa": v.pasa}, ensure_ascii=False, indent=1), encoding="utf-8"
        )
    return 0 if v.pasa else 1


if __name__ == "__main__":
    raise SystemExit(main())
