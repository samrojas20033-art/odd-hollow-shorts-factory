"""La búsqueda semanal: Shorts recientes del nicho → mediana de cada canal → puntaje y filtro (sección 5).

Solo se guardan los que entran al análisis (título, descripción, duración, cifras, múltiplo y enlace). La mediana de
cada canal se reutiliza 7 días. Si YouTube falla o se acaba el cupo, queda lo que ya estaba guardado.
"""

from __future__ import annotations

import json
import sqlite3
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from fractions import Fraction
from pathlib import Path
from typing import Any

from fabrica import calculos
from fabrica.config import RAIZ
from fabrica.escritura import banco
from fabrica.tendencias import formatos, youtube

CLAVE_ULTIMA = "tendencias_ultima"
CLAVE_ERROR = "tendencias_error"
CLAVE_COMIENZOS = "tendencias_comienzos"
DESCRIPCION_MAX = 500
CANALES_POR_TANDA = 50


@dataclass
class Resumen:
    cuando: str
    dias: int = 7
    candidatos: int = 0  # videos que devolvieron las búsquedas
    shorts: int = 0  # de esos, Shorts dentro de las fechas
    canales: int = 0
    entran: int = 0  # pasan el filtro del múltiplo
    del_nicho: int = 0  # de esos, del nicho (los demás se guardan aparte y no llegan a las ideas)
    busquedas: int = 0  # cuota gastada
    unidades: int = 0
    avisos: list[str] = field(default_factory=list)


def poner_meta(con: sqlite3.Connection, clave: str, valor: str) -> None:
    con.execute(
        "INSERT INTO meta(clave, valor) VALUES(?, ?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
        (clave, valor),
    )
    con.commit()


def leer_meta(con: sqlite3.Connection, clave: str) -> str:
    fila = con.execute("SELECT valor FROM meta WHERE clave=?", (clave,)).fetchone()
    return str(fila["valor"]) if fila else ""


def ultima(con: sqlite3.Connection) -> Resumen | None:
    try:
        datos = json.loads(leer_meta(con, CLAVE_ULTIMA))
        return Resumen(**datos)
    except (ValueError, TypeError):
        return None


def toca(con: sqlite3.Connection, momento: datetime, cada_dias: int) -> bool:
    """¿Ya pasó una semana desde la última búsqueda que salió bien?"""
    anterior = ultima(con)
    return anterior is None or momento - datetime.fromisoformat(anterior.cuando) >= timedelta(days=cada_dias)


def anotar_cuota(con: sqlite3.Connection, bolsa: str, momento: datetime) -> None:
    con.execute(
        "INSERT INTO cuota_youtube(dia, bolsa, gastado) VALUES(?, ?, 1) "
        "ON CONFLICT(dia, bolsa) DO UPDATE SET gastado = gastado + 1",
        (youtube.dia_de_cuota(momento), bolsa),
    )
    con.commit()


def cuota_de_hoy(con: sqlite3.Connection, momento: datetime) -> dict[str, int]:
    filas = con.execute(
        "SELECT bolsa, gastado FROM cuota_youtube WHERE dia=?", (youtube.dia_de_cuota(momento),)
    ).fetchall()
    return {"busquedas": 0, "unidades": 0} | {str(f["bolsa"]): int(f["gastado"]) for f in filas}


def limpiar_viejo(con: sqlite3.Connection, momento: datetime, dias: int) -> None:
    corte = (momento - timedelta(days=dias)).isoformat()
    con.execute("DELETE FROM tendencias WHERE fecha < ?", (corte,))
    con.execute("DELETE FROM medianas WHERE fecha < ?", (corte,))
    con.commit()


def _numero(item: Mapping[str, Any], nombre: str) -> int:
    try:
        return max(0, int(item.get("statistics", {}).get(nombre, 0)))
    except (TypeError, ValueError):
        return 0


def _duracion(item: Mapping[str, Any]) -> int:
    return youtube.segundos_de(str(item.get("contentDetails", {}).get("duration", "")))


def _es_short(item: Mapping[str, Any], maximo_s: int) -> bool:
    return 0 < _duracion(item) <= maximo_s and "viewCount" in item.get("statistics", {})


def _en_alfabeto_latino(titulo: str) -> bool:
    """El canal es en inglés: fuera los títulos escritos sobre todo en otro alfabeto (árabe, hindi, ruso…)."""
    letras = [c for c in titulo if c.isalpha()]
    return not letras or sum(c < "ɐ" for c in letras) / len(letras) >= 0.8


def _medianas(
    con: sqlite3.Connection,
    cliente: youtube.Cliente,
    canales: Sequence[str],
    cfg: Mapping[str, Any],
    momento: datetime,
) -> dict[str, Fraction]:
    """La mediana de vistas de los últimos Shorts de cada canal. Guarda también los que no alcanzan, para no volver
    a preguntar por ellos en 7 días. Se guarda por tandas: si se acaba el cupo, lo ya preguntado no se repite."""
    corte = (momento - timedelta(days=int(cfg["mediana_dias"]))).isoformat()
    guardadas: dict[str, str | None] = {
        str(f["canal"]): f["mediana"]
        for f in con.execute("SELECT canal, mediana FROM medianas WHERE fecha >= ?", (corte,))
    }
    faltan = [c for c in canales if c not in guardadas]
    for n in range(0, len(faltan), CANALES_POR_TANDA):
        grupo = faltan[n : n + CANALES_POR_TANDA]
        listas = cliente.listas_de_subidas(grupo)
        subidas = {c: cliente.subidas(listas[c]) if c in listas else [] for c in grupo}
        detalle = {str(v.get("id")): v for v in cliente.videos([i for ids in subidas.values() for i in ids])}
        for canal in grupo:
            vistas = [
                _numero(detalle[i], "viewCount")
                for i in subidas[canal]
                if i in detalle and _es_short(detalle[i], int(cfg["short_max_s"]))
            ][: int(cfg["videos_por_canal"])]
            valor = None
            if len(vistas) >= int(cfg["shorts_min_canal"]):
                mediana = statistics.median(Fraction(v) for v in vistas)
                valor = str(mediana) if mediana > 0 else None
            guardadas[canal] = valor
            con.execute(
                "INSERT OR REPLACE INTO medianas(canal, mediana, shorts, fecha) VALUES(?,?,?,?)",
                (canal, valor, len(vistas), momento.isoformat()),
            )
        con.commit()
    return {c: Fraction(v) for c in canales if (v := guardadas.get(c))}


def del_nicho(titulo: str, descripcion: str, cfg: Mapping[str, Any]) -> bool:
    """Por lo que dice el Short, no por la consulta que lo trajo (usuario, 8 dic 2026)."""
    return calculos.es_del_nicho(
        titulo, descripcion, cfg["nicho_frases"], cfg["nicho_palabras"], cfg["nicho_fuera"]
    )


def _candidatos(
    cliente: youtube.Cliente, cfg: Mapping[str, Any], desde: datetime
) -> tuple[int, dict[str, dict[str, Any]]]:
    """(videos encontrados, Shorts dentro de las fechas por identificador). Cada Short lleva `nicho`, según su título y
    su descripción."""
    ids: list[str] = []
    for consulta in (*cfg["nicho"], *cfg["otros"]):
        ids += [i for i in cliente.buscar(str(consulta), desde, str(cfg["idioma"])) if i not in ids]
    shorts: dict[str, dict[str, Any]] = {}
    for v in cliente.videos(list(ids)):
        datos = v.get("snippet", {})
        publicado = youtube.momento_de(str(datos.get("publishedAt", "")))
        if not publicado or publicado < desde or not _es_short(v, int(cfg["short_max_s"])):
            continue
        titulo = str(datos.get("title", ""))
        if _en_alfabeto_latino(titulo):
            shorts[str(v.get("id"))] = v | {
                "nicho": del_nicho(titulo, str(datos.get("description", "")), cfg)
            }
    return len(ids), shorts


def _puntuar(
    shorts: Mapping[str, Mapping[str, Any]],
    medianas: Mapping[str, Fraction],
    minimo: float,
    momento: datetime,
) -> list[dict[str, Any]]:
    filas = []
    for ident, v in shorts.items():
        datos = v.get("snippet", {})
        mediana = medianas.get(str(datos.get("channelId", "")))
        publicado = youtube.momento_de(str(datos.get("publishedAt", "")))
        if not mediana or not publicado:
            continue
        vistas = _numero(v, "viewCount")
        multiplo = calculos.multiplo(vistas, mediana)
        if not calculos.entra_al_analisis(multiplo, str(minimo)):
            continue
        horas = Fraction(max(0, int((momento - publicado).total_seconds())), 3600)
        likes, comentarios = _numero(v, "likeCount"), _numero(v, "commentCount")
        puntaje = calculos.puntaje_short(vistas, horas, mediana, likes, comentarios, _duracion(v))
        filas.append(
            {
                "titulo": " ".join(str(datos.get("title", "")).split())[:200],
                "canal": " ".join(str(datos.get("channelTitle", "")).split())[:100],
                "descripcion": str(datos.get("description", ""))[:DESCRIPCION_MAX],
                "duracion_s": _duracion(v),
                "vistas": vistas,
                "me_gusta": likes,
                "comentarios": comentarios,
                "publicado": publicado.isoformat(),
                "multiplo": float(calculos.redondear(multiplo, 2)),
                "puntaje": float(puntaje),
                "link": f"https://www.youtube.com/shorts/{ident}",
                "nicho": int(bool(v.get("nicho"))),
            }
        )
    # primero se separa lo del nicho y luego se ordena por puntaje (usuario, 8 dic 2026)
    return sorted(filas, key=lambda f: (-f["nicho"], -f["puntaje"]))


def _guardar(con: sqlite3.Connection, filas: Sequence[Mapping[str, Any]], momento: datetime) -> None:
    columnas = ("titulo", "canal", "descripcion", "duracion_s", "vistas", "me_gusta", "comentarios",
                "publicado", "multiplo", "puntaje", "link", "nicho")  # fmt: skip
    marcas = ",".join("?" * (len(columnas) + 1))
    with con:  # todo o nada: si falla, quedan las anteriores
        con.execute("DELETE FROM tendencias")
        con.executemany(
            f"INSERT INTO tendencias({','.join(columnas)}, fecha) VALUES({marcas})",
            [(*(f[c] for c in columnas), momento.isoformat()) for f in filas],
        )


def reclasificar(con: sqlite3.Connection, cfg: Mapping[str, Any]) -> tuple[int, int]:
    """Vuelve a marcar lo ya guardado con el filtro de nicho, sin gastar cuota. (del nicho, total)."""
    filas = con.execute("SELECT id, titulo, descripcion FROM tendencias").fetchall()
    marcas = [int(del_nicho(str(f["titulo"]), str(f["descripcion"] or ""), cfg["tendencias"])) for f in filas]
    with con:
        con.executemany(
            "UPDATE tendencias SET nicho=? WHERE id=?",
            [(m, f["id"]) for m, f in zip(marcas, filas, strict=True)],
        )
    return sum(marcas), len(filas)


def titulos_del_nicho(con: sqlite3.Connection) -> list[str]:
    return [str(f["titulo"]) for f in con.execute("SELECT titulo FROM tendencias WHERE nicho=1")]


def anotar_comienzos(con: sqlite3.Connection, comienzos: Sequence[str], momento: datetime) -> None:
    """Cuántos Shorts del nicho llevan cada comienzo en esta búsqueda (para saber si una tendencia se apaga). Se
    guardan las 2 últimas búsquedas."""
    titulos = [t.lower() for t in titulos_del_nicho(con)]
    cuenta = {c.lower(): sum(c.lower() in t for t in titulos) for c in comienzos}
    try:
        previas = json.loads(leer_meta(con, CLAVE_COMIENZOS))
    except ValueError:
        previas = []
    previas = [p for p in previas if isinstance(p, dict)][-1:] + [
        {"cuando": momento.isoformat(), "cuenta": cuenta}
    ]
    poner_meta(con, CLAVE_COMIENZOS, json.dumps(previas, ensure_ascii=False))


def tendencia_viva(con: sqlite3.Connection, comienzo: str, minimo: int) -> bool:
    """Apagada solo si en las 2 últimas búsquedas con resultados su comienzo salió en menos de `minimo` Shorts del
    nicho. Sin datos (o con una sola búsqueda) sigue viva: es lo más seguro."""
    try:
        previas = json.loads(leer_meta(con, CLAVE_COMIENZOS))
    except ValueError:
        return True
    cuentas = [p.get("cuenta", {}) for p in previas if isinstance(p, dict)][-2:]
    clave = comienzo.lower()
    if len(cuentas) < 2 or any(clave not in c for c in cuentas):
        return True
    return any(int(c[clave]) >= minimo for c in cuentas)


def comienzos_de_formatos(con: sqlite3.Connection, t: Mapping[str, Any]) -> list[str]:
    """Los comienzos de las tendencias que usamos: los conocidos («in this town») y los de formatos aprobados."""
    aprobados = [
        str(f["comienzo"])
        for f in con.execute("SELECT comienzo FROM formatos_propuestos WHERE estado='aprobado'")
    ]
    return list(dict.fromkeys([*map(str, t["comienzos_conocidos"]), *aprobados]))


def hay_banco(raiz: Path = RAIZ) -> bool:
    """Si al banco de reserva (Fase 9) le queda alguna idea o algún guion sin usar."""
    r = banco.resumen(raiz)
    return r["ideas_libres"] + r["guiones_libres"] > 0


def actualizar(
    con: sqlite3.Connection,
    cfg: Mapping[str, Any],
    cliente: youtube.Cliente,
    momento: datetime,
    raiz: Path = RAIZ,
) -> Resumen:
    """Una búsqueda completa. Lanza `youtube.ErrorYouTube` (o `SinCuota`) sin borrar lo guardado."""
    t = cfg["tendencias"]
    minimo_multiplo = float(cfg["puntaje"]["multiplo_min_filtro"])
    limpiar_viejo(con, momento, int(t["conservar_dias"]))
    resumen = Resumen(momento.isoformat(timespec="seconds"), int(t["dias"]))
    shorts: dict[str, dict[str, Any]] = {}
    filas: list[dict[str, Any]] = []
    for dias in (int(t["dias"]), int(t["dias_ampliado"])):
        resumen.dias = dias
        try:
            encontrados, nuevos = _candidatos(cliente, t, momento - timedelta(days=dias))
            shorts |= nuevos
            canales = sorted({str(v["snippet"].get("channelId", "")) for v in shorts.values()})
            medianas = _medianas(con, cliente, canales, t, momento)
        except youtube.ErrorYouTube as e:
            if dias == int(t["dias"]):
                raise
            # la ampliación es un extra: si falla, vale lo de 7 días
            resumen.dias = int(t["dias"])
            resumen.avisos.append(f"No se pudo ampliar a {dias} días: {e}")
            break
        resumen.candidatos += encontrados
        resumen.shorts, resumen.canales = len(shorts), len(canales)
        filas = _puntuar(shorts, medianas, minimo_multiplo, momento)
        if sum(f["nicho"] for f in filas) >= int(t["minimo"]):  # el mínimo cuenta solo lo del nicho
            break
    resumen.entran = len(filas)
    resumen.del_nicho = sum(f["nicho"] for f in filas)
    resumen.busquedas, resumen.unidades = cliente.gastado["busquedas"], cliente.gastado["unidades"]
    if resumen.del_nicho < int(t["minimo"]):
        if not hay_banco(raiz):
            respaldo = "el banco de reserva todavía no existe (Fase 9): sigo con lo que hay"
        elif banco.activo(cfg):
            respaldo = "se usa el banco de reserva"
        else:
            respaldo = "el banco de reserva está guardado (se enciende al volver a Pro): sigo con lo que hay"
        resumen.avisos.append(f"Solo {resumen.del_nicho} Shorts del nicho pasaron el filtro; {respaldo}.")
    if filas:
        _guardar(con, filas, momento)
        # el detector solo ve lo del nicho: lo de otros temas no llega a las ideas
        formatos.detectar(con, [f["titulo"] for f in filas if f["nicho"]], t["comienzos_conocidos"], momento)
        anotar_comienzos(con, comienzos_de_formatos(con, t), momento)
    poner_meta(con, CLAVE_ULTIMA, json.dumps(asdict(resumen), ensure_ascii=False))
    poner_meta(con, CLAVE_ERROR, "")
    return resumen
