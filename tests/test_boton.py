"""«Hacer todo»: solo el botón pone a producir; cantidad con los videos a medias, pausa, límite del plan, apagado,
medidor de uso, tareas semanales y el panel. Nada de aquí llama a Claude, a Windows ni apaga nada."""

import contextlib
import importlib.util
import json
import os
import subprocess
from datetime import timedelta
from fractions import Fraction
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from fabrica import calculos, salud
from fabrica.cola import apagado, control, dia, lanzar, orden, tanda, uso
from fabrica.config import SIN_TOPE, ahora, cargar_config, limite_diario
from fabrica.datos import db

RAIZ = Path(__file__).resolve().parents[1]
APP = str(RAIZ / "src" / "fabrica" / "panel" / "app.py")


def _json(ruta: Path, datos: object) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(datos), encoding="utf-8")


def _leer(ruta: Path) -> dict:
    return json.loads(ruta.read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _sin_tocar_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tanda, "no_dormir", lambda _: None)
    monkeypatch.setattr(tanda, "buscar_ffmpeg", lambda: None)


def _a_medias(raiz: Path) -> None:
    """Dos tandas viejas con 3 videos a medias (uno ya con guion), uno listo y uno en error."""
    uno = raiz / "runtime" / "tanda_1"
    videos = [{"clave": f"t1_{c}", "pedido": {}} for c in ("listo", "mal", "escrito", "idea")]
    _json(uno / "tanda.json", {"boton": False, "videos": videos})
    _json(
        uno / "estado.json",
        {
            "t1_listo": {"estado": "listo", "segundos": 600.0},
            "t1_mal": {"estado": "error"},
            "t1_escrito": {"estado": "pendiente", "fallos_video": 1},
        },
    )
    _json(uno / "t1_escrito" / "guion.json", {})
    _json(uno / "t1_escrito" / "plan_tomas.json", {})
    _json(uno / "idea_t1_idea.json", {"titulo": "una idea"})
    _json(
        raiz / "runtime" / "tanda_2" / "tanda.json",
        {"boton": True, "videos": [{"clave": "t2_a", "pedido": {}}]},
    )


# -------- cuántos: los que quedaron a medias cuentan dentro


def test_los_videos_a_medias_cuentan_dentro_de_la_cantidad(tmp_path: Path) -> None:
    _a_medias(tmp_path)
    assert [v["clave"] for _, v in dia.pendientes(tmp_path)] == ["t1_escrito", "t1_idea", "t2_a"]
    r = dia.reparto(8, tmp_path)
    assert (r.pendientes, r.nuevos, r.quedan, r.sin_guion) == (3, 5, 0, 7)
    assert r.segundos == 8 * 600.0
    assert (dia.reparto(2, tmp_path).quedan, dia.reparto(2, tmp_path).nuevos) == (1, 0)

    con = db.conectar(tmp_path / "a.db")
    carpeta = dia.armar(con, 5, tmp_path)
    videos = _leer(carpeta / "tanda.json")["videos"]
    assert [v["clave"] for v in videos] == ["t1_escrito", "t1_idea", "t2_a", "t3_dia_1", "t3_dia_2"]
    assert (carpeta / "t1_escrito" / "guion.json").is_file() and (carpeta / "idea_t1_idea.json").is_file()
    assert _leer(carpeta / "estado.json")["t1_escrito"]["fallos_video"] == 1
    # lo viejo conserva lo suyo y ya no tiene pendientes
    assert [v["clave"] for v in _leer(tmp_path / "runtime/tanda_1/tanda.json")["videos"]] == [
        "t1_listo",
        "t1_mal",
    ]
    assert len(dia.pendientes(tmp_path)) == 5
    for malo in (0, dia.CUANTOS_MAX + 1):
        with pytest.raises(ValueError):
            dia.armar(con, malo, tmp_path)
    con.close()


def test_sin_videos_propios_calcula_45_minutos(tmp_path: Path) -> None:
    assert dia.segundos_por_video(tmp_path) == dia.SEGUNDOS_POR_VIDEO


def test_las_ideas_se_piden_de_10_en_10(tmp_path: Path) -> None:
    carpeta = lanzar.crear([{"clave": f"n{i}", "pedido": {}} for i in range(12)], tmp_path, boton=True)
    tandas_de_ideas: list[int] = []

    def correr(args, *_):
        tandas_de_ideas.append(len(_leer(Path(args[1]))))
        return tanda.SIN_USO if len(tandas_de_ideas) == 3 else 0

    t = tanda.Tanda(carpeta, correr, lambda _: None, raiz=tmp_path, anotar=False)
    for v in t.videos[:8]:
        _json(t.ruta_idea(v), {})
    t.pedir_ideas()
    assert tandas_de_ideas == [4]
    for v in t.videos:
        t.ruta_idea(v).unlink(missing_ok=True)
    tandas_de_ideas.clear()
    t.fallo = lambda *a: None  # type: ignore[method-assign]
    t.pedir_ideas()
    assert tandas_de_ideas == [10, 2]


# -------- solo el botón


def _falso_apagado(apagar: bool, avisos: list[str]):
    def al_terminar(cancelar_si, log) -> bool:
        assert not cancelar_si()
        log("aviso")
        avisos.append("aviso")
        return apagar

    return al_terminar


def test_sin_orden_la_tarea_sale_enseguida(tmp_path: Path) -> None:
    _a_medias(tmp_path)  # videos a medias, pero nadie pulsó el botón
    apagadas: list[str] = []
    corridas = dia.correr_orden(
        tmp_path, levantar=lambda _: pytest.fail("no debía producir"),
        al_terminar=lambda *_: pytest.fail("no debía apagar"), desactivar=lambda: apagadas.append("tarea"),
    )  # fmt: skip
    assert corridas == 0 and apagadas == ["tarea"]
    (tmp_path / "runtime" / "ordenes.json").write_text("roto", encoding="utf-8")
    assert orden.activa(tmp_path) is None


@pytest.mark.parametrize("apagar", [False, True])
def test_la_orden_se_corre_sin_tope_diario_y_una_sola_vez(tmp_path: Path, apagar: bool) -> None:
    carpeta = lanzar.crear([{"clave": "a", "pedido": {}}], tmp_path, boton=True)
    orden.crear(carpeta.name, 1, apagar, 10.0, "Pro", tmp_path)
    cfg = cargar_config()
    cfg["llamadas"].pop(
        "sin_tope_cierre", None
    )  # interruptor temporal del cierre: aquí se prueba el del botón
    topes: list[int] = []
    avisos: list[str] = []

    def levantar(c: Path) -> int:
        topes.append(limite_diario(cfg))
        _json(c / "estado.json", {"t1_a": {"estado": "listo"}})
        return 0

    tarea: list[str] = []
    argumentos = {
        "levantar": levantar,
        "al_terminar": _falso_apagado(True, avisos),
        "desactivar": lambda: tarea.append("off"),
    }
    assert dia.correr_orden(tmp_path, **argumentos) == 1
    assert topes[0] > 10_000 and limite_diario(cfg) < 10_000 and SIN_TOPE not in os.environ
    assert avisos == (["aviso"] if apagar else []) and tarea == ["off"]
    hecha = orden.todas(tmp_path)[-1]
    assert hecha["terminada"] and hecha["listos"] == 1 and not hecha["fallo"]
    assert (
        dia.correr_orden(tmp_path, **argumentos) == 0
    )  # al reiniciar el PC no se repite ni se vuelve a apagar
    assert len(avisos) == (1 if apagar else 0)


def test_si_la_tanda_no_puede_seguir_se_cierra_y_apaga(tmp_path: Path) -> None:
    carpeta = lanzar.crear([{"clave": "a", "pedido": {}}], tmp_path, boton=True)
    orden.crear(carpeta.name, 1, False, None, "Pro", tmp_path)
    avisos: list[str] = []

    def levantar(_: Path) -> int:
        orden.poner_apagar(True, tmp_path)  # marcado a mitad de la tanda
        raise OSError("disco")

    dia.correr_orden(
        tmp_path, levantar=levantar, al_terminar=_falso_apagado(False, avisos), desactivar=lambda: None
    )
    assert "disco" in orden.todas(tmp_path)[-1]["fallo"] and avisos == ["aviso"]
    assert orden.activa(tmp_path) is None and len(dia.pendientes(tmp_path)) == 1


def test_espera_su_turno_si_otra_cola_tiene_el_candado(tmp_path: Path) -> None:
    carpeta = lanzar.crear([{"clave": "a", "pedido": {}}], tmp_path, boton=True)
    orden.crear(carpeta.name, 1, False, None, "Pro", tmp_path)
    otra = tanda.unica(tmp_path / "runtime" / "cola.lock")
    otra.__enter__()
    esperas: list[float] = []

    def dormir(s: float) -> None:
        esperas.append(s)
        otra.__exit__(None, None, None)

    assert dia.correr_orden(tmp_path, dormir, lambda _: 0, desactivar=lambda: None) == 1
    assert esperas == [dia.ESPERA_TURNO_S]


def test_solo_el_boton_arranca_la_cola(capsys: pytest.CaptureFixture[str]) -> None:
    assert tanda.main(["runtime/tanda_1"]) == 1  # la tarea vieja por carpeta ya no produce nada
    assert "Hacer todo" in capsys.readouterr().out


# -------- límite del plan y pausa


def test_con_el_limite_del_plan_espera_lo_que_haga_falta(tmp_path: Path, monkeypatch) -> None:
    carpeta = lanzar.crear([{"clave": "a", "pedido": {}}], tmp_path, boton=True)
    _json(carpeta / "idea_t1_a.json", {})
    sin_uso = [tanda.ESPERAS_USO_MAX + 5]
    vistos: set[str] = set()

    def correr(args, *_):
        if Path(args[0]).name == "un_guion.py":
            if sin_uso[0]:
                sin_uso[0] -= 1
                return tanda.SIN_USO
            _json(Path(args[2]) / "guion.json", {})
            _json(Path(args[2]) / "plan_tomas.json", {})
            return 0
        if Path(args[0]).name == "revisar_videos.py":
            return 0  # al final de la tanda del botón, Gemini mira los videos terminados
        (Path(args[2]) / "final.mp4").write_bytes(b"v")
        return 0

    monkeypatch.setattr(
        tanda.Tanda, "terminar", lambda self, v: self.estado[v["clave"]].update(estado="listo")
    )
    t = tanda.Tanda(
        carpeta, correr, lambda _: vistos.add(control.leer_espera(tmp_path)), raiz=tmp_path, anotar=False,
        permiso=lambda: "",
    )  # fmt: skip
    assert t.correr() == 1 and control.USO in vistos
    assert control.leer_espera(tmp_path) == ""


def test_pausar_y_reanudar(tmp_path: Path) -> None:
    assert control.permiso(tmp_path) == ""  # sin horario: se trabaja enseguida, de día o de noche
    control.pausar(tmp_path)
    assert control.permiso(tmp_path) == control.PAUSA
    control.reanudar(tmp_path)
    assert control.permiso(tmp_path) == ""
    (tmp_path / "runtime" / "control.json").write_text("roto", encoding="utf-8")
    assert control.permiso(tmp_path) == control.PAUSA


class Reloj:
    def __init__(self) -> None:
        self.motivo = ""
        self.hechos: list[str] = []
        self.pausas = 4  # más veces que los reintentos: nunca debe quedar en «error»

    def correr(self, args, tiempo, registro: Path) -> int:
        assert "--con-pausa" in args
        self.hechos.append(Path(args[2]).name)
        if self.pausas:
            self.pausas -= 1
            self.motivo = control.PAUSA
            return tanda.PAUSADO
        (Path(args[2]) / "final.mp4").write_bytes(b"v")
        return 0

    def dormir(self, segundos: float) -> None:
        self.motivo = ""


def test_la_pausa_no_cuenta_como_fallo_y_se_sigue_con_el_mismo_video(tmp_path, monkeypatch) -> None:
    carpeta = tmp_path / "runtime" / "tanda_1"
    videos = [{"clave": "a", "pedido": {}}, {"clave": "b", "pedido": {}}]
    _json(carpeta / "tanda.json", {"videos": videos})
    for v in videos:
        _json(carpeta / f"idea_{v['clave']}.json", {})
        _json(carpeta / v["clave"] / "guion.json", {})
        _json(carpeta / v["clave"] / "plan_tomas.json", {})
    monkeypatch.setattr(
        tanda.Tanda, "terminar", lambda self, v: self.estado[v["clave"]].update(estado="listo")
    )
    reloj = Reloj()
    t = tanda.Tanda(
        carpeta, reloj.correr, reloj.dormir, raiz=tmp_path, anotar=False, permiso=lambda: reloj.motivo
    )
    assert t.correr() == 2
    assert reloj.hechos[:5] == ["a"] * 5
    assert t.estado["a"]["fallos_video"] == 0 and not t.estado["a"]["errores"]
    assert "Sigo donde iba" in (carpeta / "registro.log").read_text(encoding="utf-8")


def test_hacer_video_para_entre_pasos_y_sigue_donde_iba(tmp_path: Path, monkeypatch) -> None:
    spec = importlib.util.spec_from_file_location("hacer_video", RAIZ / "scripts/produccion/hacer_video.py")
    assert spec and spec.loader
    hacer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hacer)
    corridos: list[str] = []
    pausa = {"tras": "tomas"}

    def correr(args, **_):
        corridos.append(args[2] if args[1] == "-m" else args[1])
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(hacer.subprocess, "run", correr)
    monkeypatch.setattr(hacer.ram, "tarea_pesada", lambda *_, **__: contextlib.nullcontext(8.0))
    conectar = db.conectar
    monkeypatch.setattr(hacer.db, "conectar", lambda: conectar(tmp_path / "x.db"))
    monkeypatch.setattr(
        hacer.control,
        "leer_control",
        lambda: control.Control(pausa=any(pausa["tras"] in c for c in corridos)),
    )
    carpeta = tmp_path / "video"
    args = [str(tmp_path / "idea.json"), str(carpeta), "--desde", "voz", "--sin-memoria", "--con-pausa"]
    assert hacer.main(args) == tanda.PAUSADO
    assert [c.rsplit(".", 1)[-1] for c in corridos] == ["tiempos", "guion_a_tomas"]
    corridos.clear()
    pausa["tras"] = "no hay"
    assert hacer.main(args) == 0
    assert corridos[0].endswith("sincronia")  # ni la voz ni las tomas se repiten
    assert not (carpeta / "pausado.json").exists()

    # pausa mientras espera memoria (por ejemplo, con un juego abierto): sale en pausa, sin contar como fallo
    en_pausa = {"si": False}

    def sin_memoria(nombre, dormir):
        en_pausa["si"] = True
        dormir(15.0)
        raise AssertionError("debió salir por la pausa")

    corridos.clear()
    monkeypatch.setattr(hacer.ram, "tarea_pesada", sin_memoria)
    monkeypatch.setattr(hacer.control, "leer_control", lambda: control.Control(pausa=en_pausa["si"]))
    assert hacer.main(args) == tanda.PAUSADO and corridos == []


# -------- apagado


@pytest.mark.parametrize("seguir", [True, False])
def test_apagar_solo_si_nadie_cancela(seguir: bool) -> None:
    ordenes: list[list[str]] = []
    avisos: list[int] = []

    def aviso(segundos, cancelar_si) -> bool:
        avisos.append(segundos)
        return seguir

    assert (
        apagado.al_terminar(lambda: False, lambda _: None, aviso, lambda a, **_: ordenes.append(a)) is seguir
    )
    assert avisos == [120]
    if seguir:
        assert "fabrica\\panel\\app.py" in ordenes[0][-1]  # primero cierra el panel
        assert ordenes[1] == ["shutdown", "/s", "/t", "0"]  # sin forzar
    else:
        assert ordenes == []


def test_si_no_hay_aviso_a_la_vista_no_apaga() -> None:
    notas: list[str] = []

    def roto(*_):
        raise RuntimeError("sin pantalla")

    assert not apagado.al_terminar(lambda: False, notas.append, roto, lambda *a, **k: pytest.fail("apagó"))
    assert "encendido" in notas[0]


# -------- uso del plan


def test_uso_por_video_y_videos_por_semana() -> None:
    # 10 % de una semana de Max 5x en 5 videos = 2 % por video en Max 5x = 10 % de una semana de Pro
    unidad = calculos.uso_por_video([(20, 30, 5, "Max 5x")])
    assert unidad is not None and unidad == Fraction(10)
    assert calculos.videos_por_semana(unidad, "Pro") == 10
    assert calculos.videos_por_semana(unidad, "Max 5x") == 50
    assert calculos.videos_por_semana(unidad, "Max 20x") == 200
    assert calculos.uso_de_tanda(unidad, "Max 5x", 8) == 16
    # la que bajó (se renovó la semana), la que no hizo videos y la de plan desconocido no cuentan
    assert calculos.uso_por_video([(90, 5, 4, "Pro"), (1, 2, 0, "Pro"), (1, 2, 3, "")]) is None
    assert calculos.uso_por_video([(5, 5, 2, "Pro")]) is None
    # una tanda que gastó y no terminó ningún video reparte su gasto entre los videos de las demás
    assert calculos.uso_por_video([(0, 6, 2, "Pro"), (6, 10, 0, "Pro")]) == 5
    viejas = [(0, 100, 1, "Pro")] + [(0, 4, 1, "Pro")] * calculos.TANDAS_PROMEDIO
    assert calculos.uso_por_video(viejas) == 4  # solo las últimas
    assert calculos.deja_sin_semana(80, 15) and not calculos.deja_sin_semana(80, 14)


def test_plan_lectura_y_medidas(tmp_path: Path) -> None:
    con = db.conectar(tmp_path / "a.db")
    assert uso.leer_plan(con) == ""
    uso.guardar_plan(con, "Max 5x")
    uso.guardar_plan(con, "Pro")
    assert uso.leer_plan(con) == "Pro"
    with pytest.raises(ValueError):
        uso.guardar_plan(con, "Gratis")
    con.close()

    assert uso.lectura_de_claude_code(tmp_path) is None
    _json(tmp_path / "runtime" / "uso_plan.json", {"semana": 41.5, "cuando": ahora().isoformat()})
    assert uso.lectura_de_claude_code(tmp_path) == 41.5
    assert uso.lectura_de_claude_code(tmp_path, ahora() + timedelta(hours=2)) is None  # vieja

    orden.crear("tanda_1", 4, False, 10.0, "Pro", tmp_path)
    assert orden.medida_pendiente(tmp_path) is None  # todavía corre
    orden.terminar("tanda_1", 4, raiz=tmp_path)
    assert orden.medida_pendiente(tmp_path)
    orden.anotar_despues("tanda_1", 18.0, tmp_path)
    assert orden.medida_pendiente(tmp_path) is None and uso.por_video(tmp_path) == 2
    orden.crear("tanda_2", 4, False, 20.0, "Pro", tmp_path)
    orden.terminar("tanda_2", 4, raiz=tmp_path)
    orden.crear("tanda_3", 4, False, None, "Pro", tmp_path)  # la 2 quedó sin contestar: se descarta
    assert len(orden.medidas(tmp_path)) == 1


def test_la_linea_de_estado_deja_el_porcentaje(tmp_path: Path, monkeypatch) -> None:
    spec = importlib.util.spec_from_file_location("statusline", RAIZ / ".claude" / "statusline.py")
    assert spec and spec.loader
    linea = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(linea)
    monkeypatch.setattr(linea, "USO", tmp_path / "runtime" / "uso_plan.json")
    linea.guardar_semana(None)
    assert not (tmp_path / "runtime").exists()
    linea.guardar_semana(33)
    assert uso.lectura_de_claude_code(tmp_path) == 33


# -------- tareas semanales


def test_las_tareas_semanales_van_una_vez_por_semana(tmp_path: Path) -> None:
    con = db.conectar(tmp_path / "a.db")
    cfg = cargar_config()
    assert dia.tareas_semanales(con, cfg, tmp_path)
    assert (tmp_path / "resumen_semana.md").is_file()
    assert not dia.tareas_semanales(con, cfg, tmp_path)
    hace_8 = (ahora().date() - timedelta(days=8)).isoformat()
    con.execute("UPDATE meta SET valor=? WHERE clave=?", (hace_8, dia.CLAVE_SEMANALES))
    assert dia.tareas_semanales(con, cfg, tmp_path)
    con.close()


# -------- panel


@pytest.fixture
def panel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """El panel de verdad sobre una carpeta aparte: sin salud real, sin tarea de Windows y sin internet."""
    monkeypatch.setenv("FABRICA_DB", str(tmp_path / "real.db"))
    monkeypatch.setenv("FABRICA_RAIZ", str(tmp_path))
    monkeypatch.delenv("FABRICA_DEMO", raising=False)
    lanzadas: list[str] = []
    monkeypatch.setattr(lanzar, "lanzar", lambda: lanzadas.append("cola") or "")
    monkeypatch.setattr(salud, "diagnostico", lambda *a, **k: [salud.Revision("todo", True, "")])
    return lanzadas


def _abrir() -> AppTest:
    return AppTest.from_file(APP, default_timeout=30).run()


def test_panel_hacer_todo_dos_casillas_y_pausar(tmp_path: Path, panel: list[str]) -> None:
    _a_medias(tmp_path)
    at = _abrir()
    assert not at.exception and panel == []  # abrir el panel no lanza nada
    # sugerido: 28 para 7 días menos los 3 a medias; los largos ya se pueden pedir (sugeridos: los 2 huecos próximos)
    assert at.number_input(key="cuantos_shorts").value == 25
    assert (
        not at.number_input(key="cuantos_largos").disabled
        and at.number_input(key="cuantos_largos").value == 2
    )
    at.number_input(key="cuantos_largos").set_value(0)  # esta prueba sigue solo con Shorts
    at.number_input(key="cuantos_shorts").set_value(8).run()
    assert any("**3** a medias + **5** nuevos" in m.value for m in at.markdown)
    at.button(key="hacer_todo").click().run()
    assert "plan" in at.error[0].value and panel == [] and orden.activa(tmp_path) is None
    at.segmented_control(key="plan_tanda").set_value("Max 5x").run()
    at.number_input(key="semana_antes").set_value(30.0)
    at.checkbox(key="apagar_al_terminar").check()
    at.button(key="hacer_todo").click().run()
    assert not at.exception and panel == ["cola"]
    o = orden.activa(tmp_path)
    assert o and (o["cuantos"], o["apagar"], o["semana_antes"], o["plan"]) == (8, True, 30.0, "Max 5x")
    assert len(_leer(tmp_path / "runtime" / o["tanda"] / "tanda.json")["videos"]) == 8
    assert not any(b.key == "hacer_todo" for b in at.button)  # una sola tanda a la vez
    at.checkbox(key="apagar_en_marcha").uncheck().run()
    assert (orden.activa(tmp_path) or {})["apagar"] is False
    at.button(key="pausar").click().run()
    assert control.leer_control(tmp_path).pausa and any("En pausa" in i.value for i in at.info)
    at.button(key="reanudar").click().run()
    assert not control.leer_control(tmp_path).pausa and panel == ["cola", "cola"]
    at.sidebar.radio[0].set_value("Producción").run()
    assert not at.exception and not at.error


def test_panel_avisa_si_la_tanda_deja_sin_semana(tmp_path: Path, panel: list[str]) -> None:
    con = db.conectar(tmp_path / "real.db")
    uso.guardar_plan(con, "Pro")
    con.close()
    orden.crear("tanda_9", 2, False, 10.0, "Pro", tmp_path)
    orden.terminar("tanda_9", 2, raiz=tmp_path)
    at = _abrir()
    at.number_input(key="semana_despues").set_value(30.0)
    at.button(key="guardar_medida").click().run()
    valores = {m.label: m.value for m in at.metric}
    assert (valores["Pro (tu plan)"], valores["Max 5x"], valores["Max 20x"]) == ("10", "50", "200")
    at.number_input(key="cuantos_shorts").set_value(3).run()
    at.number_input(key="semana_antes").set_value(80.0).run()
    assert at.warning and at.button(key="hacer_todo").label == "Seguir igual"
    at.button(key="hacer_todo").click().run()
    assert (orden.activa(tmp_path) or {})["cuantos"] == 3 and panel == ["cola"]


def test_panel_pregunta_se_puede_saltar_y_el_plan_se_guarda(tmp_path: Path, panel: list[str]) -> None:
    orden.crear("tanda_9", 2, False, 10.0, "Pro", tmp_path)
    orden.terminar("tanda_9", 2, raiz=tmp_path)
    at = _abrir()
    at.button(key="saltar_medida").click().run()
    assert orden.medida_pendiente(tmp_path) is None and uso.por_video(tmp_path) is None
    at.sidebar.radio[0].set_value("Configuración").run()
    at.segmented_control(key="plan_claude").set_value("Max 20x").run()
    con = db.conectar(tmp_path / "real.db")
    assert uso.leer_plan(con) == "Max 20x"
    con.close()


def test_hacer_video_pasa_la_resolucion_solo_al_dibujo(tmp_path: Path) -> None:
    spec = importlib.util.spec_from_file_location("hacer_video", RAIZ / "scripts/produccion/hacer_video.py")
    assert spec and spec.loader
    hacer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hacer)
    media = hacer.ordenes(tmp_path / "idea.json", tmp_path, 50)
    assert media["render"][-2:] == ["--porcentaje", "50"]
    assert all("--porcentaje" not in orden for paso, orden in media.items() if paso != "render")
    assert "--porcentaje" not in hacer.ordenes(tmp_path / "idea.json", tmp_path)["render"]
