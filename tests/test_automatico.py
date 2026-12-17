"""Modo automático (Fase 8, puntos 6 y 9 a 12; pruebas 43 a 45): votos, notas, cambios que se deshacen y resumen."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from fabrica.aprendizaje import automatico as A
from fabrica.config import cargar_config
from fabrica.datos import db

CFG = cargar_config()
AHORA = datetime(2026, 12, 9, 12, 0, 0)  # miércoles


@pytest.fixture
def con(tmp_path: Path) -> sqlite3.Connection:
    return db.conectar(tmp_path / "a.db")


def _video(con: sqlite3.Connection, titulo: str = "The Handshake", formato: str = "en_este_pueblo") -> int:
    cursor = con.execute(
        "INSERT INTO videos(titulo, estado, formato, creado) VALUES(?, 'Listo', ?, ?)",
        (titulo, formato, AHORA.isoformat()),
    )
    con.commit()
    return int(cursor.lastrowid or 0)


def _estado(con: sqlite3.Connection, video: int) -> str:
    return con.execute("SELECT estado FROM videos WHERE id=?", (video,)).fetchone()["estado"]


def test_43_la_tanda_automatica_no_espera_nada(con: sqlite3.Connection):
    ids = [_video(con, f"v{i}") for i in range(3)]
    assert A.tanda_terminada(con, ids)
    con.execute("UPDATE videos SET estado='Por aprobar' WHERE id=?", (ids[1],))
    assert not A.tanda_terminada(con, ids)
    with pytest.raises(A.ErrorAutomatico):
        A.tanda_terminada(con, [999])
    assert not A.modo_automatico(con)  # apagado hasta terminar el modo aprendiz
    A.poner_modo_automatico(con, True)
    assert A.modo_automatico(con)


def test_43_el_umbral_sube_solo_y_se_puede_deshacer(con: sqlite3.Connection):
    cfg = {**CFG, "critico": {**CFG["critico"], "umbral": 3.875}}
    # 10 calificaciones: el crítico (3,9 = pasa) coincide en 7 buenos y falla en 3 que marqué malos
    for i in range(10):
        A.votar(con, _video(con, f"v{i}"), bueno=i < 7, promedio=3.9, cuando=AHORA, ruta_semana=None)
    assert A.ajustar_umbral(con, cfg, AHORA) == 4.0
    assert A.umbral_vigente(con, cfg) == 4.0 and A.aplicar_a_config(con, cfg)["critico"]["umbral"] == 4.0
    assert A.ajustar_umbral(con, cfg, AHORA) is None  # esas calificaciones ya se usaron
    (cambio,) = A.cambios_que_se_pueden_deshacer(con, AHORA)
    assert cambio["tipo"] == "umbral" and "7 de tus últimas 10" in cambio["motivo"]
    A.deshacer(con, cambio["id"], "prueba", AHORA)
    assert A.umbral_vigente(con, cfg) == 3.875
    assert A.cambios_que_se_pueden_deshacer(con, AHORA) == []
    with pytest.raises(A.ErrorAutomatico):
        A.deshacer(con, cambio["id"], "otra vez", AHORA)


def test_44_un_no_me_gusta_saca_el_video_de_listo(con: sqlite3.Connection, tmp_path: Path):
    video = _video(con)
    semana = tmp_path / "votos_semana.md"
    A.votar(con, video, False, ["confuso"], "no entendí   el final\n# hola", cuando=AHORA, ruta_semana=semana)
    assert _estado(con, video) == A.RECHAZADO
    assert "No se entiende" in semana.read_text(encoding="utf-8")  # el motivo llega al escritor esta semana
    (voto,) = A.votos(con)
    assert voto["linea"] == "no entendí el final # hola" and voto["origen"] == "usuario"
    assert "Lo que el creador rechazó esta semana" in A.texto_para_el_escritor(tmp_path / "no.md", semana)
    with pytest.raises(A.ErrorAutomatico):
        A.votar(con, video, False, ["inventado"], ruta_semana=None)
    with pytest.raises(A.ErrorAutomatico):
        A.votar(con, video, True, ["confuso"], ruta_semana=None)
    with pytest.raises(A.ErrorAutomatico):
        A.votar(con, 999, True, ruta_semana=None)
    # una semana después ya no cuenta
    assert A.escribir_votos_semana(con, semana, AHORA + timedelta(days=8)) == ""


def test_44_los_resultados_votan_si_yo_no_califico(con: sqlite3.Connection):
    a, b, c, d = (_video(con, f"v{i}") for i in range(4))
    assert A.registrar_resultado(con, a, 82, "2026-12-08", cuando=AHORA) == "bueno"
    assert A.registrar_resultado(con, b, 55, "2026-12-08", cuando=AHORA) == "malo"
    assert A.registrar_resultado(con, c, 70, "2026-12-08", cuando=AHORA) is None
    A.votar(con, d, True, cuando=AHORA, ruta_semana=None)
    assert A.registrar_resultado(con, d, 40, "2026-12-08", cuando=AHORA) is None  # mi voto manda
    assert [(v["video_id"], v["origen"], v["bueno"]) for v in A.votos(con)] == [
        (a, "resultado", 1), (b, "resultado", 0), (d, "usuario", 1),
    ]  # fmt: skip
    assert A.registrar_resultado(con, a, 50, "2026-12-08", cuando=AHORA) == "malo"  # el número se actualiza
    assert len(A.votos(con)) == 3
    with pytest.raises(A.ErrorAutomatico):
        A.registrar_resultado(con, 999, 50, "2026-12-08")


def test_formatos_con_menos_del_40_por_ciento_se_pausan_solos(con: sqlite3.Connection):
    # 2 👎 míos (valen 2 cada uno) y 1 resultado bueno: 1 de 5 votos buenos (20%)
    for i in range(2):
        A.votar(con, _video(con, f"m{i}", "pov"), False, ["aburrido"], cuando=AHORA, ruta_semana=None)
    A.registrar_resultado(con, _video(con, "b", "pov"), 90, "2026-12-08", cuando=AHORA)
    A.votar(
        con, _video(con, "otro", "reto"), False, ["aburrido"], cuando=AHORA, ruta_semana=None
    )  # 2 votos: aún no
    hecho = A.aprender(con, CFG, AHORA + timedelta(minutes=1))
    assert hecho["pausados"] == ["pov"] and A.formatos_pausados(con) == ["pov"]
    assert A.revisar_formatos(con, CFG, AHORA) == []  # ya está en pausa
    (cambio,) = A.cambios_que_se_pueden_deshacer(con, AHORA + timedelta(hours=1))
    A.deshacer(con, cambio["id"], "volver", AHORA + timedelta(hours=1))
    assert A.formatos_pausados(con) == []
    assert (
        A.revisar_formatos(con, CFG, AHORA + timedelta(hours=2)) == []
    )  # los votos viejos no lo pausan otra vez


def test_45_un_cambio_que_empeora_se_deshace_solo(con: sqlite3.Connection, tmp_path: Path):
    lecciones = tmp_path / "lecciones.md"
    lecciones.write_text("lección nueva\n", encoding="utf-8")
    for i in range(10):  # 10 videos antes del cambio, con 75%
        A.registrar_resultado(con, _video(con, f"a{i}"), 75, f"2026-11-{10 + i:02d}", cuando=AHORA)
    queda = A.registrar_cambio(
        con,
        "leccion",
        "lecciones.md",
        "lección vieja\n",
        "lección nueva\n",
        "lección",
        datetime(2026, 11, 25),
    )
    for i in range(9):
        A.registrar_resultado(con, _video(con, f"d{i}"), 66, f"2026-11-{26 + i % 4:02d}", cuando=AHORA)
    assert A.revisar_cambios(con, AHORA, lecciones) == []  # con 9 videos todavía no se decide
    A.registrar_resultado(con, _video(con, "d9"), 66, "2026-11-30", cuando=AHORA)
    assert A.revisar_cambios(con, AHORA, lecciones) == [queda]  # 12% peor: se deshace
    assert lecciones.read_text(encoding="utf-8") == "lección vieja\n"
    fila = con.execute("SELECT motivo_deshecho FROM cambios WHERE id=?", (queda,)).fetchone()
    assert "bajaron de 75% a 66%" in fila["motivo_deshecho"]
    with pytest.raises(A.ErrorAutomatico):
        A.registrar_cambio(con, "raro", "x", "", "", "")
    with pytest.raises(A.ErrorAutomatico):
        A.deshacer(con, 999, "no existe")


def test_45_un_cambio_que_baja_poco_se_queda(con: sqlite3.Connection):
    for i in range(10):
        A.registrar_resultado(con, _video(con, f"a{i}"), 75, f"2026-11-{10 + i:02d}", cuando=AHORA)
    A.registrar_cambio(con, "formato", "pov", "activo", "pausado", "pausa", datetime(2026, 11, 25))
    for i in range(10):
        A.registrar_resultado(con, _video(con, f"d{i}"), 70, f"2026-11-{26 + i % 4:02d}", cuando=AHORA)
    assert A.revisar_cambios(con, AHORA) == []  # 6,7% peor: se queda


def test_volver_a_como_estaba_solo_las_ultimas_4_semanas(con: sqlite3.Connection):
    A.registrar_cambio(con, "formato", "pov", "activo", "pausado", "viejo", AHORA - timedelta(weeks=5))
    nuevo = A.registrar_cambio(
        con, "formato", "reto", "activo", "pausado", "nuevo", AHORA - timedelta(weeks=1)
    )
    assert [c["id"] for c in A.cambios_que_se_pueden_deshacer(con, AHORA)] == [nuevo]


def test_nota_para_la_fabrica(tmp_path: Path):
    ruta = tmp_path / "notas_del_creador.md"
    assert A.leer_notas(ruta) == [] and A.texto_para_el_escritor(ruta, tmp_path / "no.md") == ""
    A.guardar_nota("  menos renta,\nmás poderes  ", ruta)
    assert A.leer_notas(ruta) == ["menos renta, más poderes"]
    for i in range(12):
        A.guardar_nota(f"# nota {i} " + "x" * 300, ruta)
    notas = A.leer_notas(ruta)
    assert len(notas) == A.NOTAS_MAX and notas[-1].startswith("nota 11")  # las nuevas reemplazan a las viejas
    assert all(len(n) <= A.NOTA_LARGO_MAX for n in notas) and "menos renta" not in "".join(notas)
    assert A.texto_para_el_escritor(ruta, tmp_path / "no.md").startswith("Notas del creador")
    with pytest.raises(A.ErrorAutomatico):
        A.guardar_nota("   ", ruta)


def test_las_notas_van_en_el_mensaje_del_escritor(tmp_path: Path):
    from fabrica.escritura import mensajes

    (tmp_path / "notas_del_creador.md").write_text("- menos renta, más poderes\n", encoding="utf-8")
    assert "menos renta, más poderes" in mensajes._notas_del_creador(tmp_path)


def test_resumen_semanal(con: sqlite3.Connection, tmp_path: Path):
    assert "Todavía no hay resultados" in A.resumen_semanal(con, AHORA)
    for i, pct in enumerate([90, 80, 70, 60, 50]):
        A.registrar_resultado(con, _video(con, f"video {i}"), pct, "2026-12-08", vistas=100 * i, cuando=AHORA)
    A.votar(con, _video(con, "malo", "pov"), False, ["aburrido", "voz"], cuando=AHORA, ruta_semana=None)
    cambio = A.registrar_cambio(
        con, "formato", "pov", "activo", "pausado", "el formato «pov» se pausa", AHORA
    )
    texto = A.escribir_resumen(con, tmp_path / "resumen_semana.md", AHORA)
    assert texto == (tmp_path / "resumen_semana.md").read_text(encoding="utf-8")
    assert "Resumen de la semana del 7/12/2026" in texto
    assert "Videos producidos: 6. Publicados con resultados: 5." in texto and "0 👍 y 1 👎" in texto
    mejores = texto.split("## Qué mejoró")[1].split("## Qué empeoró")[0]
    assert "video 0: 90%" in mejores and "video 3" not in mejores
    assert "video 4: 50%" in texto.split("## Qué empeoró")[1]
    assert "el formato «pov» se pausa (se puede deshacer" in texto
    A.deshacer(con, cambio, "prueba", AHORA)
    assert "DESHECHO: prueba" in A.resumen_semanal(con, AHORA)
    assert A.lunes_de(AHORA.date()).isoformat() == "2026-12-07"


def test_mi_voto_reemplaza_al_del_resultado(con: sqlite3.Connection):
    """Los resultados votan solo cuando yo no califico: si después doy 👎, el voto del resultado no cuenta."""
    video = _video(con)
    A.registrar_resultado(con, video, 82, "2026-12-08", cuando=AHORA)
    A.votar(con, video, False, ["aburrido"], cuando=AHORA, ruta_semana=None)
    votos = con.execute("SELECT origen, bueno FROM votos WHERE video_id=?", (video,)).fetchall()
    assert [(v["origen"], v["bueno"]) for v in votos] == [("usuario", 0)]
