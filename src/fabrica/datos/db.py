"""Base de datos SQLite (modo WAL). Todas las consultas llevan parámetros."""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

from fabrica.config import RAIZ, ahora

RUTA_DB = RAIZ / "datos.db"
RUTA_DB_DEMO = RAIZ / "datos_demo.db"
VERSION_ESQUEMA = 1

# Los cálculos devuelven Decimal y Fraction; SQLite los guarda como texto exacto.
sqlite3.register_adapter(Decimal, str)
sqlite3.register_adapter(Fraction, lambda f: f"{f.numerator}/{f.denominator}")

ESQUEMA = """
CREATE TABLE IF NOT EXISTS videos(
  id INTEGER PRIMARY KEY, titulo TEXT NOT NULL, estado TEXT NOT NULL, paso TEXT,
  formato TEXT, tipo_final TEXT, personaje TEXT, escenario TEXT, poder TEXT,
  musica TEXT, arranque TEXT, creado TEXT NOT NULL,
  conservar INTEGER NOT NULL DEFAULT 0 CHECK (conservar IN (0,1)),
  link TEXT, motivo TEXT, carpeta TEXT, programado TEXT);
CREATE TABLE IF NOT EXISTS ideas(
  id INTEGER PRIMARY KEY, titulo TEXT NOT NULL UNIQUE, formato TEXT, puntaje TEXT,
  creada TEXT NOT NULL, usada INTEGER NOT NULL DEFAULT 0 CHECK (usada IN (0,1)));
CREATE TABLE IF NOT EXISTS llamadas(
  id INTEGER PRIMARY KEY, fecha TEXT NOT NULL, tarea TEXT NOT NULL, modelo TEXT,
  tokens_in INTEGER NOT NULL CHECK (tokens_in >= 0),
  tokens_out INTEGER NOT NULL CHECK (tokens_out >= 0),
  costo_usd TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tendencias(
  id INTEGER PRIMARY KEY, titulo TEXT NOT NULL, canal TEXT, vistas INTEGER,
  multiplo REAL, puntaje REAL, link TEXT, fecha TEXT NOT NULL,
  descripcion TEXT, duracion_s INTEGER, me_gusta INTEGER, comentarios INTEGER, publicado TEXT, nicho INTEGER);
CREATE TABLE IF NOT EXISTS medianas(
  canal TEXT PRIMARY KEY, mediana TEXT, shorts INTEGER NOT NULL, fecha TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS medianas_largos(
  canal TEXT PRIMARY KEY, mediana TEXT, videos INTEGER NOT NULL, fecha TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tendencias_largos(
  link TEXT PRIMARY KEY, titulo TEXT NOT NULL, canal TEXT, descripcion TEXT, duracion_s INTEGER, vistas INTEGER,
  multiplo REAL, nicho INTEGER, fecha TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS formas_largo(
  id INTEGER PRIMARY KEY, comienzo TEXT NOT NULL UNIQUE, cuantos INTEGER NOT NULL,
  estado TEXT NOT NULL DEFAULT 'detectada'
    CHECK (estado IN ('detectada','en_prueba','defecto','alternativa','pausada','descartada')),
  episodios INTEGER NOT NULL DEFAULT 0, alargada INTEGER NOT NULL DEFAULT 0, fecha TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cuota_youtube(
  dia TEXT NOT NULL, bolsa TEXT NOT NULL CHECK (bolsa IN ('busquedas','unidades')),
  gastado INTEGER NOT NULL CHECK (gastado >= 0), PRIMARY KEY (dia, bolsa));
CREATE TABLE IF NOT EXISTS formatos_propuestos(
  id INTEGER PRIMARY KEY, comienzo TEXT NOT NULL UNIQUE, cuantos INTEGER NOT NULL,
  estado TEXT NOT NULL DEFAULT 'detectado' CHECK (estado IN ('detectado','escrito','aprobado','descartado')),
  nombre TEXT, texto TEXT, fecha TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS memoria_guiones(
  id INTEGER PRIMARY KEY, clave TEXT NOT NULL, version INTEGER NOT NULL CHECK (version >= 1),
  titulo TEXT NOT NULL, formato TEXT, tecnicas TEXT NOT NULL DEFAULT '[]', tipo_gancho TEXT, narra TEXT,
  palabras INTEGER, accion_s INTEGER, duracion_s REAL,
  notas TEXT, paso_critico INTEGER CHECK (paso_critico IN (0,1)), edad_publico INTEGER,
  reescrituras INTEGER NOT NULL DEFAULT 0 CHECK (reescrituras >= 0), motivo_reescritura TEXT,
  decision TEXT NOT NULL DEFAULT 'pendiente' CHECK (decision IN ('pendiente','aprobado','rechazado')),
  motivo_decision TEXT, fecha_decision TEXT, resultados TEXT, archivo TEXT, creado TEXT NOT NULL, elementos TEXT,
  UNIQUE (clave, version));
CREATE TABLE IF NOT EXISTS votos(
  id INTEGER PRIMARY KEY, video_id INTEGER NOT NULL REFERENCES videos(id),
  origen TEXT NOT NULL CHECK (origen IN ('usuario','resultado')), bueno INTEGER NOT NULL CHECK (bueno IN (0,1)),
  motivos TEXT NOT NULL DEFAULT '[]', linea TEXT NOT NULL DEFAULT '', promedio REAL, formato TEXT, fecha TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS resultados(
  video_id INTEGER PRIMARY KEY REFERENCES videos(id), visto_pct REAL NOT NULL CHECK (visto_pct BETWEEN 0 AND 100),
  vistas INTEGER NOT NULL DEFAULT 0 CHECK (vistas >= 0), publicado TEXT NOT NULL, fecha TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cambios(
  id INTEGER PRIMARY KEY, fecha TEXT NOT NULL, tipo TEXT NOT NULL CHECK (tipo IN ('umbral','formato','leccion')),
  clave TEXT NOT NULL, antes TEXT NOT NULL, despues TEXT NOT NULL, motivo TEXT NOT NULL,
  deshecho TEXT, motivo_deshecho TEXT);
CREATE TABLE IF NOT EXISTS meta(clave TEXT PRIMARY KEY, valor TEXT NOT NULL);
"""


class BaseDatosError(Exception):
    """Problema con la base de datos, con mensaje para mostrar en pantalla."""


COLUMNAS_NUEVAS = {
    "memoria_guiones": {"elementos": "TEXT"},
    # bolsa de ideas: la idea entera (JSON), el comienzo de su tendencia, libre/usada/caducada y en qué video salió
    "ideas": {"datos": "TEXT", "tendencia": "TEXT", "estado": "TEXT", "usada_en": "TEXT"},
    "videos": {"carpeta": "TEXT", "programado": "TEXT"},
    "tendencias": {
        "descripcion": "TEXT",
        "duracion_s": "INTEGER",
        "me_gusta": "INTEGER",
        "comentarios": "INTEGER",
        "publicado": "TEXT",
        "nicho": "INTEGER",
    },
}


def _agregar_columnas(con: sqlite3.Connection) -> None:
    """Bases creadas antes de una columna nueva: se la agrega sin tocar lo que ya hay."""
    for tabla, nuevas in COLUMNAS_NUEVAS.items():
        columnas = {f["name"] for f in con.execute(f"PRAGMA table_info({tabla})")}
        for columna, tipo in nuevas.items():
            if columna not in columnas:
                con.execute(f"ALTER TABLE {tabla} ADD COLUMN {columna} {tipo}")
                con.commit()


def conectar(ruta: Path | str = RUTA_DB) -> sqlite3.Connection:
    try:
        con = sqlite3.connect(ruta, timeout=30)
    except sqlite3.Error as e:
        raise BaseDatosError(f"No puedo abrir la base de datos: {e}") from e
    try:
        con.row_factory = sqlite3.Row
        modo = con.execute("PRAGMA journal_mode=WAL").fetchone()[0]
        if str(ruta) != ":memory:" and modo.lower() != "wal":
            raise BaseDatosError(
                f"La base de datos no quedó en modo WAL (quedó en {modo}). Guárdala en un disco local."
            )
        con.execute("PRAGMA foreign_keys=ON")
        con.executescript(ESQUEMA)
        _agregar_columnas(con)
        fila = con.execute("SELECT valor FROM meta WHERE clave='version_esquema'").fetchone()
        if fila is None:
            con.execute(
                "INSERT INTO meta(clave, valor) VALUES('version_esquema', ?)", (str(VERSION_ESQUEMA),)
            )
        elif int(fila["valor"]) != VERSION_ESQUEMA:
            raise BaseDatosError(
                f"La base de datos es de otra versión ({fila['valor']}). Haz una copia y pide la migración."
            )
        con.commit()
    except (sqlite3.Error, BaseDatosError) as e:
        con.close()
        if isinstance(e, BaseDatosError):
            raise
        raise BaseDatosError(f"La base de datos no responde: {e}") from e
    return con


_LLAMADAS_DE_ESTE_PROGRAMA = 0


def registrar_llamada(
    con: sqlite3.Connection,
    tarea: str,
    modelo: str,
    tokens_in: int,
    tokens_out: int,
    costo_usd: Decimal | str | float,
) -> None:
    global _LLAMADAS_DE_ESTE_PROGRAMA
    con.execute(
        "INSERT INTO llamadas(fecha, tarea, modelo, tokens_in, tokens_out, costo_usd) VALUES(?,?,?,?,?,?)",
        (ahora().isoformat(), tarea, modelo, tokens_in, tokens_out, str(costo_usd)),
    )
    con.commit()
    _LLAMADAS_DE_ESTE_PROGRAMA += 1


def llamadas_de_este_programa() -> int:
    """Las llamadas que registró ESTE programa desde que arrancó. El presupuesto de un video se cuenta con esto y
    no con el total del día: si otro programa escribe a la vez, sus llamadas no son de este video (11 dic 2026:
    un guion de la tanda 21 se quedó sin presupuesto tras una sola llamada suya por las de otra escritura)."""
    return _LLAMADAS_DE_ESTE_PROGRAMA


def llamadas_hoy(con: sqlite3.Connection) -> int:
    hoy = ahora().date().isoformat()
    fila = con.execute("SELECT COUNT(*) AS n FROM llamadas WHERE substr(fecha,1,10)=?", (hoy,)).fetchone()
    return int(fila["n"])


def listar_videos(con: sqlite3.Connection, limite: int = 50) -> list[sqlite3.Row]:
    return con.execute("SELECT * FROM videos ORDER BY id DESC LIMIT ?", (limite,)).fetchall()


def sembrar_demo(con: sqlite3.Connection) -> None:
    """Datos de ejemplo. Solo se permite en la base de demostración, nunca en la de producción."""
    ruta = con.execute("PRAGMA database_list").fetchone()["file"]
    if ruta and Path(ruta).resolve() == RUTA_DB.resolve():
        raise BaseDatosError("Los datos de demostración no se pueden guardar en la base real.")
    if con.execute("SELECT COUNT(*) AS n FROM videos").fetchone()["n"]:
        return
    t = ahora().isoformat()
    videos = [
        (
            "My boss became a potato for 10 seconds",
            "Listo",
            "Edición",
            "poder raro",
            "se vuelve en su contra",
            "Mango",
            "Oficina",
        ),
        (
            "The group chat that ruined Friday",
            "Listo",
            "Edición",
            "malentendido",
            "sale mejor",
            "Kiwi",
            "Salón",
        ),
        (
            "Who can hold a grudge longer?",
            "Revisar",
            "Revisión automática",
            "reto",
            "empate",
            "Berry",
            "Parque",
        ),
        ("POV: Lemon cooks dinner", "En producción", "Voz", "POV", "giro absurdo", "Lemon", "Cocina"),
    ]
    for titulo, estado, paso, formato, final, personaje, lugar in videos:
        con.execute(
            "INSERT INTO videos(titulo, estado, paso, formato, tipo_final, personaje, escenario, creado, motivo)"
            " VALUES(?,?,?,?,?,?,?,?,'demo')",
            (titulo, estado, paso, formato, final, personaje, lugar, t),
        )
    tendencias = [
        ("He stopped time to avoid homework", "DemoCanal A", 1_800_000, 4.2, 78.4),
        ("My dad's weird superpower", "DemoCanal B", 900_000, 3.1, 61.0),
        ("School drama in 30 seconds", "DemoCanal C", 450_000, 2.4, 44.7),
    ]
    for titulo, canal, vistas, mult, punt in tendencias:
        con.execute(
            "INSERT INTO tendencias(titulo, canal, vistas, multiplo, puntaje, link, fecha, nicho)"
            " VALUES(?,?,?,?,?,?,?,1)",
            (titulo, canal, vistas, mult, punt, "(demostración)", t),
        )
    con.commit()
