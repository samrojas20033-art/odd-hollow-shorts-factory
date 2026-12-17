"""Memoria de guiones (Fase 8, autoaprendizaje, punto 1)."""

from __future__ import annotations

import json

import pytest

from fabrica.datos import db, memoria

NOTAS_BUENAS = dict.fromkeys(memoria.NOTAS, 4)
BASE = {"clave": "renta", "version": 1, "titulo": "La renta", "formato": "en_este_pueblo", "narra": "marlo"}


def test_guarda_y_calcula_si_paso(tmp_path):
    con = db.conectar(tmp_path / "t.db")
    memoria.guardar_guion(
        con, {**BASE, "notas": NOTAS_BUENAS, "tecnicas": ["regla_de_tres"], "palabras": 172}
    )
    memoria.guardar_guion(
        con,
        {
            **BASE,
            "version": 2,
            "notas": {**NOTAS_BUENAS, "accion": 2, "mostrar": 3, "humor": 3, "gancho": 3},
            "reescrituras": 1,
        },
    )
    filas = memoria.listar(con)
    assert [(f["version"], f["paso_critico"]) for f in filas] == [(1, 1), (2, 0)]
    assert json.loads(filas[0]["tecnicas"]) == ["regla_de_tres"]
    assert filas[0]["decision"] == "pendiente"


def test_misma_version_se_actualiza(tmp_path):
    con = db.conectar(tmp_path / "t.db")
    memoria.guardar_guion(con, BASE)
    memoria.guardar_guion(
        con, {**BASE, "decision": "aprobado", "motivo_decision": "buena", "fecha_decision": "2026-12-06"}
    )
    filas = memoria.listar(con, "aprobado")
    assert len(filas) == 1 and filas[0]["motivo_decision"] == "buena"
    assert memoria.listar(con, "rechazado") == []


@pytest.mark.parametrize(
    "cambio",
    [
        {"clave": ""},
        {"version": 0},
        {"version": True},
        {"decision": "tal vez"},
        {"decision": "rechazado"},  # sin motivo
        {"notas": {"gancho": 4}},
        {"notas": {**NOTAS_BUENAS, "humor": 6}},
        {"tecnicas": "regla_de_tres"},
        {"palabras": -1},
        {"duracion_s": "larga"},
        {"resultados": [1]},
        {"motivo_decision": 3},
        {"inventado": 1},
    ],
)
def test_rechaza_registros_malos(tmp_path, cambio):
    con = db.conectar(tmp_path / "t.db")
    with pytest.raises(memoria.ErrorMemoria):
        memoria.guardar_guion(con, {**BASE, **cambio})
    assert memoria.listar(con) == []


def test_importar_archivo(tmp_path):
    ruta = tmp_path / "g.jsonl"
    ruta.write_text(
        json.dumps(BASE) + "\n\n" + json.dumps({**BASE, "version": 2, "resultados": {"vistas": 10}}) + "\n",
        encoding="utf-8",
    )
    con = db.conectar(tmp_path / "t.db")
    assert memoria.importar(con, ruta) == 2
    assert memoria.importar(con, ruta) == 2  # volver a cargar no duplica
    assert len(memoria.listar(con)) == 2
    ruta.write_text("{mal", encoding="utf-8")
    with pytest.raises(memoria.ErrorMemoria, match="línea 1"):
        memoria.importar(con, ruta)


def test_la_memoria_del_proyecto_es_valida():
    registros = memoria.leer_registros()
    assert registros, "memoria/guiones.jsonl no puede estar vacío"
    claves = [(r["clave"], r["version"]) for r in registros]
    assert len(claves) == len(set(claves))
    for r in registros:
        memoria.validar(r)


def test_formatos_pausados_con_las_calificaciones_del_usuario() -> None:
    def reg(n: int, formato: str, bueno: bool) -> dict:
        return {
            "clave": f"prueba_{formato}_{n}", "version": 1, "formato": formato, "notas": {"a": 4, "b": 4},
            "decision": "pendiente" if bueno else "rechazado", "motivo_decision": ("Bueno: " if bueno else "Malo: ") + "x",
        }  # fmt: skip

    registros = [reg(n, "pov", n == 0) for n in range(5)] + [reg(n, "reto", n < 2) for n in range(5)]
    registros += [reg(n, "malentendido", False) for n in range(4)]
    cfg = {"variacion": {"pausa_minimo": 5, "pausa_proporcion": 0.4}}
    cuentas, pausados = memoria.formatos_pausados(cfg, registros)
    assert cuentas["pov"] == (5, 1) and cuentas["reto"] == (5, 2) and cuentas["malentendido"] == (4, 0)
    assert pausados == ["pov"]  # reto está justo en 40% y malentendido aún no tiene 5
