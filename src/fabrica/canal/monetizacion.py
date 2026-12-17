"""Panel «Monetización» (PROMPT, sección 5 «Metas de monetización» y Fase 8): cuánto falta para cada meta de
YouTube, a qué ritmo va el canal y cuánto podría pagar. Solo lee lo que la lectura diaria ya guardó; no llama a
internet. Todas las cuentas usan las vistas con interacción (las «vistas calificadas»)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from fabrica import calculos
from fabrica.canal import estadisticas

DIAS_SHORTS = 90
DIAS_HORAS = 365
DIAS_RITMO = 7
LARGOS_POR_SEMANA = 2

# Valores anunciados para el 1 de febrero de 2027 (editables en `config.yaml` → `monetizacion.metas`).
METAS: dict[str, dict[str, int]] = {
    "socios": {"suscriptores": 1000, "vistas_shorts": 20_000_000, "horas_largos": 8000},
    "cobro_shorts": {"vistas_shorts": 10_000_000},
    "fans": {"suscriptores": 500, "videos": 3, "vistas_shorts": 3_000_000, "horas_largos": 3000},
}
NOMBRES = {
    "socios": "Entrar al Programa de Socios (ingresos por anuncios)",
    "cobro_shorts": "Cobrar cada mes los anuncios de Shorts",
    "fans": "Herramientas de apoyo de los fans (Super Thanks, membresías)",
}
ETIQUETAS = {
    "suscriptores": "Suscriptores",
    "videos": "Videos públicos en 90 días",
    "vistas_shorts": "Vistas calificadas de Shorts en 90 días",
    "horas_largos": "Horas vistas de videos largos en 12 meses",
}


@dataclass(frozen=True)
class Parte:
    clave: str
    etiqueta: str
    actual: float
    meta: int
    avance_pct: Decimal  # valor actual ÷ meta, con un decimal
    ritmo_necesario: int | None = None  # por día (solo en las metas de 90 días)
    ritmo_actual: int | None = None  # promedio diario de los últimos 7 días

    @property
    def cumplida(self) -> bool:
        return self.actual >= self.meta


@dataclass(frozen=True)
class Meta:
    clave: str
    nombre: str
    partes: tuple[Parte, ...]
    cumplida: bool


@dataclass(frozen=True)
class Resumen:
    suscriptores: int | None  # None = todavía no se ha leído (o el canal lo oculta)
    vistas_shorts: int
    horas_largos: float
    horas_largos_estimadas: bool  # True = la API no separó Shorts y largos: es una estimación
    metas: tuple[Meta, ...]
    ingreso_shorts: tuple[Decimal, Decimal]  # rango en US$ con las vistas de 90 días
    ingreso_largos: tuple[Decimal, Decimal]
    vistas_por_episodio: (
        int | None
    )  # para llegar a las horas de la meta en 12 meses; None = sin datos de largos
    avisos: tuple[str, ...] = field(default_factory=tuple)


def guardar_dato(con: sqlite3.Connection, clave: str, valor: float) -> None:
    estadisticas.preparar(con)
    con.execute("CREATE TABLE IF NOT EXISTS canal_datos(clave TEXT PRIMARY KEY, valor REAL NOT NULL)")
    con.execute("INSERT OR REPLACE INTO canal_datos(clave, valor) VALUES(?, ?)", (clave, float(valor)))
    con.commit()


def dato(con: sqlite3.Connection, clave: str) -> float | None:
    con.execute("CREATE TABLE IF NOT EXISTS canal_datos(clave TEXT PRIMARY KEY, valor REAL NOT NULL)")
    fila = con.execute("SELECT valor FROM canal_datos WHERE clave = ?", (clave,)).fetchone()
    return None if fila is None else float(fila[0])


def _suma(con: sqlite3.Connection, columna: str, tipo: str, desde: date) -> float:
    fila = con.execute(
        f"SELECT COALESCE(SUM({columna}), 0) FROM canal_dias WHERE tipo = ? AND dia >= ?",
        (tipo, desde.isoformat()),
    ).fetchone()
    return float(fila[0] or 0)


def _metas(cfg: dict[str, Any]) -> dict[str, dict[str, int]]:
    propias = (cfg.get("monetizacion") or {}).get("metas") or {}
    return {
        clave: {**base, **{k: int(v) for k, v in (propias.get(clave) or {}).items()}}
        for clave, base in METAS.items()
    }


def _cumple(clave: str, partes: dict[str, Parte]) -> bool:
    """Las metas con dos caminos: vistas de Shorts **o** horas de largos (más lo que siempre se exige)."""

    def ok(nombre: str) -> bool:
        return nombre in partes and partes[nombre].cumplida

    if clave == "cobro_shorts":
        return ok("vistas_shorts")
    siempre = ok("suscriptores") and (clave != "fans" or ok("videos"))
    return siempre and (ok("vistas_shorts") or ok("horas_largos"))


def resumen(con: sqlite3.Connection, cfg: dict[str, Any], hoy: date) -> Resumen:
    estadisticas.preparar(con)
    desde_90 = hoy - timedelta(days=DIAS_SHORTS)
    vistas_shorts = int(_suma(con, "vistas_con_interaccion", "shorts", desde_90))
    vistas_largos = int(_suma(con, "vistas_con_interaccion", "largos", desde_90))
    minutos_largos = _suma(con, "minutos", "largos", hoy - timedelta(days=DIAS_HORAS))
    vistas_largos_anio = _suma(con, "vistas_con_interaccion", "largos", hoy - timedelta(days=DIAS_HORAS))
    horas_largos = float(calculos.redondear(minutos_largos / 60, 1))
    ritmo_actual = int(
        calculos.redondear(
            _suma(con, "vistas_con_interaccion", "shorts", hoy - timedelta(days=DIAS_RITMO)) / DIAS_RITMO, 0
        )
    )
    suscriptores = dato(con, "suscriptores")
    videos = int(
        con.execute(
            "SELECT COUNT(*) FROM canal_videos WHERE privacidad = 'public' AND publicado >= ? "
            "AND carpeta IS NOT NULL AND carpeta != ''",  # solo videos de la fábrica (usuario, 12 dic 2026)
            (desde_90.isoformat(),),
        ).fetchone()[0]
    )
    valores: dict[str, float] = {
        "suscriptores": suscriptores or 0,
        "videos": videos,
        "vistas_shorts": vistas_shorts,
        "horas_largos": horas_largos,
    }
    metas: list[Meta] = []
    avisos: list[str] = []
    todas = _metas(cfg)
    for clave, exigido in todas.items():
        partes: dict[str, Parte] = {}
        for nombre, meta in exigido.items():
            de_90 = nombre == "vistas_shorts"
            partes[nombre] = Parte(
                nombre,
                ETIQUETAS[nombre],
                valores[nombre],
                meta,
                calculos.avance_pct(valores[nombre], meta),
                calculos.ritmo_diario_necesario(meta, DIAS_SHORTS) if de_90 else None,
                ritmo_actual if de_90 else None,
            )
        cumplida = _cumple(clave, partes)
        metas.append(Meta(clave, NOMBRES[clave], tuple(partes.values()), cumplida))
        if cumplida:
            avisos.append(
                f"¡Meta cumplida! «{NOMBRES[clave]}». Pídele a Claude que te guíe para solicitarla "
                "(AdSense y verificación en dos pasos)."
            )
    datos_cfg = cfg.get("monetizacion") or {}
    rpm_shorts = datos_cfg.get("rpm_shorts") or [0.01, 0.07]
    rpm_largos = datos_cfg.get("rpm_largos") or [1.0, 4.0]
    por_episodio: int | None = None
    if vistas_largos_anio > 0 and minutos_largos > 0:
        minutos_por_vista = minutos_largos / vistas_largos_anio
        episodios = LARGOS_POR_SEMANA * 52
        por_episodio = int(
            calculos.redondear(todas["socios"]["horas_largos"] * 60 / minutos_por_vista / episodios, 0)
        )
    return Resumen(
        None if suscriptores is None else int(suscriptores),
        vistas_shorts,
        horas_largos,
        bool(dato(con, "horas_estimadas")),
        tuple(metas),
        calculos.ingreso_estimado(vistas_shorts, rpm_shorts[0], rpm_shorts[1]),
        calculos.ingreso_estimado(vistas_largos, rpm_largos[0], rpm_largos[1]),
        por_episodio,
        tuple(avisos),
    )
