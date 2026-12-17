"""Lo que la fábrica decide con las cifras de mi canal (Fase 8). Toda decisión con vistas pasa por
`estadisticas.vistas_que_deciden` (las vistas con interacción); las vistas públicas solo se muestran."""

from __future__ import annotations

import json
import sqlite3
import struct
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fabrica import calculos_cierre
from fabrica.canal import estadisticas

SHORT_MAX_S = 180  # hasta 3 minutos YouTube lo trata como Short
ULTIMOS_SHORTS = 20
SEMANAS_LARGOS = 4
DIAS_PARA_DECIDIR = 7


def duracion_mp4(ruta: Path) -> float:
    """Segundos de un `.mp4` leídos de su cabecera (sin programas externos). 0 si no se puede leer."""
    try:
        with ruta.open("rb") as f:
            return _duracion(f, ruta.stat().st_size)
    except (OSError, struct.error, ValueError):
        return 0.0


def _duracion(f: Any, fin: int, dentro: bool = False) -> float:
    while f.tell() + 8 <= fin:
        inicio = f.tell()
        largo, tipo = struct.unpack(">I4s", f.read(8))
        if largo == 1:
            largo = struct.unpack(">Q", f.read(8))[0]
        elif largo == 0:
            largo = fin - inicio
        if largo < 8:
            return 0.0
        if tipo == b"moov" and not dentro:
            return _duracion(f, inicio + largo, True)
        if tipo == b"mvhd" and dentro:
            version = f.read(4)[0]
            if version == 1:
                _, _, escala, duracion = struct.unpack(">QQIQ", f.read(28))
            else:
                _, _, escala, duracion = struct.unpack(">IIII", f.read(16))
            return duracion / escala if escala else 0.0
        f.seek(inicio + largo)
    return 0.0


@dataclass(frozen=True)
class Publicado:
    video: str
    titulo: str
    carpeta: str
    publicado: str
    duracion_s: int
    cifras: dict[str, Any]

    @property
    def es_short(self) -> bool:
        return self.duracion_s <= SHORT_MAX_S


def publicados(con: sqlite3.Connection) -> list[Publicado]:
    """Los videos de la fábrica que ya tienen cifras, del más nuevo al más viejo. Solo cuentan los que coinciden
    con una carpeta de `salida/` (usuario, 12 dic 2026): lo demás que haya en el canal (videos viejos de antes de
    Odd Hollow) nunca entra a la mediana, los votos, las variaciones ni las decisiones."""
    estadisticas.preparar(con)
    filas = con.execute(
        "SELECT v.video, v.titulo, v.carpeta, v.publicado, v.duracion_s FROM canal_videos v "
        "JOIN canal_estadisticas e ON e.video = v.video WHERE v.publicado IS NOT NULL "
        "AND v.carpeta IS NOT NULL AND v.carpeta != '' ORDER BY v.publicado DESC"
    ).fetchall()
    return [
        Publicado(
            str(f[0]),
            str(f[1]),
            str(f[2] or ""),
            str(f[3]),
            int(f[4]),
            estadisticas.cifras_de(con, str(f[0])) or {},
        )
        for f in filas
    ]


def mediana_de_mis_shorts(con: sqlite3.Connection) -> float:
    """La mediana de vistas con interacción de mis últimos 20 Shorts."""
    shorts = [p.cifras for p in publicados(con) if p.es_short][:ULTIMOS_SHORTS]
    return estadisticas.mediana_que_decide(shorts)


def piden_secuela(
    con: sqlite3.Connection, hoy: date, ya_tuvieron: frozenset[str] = frozenset()
) -> list[Publicado]:
    """Los Shorts con 7 días o más que se ganaron una segunda parte (prueba 75)."""
    mediana = mediana_de_mis_shorts(con)
    limite = (hoy - timedelta(days=DIAS_PARA_DECIDIR)).isoformat()
    return [
        p
        for p in publicados(con)
        if p.es_short
        and p.publicado[:10] <= limite
        and calculos_cierre.pide_secuela(
            estadisticas.vistas_que_deciden(p.cifras),
            mediana,
            float(p.cifras.get("visto_pct", 0) or 0),
            ya_tuvo=p.video in ya_tuvieron or p.carpeta in ya_tuvieron,
        )
    ]


def tres_largos_por_semana(con: sqlite3.Connection, hoy: date) -> bool:
    """¿Los largos de las últimas 4 semanas retienen más del 35% y pasan todos de 1.000 vistas con interacción?"""
    desde = (hoy - timedelta(weeks=SEMANAS_LARGOS)).isoformat()
    largos = [
        (estadisticas.vistas_que_deciden(p.cifras), float(p.cifras.get("visto_pct", 0) or 0))
        for p in publicados(con)
        if not p.es_short and p.publicado[:10] >= desde
    ]
    return calculos_cierre.subir_a_tres_largos(largos)


CLAVE_MANUALES = "resultados_manuales"


def umbrales_del_sustituto(con: sqlite3.Connection) -> tuple[float, float] | None:
    """Los cortes del porcentaje promedio visto, calibrados con mis primeros 20 Shorts publicados (los más
    viejos con cifras). None mientras no haya 20."""
    primeros = [
        float(p.cifras.get("visto_pct", 0) or 0)
        for p in reversed(publicados(con))
        if p.es_short and float(p.cifras.get("visto_pct", 0) or 0) > 0
    ]
    cortes = calculos_cierre.umbrales_del_sustituto(primeros)
    return None if cortes is None else (float(cortes[0]), float(cortes[1]))


def manuales(con: sqlite3.Connection) -> dict[int, dict[str, float]]:
    """Los números que el creador copió de YouTube Studio (cuadro opcional): mandan sobre el sustituto."""
    con.execute("CREATE TABLE IF NOT EXISTS meta(clave TEXT PRIMARY KEY, valor TEXT NOT NULL)")
    fila = con.execute("SELECT valor FROM meta WHERE clave = ?", (CLAVE_MANUALES,)).fetchone()
    try:
        return {int(k): dict(v) for k, v in json.loads(fila[0]).items()} if fila else {}
    except (ValueError, TypeError, AttributeError):
        return {}


def guardar_manual(
    con: sqlite3.Connection, video_id: int, visto_vs_deslizado: float, pct_visto: float
) -> None:
    """Guarda los dos números de YouTube Studio de un video (de 0 a 100 el primero; el segundo puede pasar)."""
    if not 0 <= visto_vs_deslizado <= 100 or pct_visto < 0:
        raise ValueError("«Visto vs. deslizado» va de 0 a 100 y el porcentaje visto no puede ser negativo.")
    todos = manuales(con) | {
        int(video_id): {"visto_vs_deslizado": float(visto_vs_deslizado), "pct_visto": float(pct_visto)}
    }
    con.execute(
        "INSERT OR REPLACE INTO meta(clave, valor) VALUES(?, ?)",
        (CLAVE_MANUALES, json.dumps({str(k): v for k, v in todos.items()})),
    )
    con.commit()


def para_el_aprendizaje(con: sqlite3.Connection) -> list[tuple[int, float, int, str]]:
    """(id del video en la fábrica, % visto, vistas con interacción, fecha de publicación) de cada video del canal
    que se pudo emparejar con una carpeta de `salida\\`. Es lo que entra a `automatico.registrar_resultado`."""
    salen: list[tuple[int, float, int, str]] = []
    for p in publicados(con):
        if not p.carpeta:
            continue
        fila = con.execute(
            "SELECT id FROM videos WHERE carpeta = ? OR carpeta LIKE ? ORDER BY id DESC LIMIT 1",
            (p.carpeta, f"%{p.carpeta}"),
        ).fetchone()
        if fila is not None:
            salen.append(
                (
                    int(fila[0]),
                    float(p.cifras.get("visto_pct", 0) or 0),
                    estadisticas.vistas_que_deciden(p.cifras),
                    p.publicado[:10],
                )
            )
    return salen


# ---------- Formas de largo que compiten (PROMPT, Fase 8; reglas de la prueba 78)

EPISODIOS_DE_PRUEBA = 4
EPISODIOS_POR_DEFECTO = 8


def _mediana(valores: list[float]) -> float:
    orden = sorted(valores)
    if not orden:
        return 0.0
    mitad = len(orden) // 2
    return orden[mitad] if len(orden) % 2 else (orden[mitad - 1] + orden[mitad]) / 2


def decidir_forma_de_largo(con: sqlite3.Connection, raiz: Path, hoy: date) -> str:
    """Si la forma en prueba ya tiene sus episodios publicados hace 7 días o más (4; 8 si ya se alargó), la compara
    con la mediana de los últimos 8 episodios de la forma por defecto y aplica la regla. Devuelve un aviso para el
    usuario, o «» si todavía no hay nada que decidir. Solo cuentan episodios originales, no antologías."""
    from fabrica.cola import largos as cola_largos
    from fabrica.tendencias import largos as tendencias_largos

    en_prueba = tendencias_largos.formas(con, "en_prueba")
    if not en_prueba:
        return ""
    forma = en_prueba[0]
    corte = (hoy - timedelta(days=DIAS_PARA_DECIDIR)).isoformat()
    por_carpeta = {
        p.carpeta: p for p in publicados(con) if p.carpeta and not p.es_short and p.publicado[:10] <= corte
    }
    de_prueba: list[Publicado] = []
    por_defecto: list[Publicado] = []
    for pedido in cola_largos.todos(raiz):
        video = por_carpeta.get(str(pedido.get("salida") or ""))
        if video is None or pedido.get("tipo") != "episodio":
            continue
        marca = raiz / "runtime" / "largos" / str(pedido["clave"]) / "forma_en_prueba.txt"
        try:
            comienzo = marca.read_text(encoding="utf-8").strip()
        except OSError:
            comienzo = ""
        if comienzo == forma["comienzo"]:
            de_prueba.append(video)
        elif not comienzo:
            por_defecto.append(video)
    hacen_falta = EPISODIOS_DE_PRUEBA * (2 if forma["alargada"] else 1)
    if len(de_prueba) < hacen_falta or not por_defecto:
        return ""

    def cifras(videos: list[Publicado]) -> tuple[float, float]:
        vistas = [float(estadisticas.vistas_que_deciden(v.cifras)) for v in videos]
        visto = [float(v.cifras.get("visto_pct", 0) or 0) for v in videos]
        return _mediana(vistas), sum(visto) / len(visto)

    base = sorted(por_defecto, key=lambda v: v.publicado)[-EPISODIOS_POR_DEFECTO:]
    mediana_defecto, visto_defecto = cifras(base)
    mediana_prueba, visto_prueba = cifras(de_prueba)
    resultado = tendencias_largos.decidir_forma(
        con, str(forma["comienzo"]), mediana_defecto, visto_defecto, mediana_prueba, visto_prueba
    )
    textos = {
        "defecto": "ganó y pasa a ser la forma por defecto de los episodios (la anterior queda de alternativa)",
        "pausa": "no ganó y queda en pausa",
        "sigue": "quedó en medio: sigue en prueba 4 episodios más, una sola vez",
    }
    return (
        f"Forma de largo «{forma['comienzo']}»: {textos.get(resultado, resultado)}. Mediana de vistas con "
        f"interacción: {mediana_prueba:.0f} contra {mediana_defecto:.0f}."
    )
