"""Seguimiento de publicación: estados, `subido.txt` y carpetas que se mueven (nunca se borran)."""

from datetime import date, datetime
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from fabrica.aprendizaje import automatico
from fabrica.cola import listo, publicacion
from fabrica.config import BOGOTA
from fabrica.datos import db

APP = str(Path(__file__).resolve().parents[1] / "src" / "fabrica" / "panel" / "app.py")
AHORA = datetime(2026, 12, 8, 12, 0, tzinfo=BOGOTA)
URL = "https://youtube.com/shorts/abc123"


def _video(tmp_path: Path, con, titulo: str, carpeta: str) -> tuple[int, Path]:
    destino = tmp_path / "salida" / carpeta
    destino.mkdir(parents=True)
    (destino / "titulo.txt").write_text(titulo + "\n", encoding="utf-8")
    (destino / "video.mp4").write_bytes(b"v")
    return listo.anotar_listo(con, {"titulo": titulo}, carpeta), destino


def _estado(con, video: int) -> str:
    return con.execute("SELECT estado FROM videos WHERE id=?", (video,)).fetchone()["estado"]


@pytest.mark.parametrize(
    "texto",
    ["2026-12-09 18:00", "2026-12-09T18:00", "9/12/2026 18:00", "9/12/2026 6:00 p. m.", "09-12-2026 a las 6:00 pm"],
)  # fmt: skip
def test_fechas_como_las_escribe_una_persona(texto: str) -> None:
    assert publicacion.leer_fecha(texto) == datetime(2026, 12, 9, 18, 0, tzinfo=BOGOTA)


def test_subido_mal_escrito_se_avisa_y_no_se_mueve(tmp_path: Path) -> None:
    con = db.conectar(tmp_path / "x.db")
    video, carpeta = _video(tmp_path, con, "Uno", "2026-12-08_01_uno")
    for contenido in (
        "url=https://malo.example/x\nprogramado=2026-12-09 18:00",
        f"url={URL}",
        f"url={URL}\nprogramado=mañana",
    ):
        (carpeta / "subido.txt").write_text(contenido, encoding="utf-8")
        avisos = publicacion.sincronizar(con, tmp_path / "salida", AHORA)
        assert len(avisos) == 1 and carpeta.is_dir() and _estado(con, video) == "Listo"


def test_programado_luego_publicado_con_su_enlace(tmp_path: Path) -> None:
    con = db.conectar(tmp_path / "x.db")
    salida = tmp_path / "salida"
    video, carpeta = _video(tmp_path, con, "Uno", "2026-12-08_01_uno")
    texto = f"url={URL}\r\nprogramado=2026-12-09 18:00\r\n"
    (carpeta / "subido.txt").write_text(texto, encoding="utf-16")  # «Unicode» del Bloc de notas
    assert publicacion.sincronizar(con, salida, AHORA) == []
    nueva = salida / "publicados" / carpeta.name
    assert (nueva / "video.mp4").is_file() and not carpeta.exists()
    fila = con.execute("SELECT estado, link, programado FROM videos WHERE id=?", (video,)).fetchone()
    assert (fila["estado"], fila["link"]) == ("Programado", URL)
    assert fila["programado"].startswith("2026-12-09T18:00")
    publicacion.sincronizar(con, salida, AHORA.replace(day=10))
    assert _estado(con, video) == "Publicado"
    assert publicacion.resumen(con)["Publicado"] == 1
    # un 👎 a algo ya publicado se guarda para aprender, pero no lo mueve ni le cambia el estado
    automatico.votar(con, video, False, ruta_semana=None)
    publicacion.sincronizar(con, salida, AHORA.replace(day=10))
    assert _estado(con, video) == "Publicado" and nueva.is_dir()
    assert listo.siguiente_fecha(salida, date(2026, 12, 8)) == date(2026, 12, 10)  # ese día ya está usado


def test_malo_a_descartados_y_bueno_lo_trae_de_vuelta(tmp_path: Path) -> None:
    con = db.conectar(tmp_path / "x.db")
    salida = tmp_path / "salida"
    video, carpeta = _video(tmp_path, con, "Uno", "2026-12-08_01_uno")
    automatico.votar(con, video, False, ruta_semana=None)
    publicacion.sincronizar(con, salida, AHORA)
    descartada = salida / "descartados" / carpeta.name
    assert (descartada / "video.mp4").is_file() and _estado(con, video) == "Rechazado"
    automatico.votar(con, video, True, ruta_semana=None)
    publicacion.sincronizar(con, salida, AHORA)
    assert (carpeta / "video.mp4").is_file() and _estado(con, video) == "Aprobado"
    assert automatico.tanda_terminada(con, [video])


def test_los_videos_de_antes_encuentran_su_carpeta_y_no_se_pisa_nada(tmp_path: Path) -> None:
    con = db.conectar(tmp_path / "x.db")
    salida = tmp_path / "salida"
    video, carpeta = _video(tmp_path, con, "Uno", "2026-12-08_01_uno")
    con.execute("UPDATE videos SET carpeta=NULL")
    (salida / "descartados" / carpeta.name).mkdir(parents=True)  # ya hay una con ese nombre
    automatico.votar(con, video, False, ruta_semana=None)
    assert publicacion.sincronizar(con, salida, AHORA) == []
    assert (salida / "descartados" / f"{carpeta.name}_2" / "video.mp4").is_file()
    guardada = con.execute("SELECT carpeta FROM videos").fetchone()["carpeta"]
    assert guardada == f"{carpeta.name}_2"
    assert publicacion.ubicar(salida, "..") is None


def test_si_la_carpeta_esta_abierta_se_queda_entera(tmp_path: Path, monkeypatch) -> None:
    con = db.conectar(tmp_path / "x.db")
    video, carpeta = _video(tmp_path, con, "Uno", "2026-12-08_01_uno")
    automatico.votar(con, video, False, ruta_semana=None)

    def ocupada(self, destino):
        raise PermissionError("en uso")

    monkeypatch.setattr(Path, "rename", ocupada)
    avisos = publicacion.sincronizar(con, tmp_path / "salida", AHORA)
    assert "No pude mover" in avisos[0] and (carpeta / "video.mp4").is_file()


def test_panel_filtra_por_estado_y_resume(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("FABRICA_DB", str(tmp_path / "real.db"))
    monkeypatch.setenv("FABRICA_RAIZ", str(tmp_path))
    monkeypatch.delenv("FABRICA_DEMO", raising=False)
    monkeypatch.setattr(automatico, "RUTA_VOTOS_SEMANA", tmp_path / "votos.md")
    monkeypatch.setattr(automatico, "RUTA_NOTAS", tmp_path / "notas.md")
    con = db.conectar(tmp_path / "real.db")
    uno, _ = _video(tmp_path, con, "Uno", "2026-12-08_01_uno")
    dos, carpeta = _video(tmp_path, con, "Dos", "2026-12-08_02_dos")
    con.commit()
    (carpeta / "subido.txt").write_text(f"url={URL}\nprogramado=2020-01-01 10:00", encoding="utf-8")
    at = AppTest.from_file(APP, default_timeout=30).run()
    valores = {m.label: m.value for m in at.metric}
    assert valores["Publicados"] == "1" and valores["Aprobados sin subir"] == "0"
    at.sidebar.radio[0].set_value("Videos listos").run()
    at.button(key=f"bueno_{uno}").click().run()
    assert not at.exception and _estado(con, uno) == "Aprobado"
    at.segmented_control(key="filtro_estado").set_value("Publicado").run()
    assert [b.key for b in at.button if str(b.key).startswith("bueno_")] == [f"bueno_{dos}"]
    con.close()


def test_un_video_rehecho_no_reutiliza_la_carpeta_de_uno_descartado(tmp_path: Path) -> None:
    trabajo, salida = tmp_path / "trabajo", tmp_path / "salida"
    trabajo.mkdir()
    (trabajo / "final.mp4").write_bytes(b"v")
    (trabajo / "guion.json").write_text('{"titulo": "Uno"}', encoding="utf-8")
    primero = listo.empacar(trabajo, salida, 1, None, hoy=date(2026, 12, 8))
    publicacion.mover(primero, salida / "descartados")
    segundo = listo.empacar(trabajo, salida, 1, None, hoy=date(2026, 12, 8))
    assert segundo.name == primero.name + "_2"
