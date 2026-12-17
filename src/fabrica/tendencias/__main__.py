"""Busca las tendencias y las analiza. Lo lanzan «Hacer todo» (con `--si-toca`) y «Actualizar tendencias».

Uso: .venv\\Scripts\\python -m fabrica.tendencias [--si-toca] [--sin-analisis] [--reclasificar]
"""

from __future__ import annotations

import argparse
import functools
import logging
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from fabrica.cola import tanda
from fabrica.config import RAIZ, ahora, cargar_config, leer_env, limite_diario
from fabrica.datos import db
from fabrica.escritura import claude
from fabrica.mantenimiento import configurar_logs
from fabrica.tendencias import analisis, buscar, largos, youtube


def candado(raiz: Path = RAIZ) -> Path:
    return raiz / "runtime" / "tendencias.lock"


def correr(
    cfg: Mapping[str, Any],
    si_toca: bool = False,
    con_analisis: bool = True,
    raiz: Path = RAIZ,
    ruta_db: Path | str = db.RUTA_DB,
    pedir: youtube.Pedir = youtube.http,
    llamar: Callable[..., Any] | None = None,
) -> int:
    """0 = bien (o no tocaba); 1 = la búsqueda falló y queda lo guardado."""
    log = logging.getLogger("fabrica")
    t = cfg["tendencias"]
    con = db.conectar(ruta_db)
    try:
        momento = ahora()
        codigo = 0
        if not si_toca or buscar.toca(con, momento, int(t["cada_dias"])):
            try:
                cliente = youtube.Cliente(
                    leer_env(raiz / ".env").get("YOUTUBE_API_KEY", ""),
                    pedir,
                    lambda bolsa: buscar.anotar_cuota(con, bolsa, ahora()),
                    int(t["max_busquedas"]),
                    int(t["max_unidades"]),
                )
                r = buscar.actualizar(con, cfg, cliente, momento, raiz)
                print(
                    f"{r.entran} Shorts pasan el filtro, {r.del_nicho} del nicho ({r.shorts} revisados de {r.canales} canales, {r.dias} días). "
                    f"Cuota: {r.busquedas} búsquedas y {r.unidades} unidades."
                )
                for aviso in r.avisos:
                    print(aviso)
                # los largos van después y son un extra: si fallan, los Shorts ya quedaron guardados
                rl = largos.actualizar(con, cfg, cliente, momento, raiz)
                print(
                    f"Largos: {rl.entran} pasan el filtro, {rl.del_nicho} del nicho ({rl.dias} días); "
                    f"{len(rl.formas_nuevas)} formas nuevas."
                )
                for aviso in rl.avisos:
                    print(aviso)
            except youtube.ErrorYouTube as e:
                log.error("Tendencias: %s", e)
                buscar.poner_meta(con, buscar.CLAVE_ERROR, f"{e} Se usa lo que ya estaba guardado.")
                print(f"{e} Se usa lo que ya estaba guardado.")
                codigo = 1
        else:
            print("Las tendencias de esta semana ya están guardadas.")
        if con_analisis and analisis.pendiente(con):
            llamar = llamar or functools.partial(
                claude.llamar,
                con=con,
                limite_diario=limite_diario(dict(cfg)),
                en_texto=bool(cfg["escritura"].get("json_en_texto", False)),
            )
            try:
                nuevas = analisis.analizar(con, cfg, llamar, raiz)
                print(f"Análisis listo: {nuevas} reglas nuevas en la lista de prohibidas.")
            except claude.ErrorLlamada as e:  # queda pendiente para la próxima
                log.warning("Análisis de tendencias pendiente: %s", e)
                print(f"El análisis queda para después: {e}")
        return codigo
    finally:
        con.close()


def main(argv: list[str] | None = None) -> int:
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("--si-toca", action="store_true", help="solo si la última búsqueda tiene una semana")
    a.add_argument("--sin-analisis", action="store_true", help="solo YouTube, sin llamar a Claude")
    a.add_argument(
        "--reclasificar",
        action="store_true",
        help="solo vuelve a marcar lo guardado con el filtro de nicho (sin cuota)",
    )
    args = a.parse_args(argv)
    configurar_logs()
    if args.reclasificar:
        con = db.conectar()
        try:
            nicho, total = buscar.reclasificar(con, cargar_config())
        finally:
            con.close()
        print(f"{nicho} de {total} Shorts guardados son del nicho; el resto queda aparte.")
        return 0
    try:
        with tanda.unica(candado()):
            return correr(cargar_config(), args.si_toca, not args.sin_analisis)
    except tanda.Ocupada:
        print("Ya se están buscando las tendencias.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
