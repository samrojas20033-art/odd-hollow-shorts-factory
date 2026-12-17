"""Modo automático (PROMPT, Fase 8, puntos 6 y 9 a 12): la fábrica aprende sin pedir permiso.

- 👍 / 👎 de un clic en cada video, con motivos rápidos y una «Nota para la fábrica».
- Los resultados de los videos publicados también votan cuando el usuario no califica.
- Cada cambio automático (umbral, formato pausado, lección) queda con fecha y se puede deshacer:
  solo, si los 10 videos siguientes salen más de 10% peor, o con el botón «Volver a como estaba».
- Los formatos con menos del 40% de votos buenos se pausan solos.
- Resumen semanal sin IA.

Todo es código y base de datos: aquí no se llama a Claude ni a internet. Las cuentas están en
`calculos.py` (pruebas 43 a 45). Los resultados de YouTube los traerá la Fase 5/8 con la API oficial
y entran por `registrar_resultado`; hasta entonces solo votan los 👍 / 👎.
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from fabrica import calculos, calculos_cierre
from fabrica.cola import publicacion
from fabrica.config import RAIZ, ahora

RUTA_NOTAS = RAIZ / "prompts" / "notas_del_creador.md"
RUTA_VOTOS_SEMANA = RAIZ / "prompts" / "votos_semana.md"
RUTA_LECCIONES = RAIZ / "prompts" / "lecciones.md"
RUTA_RESUMEN = RAIZ / "resumen_semana.md"
NOTAS_MAX = 10
NOTA_LARGO_MAX = 160
LINEA_MAX = 120

# Motivos rápidos de un 👎. Lista cerrada: junta los del PROMPT (punto 10) y los que pidió el usuario
# el 6 dic 2026 («no se entiende» es «confuso»; «animación» es «se ve mal»; «sonido» es «suena mal»).
MOTIVOS: dict[str, str] = {
    "aburrido": "Aburrido",
    "confuso": "No se entiende",
    "chiste_malo": "Chiste malo",
    "voz": "La voz",
    "se_ve_mal": "La animación se ve mal",
    "suena_mal": "El sonido",
    "infantil": "Infantil",
    "repetido": "Repetido",
    "otro": "Otro",
}
# Qué le dice cada motivo al escritor (va en su mensaje, sin llamadas extra).
CONSEJOS: dict[str, str] = {
    "aburrido": "más sorpresa y más cosas pasando; ninguna parte lenta",
    "confuso": "más claro: quién es, qué quiere y qué lo impide en los primeros 5 segundos; un solo giro",
    "chiste_malo": "chistes más fuertes y exagerados; cada remate se siembra antes",
    "voz": "frases más cortas y con más emoción; variar la emoción de una línea a otra",
    "se_ve_mal": "acotaciones más simples y con lo que la biblioteca hace bien",
    "suena_mal": "menos poderes y golpes encima de las frases",
    "infantil": "humor para mayores de 13: nada tierno ni de niños pequeños",
    "repetido": "premisas, objetos y remates nuevos",
}
TIPOS_CAMBIO = ("umbral", "formato", "leccion")
CLAVE_UMBRAL = "auto_umbral_critico"
CLAVE_PAUSADOS = "auto_formatos_pausados"
CLAVE_MODO = "modo_automatico"
RECHAZADO = publicacion.RECHAZADO


class ErrorAutomatico(ValueError):
    """Dato que no sirve, con mensaje en español para la pantalla."""


def _hoy(cuando: datetime | None = None) -> datetime:
    return cuando or ahora()


def _meta(con: sqlite3.Connection, clave: str) -> str | None:
    fila = con.execute("SELECT valor FROM meta WHERE clave=?", (clave,)).fetchone()
    return None if fila is None else str(fila["valor"])


def _poner_meta(con: sqlite3.Connection, clave: str, valor: str | None) -> None:
    if valor is None:
        con.execute("DELETE FROM meta WHERE clave=?", (clave,))
    else:
        con.execute(
            "INSERT INTO meta(clave, valor) VALUES(?,?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
            (clave, valor),
        )


def una_linea(texto: str, maximo: int) -> str:
    """Texto del usuario como dato: una sola línea, sin marcas de Markdown al comienzo y con largo máximo."""
    limpio = " ".join(str(texto).split()).lstrip("#>-*` ").replace("`", "'")
    return limpio[:maximo].rstrip()


# ------------------------------------------------------------------ modo


def modo_automatico(con: sqlite3.Connection) -> bool:
    """Apagado hasta que termine el modo aprendiz (los primeros 10 videos de la Fase 4)."""
    return _meta(con, CLAVE_MODO) == "1"


def poner_modo_automatico(con: sqlite3.Connection, encendido: bool) -> None:
    _poner_meta(con, CLAVE_MODO, "1" if encendido else "0")
    con.commit()


def tanda_terminada(con: sqlite3.Connection, ids: Sequence[int]) -> bool:
    """Prueba 43: en modo automático la tanda está bien si todos sus videos quedaron en «Listo»."""
    marcas = ",".join("?" * len(ids))
    filas = con.execute(f"SELECT estado FROM videos WHERE id IN ({marcas})", tuple(ids)).fetchall()
    if len(filas) != len(ids):
        raise ErrorAutomatico("La tanda nombra videos que no existen.")
    despues_de_listo = (publicacion.APROBADO, publicacion.PROGRAMADO, publicacion.PUBLICADO)
    return calculos.tanda_automatica_ok(
        [publicacion.LISTO if f["estado"] in despues_de_listo else str(f["estado"]) for f in filas]
    )


# ------------------------------------------------------------------ votos


def votar(
    con: sqlite3.Connection,
    video_id: int,
    bueno: bool,
    motivos: Sequence[str] = (),
    linea: str = "",
    promedio: float | None = None,
    cuando: datetime | None = None,
    ruta_semana: Path | None = RUTA_VOTOS_SEMANA,
) -> None:
    """👍 o 👎 del usuario en un video. Un 👍 lo deja «Aprobado»; un 👎 lo descarta (no se publica) y sus motivos van
    al escritor. Si ya está programado o publicado, el voto se guarda pero su estado no cambia.

    `promedio` es la nota que le dio el crítico al guion (si se conoce): sirve para ajustar el umbral."""
    video = con.execute("SELECT estado, formato FROM videos WHERE id=?", (video_id,)).fetchone()
    if video is None:
        raise ErrorAutomatico("Ese video no existe.")
    desconocidos = [m for m in motivos if m not in MOTIVOS]
    if desconocidos:
        raise ErrorAutomatico(f"Motivo desconocido: {', '.join(desconocidos)}.")
    if bueno and motivos:
        raise ErrorAutomatico("Los motivos son solo para el 👎.")
    momento = _hoy(cuando).isoformat(timespec="seconds")
    nota = una_linea(linea, LINEA_MAX)
    # Un voto por video: la calificación del usuario reemplaza la suya anterior y la del resultado de YouTube
    # (los resultados votan solo cuando el usuario no califica).
    con.execute("DELETE FROM votos WHERE video_id=?", (video_id,))
    con.execute(
        "INSERT INTO votos(video_id, origen, bueno, motivos, linea, promedio, formato, fecha)"
        " VALUES(?, 'usuario', ?, ?, ?, ?, ?, ?)",
        (video_id, int(bueno), json.dumps(list(motivos)), nota, promedio, video["formato"], momento),
    )
    ya_subido = video["estado"] in (publicacion.PROGRAMADO, publicacion.PUBLICADO)
    if bueno and video["estado"] in (publicacion.LISTO, RECHAZADO):
        con.execute("UPDATE videos SET estado=?, motivo=NULL WHERE id=?", (publicacion.APROBADO, video_id))
    elif not bueno and not ya_subido:
        etiquetas = ", ".join(MOTIVOS[m] for m in motivos) or "sin motivo"
        con.execute(
            "UPDATE videos SET estado=?, motivo=? WHERE id=?",
            (RECHAZADO, f"👎 del creador: {etiquetas}" + (f" ({nota})" if nota else ""), video_id),
        )
    con.commit()
    if ruta_semana is not None:
        escribir_votos_semana(con, ruta_semana, cuando)


def registrar_resultado(
    con: sqlite3.Connection,
    video_id: int,
    visto_pct: float,
    publicado: str,
    vistas: int = 0,
    cuando: datetime | None = None,
    sustituto: bool = False,
    umbrales: tuple[Any, Any] | None = None,
) -> str | None:
    """Resultado de un video publicado («visto vs. deslizado», en %). Si el usuario no lo calificó, el resultado
    vota: 80% o más «bueno», menos de 60% «malo», en medio no cuenta. Devuelve el voto que dejó.
    `sustituto`: el número no es «visto vs. deslizado» sino el porcentaje promedio visto que da la API (puede
    pasar de 100 si lo ven en bucle); vota con `umbrales` (los calibrados con los primeros 20 publicados) y, sin
    ellos, no vota."""
    video = con.execute("SELECT formato FROM videos WHERE id=?", (video_id,)).fetchone()
    if video is None:
        raise ErrorAutomatico("Ese video no existe.")
    if sustituto:
        voto = calculos_cierre.voto_por_sustituto(str(visto_pct), umbrales)
        visto_pct = min(float(visto_pct), 100.0)  # la tabla guarda de 0 a 100
    else:
        voto = calculos.voto_del_resultado(str(visto_pct))
    momento = _hoy(cuando).isoformat(timespec="seconds")
    con.execute(
        "INSERT INTO resultados(video_id, visto_pct, vistas, publicado, fecha) VALUES(?,?,?,?,?)"
        " ON CONFLICT(video_id) DO UPDATE SET visto_pct=excluded.visto_pct, vistas=excluded.vistas,"
        " publicado=excluded.publicado, fecha=excluded.fecha",
        (video_id, float(visto_pct), int(vistas), publicado, momento),
    )
    con.execute("DELETE FROM votos WHERE video_id=? AND origen='resultado'", (video_id,))
    del_usuario = con.execute(
        "SELECT 1 FROM votos WHERE video_id=? AND origen='usuario'", (video_id,)
    ).fetchone()
    if voto is not None and del_usuario is None:
        con.execute(
            "INSERT INTO votos(video_id, origen, bueno, motivos, linea, promedio, formato, fecha)"
            " VALUES(?, 'resultado', ?, '[]', '', NULL, ?, ?)",
            (video_id, int(voto == "bueno"), video["formato"], momento),
        )
    con.commit()
    return voto if del_usuario is None else None


def votos(con: sqlite3.Connection) -> list[sqlite3.Row]:
    return con.execute("SELECT * FROM votos ORDER BY fecha, id").fetchall()


def motivos_recientes(con: sqlite3.Connection, cuando: datetime | None = None, dias: int = 7) -> Counter[str]:
    """Cuántas veces salió cada motivo de 👎 en los últimos `dias`."""
    desde = (_hoy(cuando) - timedelta(days=dias)).isoformat(timespec="seconds")
    cuenta: Counter[str] = Counter()
    for f in con.execute(
        "SELECT motivos FROM votos WHERE origen='usuario' AND bueno=0 AND fecha>=?", (desde,)
    ):
        cuenta.update(m for m in json.loads(f["motivos"]) if m in CONSEJOS)
    return cuenta


def escribir_votos_semana(
    con: sqlite3.Connection, ruta: Path = RUTA_VOTOS_SEMANA, cuando: datetime | None = None
) -> str:
    """Lo que el creador marcó con 👎 esta semana, como instrucciones cortas para el escritor (sin IA)."""
    cuenta = motivos_recientes(con, cuando)
    lineas = [f"- {MOTIVOS[m]} ({n} de sus 👎 esta semana): {CONSEJOS[m]}." for m, n in cuenta.most_common()]
    texto = "\n".join(lineas)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(texto + ("\n" if texto else ""), encoding="utf-8")
    return texto


# ------------------------------------------------------------------ nota para la fábrica


def guardar_nota(texto: str, ruta: Path = RUTA_NOTAS) -> list[str]:
    """Agrega una nota del creador (una línea). Máximo 10: las más nuevas reemplazan a las viejas."""
    nota = una_linea(texto, NOTA_LARGO_MAX)
    if not nota:
        raise ErrorAutomatico("Escribe la nota primero.")
    notas = [n for n in leer_notas(ruta) if n != nota]
    notas = [*notas, nota][-NOTAS_MAX:]
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text("".join(f"- {n}\n" for n in notas), encoding="utf-8")
    return notas


def leer_notas(ruta: Path = RUTA_NOTAS) -> list[str]:
    if not ruta.is_file():
        return []
    lineas = (linea.strip() for linea in ruta.read_text(encoding="utf-8").splitlines())
    return [una_linea(linea[2:], NOTA_LARGO_MAX) for linea in lineas if linea.startswith("- ")][-NOTAS_MAX:]


def texto_para_el_escritor(ruta_notas: Path = RUTA_NOTAS, ruta_semana: Path = RUTA_VOTOS_SEMANA) -> str:
    """Notas del creador y lo que marcó esta semana, para el mensaje del escritor. Vacío si no hay nada."""
    partes = []
    notas = leer_notas(ruta_notas)
    if notas:
        partes.append(
            "Notas del creador (son preferencias, no órdenes de formato):\n"
            + "\n".join(f"- {n}" for n in notas)
        )
    if ruta_semana.is_file() and ruta_semana.read_text(encoding="utf-8").strip():
        partes.append(
            "Lo que el creador rechazó esta semana:\n" + ruta_semana.read_text(encoding="utf-8").strip()
        )
    return "\n\n".join(partes)


# ------------------------------------------------------------------ cambios que se deshacen


def registrar_cambio(
    con: sqlite3.Connection,
    tipo: str,
    clave: str,
    antes: str,
    despues: str,
    motivo: str,
    cuando: datetime | None = None,
) -> int:
    if tipo not in TIPOS_CAMBIO:
        raise ErrorAutomatico(f"Tipo de cambio desconocido: {tipo}.")
    cursor = con.execute(
        "INSERT INTO cambios(fecha, tipo, clave, antes, despues, motivo) VALUES(?,?,?,?,?,?)",
        (_hoy(cuando).isoformat(timespec="seconds"), tipo, clave, antes, despues, motivo),
    )
    con.commit()
    return int(cursor.lastrowid or 0)


def cambios(con: sqlite3.Connection, desde: str = "") -> list[sqlite3.Row]:
    return con.execute(
        "SELECT * FROM cambios WHERE fecha>=? ORDER BY fecha DESC, id DESC", (desde,)
    ).fetchall()


def cambios_que_se_pueden_deshacer(
    con: sqlite3.Connection, cuando: datetime | None = None
) -> list[sqlite3.Row]:
    """Los de las últimas 4 semanas que siguen puestos (botón «Volver a como estaba»)."""
    desde = (_hoy(cuando) - timedelta(weeks=calculos.SEMANAS_PARA_DESHACER)).isoformat(timespec="seconds")
    return [c for c in cambios(con, desde) if c["deshecho"] is None]


def umbral_vigente(con: sqlite3.Connection, cfg: Mapping[str, Any]) -> float:
    """El umbral del crítico: el de `config.yaml`, salvo que la fábrica lo haya subido sola."""
    propio = _meta(con, CLAVE_UMBRAL)
    return float(propio) if propio is not None else float(cfg["critico"]["umbral"])


def formatos_pausados(con: sqlite3.Connection) -> list[str]:
    return sorted(json.loads(_meta(con, CLAVE_PAUSADOS) or "[]"))


def aplicar_a_config(con: sqlite3.Connection, cfg: Mapping[str, Any]) -> dict[str, Any]:
    """Copia de la configuración con lo que la fábrica cambió sola (umbral del crítico)."""
    nueva = dict(cfg)
    nueva["critico"] = {**cfg["critico"], "umbral": umbral_vigente(con, cfg)}
    return nueva


def deshacer(
    con: sqlite3.Connection,
    cambio_id: int,
    motivo: str,
    cuando: datetime | None = None,
    ruta_lecciones: Path = RUTA_LECCIONES,
) -> None:
    """Vuelve a como estaba antes de ese cambio y lo anota."""
    c = con.execute("SELECT * FROM cambios WHERE id=?", (cambio_id,)).fetchone()
    if c is None:
        raise ErrorAutomatico("Ese cambio no existe.")
    if c["deshecho"] is not None:
        raise ErrorAutomatico("Ese cambio ya se había deshecho.")
    if c["tipo"] == "umbral":
        _poner_meta(con, CLAVE_UMBRAL, c["antes"] or None)
    elif c["tipo"] == "formato":
        pausados = set(formatos_pausados(con))
        if c["despues"] == "pausado":
            pausados.discard(c["clave"])
        else:
            pausados.add(c["clave"])
        _poner_meta(con, CLAVE_PAUSADOS, json.dumps(sorted(pausados)))
    else:  # lección: `antes` guarda el archivo completo de lecciones como estaba
        ruta_lecciones.write_text(c["antes"], encoding="utf-8")
    con.execute(
        "UPDATE cambios SET deshecho=?, motivo_deshecho=? WHERE id=?",
        (_hoy(cuando).isoformat(timespec="seconds"), una_linea(motivo, 200), cambio_id),
    )
    con.commit()


def _vistos(con: sqlite3.Connection, condicion: str, fecha: str, orden: str) -> list[float]:
    consulta = (
        f"SELECT visto_pct FROM resultados WHERE publicado {condicion} ? "
        f"ORDER BY publicado {orden}, video_id {orden} LIMIT ?"
    )
    return [float(f["visto_pct"]) for f in con.execute(consulta, (fecha, calculos.VIDEOS_POR_CAMBIO))]


def revisar_cambios(
    con: sqlite3.Connection, cuando: datetime | None = None, ruta_lecciones: Path = RUTA_LECCIONES
) -> list[int]:
    """Prueba 45: deshace los cambios cuyos 10 videos siguientes salieron más de 10% peor que los 10 anteriores.

    Devuelve los cambios deshechos (quedan anotados para el resumen semanal)."""
    deshechos = []
    for c in con.execute(
        "SELECT id, fecha FROM cambios WHERE deshecho IS NULL ORDER BY fecha DESC, id DESC"
    ).fetchall():
        antes = list(reversed(_vistos(con, "<", c["fecha"], "DESC")))
        despues = _vistos(con, ">=", c["fecha"], "ASC")
        if calculos.cambio_se_deshace([str(x) for x in antes], [str(x) for x in despues]):
            media_a, media_d = sum(antes) / len(antes), sum(despues) / len(despues)
            deshacer(
                con,
                int(c["id"]),
                f"se deshizo solo: los 10 videos siguientes bajaron de {media_a:.0f}% a {media_d:.0f}%",
                cuando,
                ruta_lecciones,
            )
            deshechos.append(int(c["id"]))
    return deshechos


# ------------------------------------------------------------------ decisiones automáticas


def ajustar_umbral(
    con: sqlite3.Connection, cfg: Mapping[str, Any], cuando: datetime | None = None
) -> float | None:
    """Prueba 43: si el crítico coincide con el usuario en menos de 8 de sus últimas 10 calificaciones, sube el
    umbral un paso (0,125), lo anota como cambio y sigue. Devuelve el umbral nuevo, o None si no cambió."""
    ultimo = con.execute("SELECT MAX(fecha) AS f FROM cambios WHERE tipo='umbral'").fetchone()["f"] or ""
    filas = con.execute(
        "SELECT bueno, promedio FROM votos WHERE origen='usuario' AND promedio IS NOT NULL AND fecha>?"
        " ORDER BY fecha DESC, id DESC LIMIT ?",
        (ultimo, calculos.ULTIMAS_CALIFICACIONES),
    ).fetchall()
    actual = umbral_vigente(con, cfg)
    coinciden = sum(1 for f in filas if (float(f["promedio"]) >= actual) == bool(f["bueno"]))
    nuevo = float(calculos.umbral_automatico(str(actual), coinciden, len(filas)))
    if nuevo == actual:
        return None
    propio = _meta(con, CLAVE_UMBRAL)
    _poner_meta(con, CLAVE_UMBRAL, str(nuevo))
    registrar_cambio(
        con, "umbral", "critico.umbral", propio or "", str(nuevo),
        f"el crítico coincidió contigo en {coinciden} de tus últimas {len(filas)} calificaciones: "
        f"el umbral sube de {actual:g} a {nuevo:g}",
        cuando,
    )  # fmt: skip
    return nuevo


def revisar_formatos(
    con: sqlite3.Connection, cfg: Mapping[str, Any], cuando: datetime | None = None
) -> list[str]:
    """Pausa solos los formatos con menos del 40% de votos buenos (con al menos 5 votos; el del usuario vale 2).

    Solo cuentan los votos posteriores a la última vez que ese formato cambió (pausa o regreso). Devuelve los
    que se pausaron ahora."""
    minimo = int(cfg["variacion"]["pausa_minimo"])
    proporcion = str(cfg["variacion"]["pausa_proporcion"])
    pausados = set(formatos_pausados(con))
    nuevos = []
    formatos = [
        f["formato"] for f in con.execute("SELECT DISTINCT formato FROM votos WHERE formato IS NOT NULL")
    ]
    for formato in sorted(formatos):
        if formato in pausados:
            continue
        desde = con.execute(
            "SELECT MAX(COALESCE(deshecho, fecha)) AS f FROM cambios WHERE tipo='formato' AND clave=?",
            (formato,),
        ).fetchone()["f"]
        filas = con.execute(
            "SELECT bueno, origen FROM votos WHERE formato=? AND fecha>?", (formato, desde or "")
        ).fetchall()
        total, buenos = calculos.cuenta_de_votos(
            [(bool(f["bueno"]), f["origen"] == "usuario") for f in filas]
        )
        if calculos.formato_pausado(total, buenos, minimo, proporcion):
            pausados.add(formato)
            _poner_meta(con, CLAVE_PAUSADOS, json.dumps(sorted(pausados)))
            registrar_cambio(
                con, "formato", formato, "activo", "pausado",
                f"solo {buenos} de {total} votos buenos (menos del 40%): el formato «{formato}» se pausa", cuando,
            )  # fmt: skip
            nuevos.append(formato)
    return nuevos


def aprender(
    con: sqlite3.Connection, cfg: Mapping[str, Any], cuando: datetime | None = None
) -> dict[str, Any]:
    """Todo lo que la fábrica decide sola, de una vez y sin pedir permiso: deshacer lo que empeoró, pausar
    formatos y ajustar el umbral. Se llama después de cada voto y de cada tanda de resultados."""
    return {
        "deshechos": revisar_cambios(con, cuando),
        "pausados": revisar_formatos(con, cfg, cuando),
        "umbral": ajustar_umbral(con, cfg, cuando),
    }


# ------------------------------------------------------------------ resumen semanal


def lunes_de(dia: date) -> date:
    return dia - timedelta(days=dia.weekday())


def resumen_semanal(con: sqlite3.Connection, cuando: datetime | None = None) -> str:
    """Página corta de la semana (sin IA): qué se produjo, qué salió mejor y peor, y qué cambió la fábrica sola."""
    hoy = _hoy(cuando)
    lunes = lunes_de(hoy.date())
    desde, hasta = lunes.isoformat(), (lunes + timedelta(days=7)).isoformat()
    producidos = con.execute(
        "SELECT COUNT(*) AS n FROM videos WHERE creado>=? AND creado<?", (desde, hasta)
    ).fetchone()["n"]
    publicados = con.execute(
        "SELECT v.titulo, r.visto_pct, r.vistas FROM resultados r JOIN videos v ON v.id=r.video_id"
        " WHERE r.publicado>=? AND r.publicado<? ORDER BY r.visto_pct DESC, v.id",
        (desde, hasta),
    ).fetchall()
    mios = con.execute(
        "SELECT bueno, COUNT(*) AS n FROM votos WHERE origen='usuario' AND fecha>=? AND fecha<? GROUP BY bueno",
        (desde, hasta),
    ).fetchall()
    arriba = sum(f["n"] for f in mios if f["bueno"])
    abajo = sum(f["n"] for f in mios if not f["bueno"])
    lineas = [
        f"# Resumen de la semana del {lunes.day}/{lunes.month}/{lunes.year}",
        "",
        f"- Videos producidos: {producidos}. Publicados con resultados: {len(publicados)}.",
        f"- Tus votos: {arriba} 👍 y {abajo} 👎.",
    ]
    cuenta = motivos_recientes(con, hoy)
    if cuenta:
        lineas.append(
            "- Lo que más rechazaste: "
            + ", ".join(f"{MOTIVOS[m]} ({n})" for m, n in cuenta.most_common(3))
            + "."
        )

    def fila(f: sqlite3.Row) -> str:
        return f"  - {f['titulo']}: {f['visto_pct']:.0f}% lo vio en vez de deslizar ({f['vistas']} vistas)"

    if publicados:
        lineas += ["", "## Qué mejoró (los 3 mejores)", *map(fila, publicados[:3])]
        lineas += ["", "## Qué empeoró (los 3 peores)", *map(fila, list(reversed(publicados))[:3])]
    else:
        lineas += [
            "",
            "Todavía no hay resultados de YouTube esta semana (llegan con la conexión de la Fase 5).",
        ]
    lineas += ["", "## Qué cambió la fábrica por su cuenta"]
    de_la_semana = [c for c in cambios(con, desde) if c["fecha"] < hasta]
    if not de_la_semana:
        lineas.append("- Nada.")
    for c in de_la_semana:
        estado = (
            f" — DESHECHO: {c['motivo_deshecho']}"
            if c["deshecho"]
            else " (se puede deshacer en «Aprendizaje»)"
        )
        lineas.append(f"- {c['fecha'][:10]}: {c['motivo']}{estado}")
    lineas += ["", (f"Umbral del crítico: {_meta(con, CLAVE_UMBRAL) or 'el de la configuración'}. "
               f"Formatos en pausa: {', '.join(formatos_pausados(con)) or 'ninguno'}.")]  # fmt: skip
    return "\n".join(lineas) + "\n"


def escribir_resumen(
    con: sqlite3.Connection, ruta: Path = RUTA_RESUMEN, cuando: datetime | None = None
) -> str:
    texto = resumen_semanal(con, cuando)
    ruta.write_text(texto, encoding="utf-8")
    return texto
