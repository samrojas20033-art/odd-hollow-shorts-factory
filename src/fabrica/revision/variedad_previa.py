"""Variedad de imágenes ANTES de dibujar (pedido de Samuel, 9 dic 2026; decisión 71 del cierre).

Los 3 videos de prueba de «comida gigante» se dibujaron dos veces porque el medidor de variedad solo miraba el video
ya hecho. Pero antes de dibujar el motor ya saca una foto pequeña de cada toma (`trabajo/revision/`): poniendo esa
foto en cada segundo de su toma y pasándola por el MISMO medidor del video (`variedad_visual.imagenes_distintas`) sale
una estimación que, en los 7 videos ya medidos, quedó a menos de 3 imágenes por minuto del valor real y separó bien
los que no llegaban a 25 de los que sí.

Además, lo que sale exacto de la lista (lugares, fondo repetido, narrador a cámara, narrador solo) se revisa aquí sin
estimar. El piso liso NO se decide aquí: con una sola foto por toma la estimación no acierta (se sigue midiendo en
el video).

Uso suelto, para contar cuántas segundas pasadas evita: python -m fabrica.revision.variedad_previa runtime
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from fabrica import calculos
from fabrica.revision import variedad_visual as vv

MARGEN = 1.0  # la estimación sale en promedio 1 imagen por minuto por encima de lo real
FOTOS_MINIMAS = 0.6  # con menos tomas fotografiadas no se estima (y no se frena nada)
INTENTOS = 2  # veces que la lista se corrige antes de dibujar; después se dibuja con lo que haya
ARCHIVO = "variedad_previa.json"
CORREGIR = "corregir_antes.json"
SALIDA_CORREGIR = 4  # código de salida del paso de dibujo: «no dibujé, corrige la lista»
MAS_FUERTE = "variedad_2"  # segunda corrección: cambia de fondo dos de cada tres tomas, no una
DEL_PLAN = ("lugares", "fondo_repetido", "narrador_a_camara", "narrador_solo")


@dataclass(frozen=True)
class Previa:
    estimado: float | None  # imágenes distintas por minuto según las fotos; None si no se pudo estimar
    fotos: int
    tomas: int
    fallos: tuple[str, ...]

    @property
    def pasa(self) -> bool:
        return not self.fallos


def _foto_de(toma: Mapping[str, Any]) -> str | None:
    """El archivo de la foto de la cámara elegida para esa toma."""
    for probada in toma.get("probadas", ()):
        if probada.get("numero") == toma.get("elegida") and probada.get("imagen"):
            return str(probada["imagen"])
    return str(toma["foto"]) if toma.get("foto") else None  # toma de acción: una sola foto, sin juzgar


def cuadros_por_segundo(plan: Mapping[str, Any], fotos: Mapping[int, Any]) -> list[Any]:
    """Un cuadro por segundo, como hace el medidor del video: la foto de la toma que cae en ese segundo."""
    fps, total = int(plan.get("fps", 0)), int(plan.get("total", 0))
    tomas = plan.get("tomas", [])
    if fps <= 0 or total <= 0 or not tomas:
        return []
    salida: list[Any] = []
    for cuadro in range(0, total, fps):
        toma = next((t for t in tomas if int(t["inicio"]) <= cuadro < int(t["fin"])), tomas[-1])
        if int(toma["n"]) in fotos:
            salida.append(fotos[int(toma["n"])])
    return salida


def leer_fotos(carpeta: Path, revision: Mapping[str, Any]) -> dict[int, Any]:
    """Las fotos de prueba, al tamaño del medidor. Una foto que falta o no abre se salta."""
    import numpy as np
    from PIL import Image

    fotos: dict[int, Any] = {}
    for toma in revision.get("tomas", ()):
        nombre = _foto_de(toma)
        if not nombre or not (carpeta / nombre).is_file():
            continue
        try:
            with Image.open(carpeta / nombre) as im:
                fotos[int(toma["n"])] = np.asarray(im.convert("RGB").resize((vv.ANCHO, vv.ALTO)))
        except OSError:
            continue
    return fotos


def estimar(plan: Mapping[str, Any], fotos: Mapping[int, Any]) -> float | None:
    tomas = plan.get("tomas", [])
    if not tomas or len(fotos) < FOTOS_MINIMAS * len(tomas):
        return None
    cuadros = cuadros_por_segundo(plan, fotos)
    if not cuadros:
        return None
    return round(len(vv.imagenes_distintas(cuadros)) * 60 / len(cuadros), 1)


def fallos_del_plan(plan: Mapping[str, Any]) -> list[str]:
    """Lo que el medidor del video saca de la lista y no de los colores: aquí se sabe exacto antes de dibujar."""
    lugares, fondo, cabeza = vv.del_plan(plan)
    fallos: list[str] = []
    if lugares:
        if lugares < calculos.LUGARES_MINIMOS:
            fallos.append("lugares")
        if fondo > float(calculos.FONDO_MAXIMO) + 1e-9:
            fallos.append("fondo_repetido")
        if cabeza > float(calculos.NARRADOR_A_CAMARA_MAXIMO) + 1e-9:
            fallos.append("narrador_a_camara")
    if vv.narrador_solo(plan) > float(calculos.NARRADOR_SOLO_MAXIMO) + 1e-9:
        fallos.append("narrador_solo")
    return fallos


def medir(plan: Mapping[str, Any], fotos: Mapping[int, Any]) -> Previa:
    estimado = estimar(plan, fotos)
    fallos = fallos_del_plan(plan)
    if estimado is not None and estimado < calculos.IMAGENES_POR_MIN_META + MARGEN:
        fallos.insert(0, "variedad")
    return Previa(estimado, len(fotos), len(plan.get("tomas", [])), tuple(fallos))


def medir_carpeta(revision: Path) -> Previa | None:
    """La medida de un trabajo desde su carpeta `revision/`. None si falta algo (no frena nada)."""
    try:
        plan = json.loads((revision / "plan.json").read_text(encoding="utf-8"))
        datos = json.loads((revision / "revision.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return medir(plan, leer_fotos(revision, datos))


# ---------- Qué se le pide corregir a la lista de tomas


def leer_lista(ruta: Path) -> list[str]:
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return [str(x) for x in datos] if isinstance(datos, list) else []


def que_corregir(fallos: Sequence[str], ya_pedido: Sequence[str]) -> list[str]:
    """Lo que se le pide a la lista de tomas tras una medida que falla, sumado a lo ya pedido. Si la variedad ya
    se había pedido y sigue fallando, se pide la corrección más fuerte. Devuelve lo mismo que `ya_pedido` cuando no
    queda nada nuevo que probar (rehacer la lista daría la misma lista)."""
    pedido = list(dict.fromkeys(ya_pedido))
    for fallo in fallos:
        if fallo == "variedad" and "variedad" in pedido and MAS_FUERTE not in pedido:
            pedido.append(MAS_FUERTE)
        elif fallo not in pedido:
            pedido.append(fallo)
    return pedido


def corregir_de(carpeta: Path) -> list[str]:
    """Todo lo que la lista de tomas debe corregir: lo de antes de dibujar más lo del video ya medido."""
    return list(dict.fromkeys([*leer_lista(carpeta / CORREGIR), *leer_lista(carpeta / "corregir.json")]))


# ---------- Registro, para medir cuántas segundas pasadas evita


def anotar(carpeta: Path, previa: Previa, corregida: bool) -> list[dict[str, Any]]:
    """Suma esta medida al registro del video (`variedad_previa.json`) y lo devuelve."""
    ruta = carpeta / ARCHIVO
    try:
        registro = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        registro = []
    registro.append(asdict(previa) | {"fallos": list(previa.fallos), "se_corrige_antes": corregida})
    ruta.write_text(json.dumps(registro, ensure_ascii=False, indent=1), encoding="utf-8")
    return registro


@dataclass(frozen=True)
class Cuenta:
    video: str
    estimados: tuple[float | None, ...]
    corregido_antes: int  # veces que la lista se corrigió antes de dibujar
    real: float | None
    fallos_del_video: tuple[str, ...]
    pasadas: int  # veces que se dibujó

    @property
    def evitada(self) -> bool:
        """Se corrigió antes de dibujar, se dibujó una sola vez y el video salió sin esos fallos."""
        return (
            self.corregido_antes > 0
            and self.pasadas == 1
            and not set(self.fallos_del_video)
            & {
                "variedad",
                *DEL_PLAN,
            }
        )


def cuenta_de(carpeta: Path) -> Cuenta | None:
    registro_ruta, medida = carpeta / ARCHIVO, carpeta / "variedad.json"
    if not registro_ruta.is_file():
        return None
    registro = json.loads(registro_ruta.read_text(encoding="utf-8"))
    real = json.loads(medida.read_text(encoding="utf-8")) if medida.is_file() else {}
    pasos = (
        (carpeta / "pasos.log").read_text(encoding="utf-8", errors="replace")
        if (carpeta / "pasos.log").is_file()
        else ""
    )
    pasadas = sum(1 for linea in pasos.splitlines() if linea.startswith("=== render") and "salida 0" in linea)
    return Cuenta(
        carpeta.name,
        tuple(r.get("estimado") for r in registro),
        sum(1 for r in registro if r.get("se_corrige_antes")),
        real.get("imagenes_min"),
        tuple(real.get("fallos", ())),
        pasadas,
    )


def informe(cuentas: Iterable[Cuenta]) -> str:
    lista = list(cuentas)
    lineas = [
        f"{c.video}: estimado {' → '.join('?' if e is None else f'{e:g}' for e in c.estimados)}; "
        f"real {'?' if c.real is None else f'{c.real:g}'}; corregido antes {c.corregido_antes} veces; "
        f"dibujado {c.pasadas} veces"
        + (f"; el video falló en {', '.join(c.fallos_del_video)}" if c.fallos_del_video else "")
        for c in lista
    ]
    evitadas = sum(1 for c in lista if c.evitada)
    dobles = sum(1 for c in lista if c.pasadas > 1)
    sin_arreglo = sum(1 for c in lista if c.corregido_antes > 0 and not c.evitada)
    lineas.append(
        f"{len(lista)} videos medidos antes de dibujar: {evitadas} segundas pasadas evitadas, "
        f"{dobles} videos dibujados dos veces, {sin_arreglo} corregidos antes que igual fallaron o se repitieron."
    )
    return "\n".join(lineas)


def main(argv: list[str] | None = None) -> int:
    raiz = Path((argv if argv is not None else sys.argv[1:])[0])
    cuentas = [c for d in sorted(raiz.glob("tanda_*/*/")) if (c := cuenta_de(d)) is not None]
    print(informe(cuentas))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
