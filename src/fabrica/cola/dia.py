"""La tanda de «Hacer todo»: la arma (primero los videos que quedaron a medias y luego los nuevos, con lo que toca de
narrador, forma, mundo y música), guarda las «ideas del creador», calcula cuánto tardará y la corre hasta el final."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fabrica.aprendizaje import automatico, variaciones
from fabrica.cola import apagado, control, lanzar, orden, tanda, tarjeta
from fabrica.cola import largos as cola_largos
from fabrica.config import RAIZ, SIN_TOPE, ahora, cargar_config
from fabrica.escritura import invitados, rotacion, variedad
from fabrica.tendencias import formatos

ESPERA_TURNO_S = 60.0
IDEAS_PENDIENTES_MAX = 20
CUANTOS_MAX = 40
SEGUNDOS_POR_VIDEO = 45 * 60  # mientras no haya videos propios con qué medir
SEMANALES_CADA = timedelta(days=7)
CLAVE_SEMANALES = "semanales_ultima"


def _leer(ruta: Path, vacio: Any) -> Any:
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return vacio


# -------- ideas del creador


def ruta_ideas(raiz: Path = RAIZ) -> Path:
    return raiz / "runtime" / "ideas_creador.json"


def ideas_pendientes(raiz: Path = RAIZ) -> list[str]:
    return [str(i["texto"]) for i in _leer(ruta_ideas(raiz), []) if not i.get("tanda")]


def guardar_idea(texto: str, raiz: Path = RAIZ) -> None:
    texto = " ".join(texto.split())[: rotacion.IDEA_MAX]
    if len(texto) < 8:
        raise ValueError("Escribe la idea con un poco más de detalle (al menos 8 letras).")
    if len(ideas_pendientes(raiz)) >= IDEAS_PENDIENTES_MAX:
        raise ValueError(f"Ya hay {IDEAS_PENDIENTES_MAX} ideas esperando: se usan primero esas.")
    ideas = _leer(ruta_ideas(raiz), [])
    ideas.append({"texto": texto, "fecha": ahora().isoformat(timespec="seconds"), "tanda": ""})
    ruta_ideas(raiz).parent.mkdir(parents=True, exist_ok=True)
    ruta_ideas(raiz).write_text(json.dumps(ideas, ensure_ascii=False, indent=1), encoding="utf-8")


CLAVE_SECUELAS = "secuelas_pedidas"


def pedir_secuela(con: sqlite3.Connection, raiz: Path = RAIZ) -> str:
    """Secuelas de los ganadores (PROMPT, Fase 8; prueba 75): si un Short publicado hace 7 días o más se ganó una
    segunda parte, su continuación entra a la cola de ideas como una idea más (una por tanda y una sola por video).
    Devuelve el título del video que tendrá secuela, o «» si no toca. El título viene de YouTube: es dato."""
    from fabrica.canal import decisiones

    fila = con.execute("SELECT valor FROM meta WHERE clave=?", (CLAVE_SECUELAS,)).fetchone()
    try:
        ya = [str(v) for v in json.loads(fila["valor"])] if fila else []
    except ValueError:
        ya = []
    ganadores = decisiones.piden_secuela(con, ahora().date(), frozenset(ya))
    if not ganadores:
        return ""
    ganador = ganadores[0]
    resumen = ""
    if ganador.carpeta:
        try:
            resumen = (raiz / "salida" / ganador.carpeta / "descripcion.txt").read_text(encoding="utf-8")
        except OSError:
            resumen = ""
    texto = (
        f"Segunda parte del Short «{ganador.titulo}», que gustó mucho: continúa la misma historia con los mismos "
        f"personajes y el mismo lugar, con un problema nuevo que nace del final. De qué trataba: {resumen}"
    )
    try:
        guardar_idea(texto, raiz)
    except ValueError:  # la cola de ideas está llena: se intenta en la siguiente tanda
        return ""
    con.execute(
        "INSERT INTO meta(clave, valor) VALUES(?, ?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
        (CLAVE_SECUELAS, json.dumps([*ya, ganador.video])),
    )
    con.commit()
    return ganador.titulo


def _marcar_usadas(usadas: int, nombre: str, raiz: Path) -> None:
    if not usadas:
        return
    ideas = _leer(ruta_ideas(raiz), [])
    for idea in ideas:
        if usadas and not idea.get("tanda"):
            idea["tanda"], usadas = nombre, usadas - 1
    ruta_ideas(raiz).write_text(json.dumps(ideas, ensure_ascii=False, indent=1), encoding="utf-8")


# -------- las tandas


def tandas(raiz: Path = RAIZ) -> list[Path]:
    """Todas las tandas, de la más vieja a la más nueva."""

    def numero(c: Path) -> int:
        return int(c.name.rsplit("_", 1)[-1]) if c.name.rsplit("_", 1)[-1].isdigit() else 0

    return sorted((p.parent for p in (raiz / "runtime").glob("tanda_*/tanda.json")), key=numero)


def del_boton(carpeta: Path) -> bool:
    return bool(_leer(carpeta / "tanda.json", {}).get("boton"))


def abierta(carpeta: Path) -> bool:
    estado = _leer(carpeta / "estado.json", {})
    return any(
        estado.get(v["clave"], {}).get("estado") not in ("listo", "error")
        for v in _leer(carpeta / "tanda.json", {}).get("videos", [])
    )


def _con_guion(carpeta: Path, v: dict[str, Any], raiz: Path) -> bool:
    d = raiz / v["de"] if v.get("de") else carpeta / v["clave"]
    return (d / "guion.json").is_file() and (d / "plan_tomas.json").is_file()


def pendientes(raiz: Path = RAIZ) -> list[tuple[Path, dict[str, Any]]]:
    """Los videos que quedaron a medias (ni listos ni en error) de todas las tandas, del más viejo al más nuevo."""
    salida = []
    for carpeta in tandas(raiz):
        estado = _leer(carpeta / "estado.json", {})
        salida += [
            (carpeta, v)
            for v in _leer(carpeta / "tanda.json", {}).get("videos", [])
            if estado.get(v["clave"], {}).get("estado") not in ("listo", "error")
        ]
    return salida


@dataclass(frozen=True)
class Reparto:
    """Qué entra en una tanda de `cuantos` videos."""

    pendientes: int  # a medias que se terminan
    nuevos: int
    quedan: int  # a medias que se quedan para otra vez
    sin_guion: int  # los que todavía necesitan a Claude
    segundos: float  # cuánto se calcula que tarda


def segundos_por_video(raiz: Path = RAIZ) -> float:
    """El promedio de los últimos 10 videos terminados."""
    tiempos = [
        float(e["segundos"])
        for carpeta in tandas(raiz)
        for e in _leer(carpeta / "estado.json", {}).values()
        if e.get("estado") == "listo" and e.get("segundos")
    ][-10:]
    return sum(tiempos) / len(tiempos) if tiempos else SEGUNDOS_POR_VIDEO


def reparto(cuantos: int, raiz: Path = RAIZ) -> Reparto:
    entran = pendientes(raiz)[:cuantos]
    nuevos = cuantos - len(entran)
    escritos = sum(_con_guion(c, v, raiz) for c, v in entran)
    return Reparto(
        len(entran),
        nuevos,
        len(pendientes(raiz)) - len(entran),
        cuantos - escritos,
        cuantos * segundos_por_video(raiz),
    )


def historial(con: sqlite3.Connection, raiz: Path = RAIZ, sin: Sequence[str] = ()) -> list[dict[str, str]]:
    """Lo ya hecho (memoria) y lo que está pedido pero sin hacer, del más viejo al más nuevo. Si un video pedido ya
    tiene su idea (de la bolsa), cuenta lo de la idea. `sin`: claves que no cuentan (las que se están decidiendo)."""
    campos = ("narra", "forma", "mundo", "musica", "familia", "formato")
    fichas = variedad.fichas_previas(con, raiz=raiz)
    hechos = [{c: str(getattr(f, c)) for c in campos} for f in reversed(fichas)]
    en_memoria = {f.clave for f in fichas}
    for carpeta in tandas(raiz):
        if abierta(carpeta):
            for v in _leer(carpeta / "tanda.json", {}).get("videos", []):
                if "pedido" in v and v["clave"] not in en_memoria and v["clave"] not in sin:
                    idea = _leer(carpeta / f"idea_{v['clave']}.json", {})
                    hechos.append({c: str(idea.get(c) or v["pedido"].get(c, "")) for c in campos})
    return hechos


def formatos_permitidos(con: sqlite3.Connection, raiz: Path = RAIZ) -> tuple[str, ...]:
    """El del pueblo, los aprobados del detector y los que ya son producibles (`memoria/formatos.json`), sin los
    pausados. Un formato «en prueba» no entra aquí: solo lo pide su tanda de prueba."""
    pausados = {*automatico.formatos_pausados(con), *cargar_config()["variacion"].get("pausados", [])}
    return (
        "en_este_pueblo",
        *(f for f in formatos.aprobados(raiz / "prompts" / "formatos") if f not in pausados),
        *(f for f in formatos_producibles(raiz) if f not in pausados),
    )


ARCHIVO_FORMATOS = Path("memoria") / "formatos.json"


def formatos_producibles(raiz: Path = RAIZ) -> tuple[str, ...]:
    """Los formatos que pasaron sus 5 videos de prueba (prueba 61), en el orden en que entraron."""
    try:
        datos = json.loads((raiz / ARCHIVO_FORMATOS).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ()
    return tuple(str(f) for f in datos.get("producibles", []) if isinstance(f, str))


def hechos_listos(raiz: Path = RAIZ) -> list[dict[str, str]]:
    """Narrador, forma, mundo y música de los videos que la cola dejó «Listo», del más viejo al más nuevo."""
    hechos: list[dict[str, str]] = []
    for carpeta in tandas(raiz):
        estado = _leer(carpeta / "estado.json", {})
        for v in _leer(carpeta / "tanda.json", {}).get("videos", []):
            guion = _leer(carpeta / v["clave"] / "guion.json", {})
            if estado.get(v["clave"], {}).get("estado") == "listo" and guion.get("frases"):
                hechos.append(
                    {"narra": str(guion["frases"][0].get("quien", ""))}
                    | {c: str(guion.get(c, "")) for c in ("forma", "mundo", "musica")}
                )
    return hechos


def _mover(entran: list[tuple[Path, dict[str, Any]]], destino: Path) -> None:
    """Pasa videos a medias a la tanda nueva con todo lo que ya tenían (idea, guion, voz, cuadros y reintentos).
    De uno en uno y apuntándolo primero en la nueva: si algo se corta, ningún video queda sin dueño."""
    for puesto, (origen, v) in enumerate(entran):
        clave = v["clave"]
        for nombre in (clave, f"idea_{clave}.json"):
            if (origen / nombre).exists():
                (origen / nombre).rename(destino / nombre)
        estado = _leer(origen / "estado.json", {})
        if clave in estado:
            control.guardar_json(
                destino / "estado.json", _leer(destino / "estado.json", {}) | {clave: estado.pop(clave)}
            )
        nueva = _leer(destino / "tanda.json", {})
        nueva["videos"].insert(puesto, v)
        control.guardar_json(destino / "tanda.json", nueva)
        viejo = _leer(origen / "tanda.json", {})
        viejo["videos"] = [x for x in viejo["videos"] if x["clave"] != clave]
        control.guardar_json(origen / "tanda.json", viejo)
        control.guardar_json(origen / "estado.json", estado)


def armar(con: sqlite3.Connection, cuantos: int, raiz: Path = RAIZ, largos: int = 0) -> Path:
    """La tanda nueva: primero los videos a medias (los más viejos) y se completa con nuevos hasta `cuantos`.
    `largos`: cuántos videos largos van en la misma tanda, después de los Shorts (con largos, los Shorts pueden
    ser 0)."""
    if not 0 <= cuantos <= CUANTOS_MAX or (cuantos == 0 and largos <= 0):
        raise ValueError(f"Pide entre 1 y {CUANTOS_MAX} Shorts, o al menos un video largo.")
    entran = pendientes(raiz)[:cuantos]
    nuevos = cuantos - len(entran)
    secuela = ""
    if nuevos > 0:
        try:
            secuela = pedir_secuela(con, raiz)
        except Exception:
            logging.getLogger("fabrica").exception("No se pudo pedir la secuela")
    ideas = ideas_pendientes(raiz)[:nuevos]
    videos = rotacion.pedidos_del_dia(
        historial(con, raiz),
        nuevos,
        ideas,
        formatos=formatos_permitidos(con, raiz),
        construidas=rotacion.familias_construidas(raiz),
        kit=invitados.kit_activo(cargar_config(), raiz),
    )
    carpeta = lanzar.crear(videos, raiz, boton=True)
    (carpeta / "fecha.txt").write_text(ahora().date().isoformat(), encoding="utf-8")
    en_prueba = [
        str(v["clave"])
        for v in _leer(carpeta / "tanda.json", {}).get("videos", [])
        if "pedido" in v and not v["pedido"].get("idea_creador")
    ]
    variaciones.asignar(raiz, carpeta.name, en_prueba)  # sin una prueba activa no hace nada
    _mover(entran, carpeta)
    _marcar_usadas(len(ideas), carpeta.name, raiz)
    cola_largos.pedir(largos, carpeta.name, raiz)
    if secuela:
        _anotar(carpeta, f"Esta tanda lleva la segunda parte de «{secuela}», que se la ganó con sus cifras.")
    return carpeta


def tareas_semanales(con: sqlite3.Connection, cfg: dict[str, Any], raiz: Path = RAIZ) -> bool:
    """Aprendizaje y resumen semanal, al pulsar el botón y como mucho una vez por semana. Sin llamadas a Claude.
    (Las tendencias las busca la propia cola antes de empezar: `buscar_tendencias`.) True si tocaban."""
    momento = ahora()
    fila = con.execute("SELECT valor FROM meta WHERE clave=?", (CLAVE_SEMANALES,)).fetchone()
    if fila and momento.date() - date.fromisoformat(fila["valor"]) < SEMANALES_CADA:
        return False
    automatico.aprender(con, cfg)
    automatico.escribir_resumen(con, raiz / automatico.RUTA_RESUMEN.name)
    for linea in (linea_de_actualizacion(raiz), variaciones.revisar(con, raiz, momento.date().isoformat())):
        if linea:
            with (raiz / automatico.RUTA_RESUMEN.name).open("a", encoding="utf-8") as f:
                f.write(f"\n- {linea}\n")
    from fabrica.aprendizaje import funciona

    if (raiz / "prompts").is_dir():
        funciona.escribir(con, raiz / "prompts" / funciona.RUTA.name)
    con.execute(
        "INSERT INTO meta(clave, valor) VALUES(?, ?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
        (CLAVE_SEMANALES, momento.date().isoformat()),
    )
    con.commit()
    return True


ARCHIVO_ACTUALIZAR = Path("runtime") / "actualizar_ultimo.json"
ACTUALIZAR_ESPERA_S = 3 * 3600
TEXTO_ACTUALIZAR = {
    "actualizado": "se subieron librerías y todo siguió en verde",
    "al_dia": "no había nada que subir",
    "devuelto": "las versiones nuevas no pasaron la comprobación y se volvió a las anteriores",
    "devolver_fallo": "ATENCIÓN: no se pudieron reinstalar las versiones anteriores (corre actualizar.bat a mano)",
    "sin_consulta": "no se pudo consultar (sin internet)",
}


def ultima_actualizacion(raiz: Path = RAIZ) -> dict[str, Any]:
    datos = _leer(raiz / ARCHIVO_ACTUALIZAR, {})
    return datos if isinstance(datos, dict) else {}


def linea_de_actualizacion(raiz: Path = RAIZ) -> str:
    """Lo que el resumen semanal dice del mantenimiento mensual («» si nunca corrió)."""
    u = ultima_actualizacion(raiz)
    if not u.get("cuando"):
        return ""
    que = TEXTO_ACTUALIZAR.get(str(u.get("estado")), str(u.get("estado")))
    cuantas = len(u.get("cambios") or [])
    return f"Mantenimiento mensual ({str(u['cuando'])[:10]}): {que}" + (
        f" ({cuantas} librerías)." if cuantas else "."
    )


def mantenimiento_mensual(raiz: Path = RAIZ, correr: Callable[..., Any] = subprocess.run) -> bool:
    """Una vez al mes, al terminar un «Hacer todo» (PROMPT, Fase 9): corre `actualizar.py`, que sube las librerías
    dentro de la misma versión mayor, comprueba todo y vuelve atrás si algo falla. Nunca detiene nada: si falla,
    queda en el log. True si tocaba."""
    from fabrica import actualizar

    programa = raiz / "scripts" / "mantenimiento" / "actualizar.py"
    if not programa.is_file() or not actualizar.toca(
        ultima_actualizacion(raiz).get("cuando"), ahora().date()
    ):
        return False
    try:
        correr([sys.executable, str(programa)], cwd=raiz, timeout=ACTUALIZAR_ESPERA_S, check=False)
    except (OSError, subprocess.SubprocessError):
        logging.getLogger(__name__).exception("El mantenimiento mensual no pudo correr.")
    return True


def _anotar(carpeta: Path, texto: str) -> None:
    with (carpeta / "registro.log").open("a", encoding="utf-8") as f:
        f.write(f"{ahora().isoformat(timespec='seconds')} {texto}\n")


CLAVE_LECCIONES = "lecciones_ultima"


def lecciones_de_la_semana(carpeta: Path, raiz: Path = RAIZ) -> None:
    """En la primera tanda de la semana: una llamada a Sonnet revisa las lecciones (PROMPT, Fase 8, punto 3). Si no
    hay uso del plan o algo falla, se anota y se intenta en la siguiente tanda; nunca detiene nada."""
    import functools
    import os

    from fabrica import mejoras
    from fabrica.aprendizaje import lecciones, regresion
    from fabrica.datos import db
    from fabrica.escritura import claude

    momento = ahora()
    con = db.conectar(os.environ.get("FABRICA_DB", str(db.RUTA_DB)))
    try:
        fila = con.execute("SELECT valor FROM meta WHERE clave=?", (CLAVE_LECCIONES,)).fetchone()
        if fila and momento.date() - date.fromisoformat(fila["valor"]) < SEMANALES_CADA:
            return
        cfg = cargar_config()
        llamar = functools.partial(claude.llamar, con=con)
        control = None
        conjunto = regresion.leer(raiz)
        if mejoras.activa(cfg, "lecciones_en_critico", raiz) and conjunto:
            control = functools.partial(regresion.medir, conjunto, regresion.con_el_critico(cfg, llamar))
        _anotar(carpeta, lecciones.aprender(con, cfg, llamar, control=control))
        con.execute(
            "INSERT INTO meta(clave, valor) VALUES(?, ?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
            (CLAVE_LECCIONES, momento.date().isoformat()),
        )
        con.commit()
    finally:
        con.close()


def buscar_tendencias(carpeta: Path) -> None:
    """Antes de la tanda: si la última búsqueda en YouTube tiene una semana, otra (y su análisis). Va en un programa
    aparte y nada de lo que le pase detiene la tanda."""
    codigo = tanda.correr_python(
        ["-m", "fabrica.tendencias", "--si-toca"], 1800.0, carpeta / "tendencias.log"
    )
    if codigo != 0:
        _anotar(carpeta, "No se pudieron actualizar las tendencias: se usan las guardadas (tendencias.log).")


def cuidar(raiz: Path, carpeta: Path) -> None:
    """Al empezar y al terminar «Hacer todo»: lee las estadísticas del canal (una vez al día, si está conectado) y
    pasa a Drive lo que ya no hace falta en el PC. Nada de esto detiene la tanda: si falla, queda anotado."""
    from fabrica import archivo
    from fabrica.canal import lectura
    from fabrica.datos import db

    momento = ahora()
    publicados: dict[str, Any] = {}
    try:
        con = db.conectar(os.environ.get("FABRICA_DB", str(db.RUTA_DB)))
        try:
            leido = lectura.leer(con, raiz, raiz / "salida", momento)
            if leido.aviso and leido.estado != lectura.SIN_CONECTAR:
                _anotar(carpeta, leido.aviso)
            publicados = lectura.publicados_por_carpeta(con)
            try:
                from fabrica.canal import decisiones, monetizacion

                avisos = [decisiones.decidir_forma_de_largo(con, raiz, momento.date())]
                avisos += monetizacion.resumen(con, cargar_config(), momento.date()).avisos
                for aviso in avisos:
                    if aviso:
                        _anotar(carpeta, aviso)
            except Exception as e:  # noqa: BLE001 - una cuenta del canal no vale perder la tanda
                _anotar(carpeta, f"No se pudo decidir con las cifras del canal ({type(e).__name__}: {e}).")
        finally:
            con.close()
    except Exception as e:  # noqa: BLE001 - las estadísticas no valen perder la tanda
        _anotar(carpeta, f"No se pudieron leer las estadísticas del canal ({type(e).__name__}: {e}).")
    try:
        hecho = archivo.archivar(
            raiz,
            archivo.carpeta_drive(cargar_config()),
            momento.replace(tzinfo=None),
            archivo.videos_de_salida(raiz, publicados),
            trabajos_en_uso=[carpeta.name],
        )
        for aviso in hecho.avisos:
            _anotar(carpeta, aviso)
    except Exception as e:  # noqa: BLE001 - el archivo en Drive no vale perder la tanda
        _anotar(carpeta, f"No se pudo archivar en Drive ({type(e).__name__}: {e}).")
    try:  # copia de seguridad en cada «Hacer todo» (Fase 9: nada arranca solo con Windows)
        from fabrica import mantenimiento

        _anotar(carpeta, f"Copia de seguridad: {mantenimiento.hacer_respaldo(raiz).name}")
    except Exception as e:  # noqa: BLE001 - la copia no vale perder la tanda
        _anotar(carpeta, f"No se pudo hacer la copia de seguridad ({type(e).__name__}: {e}).")


def hacer_largos_de(tanda_nombre: str, raiz: Path, carpeta: Path) -> int:
    """Los largos pedidos en esta tanda (las pruebas la cambian por una de mentira)."""
    from fabrica.cola import hacer_largos
    from fabrica.datos import db

    con = db.conectar(os.environ.get("FABRICA_DB", str(db.RUTA_DB)))
    try:
        tres = bool(cargar_config()["publicacion"].get("tres_largos", False))
        return hacer_largos.correr(
            tanda_nombre, con, raiz, tres_por_semana=tres, anotar=lambda texto: _anotar(carpeta, texto)
        )
    finally:
        con.close()


def _correr_una(o: orden.Orden, raiz: Path, levantar: Callable[[Path], int]) -> None:
    """Corre la tanda de la orden y la da por terminada, haya salido bien o no (así no se repite sola)."""
    carpeta = raiz / "runtime" / o["tanda"]
    fallo = ""
    try:
        if carpeta.is_dir():
            buscar_tendencias(carpeta)
    except Exception as e:  # noqa: BLE001 - las tendencias no valen perder la tanda
        _anotar(carpeta, f"No se pudieron actualizar las tendencias ({type(e).__name__}: {e}).")
    if carpeta.is_dir():
        cuidar(raiz, carpeta)
        try:
            lecciones_de_la_semana(carpeta)
        except Exception as e:  # noqa: BLE001 - las lecciones no valen perder la tanda
            _anotar(carpeta, f"No se revisaron las lecciones esta vez ({type(e).__name__}: {e}).")
    try:
        if levantar(carpeta) != 0 or abierta(carpeta):
            fallo = "La tanda no pudo seguir: lo que falta queda para la próxima vez que pulses «Hacer todo»."
    except Exception as e:  # noqa: BLE001 - queda escrito y la orden se cierra
        fallo = f"La tanda no pudo seguir ({type(e).__name__}: {e})."
    largos_listos = 0
    if not fallo and cola_largos.DISPONIBLE:  # los largos van después de los Shorts de la misma tanda
        try:
            largos_listos = hacer_largos_de(o["tanda"], raiz, carpeta)
        except Exception as e:  # noqa: BLE001 - un largo no vale perder el cierre de la tanda
            _anotar(carpeta, f"Los videos largos no pudieron seguir ({type(e).__name__}: {e}).")
    if carpeta.is_dir():
        cuidar(raiz, carpeta)
    estado = _leer(carpeta / "estado.json", {})
    listos = sum(e.get("estado") == "listo" for e in estado.values())
    if fallo and carpeta.is_dir():
        _anotar(carpeta, fallo)
    orden.terminar(o["tanda"], listos, fallo, raiz, largos_listos)
    descartados = sum(1 for e in estado.values() if e.get("descartado"))
    revisar = sum(1 for e in estado.values() if e.get("estado") == "error") - descartados
    mensaje = f"La tanda terminó: {listos} videos listos."
    if descartados:
        mensaje += f" {descartados} se descartaron solos porque la revisión los rechazó."
    if revisar:
        mensaje += f" {revisar} necesitan revisión (míralos en «Producción»)."
    tarjeta.avisar("Odd Hollow", fallo or mensaje)


def correr_orden(
    raiz: Path = RAIZ,
    dormir: Callable[[float], None] = time.sleep,
    levantar: Callable[[Path], int] = tanda.levantar,
    al_terminar: Callable[..., bool] = apagado.al_terminar,
    desactivar: Callable[[], None] = lanzar.desactivar,
) -> int:
    """Lo que corre la tarea de Windows: si hay una orden de «Hacer todo» sin terminar, la hace; si no, sale enseguida.
    Al acabar desactiva la tarea (al encender el PC no arranca nada) y, si se pidió, apaga el PC. Devuelve cuántas
    órdenes corrió."""
    corridas = 0
    antes = os.environ.get(SIN_TOPE)
    os.environ[SIN_TOPE] = "1"  # la heredan los programas que escriben
    try:
        while orden.activa(raiz):
            try:
                with tanda.unica(raiz / "runtime" / "cola.lock"):
                    tanda.no_dormir(True)
                    try:
                        while o := orden.activa(raiz):
                            _correr_una(o, raiz, levantar)
                            corridas += 1
                            hecha = orden.todas(raiz)[-1]  # «apagar» se pudo cambiar a mitad
                            if hecha["tanda"] == o["tanda"] and hecha.get("apagar"):
                                carpeta = raiz / "runtime" / o["tanda"]
                                if orden.activa(raiz) is None:
                                    mantenimiento_mensual(raiz)  # antes de apagar, si tocaba
                                if al_terminar(
                                    lambda: orden.activa(raiz) is not None,
                                    lambda texto, c=carpeta: _anotar(c, texto),
                                ):
                                    desactivar()
                                    return corridas
                    finally:
                        tanda.no_dormir(False)
            except tanda.Ocupada:
                dormir(ESPERA_TURNO_S)
    finally:
        if antes is None:
            os.environ.pop(SIN_TOPE, None)
        else:
            os.environ[SIN_TOPE] = antes
    desactivar()
    if corridas:
        try:  # con el candado puesto: mientras se actualiza no empieza otra tanda (el panel la ve «corriendo»)
            with tanda.unica(raiz / "runtime" / "cola.lock"):
                mantenimiento_mensual(raiz)
        except tanda.Ocupada:
            pass  # ya empezó otra tanda: el mantenimiento espera al próximo «Hacer todo»
    return corridas
