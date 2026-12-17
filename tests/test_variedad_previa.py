"""La variedad de imágenes se mide antes de dibujar, con las fotos de prueba (decisión 71 del cierre)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from fabrica.revision import variedad_previa as vp
from fabrica.revision import variedad_visual as vv

COLORES = [(250, 30, 30), (30, 250, 30), (30, 30, 250), (250, 250, 30), (250, 30, 250), (30, 250, 250)]


def _foto(color: tuple[int, ...]) -> Any:
    return np.full((vv.ALTO, vv.ANCHO, 3), color, dtype=np.uint8)


def _plan(tomas: int, lugares: list[str], segundos: int = 2, fps: int = 30) -> dict[str, Any]:
    lista = [
        {
            "n": n + 1,
            "inicio": n * segundos * fps,
            "fin": (n + 1) * segundos * fps,
            "escenario": lugares[n % len(lugares)],
            "tipo": "grupo",
            "personajes": ["vera", "gus"],
        }
        for n in range(tomas)
    ]
    return {"fps": fps, "total": tomas * segundos * fps, "narra": "vera", "tomas": lista}


SEIS = ["a", "b", "c", "d", "e", "f"]


def test_estima_con_el_mismo_medidor_del_video() -> None:
    plan = _plan(12, SEIS)  # 24 s
    variado = {
        n + 1: _foto(COLORES[n % 6]) for n in range(12)
    }  # 6 imágenes distintas en 24 s = 15 por minuto
    assert vp.estimar(plan, variado) == 15.0
    igual = {n + 1: _foto(COLORES[0]) for n in range(12)}
    assert vp.estimar(plan, igual) == 2.5
    assert vp.medir(plan, igual).fallos == ("variedad",)
    assert len(vp.cuadros_por_segundo(plan, variado)) == 24


def test_pasa_con_margen_y_no_frena_sin_fotos() -> None:
    plan = _plan(12, SEIS, segundos=1)  # 12 s
    rng = np.random.default_rng(1)
    distintas = {n + 1: _foto(tuple(int(x) for x in rng.integers(0, 255, 3))) for n in range(12)}
    previa = vp.medir(plan, distintas)
    assert previa.estimado is not None and previa.estimado >= 26 and previa.pasa
    pocas = {1: _foto(COLORES[0])}  # casi ninguna toma tiene foto: no se estima y no se frena el dibujo
    assert vp.estimar(plan, pocas) is None and vp.medir(plan, pocas).pasa
    assert vp.estimar({"fps": 30, "total": 0, "tomas": []}, {}) is None


def test_lo_que_sale_de_la_lista_se_sabe_exacto() -> None:
    pocos = _plan(12, ["a", "b"])  # 2 lugares y cada fondo ocupa la mitad del video
    assert vp.fallos_del_plan(pocos) == ["lugares", "fondo_repetido"]
    solo = _plan(12, SEIS)
    for t in solo["tomas"]:
        t["personajes"], t["tipo"] = ["vera"], "primer_plano"
    assert vp.fallos_del_plan(solo) == ["narrador_a_camara", "narrador_solo"]
    assert vp.fallos_del_plan(_plan(12, SEIS)) == []


def test_la_segunda_correccion_es_mas_fuerte_y_no_se_repite() -> None:
    assert vp.que_corregir(["variedad"], []) == ["variedad"]
    assert vp.que_corregir(["variedad"], ["variedad"]) == ["variedad", vp.MAS_FUERTE]
    ya = ["variedad", vp.MAS_FUERTE]
    assert vp.que_corregir(["variedad"], ya) == ya  # nada nuevo que probar: no se rehace la lista
    assert vp.que_corregir(["cuadro_vacio"], ["variedad"]) == ["variedad", "cuadro_vacio"]


def test_lee_las_fotos_de_la_carpeta_y_junta_lo_que_hay_que_corregir(tmp_path: Path) -> None:
    rev = tmp_path / "revision"
    rev.mkdir()
    plan = _plan(6, SEIS)
    tomas = []
    for n in range(6):
        Image.fromarray(_foto(COLORES[0])).save(rev / f"t{n + 1:02d}_c2.png")
        tomas.append(
            {
                "n": n + 1,
                "elegida": 2,
                "probadas": [{"numero": 1}, {"numero": 2, "imagen": f"t{n + 1:02d}_c2.png"}],
            }
        )
    tomas[5]["probadas"][1]["imagen"] = "no_esta.png"
    tomas[4] = {"n": 5, "elegida": 2, "probadas": [], "foto": "t05_c2.png"}  # de acción: foto sin juzgar
    (rev / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    (rev / "revision.json").write_text(json.dumps({"tomas": tomas}), encoding="utf-8")
    previa = vp.medir_carpeta(rev)
    assert previa is not None and previa.fotos == 5 and previa.fallos == ("variedad",)
    assert vp.medir_carpeta(tmp_path / "no_hay") is None
    assert vp.corregir_de(tmp_path) == []
    (tmp_path / vp.CORREGIR).write_text(json.dumps(["variedad"]), encoding="utf-8")
    (tmp_path / "corregir.json").write_text(json.dumps(["cuadro_vacio", "variedad"]), encoding="utf-8")
    assert vp.corregir_de(tmp_path) == ["variedad", "cuadro_vacio"]


def test_cuenta_las_segundas_pasadas_evitadas(tmp_path: Path) -> None:
    bien = tmp_path / "tanda_9" / "t9_a"
    bien.mkdir(parents=True)
    vp.anotar(bien, vp.Previa(21.0, 60, 60, ("variedad",)), corregida=True)
    vp.anotar(bien, vp.Previa(27.5, 60, 60, ()), corregida=False)
    (bien / "variedad.json").write_text(json.dumps({"imagenes_min": 26.1, "fallos": []}), encoding="utf-8")
    (bien / "pasos.log").write_text(
        "=== render (10 s, salida 4)\n=== render (600 s, salida 0)\n", encoding="utf-8"
    )
    doble = tmp_path / "tanda_9" / "t9_b"
    doble.mkdir()
    vp.anotar(doble, vp.Previa(28.0, 60, 60, ()), corregida=False)
    (doble / "variedad.json").write_text(
        json.dumps({"imagenes_min": 27.0, "fallos": ["cuadro_vacio"]}), encoding="utf-8"
    )
    (doble / "pasos.log").write_text(
        "=== render (9 s, salida 0)\n=== render (9 s, salida 0)\n", encoding="utf-8"
    )
    (tmp_path / "tanda_9" / "t9_sin_medida").mkdir()
    a, b = vp.cuenta_de(bien), vp.cuenta_de(doble)
    assert a is not None and a.evitada and a.pasadas == 1 and a.estimados == (21.0, 27.5)
    assert b is not None and not b.evitada and b.pasadas == 2
    assert vp.cuenta_de(tmp_path / "tanda_9" / "t9_sin_medida") is None
    texto = vp.informe([a, b])
    assert "1 segundas pasadas evitadas, 1 videos dibujados dos veces" in texto and "cuadro_vacio" in texto
    assert vp.main([str(tmp_path)]) == 0
