"""Lecciones semanales (PROMPT, Fase 8, punto 3): el código junta, Sonnet propone, el código valida y deja historial."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fabrica.aprendizaje import automatico, lecciones
from fabrica.datos import db, memoria

CFG = {"escritura": {"modelo_analisis": "sonnet"}}
CUANDO = datetime(2026, 12, 14, 9, 0)


def _guion(con: Any, clave: str, motivo: str | None) -> None:
    memoria.guardar_guion(
        con,
        {"clave": clave, "version": 2 if motivo else 1, "titulo": f"Titulo {clave}", "reescrituras": 1 if motivo else 0,
         "motivo_reescritura": motivo},
    )  # fmt: skip


def test_sin_nada_de_que_aprender_no_gasta_la_llamada(tmp_path: Path) -> None:
    con = db.conectar(tmp_path / "datos.db")
    _guion(con, "a", None)

    def llamar(*_: Any) -> Any:
        raise AssertionError("no debía llamar")

    assert "sin llamada" in lecciones.aprender(con, CFG, llamar, tmp_path / "lecciones.md", tmp_path / "h")
    con.close()


def test_la_propuesta_se_valida_se_escribe_y_se_puede_deshacer(tmp_path: Path) -> None:
    con = db.conectar(tmp_path / "datos.db")
    ruta, historial = tmp_path / "lecciones.md", tmp_path / "historial"
    ruta.write_text(
        lecciones.texto_de(["El giro se siembra antes: lo que parecía un defecto salva."]), encoding="utf-8"
    )
    for n in range(4):
        _guion(con, f"g{n}", "La frase 1 pasa de 2 segundos: acórtala. | El extra no tiene función clara.")
    con.execute("INSERT INTO videos(titulo, estado, creado) VALUES('Titulo g0', 'listo', '2026-12-10')")
    for _ in range(3):
        con.execute(
            "INSERT INTO votos(video_id, origen, bueno, motivos, linea, fecha) VALUES(1, 'usuario', 0, ?, ?, ?)",
            (json.dumps(["confuso"]), "no entendí el final", "2026-12-11"),
        )
    con.commit()
    datos = lecciones.datos_de_la_semana(con)
    assert datos["guiones"] == 4 and len(datos["reescrituras"]) == 4 and datos["repetidos"] == ["confuso"]
    vistos: list[str] = []

    def llamar(tarea: str, sistema: str, mensaje: str, esquema: Any, modelo: str) -> Any:
        vistos.append(mensaje)
        assert tarea == "lecciones" and modelo == "sonnet" and esquema is lecciones.ESQUEMA
        propuestas = [
            "El giro se siembra antes: lo que parecía un defecto salva.",
            "- La primera frase se dice en menos de 2 segundos.\nSin   saltos",
            "la primera frase se dice en menos de 2 segundos. sin saltos",  # repetida: se quita
            "corta",  # muy corta: se quita
            *[f"Regla de relleno número {n} para pasar del tope." for n in range(30)],
        ]
        return SimpleNamespace(
            datos={"lecciones": propuestas, "por_que": "La primera frase larga se repitió 4 veces."}
        )

    frase = lecciones.aprender(con, CFG, llamar, ruta, historial, CUANDO)
    assert "confuso: 3 veces" in vistos[0] and "pasa de 2 segundos" in vistos[0]
    nuevas = lecciones.actuales(ruta)
    assert len(nuevas) == lecciones.LECCIONES_MAX
    assert nuevas[1] == "La primera frase se dice en menos de 2 segundos. Sin saltos"
    assert "entraron 19" in frase
    registro = (historial / "2026-12-14_semanal.md").read_text(encoding="utf-8")
    assert "## Antes" in registro and "## Después" in registro and "se repitió 4 veces" in registro
    cambio = automatico.cambios(con)[0]
    assert cambio["tipo"] == "leccion"
    automatico.deshacer(con, int(cambio["id"]), "prueba", CUANDO, ruta)
    assert lecciones.actuales(ruta) == ["El giro se siembra antes: lo que parecía un defecto salva."]

    def igual(*_: Any) -> Any:
        return SimpleNamespace(datos={"lecciones": lecciones.actuales(ruta), "por_que": "Nada."})

    assert "no cambió" in lecciones.aprender(con, CFG, igual, ruta, historial, CUANDO)

    def vacia(*_: Any) -> Any:
        return SimpleNamespace(datos={"lecciones": [], "por_que": ""})

    assert "se descartó" in lecciones.aprender(con, CFG, vacia, ruta, historial, CUANDO)
    assert len(automatico.cambios(con)) == 1
    con.close()


def test_la_memoria_guarda_por_que_se_reescribio(tmp_path: Path) -> None:
    con = db.conectar(tmp_path / "datos.db")
    carpeta = tmp_path / "t1_video_1"
    carpeta.mkdir()
    critica = {
        "notas": {},
        "edad_aparente": 15,
        "elementos": {},
        "cambios": ["Acorta la frase 1.", "Quita al banquero."],
    }
    datos = {"titulo": "Uno", "formato": "poder_raro", "frases": [{"quien": "vera"}]}
    (carpeta / "v1.json").write_text(
        json.dumps({"datos": datos, "critica": critica, "pasa": False}), encoding="utf-8"
    )
    (carpeta / "v2.json").write_text(json.dumps({"datos": datos, "pasa": True}), encoding="utf-8")
    (carpeta / "guion.json").write_text("{}", encoding="utf-8")
    assert memoria.anotar_video(con, carpeta, tmp_path / "guiones.jsonl", tmp_path)
    fila = con.execute("SELECT reescrituras, motivo_reescritura FROM memoria_guiones").fetchone()
    assert (
        fila["reescrituras"] == 1 and fila["motivo_reescritura"] == "Acorta la frase 1. | Quita al banquero."
    )
    con.close()


def test_la_tanda_revisa_las_lecciones_una_vez_por_semana(tmp_path: Path, monkeypatch: Any) -> None:
    from fabrica.cola import dia

    monkeypatch.setenv("FABRICA_DB", str(tmp_path / "datos.db"))
    veces: list[int] = []
    monkeypatch.setattr(
        lecciones, "aprender", lambda con, cfg, llamar, control=None: veces.append(1) or "Lecciones: ok."
    )
    dia.lecciones_de_verdad(tmp_path)  # pyright: ignore[reportAttributeAccessIssue]
    dia.lecciones_de_verdad(tmp_path)  # pyright: ignore[reportAttributeAccessIssue]
    assert veces == [1] and "Lecciones: ok." in (tmp_path / "registro.log").read_text(encoding="utf-8")


def test_los_ejemplos_salen_de_la_memoria_aprobada(tmp_path: Path) -> None:
    from fabrica.escritura import ejemplos_memoria

    con = db.conectar(tmp_path / "datos.db")
    assert ejemplos_memoria.rutas(con, "poder_raro", tmp_path) == []
    for clave, formato, decision in [
        ("a", "pueblo", "aprobado"), ("b", "poder_raro", "aprobado"), ("c", "poder_raro", "rechazado"),
        ("d", "poder_raro", "aprobado"), ("sin_archivo", "poder_raro", "aprobado"),
    ]:  # fmt: skip
        if clave != "sin_archivo":
            (tmp_path / f"{clave}.json").write_text("{}", encoding="utf-8")
        memoria.guardar_guion(
            con,
            {"clave": clave, "version": 1, "titulo": f"T {clave}", "formato": formato, "decision": decision,
             "archivo": f"{clave}.json", "motivo_decision": "prueba", "fecha_decision": f"2026-12-0{'abcd'.find(clave) + 2}"},
        )  # fmt: skip
    nombres = [r.name for r in ejemplos_memoria.rutas(con, "poder_raro", tmp_path)]
    assert nombres == [
        "b.json",
        "d.json",
        "a.json",
    ]  # su formato primero; los rechazados y sin archivo no entran
    # con 20 publicados con resultados, manda lo que mejor retuvo
    for n in range(20):
        titulo = "T d" if n == 0 else f"otro {n}"
        con.execute("INSERT INTO videos(titulo, estado, creado) VALUES(?, 'listo', '2026-12-01')", (titulo,))
        con.execute(
            "INSERT INTO resultados(video_id, visto_pct, vistas, publicado, fecha) VALUES(?, ?, 10, '2026-12-02', '2026-12-09')",
            (n + 1, 90.0 if n == 0 else 50.0),
        )
    con.commit()
    assert [r.name for r in ejemplos_memoria.rutas(con, "poder_raro", tmp_path)][:2] == ["d.json", "b.json"]
    con.close()


def test_informe_de_variedad_y_vista_de_revisor(tmp_path: Path) -> None:
    from fabrica.aprendizaje import variedad_canal
    from fabrica.escritura.variedad import Ficha

    def ficha(n: int, formato: str, titulo: str, forma: str = "", mundo: str = "") -> Ficha:
        return Ficha(
            f"v{n}", formato, "gus", "cierre", titulo, f"empieza {n} x", "", "", forma, mundo, "", mundo
        )

    pocas = [ficha(n, "pueblo", f"In this town {n}") for n in range(5)]
    assert variedad_canal.informe(pocas)["alertas"] == []  # con menos de 10 videos no se avisa
    fichas = [
        ficha(n, "pueblo" if n < 6 else f"f{n}", f"In this town {n}" if n < 5 else f"T{n} word")
        for n in range(12)
    ]
    datos = variedad_canal.informe(fichas)
    assert datos["videos"] == 12 and datos["cuentas"]["formato"]["pueblo"] == 6
    assert any("Formato: «pueblo» sale en 6 de los últimos 12" in a for a in datos["alertas"])
    assert any("«in this»" in a for a in datos["alertas"])
    assert not any("narra" in a.lower() for a in datos["alertas"])
    iguales = [ficha(n, f"f{n}", f"T{n} w", "regla", "cielo") for n in range(3)]
    assert "3 de los últimos 5" in variedad_canal.informe(iguales)["alertas"][0]

    salida = tmp_path / "salida"
    for nombre, titulo, portada in [("2026-12-01_a", "Uno", True), ("publicados/2026-12-02_b", "Dos", False)]:
        (salida / nombre).mkdir(parents=True)
        (salida / nombre / "titulo.txt").write_text(titulo + "\n", encoding="utf-8")
        if portada:
            (salida / nombre / "portada.png").write_bytes(b"x")
    (salida / "sin_titulo").mkdir()
    vista = variedad_canal.vista_de_revisor(salida)
    assert [t for t, _ in vista] == ["Dos", "Uno"] and vista[0][1] is None and vista[1][1] is not None
    assert variedad_canal.vista_de_revisor(tmp_path / "no_hay") == []


def test_semana_a_semana_y_reserva_de_llamadas(tmp_path: Path) -> None:
    from datetime import date
    from fractions import Fraction

    from fabrica.aprendizaje import semanas

    assert semanas.reserva_por_video(18, 20) == Fraction(1, 2)  # 90% a la primera
    assert semanas.reserva_por_video(17, 20, Fraction(1, 2)) == Fraction(1, 2)  # en medio: se queda
    assert semanas.reserva_por_video(15, 20, Fraction(1, 2)) == Fraction(1)  # 75%: vuelve a 1 por video
    assert semanas.reserva_por_video(16, 20, Fraction(1, 2)) == Fraction(1, 2)  # 80% justo todavía no sube
    assert semanas.reserva_por_video(19, 19) == Fraction(1)  # menos de 20 guiones: no cambia

    con = db.conectar(tmp_path / "datos.db")
    hoy = date(2026, 12, 16)  # miércoles; su lunes es el 14
    assert semanas.semanas(con, hoy) == [] and semanas.que_empeoro([]) == ""

    def guion(clave: str, dia: str, reescrituras: int) -> None:
        memoria.guardar_guion(
            con, {"clave": clave, "version": 1, "titulo": clave, "reescrituras": reescrituras}
        )
        con.execute("UPDATE memoria_guiones SET creado = ? WHERE clave = ?", (dia, clave))

    for n in range(4):
        guion(f"viejo{n}", "2026-12-08T10:00:00", 0)
    for n in range(4):
        guion(f"nuevo{n}", "2026-12-15T10:00:00", 0 if n < 2 else 2)
    con.execute("INSERT INTO videos(titulo, estado, creado) VALUES('x', 'listo', '2026-12-15')")
    for bueno in (1, 1, 0):
        con.execute(
            "INSERT INTO votos(video_id, origen, bueno, fecha) VALUES(1, 'usuario', ?, '2026-12-15T12:00:00')",
            (bueno,),
        )
    for _ in range(18):
        con.execute(
            "INSERT INTO llamadas(fecha, tarea, modelo, tokens_in, tokens_out, costo_usd) "
            "VALUES('2026-12-15T11:00:00', 'guion', 'opus', 1, 1, '0')"
        )
    automatico.registrar_cambio(con, "umbral", "umbral", "8", "8.125", "Subió la nota mínima", CUANDO)
    con.commit()
    nueva, anterior = semanas.semanas(con, hoy)
    assert nueva.lunes == date(2026, 12, 14) and nueva.guiones == 4 and nueva.a_la_primera_pct == 50.0
    assert nueva.reescrituras_por_video == 1.0 and nueva.llamadas_por_video == 4.5
    assert nueva.aprobacion_pct == 66.7 and nueva.cambios == ("Subió la nota mínima",)
    assert anterior.a_la_primera_pct == 100.0 and anterior.aprobacion_pct is None
    aviso = semanas.que_empeoro([nueva, anterior])
    assert "50%" in aviso and "100%" in aviso and "Subió la nota mínima" in aviso
    assert semanas.que_empeoro([anterior, nueva]) == ""
    assert semanas.tabla([nueva, anterior], 4)[0]["Lecciones activas"] == 4
    assert semanas.reserva_vigente(con) == Fraction(1)
    con.close()


def test_prueba_de_control_del_critico_y_deshacer_solo(tmp_path: Path) -> None:
    from fabrica.aprendizaje import regresion

    buenos = [
        {"clave": f"b{n}", "formato": "pueblo", "promedio": 4.0 + n / 10, "datos": {"n": n}} for n in range(7)
    ]
    malos = [
        {"clave": f"m{n}", "formato": "pueblo", "promedio": 3.0 + n / 10, "datos": {"n": -n}}
        for n in range(7)
    ]
    conjunto = regresion.armar(buenos, malos)
    assert [c["clave"] for c in conjunto] == ["b6", "b5", "b4", "b3", "b2", "m0", "m1", "m2", "m3", "m4"]
    regresion.guardar(conjunto, tmp_path)
    assert regresion.leer(tmp_path) == conjunto and regresion.leer(tmp_path / "no") == []
    espera = {json.dumps(c["datos"]): c["pasa"] for c in conjunto}
    bien = regresion.medir(conjunto, lambda datos, formato: espera[json.dumps(datos)])
    assert bien.pasa and bien.errores == ()
    uno = regresion.medir(conjunto, lambda datos, formato: datos["n"] != 2 and espera[json.dumps(datos)])
    assert uno.pasa and uno.errores == ("b2",)  # 1 de 10 todavía pasa
    dos = regresion.medir(conjunto, lambda datos, formato: True)
    assert not dos.pasa and len(dos.errores) == 5

    def roto(datos: Any, formato: str) -> bool:
        raise ValueError("no se pudo calificar")

    assert len(regresion.medir(conjunto, roto).errores) == 10 and not regresion.medir([], roto).pasa

    # lecciones nuevas que confunden al crítico: se deshacen solas
    con = db.conectar(tmp_path / "datos.db")
    ruta = tmp_path / "lecciones.md"
    ruta.write_text(
        lecciones.texto_de(["La regla del pueblo se dice en la primera frase."]), encoding="utf-8"
    )
    _guion(con, "g", "La frase 1 es larga.")

    def llamar(*_: Any) -> Any:
        return SimpleNamespace(
            datos={"lecciones": ["Todo guion debe tener exactamente 3 chistes de palabras."], "por_que": "x"}
        )

    frase = lecciones.aprender(con, CFG, llamar, ruta, tmp_path / "h", CUANDO, control=lambda: dos)
    assert "se deshizo sola" in frase and "5 de 10" in frase
    assert lecciones.actuales(ruta) == ["La regla del pueblo se dice en la primera frase."]
    assert automatico.cambios(con)[0]["deshecho"] is not None
    frase = lecciones.aprender(con, CFG, llamar, ruta, tmp_path / "h", CUANDO, control=lambda: bien)
    assert "entraron 1" in frase and "3 chistes" in lecciones.actuales(ruta)[0]
    con.close()


def test_que_esta_funcionando_va_al_mensaje_de_ideas(tmp_path: Path) -> None:
    from fabrica.aprendizaje import funciona

    con = db.conectar(tmp_path / "datos.db")
    ruta = tmp_path / "que_funciona.md"
    assert funciona.escribir(con, ruta) == "" and not ruta.exists()
    for n in range(12):
        formato, visto = ("poder_raro", 80.0) if n < 4 else ("pueblo", 50.0)
        memoria.guardar_guion(
            con,
            {"clave": f"v{n}", "version": 1, "titulo": f"T{n}", "formato": formato, "narra": "gus",
             "tecnicas": ["escalada"] if n < 3 else ["regla de tres", "escalada"]},
        )  # fmt: skip
        con.execute("INSERT INTO videos(titulo, estado, creado) VALUES(?, 'listo', '2026-12-01')", (f"T{n}",))
        con.execute(
            "INSERT INTO resultados(video_id, visto_pct, vistas, publicado, fecha) VALUES(?, ?, 10, '2026-12-02', '2026-12-09')",
            (n + 1, visto),
        )
    con.commit()
    texto = funciona.escribir(con, ruta)
    assert "se ve hasta el 60%" in texto
    assert "Retiene más: formato «poder_raro» (4 videos, 80% visto)" in texto
    assert "Retiene menos: formato «pueblo» (8 videos, 50% visto)" in texto
    assert "narrador" not in texto  # un solo narrador: igual al promedio, no dice nada
    assert ruta.read_text(encoding="utf-8").strip() == texto
    con.close()


def test_los_ejemplos_del_escritor_nunca_son_las_referencias_del_juicio(tmp_path: Path) -> None:
    """Usuario, 12 dic 2026: lo que lee el escritor no puede ser lo mismo contra lo que se le juzga."""
    import json

    from fabrica.config import RAIZ
    from fabrica.escritura import ejemplos_memoria

    def guion(nombre: str, titulo: str, palabras: int) -> Path:
        ruta = tmp_path / "prompts" / "ejemplos" / nombre
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_text(
            json.dumps({"titulo": titulo, "frases": [{"texto": "word " * palabras}]}), encoding="utf-8"
        )
        return ruta

    (tmp_path / "ejemplos" / "banco_comparacion").mkdir(parents=True)
    (tmp_path / "ejemplos" / "banco_comparacion" / "indice.json").write_text(
        json.dumps([{"clave": "warm_toast", "titulo": "Warm Toast"}]), encoding="utf-8"
    )
    guion("1_warm_toast.json", "Warm Toast", 300)
    bueno = guion("2_otro.json", "Otro", 300)
    viejo = guion("0_viejo.json", "Viejo y corto", 170)
    roto = tmp_path / "roto.json"
    roto.write_text("{", encoding="utf-8")
    assert ejemplos_memoria.sin_referencias([viejo, roto], tmp_path) == [bueno]
    # en la fábrica de verdad: ninguno de los candidatos es una de las 5 referencias
    prohibidos = ejemplos_memoria.titulos_de_referencia()
    assert len(prohibidos) == 5
    candidatos = ejemplos_memoria.sin_referencias([], RAIZ)
    assert len(candidatos) >= 2
    for ruta in candidatos:
        assert json.loads(ruta.read_text(encoding="utf-8"))["titulo"].lower() not in prohibidos
