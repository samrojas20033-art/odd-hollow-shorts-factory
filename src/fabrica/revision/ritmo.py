"""Ritmo de «En este pueblo todos…» medido en un video ya hecho (prueba 46). Sin IA.

Lee de la carpeta del trabajo: `plan.json` (cortes y duración), `tiempos/tiempos.json` (palabras y sus sílabas), `voz/voz.wav` y
`voz/voz.json` (silencios de la voz; el que queda justo antes de la última frase es la pausa del remate) y
`sonido/mezcla.json` (volumen). La decisión la toma `calculos.ritmo_del_pueblo`.

Uso: python -m fabrica.revision.ritmo carpeta
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fabrica import calculos, silabas

VENTANA_S = 0.02
SILENCIO_DB = -38.0  # por debajo de esto (respecto al pico de la voz) no hay voz
SILENCIO_MIN_S = 0.3  # los huecos más cortos son respiraciones, no silencios
CERCA_DEL_REMATE_S = 0.35

QUE_HACER = {
    "montar": "volver a montar: los planos no duran entre 0,9 y 2,0 s en promedio",
    "escribir": "volver a escribir: la narración va a menos de 4,3 sílabas por segundo",
    "recortar": "recortar el texto y regenerar la voz: va a más de 4,8 sílabas por segundo",
    "cortar_silencio": "cortar el silencio de más de 0,7 s",
    "mezclar": "volver a mezclar: el volumen no está entre −14 y −12 LUFS",
}


class ErrorRitmo(Exception):
    pass


@dataclass(frozen=True)
class Ritmo:
    duracion_s: float
    cortes: int
    plano_medio_s: float
    plano_mediana_s: float
    palabras: int
    palabras_s: float
    silabas: int
    silabas_s: float
    silencios: tuple[tuple[float, float, bool], ...]  # (inicio, segundos, ¿pausa antes del remate?)
    lufs: float
    que_hacer: tuple[str, ...]

    @property
    def pasa(self) -> bool:
        return not self.que_hacer


def _json(ruta: Path) -> dict[str, Any]:
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ErrorRitmo(f"No puedo leer {ruta.name}: falta o está dañado. Termina primero el video.") from e


def silencios_de(
    audio: Any, frecuencia: int, remate_s: float | None = None
) -> list[tuple[float, float, bool]]:
    """Tramos sin voz de al menos 0,3 s: (inicio, segundos, ¿termina donde empieza la última frase?)."""
    import numpy as np

    paso = max(1, int(VENTANA_S * frecuencia))
    n = len(audio) // paso
    if n == 0:
        return []
    fuerza = np.sqrt(np.mean(np.asarray(audio[: n * paso], dtype=np.float64).reshape(n, paso) ** 2, axis=1))
    pico = float(fuerza.max())
    if pico <= 0:
        return [(0.0, round(n * paso / frecuencia, 2), False)]
    callado = fuerza < pico * 10 ** (SILENCIO_DB / 20)
    salida: list[tuple[float, float, bool]] = []
    inicio: int | None = None
    for i, c in enumerate([*callado, False]):
        if c and inicio is None:
            inicio = i
        elif not c and inicio is not None:
            a, b = inicio * paso / frecuencia, i * paso / frecuencia
            if b - a >= SILENCIO_MIN_S:
                del_remate = remate_s is not None and abs(b - remate_s) <= CERCA_DEL_REMATE_S
                salida.append((round(a, 2), round(b - a, 2), del_remate))
            inicio = None
    return salida


def medir(trabajo: Path) -> Ritmo:
    from fabrica.produccion.tiempos import leer_wav

    plan = _json(trabajo / "plan.json")
    tiempos = _json(trabajo / "tiempos" / "tiempos.json")
    voz = _json(trabajo / "voz" / "voz.json")
    mezcla = _json(trabajo / "sonido" / "mezcla.json")
    try:
        fps = int(plan["fps"])
        duracion = int(plan["total"]) / fps
        planos = [(int(t["fin"]) - int(t["inicio"])) / fps for t in plan["tomas"]]
        if not planos or duracion <= 0:
            raise ValueError("el plan no tiene tomas")
        palabras = len(tiempos["palabras"])
        total_silabas = sum(silabas.contar(p["texto"]) for p in tiempos["palabras"])
        remate_s = float(voz["tramos"][-1]["inicio_s"]) if len(voz["tramos"]) > 1 else None
        lufs = float(mezcla["lufs"])
        acciones = [(float(a["inicio_s"]), float(a["fin_s"])) for a in tiempos.get("acciones", [])]
    except (KeyError, IndexError, TypeError, ValueError, ZeroDivisionError) as e:
        raise ErrorRitmo(f"Los archivos del video no cuadran ({e}). Rehaz el paso que falta.") from e
    audio, frecuencia = leer_wav(trabajo / "voz" / str(voz.get("audio", "voz.wav")))
    silencios = [  # el silencio de una acotación de acción es a propósito: no cuenta
        (a, s, r)
        for a, s, r in silencios_de(audio, frecuencia, remate_s)
        if not any(min(a + s, fin) - max(a, ini) > s / 2 for ini, fin in acciones)
    ]
    que = calculos.ritmo_del_pueblo(
        str(round(duracion, 3)),
        len(planos) - 1,
        total_silabas,
        [(str(s), r) for _, s, r in silencios],
        str(lufs),
    )  # la velocidad se mide sobre el video completo, con las pausas dentro
    return Ritmo(
        round(duracion, 2),
        len(planos) - 1,
        round(duracion / len(planos), 2),
        round(statistics.median(planos), 2),
        palabras,
        round(palabras / duracion, 2),
        total_silabas,
        round(total_silabas / duracion, 2),
        tuple(silencios),
        lufs,
        tuple(que),
    )


def informe(r: Ritmo) -> str:
    largos = [
        f"{s:g} s en el segundo {a:g}{' (pausa del remate)' if rem else ''}" for a, s, rem in r.silencios
    ]
    lineas = [
        f"Duración: {r.duracion_s:g} s. Cortes: {r.cortes} (plano medio {r.plano_medio_s:g} s, mediana {r.plano_mediana_s:g} s).",
        f"Narración: {r.silabas_s:g} sílabas por segundo ({r.silabas} sílabas, {r.palabras} palabras, {r.palabras_s:g} palabras por segundo).",
        "Silencios de la voz de 0,3 s o más: " + (", ".join(largos) if largos else "ninguno") + ".",
        f"Volumen: {r.lufs:g} LUFS.",
        "PASA la prueba 46." if r.pasa else "NO pasa: " + "; ".join(QUE_HACER[q] for q in r.que_hacer) + ".",
    ]
    return "\n".join(lineas)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Ritmo de «En este pueblo todos…» (prueba 46) de un video hecho")
    p.add_argument("carpeta", type=Path)
    a = p.parse_args(argv)
    try:
        r = medir(a.carpeta)
    except ErrorRitmo as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    print(informe(r))
    (a.carpeta / "ritmo.json").write_text(
        json.dumps(r.__dict__ | {"pasa": r.pasa}, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    return 0 if r.pasa else 1


if __name__ == "__main__":
    raise SystemExit(main())
