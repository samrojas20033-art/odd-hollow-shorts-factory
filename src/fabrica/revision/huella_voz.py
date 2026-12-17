"""Medidor de la huella de voz (sección 5, prueba 47). Sin IA: solo cuentas sobre la pista de voz.

Mide, sobre `voz/voz.wav` (la voz sola, antes de mezclar):
- **tono medio** (Hz): mediana del tono en los tramos con voz (método YIN, de 70 a 500 Hz);
- **rango de tono** (semitonos): del percentil 5 al 95 del tono;
- **presencia** (dB): cuánto queda la banda de 2 a 6 kHz por debajo de la de 200 Hz a 1 kHz;
- **dinámica** (dB): diferencia entre los percentiles 10 y 90 del volumen, en ventanas de 150 ms;
- **activa**: parte del tiempo en que la voz suena (todo menos los silencios de 0,25 s o más).

Calibrado el 7 dic 2026 contra lo que el usuario midió en `runtime/apreton_pueblo/voz/voz.wav` (174 Hz; 15,8
semitonos; 12,9 dB; 17,2 dB): este medidor da 177,6 Hz; 15,7; 13,5 y 17,3 sobre el mismo archivo.

Uso: `python -m fabrica.revision.huella_voz carpeta_o_wav [...]`.
"""

from __future__ import annotations

import argparse
import json
import sys
import wave
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from fabrica import calculos

VERSION = 1
TONO_MIN_HZ, TONO_MAX_HZ = 70.0, 500.0
VENTANA_S, PASO_S = 0.04, 0.01
UMBRAL_SONORO = 0.5  # YIN: por debajo, el cuadro tiene tono
PISO_DB = 40.0  # lo que queda más de 40 dB por debajo del máximo es silencio
VENTANA_DINAMICA_S = 0.15
SILENCIO_MIN_S = 0.25
BANDA_GRAVE = (200.0, 1000.0)
BANDA_PRESENCIA = (2000.0, 6000.0)


@dataclass(frozen=True)
class Medida:
    tono_hz: float
    rango_st: float
    presencia_db: float
    dinamica_db: float
    activa: float
    base_hz: float = 0.0  # percentil 10 del tono: la base grave de la voz

    def ajuste(self, ref: calculos.RefVoz = calculos.REF_VERA) -> calculos.AjusteVoz:
        return calculos.huella_voz(
            repr(self.tono_hz),
            repr(self.rango_st),
            repr(self.presencia_db),
            repr(self.dinamica_db),
            repr(self.activa),
            ref,
        )


def leer_wav(ruta: Path) -> tuple[Any, int]:
    """WAV de 16 bits → (muestras de −1 a 1 en un solo canal, frecuencia)."""
    import numpy as np

    with wave.open(str(ruta), "rb") as w:
        if w.getsampwidth() != 2:
            raise ValueError(f"{ruta.name} no es un WAV de 16 bits.")
        canales, frecuencia = w.getnchannels(), w.getframerate()
        datos = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float64) / 32768.0
    if canales > 1:
        datos = datos.reshape(-1, canales).mean(axis=1)
    return datos, frecuencia


def tono_por_cuadro(x: Any, frecuencia: int) -> tuple[Any, Any, Any]:
    """YIN: (tono en Hz, aperiodicidad, volumen en dB) de cada cuadro de 40 ms, uno cada 10 ms."""
    import numpy as np

    ventana, paso = int(VENTANA_S * frecuencia), int(PASO_S * frecuencia)
    largo_max, largo_min = int(frecuencia / TONO_MIN_HZ), int(frecuencia / TONO_MAX_HZ)
    n = max(0, (len(x) - ventana - largo_max) // paso)
    tono, aper, nivel = np.zeros(n), np.ones(n), np.full(n, -200.0)
    indices = np.arange(1, largo_max + 1)
    for i in range(n):
        s = x[i * paso : i * paso + ventana + largo_max]
        a = s[:ventana]
        nivel[i] = 10 * np.log10(float(np.mean(a * a)) + 1e-20)
        tam = 2 * len(s)
        corr = np.fft.irfft(np.fft.rfft(s, tam) * np.fft.rfft(a[::-1], tam))[
            ventana - 1 : ventana + largo_max
        ]
        acumulada = np.concatenate([[0.0], np.cumsum(s * s)])
        energia = acumulada[ventana : ventana + largo_max + 1] - acumulada[: largo_max + 1]
        d = energia[0] + energia - 2 * corr
        d[0] = 0.0
        normal = np.ones_like(d)
        normal[1:] = d[1:] * indices / np.maximum(np.cumsum(d[1:]), 1e-20)
        tramo = normal[largo_min:largo_max]
        bajos = np.nonzero(tramo < 0.15)[0]
        if len(bajos):
            j = int(bajos[0])
            while j + 1 < len(tramo) and tramo[j + 1] < tramo[j]:
                j += 1
        else:
            j = int(np.argmin(tramo))
        t = j + largo_min
        fino = float(t)
        if 1 < t < largo_max - 1:
            y0, y1, y2 = normal[t - 1], normal[t], normal[t + 1]
            curva = y0 - 2 * y1 + y2
            if abs(curva) > 1e-12:
                fino = t + 0.5 * (y0 - y2) / curva
        tono[i], aper[i] = frecuencia / fino, normal[t]
    return tono, aper, nivel


VOZ_MINIMA_CUADROS = 12  # menos de 0,12 s con tono no alcanzan para medir una línea


def tono_medio(x: Any, frecuencia: int) -> float | None:
    """Tono medio (Hz) de un trozo; None si no tiene voz suficiente para medirlo."""
    import numpy as np

    tono, aper, nivel = tono_por_cuadro(np.asarray(x, dtype=np.float64), frecuencia)
    if not len(tono) or nivel.max() < -80.0:
        return None
    sonoro = (aper < UMBRAL_SONORO) & (nivel > nivel.max() - PISO_DB)
    if int(sonoro.sum()) < VOZ_MINIMA_CUADROS:
        return None
    return float(np.median(tono[sonoro]))


def _dinamica(x: Any, frecuencia: int) -> float:
    import numpy as np

    ventana = int(VENTANA_DINAMICA_S * frecuencia)
    paso = max(1, ventana // 2)
    niveles = np.array(
        [
            10 * np.log10(float(np.mean(x[i : i + ventana] ** 2)) + 1e-20)
            for i in range(0, len(x) - ventana, paso)
        ]
    )
    if not len(niveles):
        return 0.0
    vivos = niveles[niveles > niveles.max() - PISO_DB]
    return float(np.percentile(vivos, 90) - np.percentile(vivos, 10))


def _presencia(x: Any, frecuencia: int) -> float:
    import numpy as np

    espectro = np.abs(np.fft.rfft(x)) ** 2
    f = np.fft.rfftfreq(len(x), 1 / frecuencia)

    def banda(desde: float, hasta: float) -> float:
        return float(espectro[(f >= desde) & (f < hasta)].sum()) + 1e-20

    return 10 * float(np.log10(banda(*BANDA_GRAVE) / banda(*BANDA_PRESENCIA)))


def _activa(nivel: Any) -> float:
    """Parte del tiempo que no cae en un silencio de 0,25 s o más."""
    import numpy as np

    if not len(nivel):
        return 0.0
    callado = nivel <= nivel.max() - PISO_DB
    minimo = round(SILENCIO_MIN_S / PASO_S)
    en_silencio, racha = 0, 0
    for c in np.append(callado, False):
        if c:
            racha += 1
        else:
            if racha >= minimo:
                en_silencio += racha
            racha = 0
    return 1.0 - en_silencio / len(nivel)


def medir_audio(x: Any, frecuencia: int) -> Medida:
    import numpy as np

    tono, aper, nivel = tono_por_cuadro(x, frecuencia)
    if not len(tono):
        raise ValueError("El audio es demasiado corto para medirlo.")
    sonoro = (aper < UMBRAL_SONORO) & (nivel > nivel.max() - PISO_DB)
    if nivel.max() < -80.0 or not sonoro.any():
        raise ValueError("No se encontró voz en el audio.")
    f = tono[sonoro]
    return Medida(
        tono_hz=round(float(np.median(f)), 1),
        rango_st=round(float(12 * np.log2(np.percentile(f, 95) / np.percentile(f, 5))), 1),
        presencia_db=round(_presencia(x, frecuencia), 1),
        dinamica_db=round(_dinamica(x, frecuencia), 1),
        activa=round(_activa(nivel), 3),
        base_hz=round(float(np.percentile(f, 10)), 1),
    )


def medir(ruta: Path) -> Medida:
    """Mide un WAV de voz (o `carpeta/voz/voz.wav` si llega la carpeta de un video)."""
    if ruta.is_dir():
        ruta = ruta / "voz" / "voz.wav"
    if not ruta.is_file():
        raise FileNotFoundError(f"No existe {ruta}. Primero hay que hacer la voz del video.")
    return medir_audio(*leer_wav(ruta))


def que_falta(m: Medida, ref: calculos.RefVoz = calculos.REF_VERA) -> list[str]:
    """Lo que hay que hacer, en palabras, para que la voz caiga en la huella. Vacío = pasa."""
    a = m.ajuste(ref)
    que: list[str] = []
    if not calculos.base_grave_ok(repr(m.base_hz), ref):
        que.append(
            f"la base grave está en {m.base_hz:.0f} Hz y se pide de {ref.base_min_hz} a {ref.base_max_hz}"
        )
    if a.subir_st:
        que.append(f"cambiar el tono {a.subir_st:+} semitonos sin acelerar")
    if a.realzar_db:
        que.append(f"cambiar la presencia {a.realzar_db:+} dB")
    if a.mas_emocion:
        que.append("regenerar la voz con más emoción (el tono se mueve poco)")
    if a.menos_emocion:
        que.append("regenerar la voz con menos emoción (el tono se mueve de más)")
    if a.comprimir:
        que.append("comprimir más (mucha diferencia entre lo suave y lo fuerte)")
    if a.soltar:
        que.append("comprimir menos (muy poca diferencia entre lo suave y lo fuerte)")
    if a.mas_voz:
        que.append("la voz suena menos del 90% del tiempo")
    return que


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Mide la huella de voz (prueba 47).")
    p.add_argument("rutas", nargs="+", type=Path, help="carpetas de video o archivos WAV de voz")
    args = p.parse_args(argv)
    for ruta in args.rutas:
        try:
            m = medir(ruta)
        except (OSError, ValueError, wave.Error) as e:
            print(f"{ruta}: {e}", file=sys.stderr)
            return 1
        falta = que_falta(m)
        print(
            json.dumps(
                {"ruta": str(ruta), **asdict(m), "pasa": not falta, "que_hacer": falta}, ensure_ascii=False
            )
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
