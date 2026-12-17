"""La cola: reintentos, espera sin uso, guiones aprobados y carpeta «Listo». Sin Claude, voz ni Blender."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date
from pathlib import Path

import pytest

from fabrica.cola import lanzar, listo, tanda
from fabrica.datos import db

GUION = {
    "titulo": "Heavy Kid!",
    "formato": "en_este_pueblo",
    "tipo_final": "tomar_partido",
    "familia": "fisica",
    "resumen": "A kid is too heavy.",
    "comentario_fijado": "What would you lift? #huss",
    "escenarios": ["pueblo"],
    "frases": [{"quien": "gus", "texto": "Hi."}],
}


def _json(ruta: Path, datos: object) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(datos), encoding="utf-8")


class Programas:
    """Hace de pedir_ideas, un_guion y hacer_video."""

    def __init__(self, fallos_video: dict[str, int] | None = None, sin_uso: int = 0) -> None:
        self.fallos = dict(fallos_video or {})
        self.sin_uso = sin_uso
        self.llamadas: list[list[str]] = []
        self.revision_rota = False
        self.rechazados: set[str] = set()  # videos que la revisión de imagen rechaza

    def __call__(self, args: Sequence[str], tiempo: float, registro: Path) -> int:
        self.llamadas.append(list(args))
        programa = Path(args[0]).name
        if programa == "pedir_ideas.py":
            for p in json.loads(Path(args[1]).read_text(encoding="utf-8")):
                _json(Path(args[2]) / f"idea_{p['clave']}.json", {"titulo": p["clave"]})
            return 0
        if programa == "revisar_videos.py":
            return 0
        if programa == "revisar_guiones.py":
            carpeta = Path(args[1])
            if self.revision_rota:
                return 0  # termina sin anotar nada
            claves = [d.name for d in carpeta.iterdir() if (d / "guion.json").is_file()]
            previo = (
                json.loads((carpeta / "revision_guiones.json").read_text())
                if (carpeta / "revision_guiones.json").is_file()
                else {"guiones": {}}
            )
            previo["guiones"] |= {c: {"nota_gemini": 5, "decision": "pasa"} for c in claves}
            _json(carpeta / "revision_guiones.json", previo)
            return 0
        destino = Path(args[2])
        if programa == "un_guion.py":
            if self.sin_uso:
                self.sin_uso -= 1
                return 2
            _json(destino / "guion.json", GUION | {"titulo": destino.name})
            _json(destino / "plan_tomas.json", {"momentos": []})
            return 0
        if self.fallos.get(destino.name, 0):
            self.fallos[destino.name] -= 1
            return 1
        (destino / "final.mp4").write_bytes(b"video")
        if destino.name in self.rechazados:
            _json(destino / "variedad.json", {"pasa": False, "fallos": ["variedad", "cuadro_vacio"]})
        _json(destino / "voz" / "voz.json", {"ritmo_voz": {"silabas_s": 5.5}})
        return 0


def _armar(
    tmp_path: Path, videos: list[dict[str, object]], programas: Programas
) -> tuple[tanda.Tanda, list[float]]:
    carpeta = tmp_path / "runtime" / "tanda_1"
    _json(carpeta / "tanda.json", {"videos": videos})
    siestas: list[float] = []
    t = tanda.Tanda(
        carpeta, programas, siestas.append, raiz=tmp_path, salida=tmp_path / "salida", anotar=False
    )
    return t, siestas


@pytest.fixture(autouse=True)
def _sin_ffmpeg(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tanda, "buscar_ffmpeg", lambda: None)


def test_la_tanda_produce_todo_y_deja_los_textos(tmp_path: Path) -> None:
    _json(tmp_path / "ideas" / "a.json", {"familia": "fisica"})
    _json(tmp_path / "aprobado" / "guion.json", GUION)
    _json(tmp_path / "aprobado" / "plan_tomas.json", {"momentos": []})
    videos: list[dict[str, object]] = [
        {"clave": "heavy", "idea": "ideas/a.json", "de": "aprobado"},
        {"clave": "nuevo_1", "pedido": {"formato": "en_este_pueblo"}},
    ]
    programas = Programas()
    t, _ = _armar(tmp_path, videos, programas)
    assert t.correr() == 2
    hechos = [Path(a[0]).name for a in programas.llamadas]
    assert hechos.count("un_guion.py") == 1  # el aprobado no se vuelve a escribir
    assert hechos == ["pedir_ideas.py", "hacer_video.py", "un_guion.py", "hacer_video.py"]
    assert "--sin-reescribir" in programas.llamadas[1]  # su texto no se toca
    assert "--sin-reescribir" not in programas.llamadas[3]
    destino = Path(t.estado["heavy"]["salida"])
    assert destino.name.endswith("_01_heavy-kid")
    for nombre in ("video.mp4", "titulo.txt", "descripcion.txt", "etiquetas.txt", "comentario_fijado.txt",
                   "publicar.txt", "video_relacionado.txt", "hashtags.txt"):  # fmt: skip
        assert (destino / nombre).is_file()
    assert "sílabas" in t.estado["heavy"]["avisos"][0]
    assert "LISTO" in (t.carpeta / "registro.log").read_text(encoding="utf-8")
    assert "listo" in (t.carpeta / "resumen.md").read_text(encoding="utf-8")


def test_un_video_que_falla_se_reintenta_dos_veces_y_no_detiene_a_los_demas(tmp_path: Path) -> None:
    videos: list[dict[str, object]] = [{"clave": "nuevo_1", "pedido": {}}, {"clave": "nuevo_2", "pedido": {}}]
    t, siestas = _armar(tmp_path, videos, Programas(fallos_video={"nuevo_1": 9, "nuevo_2": 1}))
    assert t.correr() == 1
    assert t.estado["nuevo_1"]["estado"] == "error" and t.estado["nuevo_1"]["fallos_video"] == 3
    assert t.estado["nuevo_2"]["estado"] == "listo" and t.estado["nuevo_2"]["fallos_video"] == 1
    assert siestas.count(tanda.ESPERA_REINTENTO_S) == 3
    # al relanzarla no repite nada
    programas = Programas()
    otra = tanda.Tanda(t.carpeta, programas, siestas.append, raiz=tmp_path, anotar=False)
    assert otra.correr() == 1 and programas.llamadas == []


def test_sin_uso_de_claude_espera_y_no_cuenta_como_fallo(tmp_path: Path) -> None:
    t, siestas = _armar(tmp_path, [{"clave": "nuevo_1", "pedido": {}}], Programas(sin_uso=2))
    assert t.correr() == 1
    assert siestas == [tanda.ESPERA_USO_S] * 2 and t.estado["nuevo_1"]["fallos_guion"] == 0


def test_solo_una_tanda_a_la_vez(tmp_path: Path) -> None:
    candado = tmp_path / "cola.lock"
    assert not tanda.esta_corriendo(candado)
    with tanda.unica(candado):
        assert tanda.esta_corriendo(candado)


def test_el_nombre_de_la_carpeta_no_trae_rutas() -> None:
    assert listo.nombre_seguro("..\\..\\Say: «Ñame»?") == "say-name"
    assert listo.nombre_seguro("¿?") == "video"
    assert "2026-12-09" in listo.publicar_txt(date(2026, 12, 9), "18:00")


def test_listo_en_la_base_no_se_duplica(tmp_path: Path) -> None:
    con = db.conectar(tmp_path / "d.db")
    assert listo.anotar_listo(con, GUION) == listo.anotar_listo(con, GUION)
    assert len(db.listar_videos(con)) == 1


def test_crear_tandas_y_la_orden_para_windows(tmp_path: Path) -> None:
    videos = lanzar.pedidos_nuevos(8, ["vera", "gus"])
    assert len({v["clave"] for v in videos}) == 8
    assert [v["pedido"]["narra"] for v in videos[:3]] == ["vera", "gus", "vera"]
    uno, dos = lanzar.crear(videos, tmp_path), lanzar.crear(videos, tmp_path)
    assert (uno.name, dos.name) == ("tanda_1", "tanda_2")
    assert '"t2_nuevo_1"' in (dos / "tanda.json").read_text(encoding="utf-8")
    comando = lanzar.comando_tarea(tmp_path)
    assert comando[0] == "powershell" and lanzar.TAREA in comando[-1] and "pythonw.exe" in comando[-1]
    assert "--boton" in comando[-1] and "ya estaba corriendo" in comando[-1]


def test_corre_un_programa_y_corta_el_que_no_termina(tmp_path: Path) -> None:
    assert tanda.correr_python(["-c", "print('ok')"], 60, tmp_path / "r.log") == 0
    assert tanda.correr_python(["-c", "import time; time.sleep(30)"], 1, tmp_path / "r.log") == 124
    assert "ok" in (tmp_path / "r.log").read_text(encoding="utf-8")


def test_sin_idea_ni_pedido_no_se_queda_dando_vueltas(tmp_path: Path) -> None:
    t, _ = _armar(tmp_path, [{"clave": "perdido", "idea": "no/existe.json"}], Programas())
    assert t.correr() == 0 and t.estado["perdido"]["estado"] == "error"


def test_un_error_inesperado_no_tumba_la_tanda(tmp_path: Path) -> None:
    class Roto(Programas):
        def __call__(self, args: Sequence[str], tiempo: float, registro: Path) -> int:
            if Path(args[0]).name == "hacer_video.py" and Path(args[2]).name == "nuevo_1":
                raise PermissionError("archivo ocupado")
            return super().__call__(args, tiempo, registro)

    videos: list[dict[str, object]] = [{"clave": "nuevo_1", "pedido": {}}, {"clave": "nuevo_2", "pedido": {}}]
    t, _ = _armar(tmp_path, videos, Roto())
    assert t.correr() == 1
    assert t.estado["nuevo_1"]["estado"] == "error" and t.estado["nuevo_2"]["estado"] == "listo"


def test_el_ultimo_intento_no_vuelve_a_pedir_reescritura(tmp_path: Path) -> None:
    programas = Programas(fallos_video={"nuevo_1": 2})
    t, _ = _armar(tmp_path, [{"clave": "nuevo_1", "pedido": {}}], programas)
    assert t.correr() == 1
    videos = [a for a in programas.llamadas if Path(a[0]).name == "hacer_video.py"]
    assert ["--sin-reescribir" in a for a in videos] == [False, False, True]


def test_la_cola_se_levanta_si_se_cae(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    carpeta = tmp_path / "tanda"
    _json(carpeta / "tanda.json", {"videos": []})
    caidas = [OSError("disco")]

    def correr(self: tanda.Tanda) -> int:
        if caidas:
            raise caidas.pop()
        return 0

    monkeypatch.setattr(tanda.Tanda, "correr", correr)
    siestas: list[float] = []
    assert tanda.levantar(carpeta, siestas.append) == 0 and siestas == [tanda.ESPERA_REINTENTO_S]


def _con_revision(tmp_path: Path, programas: Programas) -> tanda.Tanda:
    carpeta = tmp_path / "runtime" / "tanda_1"
    videos = [{"clave": f"n{i}", "pedido": {"formato": "en_este_pueblo"}} for i in (1, 2, 3)]
    _json(carpeta / "tanda.json", {"videos": videos})
    return tanda.Tanda(carpeta, programas, lambda _s: None, raiz=tmp_path, salida=tmp_path / "salida",
                       anotar=False, revision=True)  # fmt: skip


def test_con_revision_primero_todos_los_guiones_y_una_sola_pasada(tmp_path: Path) -> None:
    programas = Programas()
    t = _con_revision(tmp_path, programas)
    assert t.correr() == 3
    hechos = [Path(a[0]).name for a in programas.llamadas]
    assert hechos == ["pedir_ideas.py", *["un_guion.py"] * 3, "revisar_guiones.py", *["hacer_video.py"] * 3]
    assert tanda.nota_gemini(t.carpeta / "n1") == 5
    _json(t.carpeta / "n1" / "v1.json", {"pasa": True, "promedio": 4.2})
    assert tanda.nota_para_publicar(t.carpeta / "n1") == 4.47  # (2 × 4,2 + 5) / 3
    assert tanda.nota_para_publicar(t.carpeta / "n2") == 0.0
    assert tanda.nota_gemini(tmp_path / "no" / "esta") is None


def test_si_la_revision_no_anota_la_tanda_sigue(tmp_path: Path) -> None:
    programas = Programas()
    programas.revision_rota = True
    t = _con_revision(tmp_path, programas)
    assert t.correr() == 3
    hechos = [Path(a[0]).name for a in programas.llamadas]
    assert hechos.count("revisar_guiones.py") == 2 and hechos.count("hacer_video.py") == 3
    assert "no terminó" in (t.carpeta / "registro.log").read_text(encoding="utf-8")


def test_un_video_que_la_revision_rechaza_se_descarta_solo(tmp_path: Path) -> None:
    videos: list[dict[str, object]] = [
        {"clave": "nuevo_1", "pedido": {"formato": "en_este_pueblo"}},
        {"clave": "nuevo_2", "pedido": {"formato": "en_este_pueblo"}},
    ]
    programas = Programas()
    programas.rechazados = {"nuevo_1"}
    t, siestas = _armar(tmp_path, videos, programas)
    assert t.correr() == 1
    e = t.estado["nuevo_1"]
    assert e["estado"] == "error" and e["descartado"] and "revisión de imagen" in e["errores"][-1]
    assert "salida" not in e and e["fallos_video"] == 0 and siestas == []  # ni se reintenta ni se espera
    assert (t.carpeta / "nuevo_1" / "final.mp4").is_file()  # nada se borra
    assert not any("nuevo-1" in c.name for c in (tmp_path / "salida").iterdir())
    assert "DESCARTADO solo" in (t.carpeta / "registro.log").read_text(encoding="utf-8")
    assert t.estado["nuevo_2"]["estado"] == "listo"
    assert tanda.rechazo_de_la_revision(t.carpeta / "nuevo_2") == ""


def test_las_pruebas_de_mundos_se_dibujan_a_media_resolucion(tmp_path: Path) -> None:
    carpeta = lanzar.crear(
        [{"clave": "comida_1", "pedido": {"formato": "en_este_pueblo"}}], tmp_path, porcentaje=50
    )
    assert json.loads((carpeta / "tanda.json").read_text(encoding="utf-8"))["porcentaje"] == 50
    normal = lanzar.crear([{"clave": "nuevo_1", "pedido": {}}], tmp_path)
    assert "porcentaje" not in json.loads((normal / "tanda.json").read_text(encoding="utf-8"))
    programas = Programas()
    t = tanda.Tanda(
        carpeta, programas, lambda _: None, raiz=tmp_path, salida=tmp_path / "salida", anotar=False
    )
    assert t.correr() == 0 and t.estado["t1_comida_1"]["estado"] == tanda.PRUEBA  # no va a `salida`
    video = next(a for a in programas.llamadas if Path(a[0]).name == "hacer_video.py")
    assert video[video.index("--porcentaje") + 1] == "50"
    t2 = tanda.Tanda(
        normal, Programas(), lambda _: None, raiz=tmp_path, salida=tmp_path / "salida", anotar=False
    )
    assert t2.porcentaje == 100


def test_la_prueba_que_pasa_queda_como_short_a_medias_y_hacer_todo_la_termina(tmp_path: Path) -> None:
    from fabrica.cola import dia

    videos: list[dict[str, object]] = [
        {"clave": "comida_1", "pedido": {"formato": "en_este_pueblo"}},
        {"clave": "comida_2", "pedido": {"formato": "en_este_pueblo"}},
    ]
    prueba = lanzar.crear(videos, tmp_path, porcentaje=50)
    programas = Programas()
    programas.rechazados = {"t1_comida_2"}  # a este lo rechaza la revisión de imagen
    t = tanda.Tanda(
        prueba, programas, lambda _: None, raiz=tmp_path, salida=tmp_path / "salida", anotar=False
    )
    assert t.correr() == 0  # ninguno va a `salida`: están a media resolución
    assert t.estado["t1_comida_1"]["estado"] == tanda.PRUEBA and t.estado["t1_comida_2"]["estado"] == "error"
    assert not (tmp_path / "salida").exists() and not t.abiertos()
    assert "quedan como Shorts a medias" in (prueba / "registro.log").read_text(encoding="utf-8")
    # para «Hacer todo» el que pasó es un Short a medias (cuenta dentro de los pedidos); el rechazado no
    a_medias = dia.pendientes(tmp_path)
    assert [v["clave"] for _, v in a_medias] == ["t1_comida_1"] and dia.reparto(3, tmp_path).pendientes == 1
    nueva = lanzar.crear([], tmp_path, boton=True)
    dia._mover(a_medias, nueva)
    otros = Programas()
    t2 = tanda.Tanda(nueva, otros, lambda _: None, raiz=tmp_path, salida=tmp_path / "salida", anotar=False)
    assert [v["clave"] for v in t2.abiertos()] == ["t1_comida_1"]  # en la tanda del botón sigue abierto
    assert t2.correr() == 1
    hechos = [Path(a[0]).name for a in otros.llamadas]
    # mismo guion y misma idea: nada se vuelve a escribir; al final, la revisión de videos con Gemini (paso 4b)
    assert hechos == ["hacer_video.py", "revisar_videos.py"]
    assert "--porcentaje" not in otros.llamadas[0]  # ahora a tamaño completo
    assert t2.estado["t1_comida_1"]["estado"] == "listo" and list((tmp_path / "salida").iterdir())
    assert not dia.pendientes(tmp_path)


def test_sin_uso_y_con_el_banco_encendido_la_tanda_produce_un_guion_de_reserva(tmp_path: Path) -> None:
    from fabrica.escritura import banco

    origen = tmp_path / "escritos" / "b01"
    _json(origen / "guion.json", GUION | {"titulo": "In this town, hats are money"})
    _json(origen / "plan_tomas.json", {"momentos": []})
    banco.agregar_guion(tmp_path, "b01", origen, {"forma": "duelo"})
    videos: list[dict[str, object]] = [{"clave": "nuevo_1", "pedido": {}}, {"clave": "nuevo_2", "pedido": {}}]
    programas = Programas(sin_uso=3)
    t, siestas = _armar(tmp_path, videos, programas)
    t.del_banco = lambda raiz, usado_en, ya: banco.tomar_guion(
        raiz, list(ya), ("en_este_pueblo",), [], "0.6", usado_en
    )
    assert t.correr() == 2
    # el primero salió del banco sin esperar ni gastar llamadas; el segundo esperó a que volviera el uso
    guardado = json.loads((t.carpeta / "tanda.json").read_text(encoding="utf-8"))["videos"]
    assert (
        guardado[0]["de"] == "banco/guiones/b01" and guardado[0]["banco"] == "b01" and "de" not in guardado[1]
    )
    assert banco.guiones(tmp_path)[0]["usado_en"] == "tanda_1/nuevo_1"
    # la idea del video es ahora la del guion del banco; la carpeta del banco queda intacta
    assert json.loads((t.carpeta / "idea_nuevo_1.json").read_text(encoding="utf-8")) == {"forma": "duelo"}
    intacto = sorted(f.name for f in (tmp_path / "banco" / "guiones" / "b01").iterdir())
    assert intacto == ["guion.json", "idea.json", "plan_tomas.json"]
    video_1 = [x for x in programas.llamadas if Path(x[0]).name == "hacer_video.py" and "nuevo_1" in x[2]]
    assert video_1 and "--sin-reescribir" in video_1[0]
    assert any(
        "banco de reserva" in linea for linea in (t.carpeta / "registro.log").read_text("utf-8").splitlines()
    )
    assert siestas.count(tanda.ESPERA_USO_S) >= 1


def test_dos_guiones_del_banco_en_la_misma_tanda_no_repiten_forma(tmp_path: Path) -> None:
    from fabrica.escritura import banco

    for clave, titulo, forma in (
        ("b01", "In this town, hats are money", "duelo"),
        ("b02", "The bridge that got shy", "duelo"),
        ("b03", "Nobody here can whisper", "misterio"),
    ):
        origen = tmp_path / "escritos" / clave
        _json(origen / "guion.json", GUION | {"titulo": titulo})
        _json(origen / "plan_tomas.json", {"momentos": []})
        banco.agregar_guion(tmp_path, clave, origen, {"forma": forma})
    videos: list[dict[str, object]] = [{"clave": f"nuevo_{n}", "pedido": {}} for n in (1, 2, 3)]
    t, _siestas = _armar(tmp_path, videos, Programas(sin_uso=50))
    _json(t.carpeta / "idea_nuevo_1.json", {"titulo": "An idea nobody wrote yet"})
    vistos: list[list[str]] = []

    def del_banco(raiz: Path, usado_en: str, ya: list[dict[str, object]]) -> dict[str, object] | None:
        vistos.append([str(y["forma"]) for y in ya])
        return banco.tomar_guion(raiz, list(ya), ("en_este_pueblo",), [], "0.6", usado_en)  # type: ignore[arg-type]

    t.del_banco = del_banco
    assert t.usar_banco()
    guardado = json.loads((t.carpeta / "tanda.json").read_text(encoding="utf-8"))["videos"]
    # el segundo «duelo» no cabe justo después del primero: entra el de misterio; el tercer video se queda sin guion
    assert [v.get("banco") for v in guardado] == ["b01", "b03", None]
    assert (t.carpeta / "sin_usar_idea_nuevo_1.json").is_file()  # la idea que ya tenía se aparta, no se borra
    assert vistos == [[], ["duelo"], ["duelo", "misterio"]]
    assert (
        guardado[1]["ficha_banco"]["video"] == "nuevo_2" and guardado[1]["ficha_banco"]["forma"] == "misterio"
    )
    libres = [g["clave"] for g in banco.guiones(tmp_path) if not g["usado_en"]]
    assert libres == ["b02"]


def test_con_el_banco_apagado_la_tanda_espera_como_siempre(tmp_path: Path) -> None:
    t, siestas = _armar(tmp_path, [{"clave": "nuevo_1", "pedido": {}}], Programas(sin_uso=1))
    assert t.del_banco is None and not t.usar_banco()
    assert t.correr() == 1 and siestas == [tanda.ESPERA_USO_S]
