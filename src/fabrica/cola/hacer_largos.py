"""Hace los videos largos pedidos en «Hacer todo», después de los Shorts de la misma tanda (PROMPT, Fase 7).

No hay botón aparte ni horario: `correr` la llama la orden de «Hacer todo». Por cada largo pedido:

1. decide qué toca según el hueco del calendario que va a llenar (`tipo_que_toca`): el del miércoles es un episodio
   original y el del domingo la antología de la semana; sin 5 Shorts publicados esa semana (o sin una historia
   inédita que reservar), en su lugar va otro episodio original;
2. lo produce con `scripts/largos/hacer_largo.py` o `hacer_antologia.py` (se retoman donde iban);
3. lo deja en `salida/` con su ficha, y el pedido queda «listo» para la pantalla «Publicar».

Sin uso de Claude, el largo queda «pausado» y sigue en el próximo «Hacer todo». Un largo con error no detiene a los
demás. Nada se publica solo.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fabrica.cola import calendario, publicacion
from fabrica.cola import largos as cola_largos
from fabrica.config import RAIZ, ahora
from fabrica.produccion import antologia

SIN_USO = 75
SCRIPTS = RAIZ / "scripts" / "largos"
DIA_DE_ANTOLOGIA = 6  # domingo (lunes = 0)
SHORTS_PARA_ANTOLOGIA = antologia.HISTORIAS_MIN
DIAS_DE_LA_SEMANA = 7
RESERVADO = "NO_PUBLICAR.txt"
ARCHIVOS = (
    "titulos.txt",
    "descripcion.txt",
    "subtitulos.srt",
    "publicar.txt",
    "hoja_de_contacto.png",
    "revision.txt",
)

Ejecutar = Callable[[Sequence[str], Path], int]


def hueco_que_llena(hoy: date, ocupados: int, tres_por_semana: bool = False) -> date:
    """El día de largos que le toca al siguiente largo: los huecos se llenan en orden desde mañana y `ocupados`
    son los largos que ya están listos sin publicar (o hechos antes en esta misma tanda)."""
    tocan = calendario.dias_de_largos(tres_por_semana)
    dia, faltan = hoy, max(ocupados, 0) + 1
    while faltan:
        dia += timedelta(days=1)
        if dia.weekday() in tocan:
            faltan -= 1
    return dia


def tipo_que_toca(hueco: date, shorts_publicados: int, hay_inedita: bool) -> str:
    """`episodio` o `antologia`. El domingo va la antología si hay con qué armarla."""
    if hueco.weekday() == DIA_DE_ANTOLOGIA and shorts_publicados >= SHORTS_PARA_ANTOLOGIA and hay_inedita:
        return "antologia"
    return "episodio"


def carpeta_de_trabajo(raiz: Path, titulo: str) -> Path | None:
    """La carpeta donde se hizo un Short (ahí están su voz y su lista de tomas), buscada por su título."""
    for guion in sorted((raiz / "runtime").glob("tanda_*/*/guion.json"), reverse=True):
        try:
            mismo = json.loads(guion.read_text(encoding="utf-8")).get("titulo") == titulo
        except (OSError, ValueError):
            continue
        if mismo and (guion.parent / "lista_sincronizada.json").is_file() and (guion.parent / "voz").is_dir():
            return guion.parent
    return None


def publicados_de_la_semana(con: sqlite3.Connection, raiz: Path, hoy: date) -> list[dict[str, Any]]:
    """Los Shorts publicados (o ya programados) en los últimos 7 días que todavía tienen su carpeta de trabajo,
    con su 👍 o 👎 y sus vistas con interacción si se conocen."""
    desde = (hoy - timedelta(days=DIAS_DE_LA_SEMANA)).isoformat()
    filas = con.execute(
        "SELECT v.id, v.titulo, v.carpeta, "
        " (SELECT bueno FROM votos WHERE video_id = v.id AND origen = 'usuario' ORDER BY id DESC LIMIT 1) AS bueno "
        "FROM videos v WHERE v.estado IN (?, ?) AND substr(v.programado, 1, 10) >= ? ORDER BY v.id",
        (publicacion.PROGRAMADO, publicacion.PUBLICADO, desde),
    ).fetchall()
    salen = []
    for f in filas:
        trabajo = carpeta_de_trabajo(raiz, str(f["titulo"]))
        if trabajo is None:
            continue
        guion = json.loads((trabajo / "guion.json").read_text(encoding="utf-8"))
        voto = 0 if f["bueno"] is None else (1 if f["bueno"] else -1)
        salen.append({"clave": trabajo.name, "titulo": f["titulo"], "resumen": guion.get("resumen", ""),
                      "voto": voto, "trabajo": str(trabajo), "vistas": _vistas(con, str(f["carpeta"] or ""))})  # fmt: skip
    return salen


def _vistas(con: sqlite3.Connection, carpeta: str) -> int:
    """Vistas con interacción del video de esa carpeta de `salida/` (0 si el canal todavía no se ha leído)."""
    from fabrica.canal import estadisticas

    estadisticas.preparar(con)
    fila = con.execute(
        "SELECT e.vistas_con_interaccion FROM canal_videos v JOIN canal_estadisticas e ON e.video = v.video "
        "WHERE v.carpeta = ?",
        (carpeta,),
    ).fetchone()
    return estadisticas.vistas_que_deciden(fila) if fila else 0


def reservar_inedita(con: sqlite3.Connection, raiz: Path, salida: Path) -> dict[str, Any] | None:
    """Aparta un Short listo que nadie ha visto para que salga solo en la antología: el mejor de los que el
    calendario dejaría en reserva (el tercero por nota; con menos de 3, el último). Queda marcado en su carpeta de
    `salida/` con `NO_PUBLICAR.txt`, así no se publica como Short. Sin ninguno, None."""
    filas = con.execute(
        "SELECT titulo, carpeta FROM videos WHERE estado IN (?, ?) AND carpeta IS NOT NULL ORDER BY id",
        (publicacion.LISTO, publicacion.APROBADO),
    ).fetchall()
    libres = []
    for f in filas:
        destino = salida / str(f["carpeta"])
        trabajo = carpeta_de_trabajo(raiz, str(f["titulo"]))
        if destino.is_dir() and trabajo is not None and not (destino / RESERVADO).is_file():
            libres.append((calendario.leer_ficha(destino), destino, trabajo))
    if not libres:
        return None
    libres.sort(key=lambda x: (-x[0].nota, x[0].carpeta))
    ficha, destino, trabajo = libres[min(2, len(libres) - 1)]
    (destino / RESERVADO).write_text(
        "Esta historia quedó apartada para la antología de la semana: es la historia inédita del final.\n"
        "No se publica como Short. Si prefieres publicarla, borra este archivo.\n",
        encoding="utf-8",
    )
    guion = json.loads((trabajo / "guion.json").read_text(encoding="utf-8"))
    return {"clave": trabajo.name, "titulo": ficha.titulo, "resumen": guion.get("resumen", ""),
            "trabajo": str(trabajo), "inedita": True, "carpeta": str(destino)}  # fmt: skip


def liberar_inedita(pedido: Mapping[str, Any], anotar: Callable[[str], None]) -> None:
    """Si la antología falló, la historia que se había apartado para ella vuelve a poder publicarse como Short."""
    carpeta = str(pedido.get("reservada") or "")
    marca = Path(carpeta) / RESERVADO
    if carpeta and marca.is_file():
        marca.unlink()
        anotar(
            f"La historia apartada para la antología ({Path(carpeta).name}) vuelve a estar libre como Short."
        )


def entregar(trabajo: Path, salida: Path, tipo: str, clave: str, hoy: date) -> Path:
    """Copia el largo terminado a `salida/` con sus textos, sus miniaturas y su ficha. Devuelve la carpeta."""
    video = trabajo / "episodio.mp4"
    if not video.is_file():
        raise FileNotFoundError(f"No hay video terminado en {trabajo}.")
    titulos = (trabajo / "titulos.txt").read_text(encoding="utf-8").splitlines()
    destino = salida / f"{hoy.isoformat()}_{clave}"
    destino.mkdir(parents=True, exist_ok=True)
    shutil.copy2(video, destino / "video.mp4")
    for nombre in (*ARCHIVOS, *(p.name for p in sorted(trabajo.glob("miniatura_*.png")))):
        if (trabajo / nombre).is_file():
            shutil.copy2(trabajo / nombre, destino / nombre)
    (destino / "titulo.txt").write_text(titulos[0] + "\n", encoding="utf-8")
    calendario.guardar_ficha(destino, calendario.Ficha(carpeta=destino.name, titulo=titulos[0], tipo=tipo))
    return destino


def _ejecutar(orden: Sequence[str], registro: Path) -> int:
    registro.parent.mkdir(parents=True, exist_ok=True)
    with registro.open("a", encoding="utf-8") as salida:
        return subprocess.run(
            [sys.executable, "-X", "utf8", *orden],
            cwd=RAIZ,
            stdout=salida,
            stderr=subprocess.STDOUT,
            check=False,
        ).returncode


def correr(
    tanda: str,
    con: sqlite3.Connection,
    raiz: Path = RAIZ,
    salida: Path | None = None,
    ejecutar: Ejecutar = _ejecutar,
    hoy: date | None = None,
    tres_por_semana: bool = False,
    anotar: Callable[[str], None] = lambda _: None,
) -> int:
    """Hace los largos de esta tanda. Devuelve cuántos quedaron listos."""
    hoy = hoy or ahora().date()
    salida = salida or raiz / "salida"
    hechos = 0
    for pedido in [p for p in cola_largos.pendientes(raiz) if p.get("tanda") == tanda]:
        clave = str(pedido["clave"])
        trabajo = raiz / "runtime" / "largos" / clave
        tipo = str(pedido.get("tipo") or "")
        orden_extra: list[str] = list(pedido.get("orden") or [])
        if not tipo:  # se decide una vez; al retomar se respeta lo ya decidido
            hueco = hueco_que_llena(hoy, len(cola_largos.listos(raiz)), tres_por_semana)
            semana = publicados_de_la_semana(con, raiz, hoy)
            mejores = antologia.elegir(semana)
            inedita = None
            if hueco.weekday() == DIA_DE_ANTOLOGIA and len(mejores) >= SHORTS_PARA_ANTOLOGIA:
                inedita = reservar_inedita(con, raiz, salida)
            tipo = tipo_que_toca(hueco, len(mejores), inedita is not None)
            if tipo == "antologia" and inedita is not None:
                orden_extra = [
                    "--historias",
                    *(str(m["trabajo"]) for m in mejores),
                    "--inedita",
                    inedita["trabajo"],
                ]
            pedido = {**pedido, "reservada": inedita["carpeta"] if inedita is not None else ""}
            cola_largos.cambiar(
                clave,
                raiz,
                tipo=tipo,
                orden=orden_extra,
                hueco=hueco.isoformat(),
                reservada=pedido["reservada"],
            )
        cola_largos.cambiar(clave, raiz, estado="haciendo")
        programa = "hacer_antologia.py" if tipo == "antologia" else "hacer_largo.py"
        codigo = ejecutar([str(SCRIPTS / programa), str(trabajo), *orden_extra], trabajo / "cola.log")
        if codigo == SIN_USO:
            cola_largos.cambiar(clave, raiz, estado="pausado")
            anotar(
                f"El largo {clave} quedó en pausa: se acabó el uso de Claude. Sigue en el próximo «Hacer todo»."
            )
            break  # sin uso, los demás tampoco pueden escribirse
        if codigo != 0:
            cola_largos.cambiar(clave, raiz, estado="error")
            anotar(f"El largo {clave} no terminó (detalle en {trabajo / 'cola.log'}).")
            liberar_inedita(pedido, anotar)
            continue
        try:
            destino = entregar(trabajo, salida, tipo, clave, hoy)
            resumen: Mapping[str, Any] = json.loads((trabajo / "largo.json").read_text(encoding="utf-8"))
        except (OSError, ValueError, IndexError) as e:
            cola_largos.cambiar(clave, raiz, estado="error")
            anotar(f"El largo {clave} se hizo pero no se pudo entregar ({type(e).__name__}: {e}).")
            liberar_inedita(pedido, anotar)
            continue
        cola_largos.cambiar(
            clave, raiz, estado="listo", salida=destino.name, titulo=str(resumen.get("titulo", clave)),
            segundos=float(resumen.get("segundos_de_trabajo", 0) or 0), terminado=ahora().isoformat(timespec="seconds"),
        )  # fmt: skip
        hechos += 1
        anotar(f"Largo listo: {resumen.get('titulo', clave)} ({tipo}).")
    return hechos
