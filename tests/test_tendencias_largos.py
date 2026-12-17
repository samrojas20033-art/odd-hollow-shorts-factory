"""Fase 7: tendencias de videos largos (3 consultas, múltiplo contra los largos del canal, formas e inspiración)."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from tests.test_tendencias import HOY, LLAVE, Mentira, _id

from fabrica.config import cargar_config
from fabrica.datos import db
from fabrica.produccion import largo
from fabrica.tendencias import largos, youtube


class MentiraLargos(Mentira):
    """`largos` = (título, canal, vistas, días, minutos). Cada canal tiene además 4 largos normales de 1.000 vistas."""

    def __init__(self, videos: list[tuple[str, int, int, int, int]], normales: int = 4):
        super().__init__([])
        self.duraciones_pedidas: list[str] = []
        n = 0
        for titulo, canal, vistas, dias, minutos in videos:
            n += 1
            self._video(n, titulo, canal, vistas, dias, f"PT{minutos}M")
            self.encontrados.append((_id(n), dias))
            self.listas.setdefault(f"UU{canal:022d}", []).append(_id(n))
        for canal in {c for _, c, _, _, _ in videos}:
            for _ in range(normales):
                n += 1
                self._video(n, "a normal episode", canal, 1000, 60, "PT9M")
                self.listas[f"UU{canal:022d}"].append(_id(n))
            n += 1
            self._video(n, "a short", canal, 9_000_000, 60, "PT40S")  # los Shorts del canal no cuentan
            self.listas[f"UU{canal:022d}"].append(_id(n))

    def __call__(self, recurso: str, p: Any, llave: str) -> tuple[int, Any]:
        if recurso == "search":
            self.duraciones_pedidas.append(p["videoDuration"])
        return super().__call__(recurso, p, llave)


@pytest.fixture
def cfg() -> dict[str, Any]:
    return cargar_config()


@pytest.fixture
def con(tmp_path: Path):
    c = db.conectar(tmp_path / "datos.db")
    yield c
    c.close()


WHAT_IF = [(f"What if your town animation number {n}", n, 50_000, 3, 9) for n in range(1, 7)]


def _correr(con, cfg, mentira, tmp_path, **topes):
    return largos.actualizar(con, cfg, youtube.Cliente(LLAVE, mentira, **topes), HOY, tmp_path)


def test_tres_consultas_de_largos_formas_e_inspiracion(con, cfg, tmp_path):
    mentira = MentiraLargos(
        [
            *WHAT_IF,
            ("What if your town animation flops", 7, 1500, 3, 9),
            ("History of Rome documentary", 8, 90_000, 3, 12),
        ]
    )
    r = _correr(con, cfg, mentira, tmp_path)
    assert mentira.duraciones_pedidas == ["medium"] * 3  # 2 del nicho y 1 de otros, una sola ventana
    assert r.entran == 7 and r.del_nicho == 6 and r.dias == 14 and not r.avisos  # el de 1,5 veces no pasa
    assert r.formas_nuevas == ["what if your town"] or r.formas_nuevas == ["what if your town animation"]
    assert [f["estado"] for f in largos.formas(con)] == ["detectada"]
    assert (
        con.execute("SELECT count(*) FROM formatos_propuestos").fetchone()[0] == 0
    )  # no se mezcla con los Shorts
    inspira = largo.inspiracion(tmp_path)
    assert len(inspira) == 3 and all(i["titulo"].startswith("What if") for i in inspira)
    guardado = json.loads((tmp_path / largo.INSPIRACION).read_text(encoding="utf-8"))
    assert set(guardado["largos"][0]) == {"titulo", "descripcion"}  # sin cifras de nadie
    assert _correr(con, cfg, mentira, tmp_path).formas_nuevas == []  # la misma forma no se propone dos veces
    assert "search" in mentira.pedidos and mentira.pedidos.count("channels") == 1  # la mediana se reutiliza


def test_solo_cuentan_videos_de_6_a_25_minutos(con, cfg, tmp_path):
    cortos = [(f"What if your town animation number {n}", n, 50_000, 3, 4) for n in range(1, 7)]
    r = _correr(con, cfg, MentiraLargos(cortos), tmp_path)
    assert r.entran == 0 and r.dias == 30 and "no se propone nada" in r.avisos[0]
    assert largo.inspiracion(tmp_path) == [] and largos.formas(con) == []


def test_pocos_largos_amplia_a_30_dias(con, cfg, tmp_path):
    viejos = [(t, c, v, 20, m) for t, c, v, _, m in WHAT_IF]
    mentira = MentiraLargos(viejos)
    r = _correr(con, cfg, mentira, tmp_path)
    assert r.dias == 30 and r.entran == 6 and len(mentira.duraciones_pedidas) == 6


def test_si_youtube_falla_solo_queda_un_aviso(con, cfg, tmp_path):
    r = _correr(con, cfg, MentiraLargos(WHAT_IF), tmp_path, max_busquedas=1)
    assert r.entran == 0 and "Tendencias de largos" in r.avisos[0]
    assert con.execute("SELECT count(*) FROM tendencias_largos").fetchone()[0] == 0


def test_lo_viejo_de_largos_se_borra_a_los_30_dias(con, cfg, tmp_path):
    _correr(con, cfg, MentiraLargos(WHAT_IF), tmp_path)
    assert con.execute("SELECT count(*) FROM medianas_largos").fetchone()[0] == 6
    largos.limpiar_viejo(con, HOY + timedelta(days=31), 30)
    assert con.execute("SELECT count(*) FROM medianas_largos").fetchone()[0] == 0
    assert con.execute("SELECT count(*) FROM tendencias_largos").fetchone()[0] == 0


def test_buscar_solo_acepta_dos_duraciones():
    with pytest.raises(ValueError, match="short o medium"):
        youtube.Cliente(LLAVE, MentiraLargos([])).buscar("x", HOY, duracion="any")


def test_prueba_78_una_forma_en_prueba_1_de_cada_4_desde_el_quinto(con):
    assert largos.forma_por_defecto(con) == "hipotesis" and largos.forma_para(con, 5) is None  # no hay formas
    largos.detectar_formas(con, [f"I survived 100 days in town {n}" for n in range(5)], HOY)
    largos.detectar_formas(con, [f"Every rule in this place {n}" for n in range(6)], HOY)
    assert largos.forma_para(con, 4) is None  # antes del quinto no toca, pero ya quedó una sola en prueba
    assert [f["estado"] for f in largos.formas(con)] == ["en_prueba", "detectada"]
    forma = largos.forma_para(con, 5)
    assert forma is not None and forma["comienzo"].startswith("i survived 100 days")
    assert largos.forma_para(con, 6) is None and largos.forma_para(con, 9) is not None
    largos.contar_episodio(con, forma["comienzo"])
    assert largos.formas(con, "en_prueba")[0]["episodios"] == 1


def test_prueba_78_la_forma_gana_se_pausa_o_sigue_una_sola_vez(con):
    largos.detectar_formas(con, [f"I survived 100 days in town {n}" for n in range(5)], HOY)
    largos.detectar_formas(con, [f"Every rule in this place {n}" for n in range(6)], HOY)
    fila = largos.forma_para(con, 5)
    assert fila is not None
    primera = fila["comienzo"]
    assert largos.decidir_forma(con, primera, 1000, 40, 1100, 40) == "sigue"  # en medio: 4 episodios más
    assert largos.decidir_forma(con, primera, 1000, 40, 1100, 40) == "pausa"  # ya se alargó una vez
    fila = largos.forma_para(con, 9)
    assert fila is not None
    segunda = fila["comienzo"]
    assert (
        segunda.startswith("every rule")
        and largos.decidir_forma(con, segunda, 1000, 40, 1200, 39) == "defecto"
    )
    assert largos.forma_por_defecto(con) == segunda
    assert largos.decidir_forma(con, "no existe", 1, 1, 1, 1) == ""
