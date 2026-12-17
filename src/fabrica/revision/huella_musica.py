"""Medidor de la huella de música (sección 5, prueba 48). Sin IA: solo cuentas sobre el audio de una pista.

Mide: **batería** (parte de la energía que es percusión: golpes cortos de banda ancha, separados de las notas
sostenidas con filtros de mediana), **pulsos por minuto**, **notas por segundo** (ataques), si está en **tonalidad
menor** (perfil de las 12 notas contra los perfiles mayor y menor) y **brillo** (parte de la energía por encima de
2,5 kHz). `calculos.huella_musica` decide con eso si la pista pasa y `distancia_huella_musica` las ordena.

Son medidas aproximadas, calibradas el 7 dic 2026 con pistas conocidas (ver `docs/huella_musica.md`).

Uso: `python -m fabrica.revision.huella_musica pista.wav [...]`.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from fabrica import calculos

VERSION = 1
FRECUENCIA = 22050
VENTANA, PASO = 2048, 512
MEDIANA = 17  # tamaño de los filtros de mediana (en cuadros y en bandas)
MARGEN = 2.0  # un punto del espectro es percusión solo si gana por este margen a lo sostenido
BRILLO_HZ = 2500.0
PULSOS_BUSCA = (60.0, 180.0)
MAYOR = (6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88)
MENOR = (6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17)
TIEMPO_FFMPEG_S = 120


@dataclass(frozen=True)
class MedidaMusica:
    bateria: float  # 0 a 1
    pulsos: float
    notas_s: float
    menor: bool
    brillo: float  # 0 a 1
    duracion_s: float

    def distancia(self) -> float:
        return float(
            calculos.distancia_huella_musica(
                repr(self.bateria), repr(self.pulsos), repr(self.notas_s), self.menor, repr(self.brillo)
            )
        )

    def ajuste(self, bajo_voz_db: float = 16.0) -> calculos.AjusteMusica:
        return calculos.huella_musica(
            repr(self.bateria), repr(self.pulsos), repr(self.notas_s), repr(bajo_voz_db)
        )


def leer_audio(ruta: Path, ffmpeg: str = "ffmpeg", segundos: float = 90.0) -> Any:
    """Cualquier audio → muestras en un canal a 22 kHz (como mucho los primeros `segundos`)."""
    import numpy as np

    orden = [
        ffmpeg, "-v", "error", "-t", f"{segundos:.1f}", "-i", str(ruta),
        "-ac", "1", "-ar", str(FRECUENCIA), "-f", "f32le", "-",
    ]  # fmt: skip
    r = subprocess.run(orden, capture_output=True, timeout=TIEMPO_FFMPEG_S, check=False)
    if r.returncode != 0 or not r.stdout:
        raise ValueError(f"ffmpeg no pudo leer {ruta.name}.")
    return np.frombuffer(r.stdout, dtype=np.float32).astype(np.float64)


def _espectro(x: Any) -> Any:
    import numpy as np

    n = 1 + (len(x) - VENTANA) // PASO
    if n < 2 * MEDIANA:
        raise ValueError("La pista es demasiado corta para medirla.")
    indices = np.arange(VENTANA)[None, :] + PASO * np.arange(n)[:, None]
    return np.abs(np.fft.rfft(x[indices] * np.hanning(VENTANA), axis=1)).T  # bandas × cuadros


def _mediana(s: Any, eje: int) -> Any:
    import numpy as np
    from numpy.lib.stride_tricks import sliding_window_view

    mitad = MEDIANA // 2
    relleno = [(0, 0), (0, 0)]
    relleno[eje] = (mitad, mitad)
    return np.median(sliding_window_view(np.pad(s, relleno, mode="reflect"), MEDIANA, axis=eje), axis=-1)


def _pulsos(ataques: Any) -> float:
    """Pulsos por minuto: el retraso que más se repite en la curva de ataques, entre 60 y 180."""
    import numpy as np

    curva = ataques - ataques.mean()
    corr = np.correlate(curva, curva, mode="full")[len(curva) - 1 :]
    por_segundo = FRECUENCIA / PASO
    mejor, pulsos = -1e30, 0.0
    for retraso in range(
        int(por_segundo * 60 / PULSOS_BUSCA[1]), int(por_segundo * 60 / PULSOS_BUSCA[0]) + 1
    ):
        if retraso >= len(corr):
            break
        candidato = 60.0 * por_segundo / retraso
        # preferencia suave por el centro (100 pulsos) para no caer en el doble o la mitad
        valor = corr[retraso] * float(np.exp(-0.5 * (np.log2(candidato / 100.0) / 0.9) ** 2))
        if valor > mejor:
            mejor, pulsos = valor, candidato
    return pulsos


def medir_audio(x: Any) -> MedidaMusica:
    import numpy as np

    s = _espectro(x)
    sostenido = _mediana(s, 1)  # lo que dura en el tiempo: notas
    golpe = _mediana(s, 0)  # lo que ocupa muchas bandas a la vez: percusión
    es_golpe = golpe > MARGEN * sostenido
    energia = s**2
    total = float(energia.sum()) + 1e-20
    bateria = float(energia[es_golpe].sum()) / total

    f = np.fft.rfftfreq(VENTANA, 1 / FRECUENCIA)
    brillo = float(energia[f >= BRILLO_HZ].sum()) / total

    registro = np.log1p(100 * s)
    flujo = np.maximum(0.0, np.diff(registro, axis=1)).sum(axis=0)
    flujo = flujo / (flujo.max() + 1e-20)
    # un ataque = pico de la curva por encima de su media local
    ancho = 8
    media = np.convolve(flujo, np.ones(2 * ancho + 1) / (2 * ancho + 1), mode="same")
    picos = [
        i
        for i in range(1, len(flujo) - 1)
        if flujo[i] > flujo[i - 1] and flujo[i] >= flujo[i + 1] and flujo[i] > media[i] + 0.04
    ]
    limpios: list[int] = []
    for i in picos:  # dos ataques a menos de 70 ms son el mismo
        if not limpios or (i - limpios[-1]) * PASO / FRECUENCIA > 0.07:
            limpios.append(i)
    duracion = len(x) / FRECUENCIA

    notas = np.zeros(12)
    for banda in np.nonzero((f >= 55.0) & (f <= 2000.0))[0]:
        nota = round(12 * float(np.log2(f[banda] / 440.0))) % 12  # 0 = la
        notas[nota] += float(energia[banda].sum())
    notas = notas / (notas.sum() + 1e-20)
    mejor_mayor = max(float(np.corrcoef(np.roll(MAYOR, k), notas)[0, 1]) for k in range(12))
    mejor_menor = max(float(np.corrcoef(np.roll(MENOR, k), notas)[0, 1]) for k in range(12))

    return MedidaMusica(
        bateria=round(bateria, 3),
        pulsos=round(_pulsos(flujo), 1),
        notas_s=round(len(limpios) / duracion, 2),
        menor=mejor_menor > mejor_mayor,
        brillo=round(brillo, 3),
        duracion_s=round(duracion, 1),
    )


def medir(ruta: Path, ffmpeg: str = "ffmpeg") -> MedidaMusica:
    if not ruta.is_file():
        raise FileNotFoundError(f"No existe {ruta}.")
    return medir_audio(leer_audio(ruta, ffmpeg))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Mide la huella de música (prueba 48).")
    p.add_argument("pistas", nargs="+", type=Path)
    args = p.parse_args(argv)
    for ruta in args.pistas:
        try:
            m = medir(ruta)
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            print(f"{ruta}: {e}", file=sys.stderr)
            return 1
        a = m.ajuste()
        print(
            json.dumps(
                {
                    "pista": ruta.name,
                    **asdict(m),
                    "distancia": round(m.distancia(), 2),
                    "descartar": list(a.descartar),
                },
                ensure_ascii=False,
            )
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
