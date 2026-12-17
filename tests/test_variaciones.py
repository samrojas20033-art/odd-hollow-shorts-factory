"""Variaciones controladas (Fase 8): una prueba a la vez, dos lados por turnos, veredicto con 5 videos de cada uno."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fabrica import calculos_cierre as cc
from fabrica.aprendizaje import variaciones
from fabrica.datos import db


def test_gana_el_lado_que_promedia_cinco_puntos_mas_con_cinco_videos_de_cada_uno() -> None:
    assert cc.variacion_que_gana([70] * 4, [50] * 9) is None  # faltan videos de un lado
    assert cc.variacion_que_gana([70] * 5, [65] * 5) == "a"
    assert cc.variacion_que_gana([60, 61, 62, 63, 64], [70] * 6) == "b"
    assert cc.variacion_que_gana([64] * 5, [60] * 5) == "empate"


def test_una_prueba_a_la_vez_y_los_videos_se_reparten_por_turnos(tmp_path: Path) -> None:
    assert variaciones.asignar(tmp_path, "tanda_1", ["t1_a"]) == {}  # sin prueba activa no hace nada
    assert variaciones.regla_para(tmp_path, "tanda_1", "t1_a") == ""
    with pytest.raises(variaciones.ErrorVariacion, match="dos reglas distintas"):
        variaciones.empezar(tmp_path, "gancho", "igual", "igual", "2026-12-12")
    variaciones.empezar(
        tmp_path, "gancho", "The hook is a question.", "The hook is a loud claim.", "2026-12-12"
    )
    with pytest.raises(variaciones.ErrorVariacion, match="una a la vez"):
        variaciones.empezar(tmp_path, "otra", "x", "y", "2026-12-13")
    assert variaciones.asignar(tmp_path, "tanda_1", ["t1_a", "t1_b", "t1_c"]) == {
        "t1_a": "a",
        "t1_b": "b",
        "t1_c": "a",
    }
    assert variaciones.asignar(tmp_path, "tanda_2", ["t2_a", "t2_b"]) == {"t2_a": "b", "t2_b": "a"}
    assert variaciones.asignar(tmp_path, "tanda_1", ["t1_a"]) == {
        "t1_a": "a"
    }  # reanudar no lo cambia de lado
    assert variaciones.regla_para(tmp_path, "tanda_1", "t1_b") == "The hook is a loud claim."
    assert variaciones.regla_para(tmp_path, "tanda_9", "t9_a") == ""


def test_el_resumen_dice_cual_gano_y_cierra_la_prueba(tmp_path: Path) -> None:
    con = db.conectar(tmp_path / "datos.db")
    variaciones.empezar(tmp_path, "gancho", "Question hook.", "Loud claim hook.", "2026-12-12")
    claves = [f"t1_v{n}" for n in range(10)]
    lados = variaciones.asignar(tmp_path, "tanda_1", claves)
    for n, clave in enumerate(claves[:9]):  # el décimo todavía no se publica
        carpeta = tmp_path / "runtime" / "tanda_1" / clave
        carpeta.mkdir(parents=True)
        (carpeta / "guion.json").write_text(json.dumps({"titulo": f"Story {n}"}), encoding="utf-8")
        cur = con.execute(
            "INSERT INTO videos(titulo, estado, creado) VALUES(?, 'listo', '2026-12-12')", (f"Story {n}",)
        )
        visto = 72.0 if lados[clave] == "a" else 61.0
        con.execute(
            "INSERT INTO resultados(video_id, visto_pct, vistas, publicado, fecha) VALUES(?,?,100,'2026-12-13','x')",
            (cur.lastrowid, visto),
        )
    con.commit()
    assert "van 5 videos publicados del lado A y 4 del B" in variaciones.revisar(con, tmp_path, "2026-12-20")
    assert variaciones.leer(tmp_path)["activa"]  # sigue abierta
    carpeta = tmp_path / "runtime" / "tanda_1" / claves[9]
    carpeta.mkdir(parents=True)
    (carpeta / "guion.json").write_text(json.dumps({"titulo": "Story 9"}), encoding="utf-8")
    cur = con.execute("INSERT INTO videos(titulo, estado, creado) VALUES('Story 9', 'listo', '2026-12-12')")
    con.execute(
        "INSERT INTO resultados(video_id, visto_pct, vistas, publicado, fecha) VALUES(?,61,100,'2026-12-14','x')",
        (cur.lastrowid,),
    )
    con.commit()
    linea = variaciones.revisar(con, tmp_path, "2026-12-27")
    assert "gana A («Question hook.»)" in linea and "A 72.0%, B 61.0% (5 y 5 videos)" in linea
    datos = variaciones.leer(tmp_path)
    assert (
        datos["activa"] is None
        and datos["terminadas"][0] | {"gana": "a", "hasta": "2026-12-27"} == datos["terminadas"][0]
    )
    assert variaciones.revisar(con, tmp_path) == ""
    con.close()
