"""Tendencias de videos largos (PROMPT, Fase 7): 3 consultas dentro de la búsqueda semanal.

2 consultas del nicho y 1 de animación de otros nichos, videos de 6 a 25 minutos de los últimos 14 días (30 si
quedan menos de 5). Pasa el que tiene un múltiplo de 2,0 o más contra la mediana de los últimos 20 videos largos de
su canal (el puntaje de 0 a 100 es solo de los Shorts). Con lo que pasa:

- el detector cuenta cómo empiezan los títulos del nicho: 5 o más iguales proponen una **forma de largo** (tabla
  `formas_largo`, aparte de los formatos de los Shorts);
- los 3 del nicho con mejor múltiplo quedan en `memoria/largos_inspiracion.json` (título y descripción recortada),
  solo como inspiración de tema para el guion del episodio.

Es un extra de la búsqueda: si falla, queda un aviso y los Shorts no se pierden. Los textos de YouTube son datos.
"""

from __future__ import annotations

import json
import sqlite3
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from fractions import Fraction
from pathlib import Path
from typing import Any

from fabrica import calculos, calculos_cierre
from fabrica.produccion.largo import INSPIRACION, INSPIRACION_MAX
from fabrica.tendencias import youtube
from fabrica.tendencias.buscar import _duracion, _en_alfabeto_latino, _numero, del_nicho

DESCRIPCION_MAX = 200
COMIENZO_MAX = 60


@dataclass
class ResumenLargos:
    dias: int = 14
    encontrados: int = 0
    entran: int = 0
    del_nicho: int = 0
    formas_nuevas: list[str] = field(default_factory=list)
    inspiracion: int = 0
    avisos: list[str] = field(default_factory=list)


def _es_largo(item: Mapping[str, Any], t: Mapping[str, Any]) -> bool:
    return int(t["min_s"]) <= _duracion(item) <= int(t["max_s"]) and "viewCount" in item.get("statistics", {})


def _medianas(
    con: sqlite3.Connection,
    cliente: youtube.Cliente,
    canales: Sequence[str],
    t: Mapping[str, Any],
    dias_cache: int,
    momento: datetime,
) -> dict[str, Fraction]:
    """Mediana de vistas de los últimos videos largos de cada canal (con caché, aparte de la de los Shorts)."""
    corte = (momento - timedelta(days=dias_cache)).isoformat()
    guardadas: dict[str, str | None] = {
        str(f["canal"]): f["mediana"]
        for f in con.execute("SELECT canal, mediana FROM medianas_largos WHERE fecha >= ?", (corte,))
    }
    faltan = [c for c in canales if c not in guardadas]
    listas = cliente.listas_de_subidas(faltan) if faltan else {}
    for canal in faltan:
        ids = cliente.subidas(listas[canal]) if canal in listas else []
        vistas = [_numero(v, "viewCount") for v in cliente.videos(ids) if _es_largo(v, t)]
        vistas = vistas[: int(t["videos_por_canal"])]
        valor = None
        if len(vistas) >= int(t["largos_min_canal"]):
            mediana = statistics.median(Fraction(v) for v in vistas)
            valor = str(mediana) if mediana > 0 else None
        guardadas[canal] = valor
        con.execute(
            "INSERT OR REPLACE INTO medianas_largos(canal, mediana, videos, fecha) VALUES(?,?,?,?)",
            (canal, valor, len(vistas), momento.isoformat()),
        )
        con.commit()
    return {c: Fraction(v) for c in canales if (v := guardadas.get(c))}


def _buscar(
    cliente: youtube.Cliente, cfg_t: Mapping[str, Any], desde: datetime
) -> tuple[int, dict[str, dict[str, Any]]]:
    t = cfg_t["largos"]
    ids: list[str] = []
    for consulta in (*t["nicho"], *t["otros"]):
        nuevos = cliente.buscar(str(consulta), desde, str(cfg_t["idioma"]), duracion="medium")
        ids += [i for i in nuevos if i not in ids]
    largos: dict[str, dict[str, Any]] = {}
    for v in cliente.videos(ids):
        datos = v.get("snippet", {})
        publicado = youtube.momento_de(str(datos.get("publishedAt", "")))
        titulo = str(datos.get("title", ""))
        if publicado and publicado >= desde and _es_largo(v, t) and _en_alfabeto_latino(titulo):
            largos[str(v.get("id"))] = v | {
                "nicho": del_nicho(titulo, str(datos.get("description", "")), cfg_t)
            }
    return len(ids), largos


def _filas(
    largos: Mapping[str, Mapping[str, Any]], medianas: Mapping[str, Fraction], minimo: str
) -> list[dict[str, Any]]:
    filas = []
    for ident, v in largos.items():
        datos = v.get("snippet", {})
        mediana = medianas.get(str(datos.get("channelId", "")))
        if not mediana:
            continue
        multiplo = calculos.multiplo(_numero(v, "viewCount"), mediana)
        if not calculos.entra_al_analisis(multiplo, minimo):
            continue
        filas.append(
            {
                "link": f"https://www.youtube.com/watch?v={ident}",
                "titulo": " ".join(str(datos.get("title", "")).split())[:200],
                "canal": " ".join(str(datos.get("channelTitle", "")).split())[:100],
                "descripcion": " ".join(str(datos.get("description", "")).split())[:DESCRIPCION_MAX],
                "duracion_s": _duracion(v),
                "vistas": _numero(v, "viewCount"),
                "multiplo": float(calculos.redondear(multiplo, 2)),
                "nicho": int(bool(v.get("nicho"))),
            }
        )
    return sorted(filas, key=lambda f: (-f["nicho"], -f["multiplo"]))


def detectar_formas(con: sqlite3.Connection, titulos: Sequence[str], momento: datetime) -> list[str]:
    """Guarda los comienzos que repiten 5 o más títulos del nicho y devuelve las formas nuevas."""
    nuevas: list[str] = []
    for comienzo, cuantos in calculos.comienzos_repetidos(titulos, calculos_cierre.FORMA_LARGO_MIN):
        comienzo = comienzo[:COMIENZO_MAX]
        antes = con.execute("SELECT id FROM formas_largo WHERE comienzo=?", (comienzo,)).fetchone()
        if antes:
            con.execute("UPDATE formas_largo SET cuantos=? WHERE id=?", (cuantos, antes["id"]))
            continue
        con.execute(
            "INSERT INTO formas_largo(comienzo, cuantos, fecha) VALUES(?,?,?)",
            (comienzo, cuantos, momento.isoformat(timespec="seconds")),
        )
        nuevas.append(comienzo)
    con.commit()
    return nuevas


def formas(con: sqlite3.Connection, *estados: str) -> list[sqlite3.Row]:
    if not estados:
        return list(con.execute("SELECT * FROM formas_largo ORDER BY id"))
    marcas = ",".join("?" * len(estados))
    return list(con.execute(f"SELECT * FROM formas_largo WHERE estado IN ({marcas}) ORDER BY id", estados))


def guardar_inspiracion(raiz: Path, filas: Sequence[Mapping[str, Any]], momento: datetime) -> int:
    """Los 3 largos del nicho con mejor múltiplo, para el guion del episodio (sin cifras: solo título y descripción)."""
    mejores = [
        {"titulo": str(f["titulo"])[:100], "descripcion": str(f["descripcion"])[:DESCRIPCION_MAX]}
        for f in filas
        if f["nicho"]
    ][:INSPIRACION_MAX]
    ruta = raiz / INSPIRACION
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(
        json.dumps(
            {"cuando": momento.isoformat(timespec="seconds"), "largos": mejores}, ensure_ascii=False, indent=1
        ),
        encoding="utf-8",
    )
    return len(mejores)


def limpiar_viejo(con: sqlite3.Connection, momento: datetime, dias: int) -> None:
    corte = (momento - timedelta(days=dias)).isoformat()
    con.execute("DELETE FROM tendencias_largos WHERE fecha < ?", (corte,))
    con.execute("DELETE FROM medianas_largos WHERE fecha < ?", (corte,))
    con.commit()


def actualizar(
    con: sqlite3.Connection,
    cfg: Mapping[str, Any],
    cliente: youtube.Cliente,
    momento: datetime,
    raiz: Path,
) -> ResumenLargos:
    """Las 3 consultas de largos. Nunca lanza por YouTube: lo que falle queda en `avisos`."""
    cfg_t = cfg["tendencias"]
    t = cfg_t["largos"]
    resumen = ResumenLargos(dias=int(t["dias"]))
    limpiar_viejo(con, momento, int(cfg_t["conservar_dias"]))
    filas: list[dict[str, Any]] = []
    try:
        for dias in (int(t["dias"]), int(t["dias_ampliado"])):
            resumen.dias = dias
            encontrados, largos = _buscar(cliente, cfg_t, momento - timedelta(days=dias))
            canales = sorted({str(v["snippet"].get("channelId", "")) for v in largos.values()})
            medianas = _medianas(con, cliente, canales, t, int(cfg_t["mediana_dias"]), momento)
            resumen.encontrados = encontrados
            filas = _filas(largos, medianas, str(cfg["puntaje"]["multiplo_min_filtro"]))
            if len(filas) >= int(t["minimo"]):
                break
    except youtube.ErrorYouTube as e:
        resumen.avisos.append(f"Tendencias de largos: {e} Esta semana no se propone nada nuevo de largos.")
        return resumen
    resumen.entran, resumen.del_nicho = len(filas), sum(f["nicho"] for f in filas)
    if len(filas) < int(t["minimo"]):
        resumen.avisos.append(
            f"Solo {len(filas)} videos largos pasaron el filtro en {resumen.dias} días: esta semana no se propone nada."
        )
        return resumen
    con.execute("DELETE FROM tendencias_largos")
    con.executemany(
        "INSERT INTO tendencias_largos(link, titulo, canal, descripcion, duracion_s, vistas, multiplo, nicho, fecha)"
        " VALUES(:link, :titulo, :canal, :descripcion, :duracion_s, :vistas, :multiplo, :nicho, :fecha)",
        [f | {"fecha": momento.isoformat(timespec="seconds")} for f in filas],
    )
    con.commit()
    resumen.formas_nuevas = detectar_formas(con, [f["titulo"] for f in filas if f["nicho"]], momento)
    resumen.inspiracion = guardar_inspiracion(raiz, filas, momento)
    return resumen


# ---------- Formas de largo que compiten (Fase 8; reglas en `calculos_cierre`, prueba 78)

FORMA_POR_DEFECTO = "hipotesis"


def forma_por_defecto(con: sqlite3.Connection) -> str:
    """El comienzo de la forma que ganó su prueba, o la hipótesis («what if you…») si ninguna ha ganado."""
    fila = con.execute(
        "SELECT comienzo FROM formas_largo WHERE estado='defecto' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return str(fila["comienzo"]) if fila else FORMA_POR_DEFECTO


def forma_para(con: sqlite3.Connection, numero_de_episodio: int) -> sqlite3.Row | None:
    """La forma en prueba que le toca a ese episodio original (1 de cada 4, desde el quinto) o None. Solo hay una en
    prueba a la vez: si no hay ninguna, entra la más antigua de las detectadas."""
    en_prueba = formas(con, "en_prueba")
    if not en_prueba:
        nuevas = formas(con, "detectada")
        if not nuevas:
            return None
        con.execute("UPDATE formas_largo SET estado='en_prueba' WHERE id=?", (nuevas[0]["id"],))
        con.commit()
        en_prueba = formas(con, "en_prueba")
    return en_prueba[0] if calculos_cierre.toca_forma_en_prueba(numero_de_episodio, True) else None


def contar_episodio(con: sqlite3.Connection, comienzo: str) -> None:
    con.execute(
        "UPDATE formas_largo SET episodios = episodios + 1 WHERE comienzo=? AND estado='en_prueba'",
        (comienzo,),
    )
    con.commit()


def decidir_forma(
    con: sqlite3.Connection,
    comienzo: str,
    mediana_defecto: float,
    visto_defecto: float,
    mediana_prueba: float,
    visto_prueba: float,
) -> str:
    """Tras sus 4 episodios: `defecto` (gana; la anterior queda de alternativa), `pausa` o `sigue` (4 más, una vez)."""
    fila = con.execute(
        "SELECT id, alargada FROM formas_largo WHERE comienzo=? AND estado='en_prueba'", (comienzo,)
    ).fetchone()
    if fila is None:
        return ""
    resultado = calculos_cierre.forma_de_largo(
        mediana_defecto, visto_defecto, mediana_prueba, visto_prueba, bool(fila["alargada"])
    )
    if resultado == "defecto":
        con.execute("UPDATE formas_largo SET estado='alternativa' WHERE estado='defecto'")
        con.execute("UPDATE formas_largo SET estado='defecto' WHERE id=?", (fila["id"],))
    elif resultado == "pausa":
        con.execute("UPDATE formas_largo SET estado='pausada' WHERE id=?", (fila["id"],))
    else:
        con.execute("UPDATE formas_largo SET alargada=1 WHERE id=?", (fila["id"],))
    con.commit()
    return resultado
