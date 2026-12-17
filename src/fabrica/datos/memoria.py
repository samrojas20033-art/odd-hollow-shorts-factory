"""Memoria de guiones (PROMPT, Fase 8, «Autoaprendizaje», punto 1). Sin IA.

Cada versión de un guion guarda su formato, técnicas, quién narra, medidas, las notas del crítico,
si pasó, cuántas reescrituras lleva y por qué, la decisión del usuario con su motivo y, si se publicó,
sus resultados. La base de datos no está en git: lo anotado durante la actualización de calidad vive en
`memoria/guiones.jsonl` (un registro por línea) y se carga con `importar`.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from fractions import Fraction
from pathlib import Path
from typing import Any

from fabrica import calculos
from fabrica.config import RAIZ, ahora
from fabrica.escritura import enfriamiento

RUTA_MEMORIA = RAIZ / "memoria" / "guiones.jsonl"
DECISIONES = ("pendiente", "aprobado", "rechazado")
NOTAS_8 = ("gancho", "conflicto", "causa_y_efecto", "sorpresas", "accion", "mostrar", "humor", "remate")
NOTAS_9 = ("claridad", *NOTAS_8)
NOTAS = (*NOTAS_9, "sin_sonido", "apuesta")
"""El crítico da 11 notas desde el 7 dic 2026; antes 9 (cambio de tono, 6 dic) y antes 8. Las viejas se conservan."""
_TEXTOS = (
    "formato",
    "tipo_gancho",
    "narra",
    "motivo_reescritura",
    "motivo_decision",
    "fecha_decision",
    "archivo",
)
_ENTEROS = ("palabras", "accion_s", "edad_publico")


class ErrorMemoria(ValueError):
    """Registro de la memoria de guiones mal formado, con mensaje para mostrar."""


def _texto(valor: Any, campo: str, maximo: int = 600) -> str | None:
    if valor is None:
        return None
    if not isinstance(valor, str) or len(valor) > maximo:
        raise ErrorMemoria(f"«{campo}» debe ser un texto de máximo {maximo} letras")
    return valor


def _entero(valor: Any, campo: str) -> int | None:
    if valor is None:
        return None
    if isinstance(valor, bool) or not isinstance(valor, int) or valor < 0:
        raise ErrorMemoria(f"«{campo}» debe ser un número entero de 0 en adelante")
    return valor


def validar(registro: Mapping[str, Any]) -> dict[str, Any]:
    """Devuelve el registro limpio o lanza ErrorMemoria diciendo qué campo está mal."""
    sobran = set(registro) - {
        "clave", "version", "titulo", "tecnicas", "duracion_s", "notas", "reescrituras",
        "decision", "resultados", "elementos", *_TEXTOS, *_ENTEROS,
    }  # fmt: skip
    if sobran:
        raise ErrorMemoria(f"Campos que no conozco: {', '.join(sorted(sobran))}")
    clave, titulo = registro.get("clave"), registro.get("titulo")
    if not isinstance(clave, str) or not clave or not isinstance(titulo, str) or not titulo:
        raise ErrorMemoria("Faltan «clave» o «titulo»")
    version = _entero(registro.get("version"), "version")
    if not version:
        raise ErrorMemoria("«version» empieza en 1")
    decision = registro.get("decision", "pendiente")
    if decision not in DECISIONES:
        raise ErrorMemoria(f"«decision» debe ser una de: {', '.join(DECISIONES)}")
    if decision != "pendiente" and not registro.get("motivo_decision"):
        raise ErrorMemoria("Una decisión del usuario lleva su motivo en una línea")
    tecnicas = registro.get("tecnicas", [])
    if not isinstance(tecnicas, list) or not all(isinstance(t, str) for t in tecnicas):
        raise ErrorMemoria("«tecnicas» es una lista de nombres")
    notas = registro.get("notas")
    paso = None
    if notas is not None:
        if not isinstance(notas, Mapping) or set(notas) not in (set(NOTAS), set(NOTAS_9), set(NOTAS_8)):
            raise ErrorMemoria(f"«notas» lleva exactamente: {', '.join(NOTAS)}")
        try:
            paso = calculos.critica_pasa([notas[n] for n in NOTAS if n in notas])
        except ValueError as e:
            raise ErrorMemoria(str(e)) from e
    duracion = registro.get("duracion_s")
    if duracion is not None and (isinstance(duracion, bool) or not isinstance(duracion, (int, float))):
        raise ErrorMemoria("«duracion_s» debe ser un número")
    elementos = registro.get("elementos")
    if elementos is not None and (
        not isinstance(elementos, Mapping)
        or set(elementos) - {*enfriamiento.CATEGORIAS, *enfriamiento.FORMAS}
        or not all(isinstance(v, list) and all(isinstance(e, str) for e in v) for v in elementos.values())
    ):
        raise ErrorMemoria(f"«elementos» lleva listas de textos en: {', '.join(enfriamiento.CATEGORIAS)}")
    resultados = registro.get("resultados")
    if resultados is not None and not isinstance(resultados, Mapping):
        raise ErrorMemoria("«resultados» lleva los datos de YouTube por nombre")
    limpio: dict[str, Any] = {
        "clave": clave,
        "version": version,
        "titulo": titulo,
        "tecnicas": json.dumps(tecnicas, ensure_ascii=False),
        "duracion_s": duracion,
        "notas": None if notas is None else json.dumps({n: notas[n] for n in NOTAS if n in notas}),
        "paso_critico": None if paso is None else int(paso),
        "reescrituras": _entero(registro.get("reescrituras", 0), "reescrituras"),
        "decision": decision,
        "resultados": None if resultados is None else json.dumps(dict(resultados), ensure_ascii=False),
        "elementos": None if elementos is None else json.dumps(dict(elementos), ensure_ascii=False),
    }
    for campo in _TEXTOS:
        limpio[campo] = _texto(registro.get(campo), campo)
    for campo in _ENTEROS:
        limpio[campo] = _entero(registro.get(campo), campo)
    return limpio


def guardar_guion(con: sqlite3.Connection, registro: Mapping[str, Any]) -> None:
    """Guarda o actualiza una versión de un guion (misma clave y versión = se actualiza)."""
    limpio = validar(registro)
    campos = list(limpio)
    con.execute(
        f"INSERT INTO memoria_guiones({', '.join(campos)}, creado) VALUES({', '.join('?' for _ in campos)}, ?)"
        " ON CONFLICT(clave, version) DO UPDATE SET "
        + ", ".join(f"{c}=excluded.{c}" for c in campos if c not in ("clave", "version")),
        (*limpio.values(), ahora().isoformat()),
    )
    con.commit()


def leer_registros(ruta: Path = RUTA_MEMORIA) -> list[dict[str, Any]]:
    registros = []
    for n, linea in enumerate(ruta.read_text(encoding="utf-8").splitlines(), 1):
        if not linea.strip():
            continue
        try:
            registros.append(json.loads(linea))
        except json.JSONDecodeError as e:
            raise ErrorMemoria(f"{ruta.name}, línea {n}: no es JSON válido ({e.msg})") from e
    return registros


def importar(con: sqlite3.Connection, ruta: Path = RUTA_MEMORIA) -> int:
    """Carga `memoria/guiones.jsonl` en la base de datos. Devuelve cuántos registros guardó."""
    registros = leer_registros(ruta)
    for r in registros:
        guardar_guion(con, r)
    return len(registros)


def _motivos_de_reescritura(rechazadas: list[Path], maximo: int = 600) -> str | None:
    """Los cambios que pidió el crítico en las versiones que no pasaron (para las lecciones semanales)."""
    motivos: list[str] = []
    for ruta in rechazadas:
        try:
            critica = json.loads(ruta.read_text(encoding="utf-8")).get("critica") or {}
        except (OSError, ValueError, AttributeError):
            continue
        motivos += [" ".join(str(c).split()) for c in critica.get("cambios") or []]
    texto = " | ".join(m for m in motivos if m)
    return texto[:maximo] or None


def anotar_video(
    con: sqlite3.Connection, carpeta: Path, ruta: Path = RUTA_MEMORIA, raiz: Path = RAIZ
) -> bool:
    """Deja un video terminado de la fábrica en la memoria (base y `guiones.jsonl`), para que cuente en el turno del
    narrador, la variedad y el enfriamiento. Rehacer el mismo video lo actualiza. False si no hay guion que anotar."""
    versiones = sorted(carpeta.glob("v[0-9]*.json"), key=lambda r: int(r.stem[1:]))
    guion = carpeta / "guion.json"
    if not versiones or not guion.is_file():
        return False
    version = json.loads(versiones[-1].read_text(encoding="utf-8"))
    d, c, m = version["datos"], version.get("critica") or {}, version.get("medidas") or {}
    numero = int(versiones[-1].stem[1:])
    frases = d.get("frases") or [{}]
    registro: dict[str, Any] = {
        "clave": carpeta.name,
        "version": numero,
        "titulo": d.get("titulo") or carpeta.name,
        "formato": d.get("formato"),
        "narra": frases[0].get("quien"),
        "tecnicas": d.get("tecnicas", []),
        "palabras": m.get("palabras"),
        "accion_s": m.get("accion_s"),
        "duracion_s": m.get("duracion_s"),
        "reescrituras": numero - 1,
        "motivo_reescritura": _motivos_de_reescritura(versiones[:-1]),
        "decision": "pendiente",
        "archivo": guion.resolve().relative_to(raiz.resolve()).as_posix()
        if guion.resolve().is_relative_to(raiz.resolve())
        else None,
    }
    if c:
        registro |= {"notas": c["notas"], "edad_publico": c["edad_aparente"], "elementos": c["elementos"]}
    anotados = [
        json.loads(linea)
        for linea in (ruta.read_text(encoding="utf-8").splitlines() if ruta.is_file() else [])
        if linea.strip()
    ]
    for antes in anotados:  # lo que el usuario ya dijo de este video no se borra al rehacerlo
        if antes["clave"] == carpeta.name and (
            antes.get("motivo_decision") or antes["decision"] != "pendiente"
        ):
            registro |= {
                k: antes[k] for k in ("decision", "motivo_decision", "fecha_decision") if antes.get(k)
            }
    guardar_guion(con, registro)
    previas = [json.dumps(a, ensure_ascii=False) for a in anotados if a["clave"] != carpeta.name]
    ruta.parent.mkdir(parents=True, exist_ok=True)
    nuevas = [*previas, json.dumps(registro, ensure_ascii=False)]
    ruta.write_text("\n".join(nuevas) + "\n", encoding="utf-8")
    return True


def listar(con: sqlite3.Connection, decision: str | None = None) -> list[sqlite3.Row]:
    if decision is None:
        return con.execute("SELECT * FROM memoria_guiones ORDER BY clave, version").fetchall()
    return con.execute(
        "SELECT * FROM memoria_guiones WHERE decision=? ORDER BY clave, version", (decision,)
    ).fetchall()


def historial_videos(con: sqlite3.Connection, hasta: str | None = None) -> list[dict[str, list[str]]]:
    """Lo que ya salió, un elemento por guion (su última versión), del más reciente al más viejo.

    Cuentan los guiones que el usuario no rechazó (de los rechazados solo cuenta `en_juego`: esa trama no vuelve enseguida). `hasta`: clave del guion que se está escribiendo (y los
    posteriores), que no cuentan. Los que no tienen `elementos` se saltan: no se sabe qué tenían."""
    filas = con.execute(
        "SELECT m.clave, m.elementos, m.id, m.decision FROM memoria_guiones m JOIN "
        "(SELECT clave, MAX(version) v FROM memoria_guiones GROUP BY clave) u ON u.clave=m.clave AND u.v=m.version "
        "ORDER BY m.id DESC"
    ).fetchall()
    videos: list[dict[str, list[str]]] = []
    saltar = hasta is not None and any(f["clave"] == hasta for f in filas)
    for f in filas:
        if saltar and f["clave"] == hasta:
            saltar = False
            continue
        if saltar or not f["elementos"]:
            continue
        elementos = enfriamiento.limpiar(json.loads(f["elementos"]))
        if (
            f["decision"] == "rechazado"
        ):  # no salió, pero la trama («lo que está en juego») no vuelve enseguida
            elementos = {"en_juego": elementos["en_juego"]}
            if not elementos["en_juego"]:
                continue
        videos.append(elementos)
    return videos


PREFIJOS_PROPIOS = ("calibracion_", "prueba")
"""Claves de los guiones que el usuario calificó leyéndolos (sin los ejemplos aprobados de la guía)."""


def calificaciones(
    registros: Sequence[Mapping[str, Any]] | None = None,
    propios: Sequence[str] | None = PREFIJOS_PROPIOS,
    desde: str | None = None,
) -> list[dict[str, Any]]:
    """Una por guion calificado por el usuario (su última versión): clave, formato, promedio del crítico y si fue «bueno».

    Se califica con la decisión (aprobado/rechazado) o con «Bueno:» / «Malo:» al comienzo de `motivo_decision`.
    `desde`: solo las calificadas a partir de esa fecha y hora (el cambio de tono: PROMPT, Fase 8, punto 3b)."""
    ultimas: dict[str, Mapping[str, Any]] = {}
    for r in registros if registros is not None else leer_registros():
        if propios is not None and not str(r["clave"]).startswith(tuple(propios)):
            continue
        calificado = r.get("decision") in ("aprobado", "rechazado") or r.get("motivo_decision")
        if desde is not None and str(r.get("fecha_decision") or "") < desde:
            continue
        if (
            r.get("notas")
            and calificado
            and r["version"] > ultimas.get(r["clave"], {"version": 0})["version"]
        ):
            ultimas[r["clave"]] = r
    salida = []
    for clave, r in ultimas.items():
        motivo = str(r.get("motivo_decision") or "").lower()
        bueno = (r.get("decision") == "aprobado" or motivo.startswith("bueno")) and not motivo.startswith(
            "malo"
        )
        salida.append(
            {
                "clave": clave,
                "formato": r.get("formato"),
                "promedio": Fraction(sum(r["notas"].values()), len(r["notas"])),
                "bueno": bueno,
            }
        )
    return salida


def formatos_pausados(
    cfg: Mapping[str, Any], registros: Sequence[Mapping[str, Any]] | None = None
) -> tuple[dict[str, tuple[int, int]], list[str]]:
    """(formato → (calificados, buenos), formatos pausados) según la prueba 35 y `variacion.pausa_*` de la configuración."""
    cuentas: dict[str, list[int]] = {}
    desde = cfg.get("critico", {}).get("cambio_de_tono")  # solo cuentan las calificaciones del tono vigente
    for c in calificaciones(registros, desde=None if desde is None else str(desde)):
        if c["formato"]:
            n = cuentas.setdefault(str(c["formato"]), [0, 0])
            n[0] += 1
            n[1] += int(c["bueno"])
    v = cfg["variacion"]
    pausados = sorted(
        f
        for f, (n, b) in cuentas.items()
        if calculos.formato_pausado(n, b, int(v["pausa_minimo"]), str(v["pausa_proporcion"]))
    )
    return {f: (n, b) for f, (n, b) in sorted(cuentas.items())}, pausados
