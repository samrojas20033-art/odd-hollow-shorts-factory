"""La cola: produce una tanda de videos de principio a fin sin que nadie la mire.

`runtime/<tanda>/tanda.json` dice qué videos; `estado.json` va guardando por dónde va y `registro.log` cuenta todo.
Orden: ideas, y luego se alternan un video (en cuanto hay guion) y el siguiente guion; todo de uno en uno. Si un paso falla o falta memoria, el video se reintenta (2 veces más) y, si sigue, queda en «error» y la tanda
pasa al siguiente. Si se acaba el uso de Claude, lo que no lo necesita sigue y lo demás espera. Se puede cortar y
volver a lanzar: no repite lo hecho.

La cola solo existe porque se pulsó «Hacer todo»: trabaja de inmediato, sin horario ni tope diario de llamadas. Con
pausa se detiene al terminar el paso en curso. Si se alcanza el límite del plan de Claude, espera a que se renueve.

Uso (lo hace la tarea de Windows): pythonw scripts\\produccion\\cola.py --boton
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Any

from fabrica import calculos_cierre, mejoras, ram
from fabrica.cola import calendario, control, listo, publicacion, tarjeta
from fabrica.config import RAIZ, ahora, cargar_config
from fabrica.datos import db, memoria
from fabrica.escritura import villanos
from fabrica.produccion import poster
from fabrica.salud import buscar_ffmpeg

REINTENTOS = 2  # además del primer intento
ESPERA_REINTENTO_S = 120.0
ESPERA_USO_S = 1800.0  # sin uso de Claude y sin nada más que hacer: se mira otra vez en media hora
ESPERAS_USO_MAX = 40  # unas 20 horas (solo tandas sin botón: las del botón esperan lo que haga falta)
IDEAS_POR_LLAMADA = (
    10  # videos por cada vez que se corre pedir_ideas.py (saca de la bolsa y, si falta, pide 10)
)
ESPERA_TURNO_S = 30.0  # en pausa: cada cuánto se vuelve a mirar
PAUSADO = 75  # lo que devuelve `hacer_video.py` cuando para por la pausa
# Un video de prueba (mundo o formato nuevo) que pasó a media resolución: para su tanda de prueba está
# terminado; para «Hacer todo» es un Short a medias que se vuelve a dibujar a tamaño completo, sin
# llamadas nuevas a Claude («nada se desperdicia», PROMPT, sección 10).
PRUEBA = "prueba"
TIEMPO_MAX_S = {"ideas": 1800.0, "guion": 3600.0, "video": 4 * 3600.0}
REVISION = "revision_guiones.json"
SIN_USO = 2  # lo que devuelven los programas de escritura cuando no queda uso
CANDADO = RAIZ / "runtime" / "cola.lock"
CAIDAS_MAX = 5  # si algo inesperado tumba la tanda, se levanta sola
REPUESTOS_MAX = (
    2  # en la tanda del botón, un video que falla del todo se cambia por otro (para entregar los 4)
)

Corredor = Callable[[Sequence[str], float, Path], int]
"""(argumentos de Python, tiempo máximo, registro del video) → código de salida."""


class Ocupada(RuntimeError):
    """Ya hay una tanda corriendo."""


def correr_python(args: Sequence[str], tiempo_max_s: float, registro: Path) -> int:
    """Corre un programa del proyecto sin ventana; si pasa del tiempo, cierra también lo que él abrió."""
    entorno = os.environ | {"PYTHONPATH": str(RAIZ / "src"), "PYTHONIOENCODING": "utf-8"}
    python = Path(sys.executable).with_name("python.exe")
    sin_ventana = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    registro.parent.mkdir(parents=True, exist_ok=True)
    with registro.open("a", encoding="utf-8") as salida:
        proceso = subprocess.Popen(
            [str(python if python.is_file() else sys.executable), *args],
            cwd=RAIZ,
            env=entorno,
            stdout=salida,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            creationflags=sin_ventana,
        )
        try:
            return proceso.wait(timeout=tiempo_max_s)
        except subprocess.TimeoutExpired:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proceso.pid)], capture_output=True, check=False
            )
            proceso.wait(timeout=60)
            return 124


@contextmanager
def unica(candado: Path = CANDADO) -> Generator[None]:
    """Una sola tanda a la vez (si el programa se cae, Windows suelta el candado solo)."""
    import msvcrt

    candado.parent.mkdir(parents=True, exist_ok=True)
    archivo = os.open(candado, os.O_RDWR | os.O_CREAT)
    try:
        try:
            msvcrt.locking(archivo, msvcrt.LK_NBLCK, 1)
        except OSError as e:
            raise Ocupada("Ya hay una tanda corriendo.") from e
        try:
            yield
        finally:
            os.lseek(archivo, 0, os.SEEK_SET)
            msvcrt.locking(archivo, msvcrt.LK_UNLCK, 1)
    finally:
        os.close(archivo)


def esta_corriendo(candado: Path = CANDADO) -> bool:
    try:
        with unica(candado):
            return False
    except Ocupada:
        return True


def no_dormir(activo: bool) -> None:
    """Pide a Windows que no suspenda el PC mientras la tanda corre."""
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001 if activo else 0x80000000)


def _leer(ruta: Path) -> Any:
    return json.loads(ruta.read_text(encoding="utf-8"))


def _guardar(ruta: Path, datos: Any) -> None:
    temporal = ruta.with_suffix(".tmp")
    temporal.write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")
    temporal.replace(ruta)


def _nuevo() -> dict[str, Any]:
    return {"estado": "pendiente", "fallos_guion": 0, "fallos_video": 0, "segundos": 0.0, "errores": []}


def nota_de(carpeta: Path) -> float:
    """La nota del crítico de la versión que quedó (0 si no se puede leer)."""
    versiones = sorted(carpeta.glob("v[0-9]*.json"), key=lambda r: int(r.stem[1:]))
    for ruta in reversed(versiones):
        try:
            v = _leer(ruta)
            if v.get("pasa") and v.get("promedio"):
                return float(v["promedio"])
        except (OSError, ValueError):
            continue
    return 0.0


def nota_gemini(carpeta: Path) -> int | None:
    """La nota que Gemini le dio a este guion en la revisión de la tanda (None si no la hubo)."""
    try:
        nota = _leer(carpeta.parent / REVISION)["guiones"][carpeta.name]["nota_gemini"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return nota if isinstance(nota, int) and 1 <= nota <= 5 else None


def nota_para_publicar(carpeta: Path) -> float:
    """Prueba 72: dos tercios la nota del crítico de Claude y un tercio la de Gemini; sin Gemini, solo Claude."""
    claude = nota_de(carpeta)
    if not claude:
        return 0.0
    return float(calculos_cierre.nota_combinada(str(claude), nota_gemini(carpeta)))


class Tanda:
    def __init__(
        self,
        carpeta: Path,
        corredor: Corredor = correr_python,
        dormir: Callable[[float], None] = time.sleep,
        raiz: Path = RAIZ,
        salida: Path | None = None,
        anotar: bool = True,
        permiso: Callable[[], str] | None = None,
        medir_tarjeta: tarjeta.Medidor | None = None,
        revision: bool | None = None,
    ) -> None:
        self.revision = revision  # None: lo decide el interruptor `lectura_en_frio` (solo con el botón)
        self.permiso = permiso  # sin él (pruebas, guiones a mano) se trabaja siempre
        # la tarjeta solo se vigila en la producción de verdad (con permiso del panel)
        self.medir_tarjeta: tarjeta.Medidor = medir_tarjeta or (
            tarjeta.medir if permiso is not None else (lambda: None)
        )
        self.pausado = False
        self.carpeta = carpeta.resolve()
        self.raiz = raiz
        self.salida = salida or raiz / "salida"
        self.corredor = corredor
        self.dormir = dormir
        self.anotar = anotar  # en las pruebas no se toca la memoria real
        # quién da un guion del banco de reserva (None: apagado). Lo pone `levantar` según `config.yaml`
        self.del_banco: Callable[[Path, str, list[dict[str, Any]]], dict[str, Any] | None] | None = None
        datos = _leer(self.carpeta / "tanda.json")
        self.boton = bool(datos.get("boton"))
        # videos de prueba de mundos y formatos: se dibujan a media resolución (PROMPT, sección 10)
        self.porcentaje = int(datos.get("porcentaje", 100))
        self.videos: list[dict[str, Any]] = datos["videos"]
        ruta = self.carpeta / "estado.json"
        previo: dict[str, Any] = _leer(ruta) if ruta.is_file() else {}
        self.estado: dict[str, dict[str, Any]] = {
            v["clave"]: previo.get(v["clave"]) or _nuevo() for v in self.videos
        }
        self.sin_uso = False
        self.revisiones_fallidas = 0
        # las fechas de publicación cuentan desde que se creó la tanda, aunque termine otro día
        fecha = self.carpeta / "fecha.txt"
        if not fecha.is_file():
            fecha.write_text(ahora().date().isoformat(), encoding="utf-8")
        self.fecha = date.fromisoformat(fecha.read_text(encoding="utf-8").strip())

    # -------- utilidades

    def log(self, texto: str) -> None:
        linea = f"{ahora().isoformat(timespec='seconds')} {texto}"
        with (self.carpeta / "registro.log").open("a", encoding="utf-8") as f:
            f.write(linea + "\n")

    def guardar(self) -> None:
        _guardar(self.carpeta / "estado.json", self.estado)
        self.resumen()

    def dir_video(self, v: dict[str, Any]) -> Path:
        return self.carpeta / v["clave"]

    def ruta_idea(self, v: dict[str, Any]) -> Path:
        return self.raiz / v["idea"] if v.get("idea") else self.carpeta / f"idea_{v['clave']}.json"

    def tiene_guion(self, v: dict[str, Any]) -> bool:
        d = self.dir_video(v)
        return (d / "guion.json").is_file() and (d / "plan_tomas.json").is_file()

    def abiertos(self) -> list[dict[str, Any]]:
        cerrados = ("listo", "error", PRUEBA) if self.porcentaje != 100 else ("listo", "error")
        return [v for v in self.videos if self.estado[v["clave"]]["estado"] not in cerrados]

    def memoria_de(self, v: dict[str, Any]) -> None:
        """El guion recién escrito ya cuenta para el siguiente (narrador, repetidos y monstruo)."""
        if not self.anotar:
            return
        d = self.dir_video(v)
        try:
            memoria.anotar_video(db.conectar(), d)
            villanos.anotar(d.name, _leer(d / "plan_tomas.json"))
        except Exception as e:  # noqa: BLE001 - la memoria no vale perder el video
            self.log(f"[{v['clave']}] no se pudo anotar en la memoria: {e}")

    def fallo(self, v: dict[str, Any], cual: str, motivo: str) -> None:
        e = self.estado[v["clave"]]
        e[f"fallos_{cual}"] += 1
        e["errores"].append(f"{ahora():%H:%M} {cual}: {motivo}")
        if e[f"fallos_{cual}"] > REINTENTOS:
            e["estado"] = "error"
            self.log(f"[{v['clave']}] ERROR definitivo en {cual}: {motivo}")
            self.reponer(v)
        else:
            self.log(f"[{v['clave']}] FALLO en {cual} ({motivo}); se reintenta en {ESPERA_REINTENTO_S:.0f} s")
        self.guardar()

    def descartar(self, v: dict[str, Any], motivo: str) -> None:
        """La revisión automática rechazó el video ya terminado (después de su corrección): se descarta solo. No va
        a `salida` ni espera a nadie; el trabajo queda en la carpeta de la tanda (nada se borra) y, en la tanda del
        botón, otro video con una idea nueva ocupa su lugar (usuario, 9 dic 2026)."""
        e = self.estado[v["clave"]]
        e |= {"estado": "error", "descartado": True}
        e["errores"].append(f"{ahora():%H:%M} revisión: {motivo}")
        self.log(f"[{v['clave']}] DESCARTADO solo: {motivo}")
        self.reponer(v)
        self.guardar()

    def reponer(self, v: dict[str, Any]) -> None:
        """En la tanda del botón, otro video con el mismo encargo y una idea nueva ocupa el lugar del que falló."""
        hechos = sum("repone" in x for x in self.videos)
        if not self.boton or "pedido" not in v or hechos >= REPUESTOS_MAX:
            return
        clave = f"{v['clave']}_r{hechos + 1}"
        self.videos.append({"clave": clave, "pedido": v["pedido"], "repone": v["clave"]})
        self.estado[clave] = _nuevo()
        _guardar(
            self.carpeta / "tanda.json",
            {"boton": True, "videos": self.videos}
            | ({"porcentaje": self.porcentaje} if self.porcentaje != 100 else {}),
        )
        self.log(f"[{clave}] repone a {v['clave']}")

    def mejores(self) -> None:
        """Marca en `publicar.txt` los 2 mejores de la tanda (nota del crítico menos los avisos de las medidas)."""
        puntos = {
            Path(e["salida"]): nota_para_publicar(self.carpeta / clave) - 0.1 * len(e.get("avisos", []))
            for clave, e in self.estado.items()
            if e["estado"] == "listo" and e.get("salida") and Path(e["salida"]).is_dir()
        }
        # los que ya se subieron cuentan entre los 2 mejores: su carpeta ya no está en `salida/`
        subidos = sum(
            (self.salida / publicacion.PUBLICADOS / Path(e["salida"]).name).is_dir()
            for e in self.estado.values()
            if e.get("salida")
        )
        if self.boton and puntos:
            listo.marcar_mejores(
                puntos,
                self.salida,
                self.fecha,
                str(cargar_config()["publicacion"]["hora_inicial"]),
                cuantos=max(0, 2 - subidos),
            )

    # -------- pausa y límite del plan

    def esperar_turno(self) -> None:
        """No deja empezar nada mientras haya pausa. No cuenta como fallo."""
        if self.permiso is None:
            return
        anterior = ""
        while motivo := self.permiso():
            if motivo != anterior:
                anterior = motivo
                control.anotar_espera(motivo, self.raiz)
                self.log("En pausa: espero «Reanudar»")
                no_dormir(False)  # en pausa el PC puede dormir
            self.dormir(ESPERA_TURNO_S)
        if anterior:
            no_dormir(True)
            self.log("Sigo donde iba")
        control.anotar_espera("", self.raiz)

    def esperar_uso(self) -> None:
        """Media hora sin uso de Claude, atenta a los botones del panel."""
        if self.permiso is None:
            self.dormir(ESPERA_USO_S)
            return
        control.anotar_espera(control.USO, self.raiz)
        antes = control.leer_control(self.raiz)
        for _ in range(int(ESPERA_USO_S // ESPERA_TURNO_S)):
            self.dormir(ESPERA_TURNO_S)
            if control.leer_control(self.raiz) != antes:
                return

    # -------- pasos

    def copiar_aprobado(self, v: dict[str, Any]) -> None:
        """Un guion que el usuario ya aprobó se copia tal cual (no se vuelve a escribir)."""
        if not v.get("de") or self.tiene_guion(v):
            return
        origen, destino = self.raiz / v["de"], self.dir_video(v)
        destino.mkdir(parents=True, exist_ok=True)
        for f in [*origen.glob("v[0-9]*.json"), origen / "guion.json", origen / "plan_tomas.json"]:
            if f.is_file():
                shutil.copy2(f, destino / f.name)
        self.log(f"[{v['clave']}] guion aprobado copiado de {v['de']}")
        self.memoria_de(v)

    def usar_banco(self) -> bool:
        """Sin uso de Claude y con el banco encendido: los videos que siguen sin guion toman uno del banco de
        reserva (ya aprobado: no gasta llamadas). Antes de usarlo pasa otra vez el control de parecido, la regla de
        variación y el ensayo del plan. True si alguno entró."""
        if not self.del_banco:
            return False
        entro = False
        ya = [x["ficha_banco"] for x in self.videos if x.get("ficha_banco")]  # lo tomado antes en esta tanda
        for v in [x for x in self.abiertos() if not self.tiene_guion(x) and not x.get("de")]:
            ficha = self.del_banco(self.raiz, f"{self.carpeta.name}/{v['clave']}", ya)
            if ficha is None:
                self.log("El banco de reserva no tiene un guion que quepa hoy: se produce menos")
                break
            v["de"] = ficha["de"]
            v["banco"] = ficha["clave"]
            v["ficha_banco"] = {c: str(ficha.get(c, "")) for c in banco_campos()} | {"video": v["clave"]}
            ya.append(v["ficha_banco"])
            self.idea_del_banco(v, self.raiz / ficha["de"] / "idea.json")
            self.guardar_videos()
            self.log(f"[{v['clave']}] toma del banco de reserva «{ficha.get('titulo', ficha['clave'])}»")
            self.copiar_aprobado(v)
            entro = True
        return entro

    def idea_del_banco(self, v: dict[str, Any], idea: Path) -> None:
        """La idea del video pasa a ser la del guion del banco (de ella salen la forma, el mundo y la música que
        cuentan en el historial). Si el video ya tenía una idea sin escribir, se aparta: nada se borra."""
        if v.get("idea") or not idea.is_file():
            return
        destino = self.ruta_idea(v)
        if destino.is_file():
            destino.replace(destino.with_name(f"sin_usar_{destino.name}"))
        shutil.copy2(idea, destino)

    def guardar_videos(self) -> None:
        _guardar(
            self.carpeta / "tanda.json",
            {"boton": self.boton, "videos": self.videos}
            | ({"porcentaje": self.porcentaje} if self.porcentaje != 100 else {}),
        )

    def pedir_ideas(self) -> None:
        sin_idea = [v for v in self.abiertos() if "pedido" in v and not self.ruta_idea(v).is_file()]
        for i in range(0, len(sin_idea), IDEAS_POR_LLAMADA):
            self.esperar_turno()
            self._pedir_ideas(sin_idea[i : i + IDEAS_POR_LLAMADA])
            if self.sin_uso:
                return

    def _pedir_ideas(self, faltan: list[dict[str, Any]]) -> None:
        pedidos = [v["pedido"] | {"clave": v["clave"]} for v in faltan]
        _guardar(self.carpeta / "pedidos.json", pedidos)
        self.log(f"Pidiendo {len(pedidos)} ideas nuevas")
        rc = self.corredor(
            [str(self.raiz / "scripts" / "escritura" / "pedir_ideas.py"), str(self.carpeta / "pedidos.json"),
             str(self.carpeta)],
            TIEMPO_MAX_S["ideas"],
            self.carpeta / "escritura.log",
        )  # fmt: skip
        if rc == SIN_USO:
            self.sin_uso = True
            self.log("Sin uso de Claude: las ideas esperan")
        else:
            for v in faltan:
                if not self.ruta_idea(v).is_file():
                    self.fallo(v, "guion", f"no llegó su idea (código {rc})")

    def escribir(self, v: dict[str, Any]) -> None:
        if self.tiene_guion(v) or self.sin_uso:
            return
        if not self.ruta_idea(v).is_file():
            if "pedido" not in v:  # sin idea y sin pedido no hay nada que esperar
                self.fallo(v, "guion", f"falta el archivo de la idea {self.ruta_idea(v)}")
            return
        e = self.estado[v["clave"]]
        self.log(f"[{v['clave']}] escribiendo el guion")
        antes = time.monotonic()
        rc = self.corredor(
            [str(self.raiz / "scripts" / "escritura" / "un_guion.py"), str(self.ruta_idea(v)),
             str(self.dir_video(v)), "--rehace", v["clave"], "--versiones",
             str((5 if any(self.dir_video(v).glob("v[0-9]*.json")) else 3) + e["fallos_guion"])],
            TIEMPO_MAX_S["guion"],
            self.carpeta / "escritura.log",
        )  # fmt: skip
        e["segundos"] = round(e["segundos"] + time.monotonic() - antes, 1)
        if rc == SIN_USO:
            self.sin_uso = True
            self.log(f"[{v['clave']}] sin uso de Claude: el guion espera")
        elif rc == 0 and self.tiene_guion(v):
            self.log(f"[{v['clave']}] guion listo")
            self.memoria_de(v)
        else:
            self.fallo(v, "guion", f"el guion salió con código {rc}")
        self.guardar()

    # -------- revisión de guiones (Fase 10: lectura en frío y nota de Gemini)

    def con_revision(self) -> bool:
        if self.revision is not None:
            return self.revision
        return self.boton and mejoras.activa(cargar_config(), "lectura_en_frio")

    def sin_revisar(self) -> list[str]:
        try:
            hechos = _leer(self.carpeta / REVISION)["guiones"]
        except (OSError, ValueError, KeyError):
            hechos = {}
        return [v["clave"] for v in self.abiertos() if self.tiene_guion(v) and v["clave"] not in hechos]

    def guiones_primero(self) -> bool:
        """¿Se espera a tener todos los guiones antes de dibujar? Solo hasta la primera revisión de la tanda, y
        mientras quede alguno que se pueda escribir ahora."""
        if not self.con_revision() or self.sin_uso or (self.carpeta / REVISION).is_file():
            return False
        return any(not self.tiene_guion(v) and self.ruta_idea(v).is_file() for v in self.abiertos())

    def revisar_guiones(self) -> None:
        """Una pasada por los guiones nuevos antes de dibujarlos. Nunca detiene la tanda."""
        if not self.con_revision() or self.revisiones_fallidas >= REINTENTOS or not self.sin_revisar():
            return
        self.log(f"Revisando {len(self.sin_revisar())} guiones con un lector que no vio la idea")
        self.corredor(
            [str(self.raiz / "scripts" / "escritura" / "revisar_guiones.py"), str(self.carpeta)],
            TIEMPO_MAX_S["guion"],
            self.carpeta / "escritura.log",
        )
        if (
            self.sin_revisar()
        ):  # no dejó anotado alguno: se intenta una vez más y después se sigue sin revisión
            self.revisiones_fallidas += 1
            self.log("La revisión de guiones no terminó; la tanda sigue")

    def revisar_videos(self) -> None:
        """Al final de la tanda del botón: Gemini mira hasta 2 videos terminados (Fase 10, paso 4b). Nunca
        detiene nada: el programa termina siempre con código 0 y, si Gemini no está, se salta."""
        if self.revision is False or not self.boton:
            return
        if not dict(cargar_config().get("gemini", {})).get("revision_video", False):
            return
        if not any(e["estado"] == "listo" for e in self.estado.values()):
            return
        self.log("Revisando hasta 2 videos terminados con Gemini (ritmo y claridad)")
        self.corredor(
            [str(self.raiz / "scripts" / "produccion" / "revisar_videos.py"), str(self.carpeta)],
            TIEMPO_MAX_S["guion"],
            self.carpeta / "escritura.log",
        )

    def producir(self, v: dict[str, Any]) -> None:
        e = self.estado[v["clave"]]
        d = self.dir_video(v)
        args = [str(self.raiz / "scripts" / "produccion" / "hacer_video.py"), str(self.ruta_idea(v)), str(d),
                "--desde", "voz"]  # fmt: skip
        if self.permiso is not None:
            args.append("--con-pausa")
        if self.porcentaje != 100:
            args += ["--porcentaje", str(self.porcentaje)]
        # un guion aprobado no se toca; y en el último intento se hace como está antes que perder el video
        if v.get("de") or e["fallos_video"] >= REINTENTOS:
            args.append("--sin-reescribir")
        _esperar_memoria(f"video {v['clave']}", self.log)
        self.log(
            f"[{v['clave']}] produciendo (intento {e['fallos_video'] + 1}, {_libre()} libres, {_sistema()})"
        )
        antes = time.monotonic()
        rc = self.corredor(args, TIEMPO_MAX_S["video"], d / "cola.log")
        tardo = time.monotonic() - antes
        self.log(f"[{v['clave']}] terminó de producir ({_libre()} libres, {_sistema()})")
        e["segundos"] = round(e["segundos"] + tardo, 1)
        if rc == PAUSADO:
            self.pausado = True
            self.log(f"[{v['clave']}] en pausa: se detuvo al terminar el paso")
            self.guardar()
            return
        if rc == SIN_USO and not self.tiene_guion(v):  # la voz pidió reescribir y no queda uso
            self.sin_uso = True
            self.log(f"[{v['clave']}] sin uso de Claude: el guion espera para reescribirse")
            self.guardar()
            return
        if rc == 0 and (d / "final.mp4").is_file():
            if rechazo := rechazo_de_la_revision(d):
                self.descartar(v, rechazo)
                return
            if self.porcentaje != 100:
                self.dejar_a_medias(v)
                return
            try:
                self.terminar(v)
                return
            except (OSError, ValueError, KeyError) as err:
                self.fallo(v, "video", f"no se pudo armar la carpeta Listo: {err}")
        else:
            self.fallo(v, "video", f"código {rc}: {_ultimo_error(d)}")
        if e["estado"] != "error":
            self.dormir(ESPERA_REINTENTO_S)

    def dejar_a_medias(self, v: dict[str, Any]) -> None:
        """El video de prueba pasó: no va a `salida` (está a media resolución). Queda como Short a medias y el
        siguiente «Hacer todo» lo termina a tamaño completo con su mismo guion y su misma voz."""
        e = self.estado[v["clave"]]
        d = self.dir_video(v)
        e |= {"estado": PRUEBA, "titulo": _leer(d / "guion.json").get("titulo"), "avisos": avisos_de(d)}
        e["segundos_prueba"] = e["segundos"]
        self.log(
            f"[{v['clave']}] PRUEBA lista al {self.porcentaje}% ({e['segundos'] / 60:.0f} min): queda como Short a "
            "medias para el siguiente «Hacer todo»"
        )
        self.guardar()

    def terminar(self, v: dict[str, Any]) -> None:
        e = self.estado[v["clave"]]
        d = self.dir_video(v)
        cfg = cargar_config()
        numero = self.videos.index(v) + 1
        idea = _leer(self.ruta_idea(v))
        previos = [x for x in self.videos[: numero - 1] if self.estado[x["clave"]].get("titulo")]
        elegido = poster.de_la_carpeta(d) if mejoras.activa(cfg, poster.INTERRUPTOR) else None
        if elegido is None and mejoras.activa(cfg, poster.INTERRUPTOR_GRANDE):
            elegido = poster.de_la_carpeta(d, solo_grande=True)
        destino = listo.empacar(
            d,
            self.salida,
            numero,
            buscar_ffmpeg(),
            hora=str(cfg["publicacion"]["hora_inicial"]),
            familia=str(idea.get("familia", "")),
            hoy=self.fecha,
            # un video que falló no deja un día sin publicar
            puesto=1 + sum(1 for x in self.estado.values() if x["estado"] == "listo"),
            anterior=self.estado[previos[-1]["clave"]]["titulo"] if previos else "",
            segundo_portada=float(elegido["segundo"]) if elegido else 1.0,
            letrero_portada=str(elegido.get("letrero", "")) if elegido else "",
            fuente=RAIZ / str(cfg["subtitulos"]["fuente"]),
        )
        guion = _leer(d / "guion.json")
        calendario.guardar_ficha(
            destino, calendario.hacer_ficha(destino.name, guion, idea, nota_para_publicar(d))
        )
        if self.anotar:
            listo.anotar_listo(db.conectar(), guion, destino.name)
        e |= {
            "estado": "listo",
            "titulo": guion.get("titulo"),
            "salida": str(destino),
            "avisos": avisos_de(d),
        }
        self.log(f"[{v['clave']}] LISTO en {destino} ({e['segundos'] / 60:.0f} min)")
        self.guardar()
        try:
            self.mejores()
        except (OSError, ValueError, KeyError) as err:  # la marca no vale perder el video
            self.log(f"No se pudieron marcar los mejores: {err}")

    def resumen(self) -> None:
        lineas = [
            "# Tanda " + self.carpeta.name,
            "",
            "| Video | Estado | Minutos | Dónde | Avisos |",
            "|---|---|---|---|---|",
        ]
        for v in self.videos:
            e = self.estado[v["clave"]]
            lineas.append(
                f"| {e.get('titulo') or v['clave']} | {e['estado']} | {e['segundos'] / 60:.0f} | "
                f"{e.get('salida', '')} | {'; '.join(e.get('avisos', []))} |"
            )
        for v in self.videos:
            if self.estado[v["clave"]]["errores"]:
                lineas += ["", f"Fallos de {v['clave']}:"]
                lineas += [f"- {x}" for x in self.estado[v["clave"]]["errores"]]
        (self.carpeta / "resumen.md").write_text("\n".join(lineas) + "\n", encoding="utf-8")

    def seguro(self, v: dict[str, Any], cual: str, paso: Callable[[dict[str, Any]], None]) -> None:
        """Un error inesperado en un video cuenta como fallo suyo y no tumba a los demás."""
        try:
            paso(v)
        except Exception as e:  # noqa: BLE001 - queda escrito y la tanda sigue
            self.fallo(v, cual, f"{type(e).__name__}: {e}")
            if self.estado[v["clave"]]["estado"] != "error":
                self.dormir(ESPERA_REINTENTO_S)

    def correr(self) -> int:
        """Hasta que cada video quede en «listo» o en «error». Devuelve cuántos quedaron listos."""
        self.log("=== Empieza la tanda")
        esperas = 0
        while self.abiertos():
            self.esperar_turno()
            self.sin_uso = False
            for v in self.abiertos():
                self.seguro(v, "guion", self.copiar_aprobado)
            self.pedir_ideas()
            # primero un video (si ya hay guion), así hay algo para ver pronto; entre video y video, un guion
            listos = [v for v in self.abiertos() if self.tiene_guion(v)]
            if listos and self.guiones_primero():
                listos = []  # con la revisión de guiones encendida, primero se escriben todos y se revisan juntos
            if listos:
                self.esperar_turno()
                self.revisar_guiones()
                self.pausado = False
                if self.boton:  # si otro programa usa la tarjeta gráfica, se espera a que quede libre
                    tarjeta.esperar_libre(self.medir_tarjeta, self.dormir, self.log)
                self.seguro(listos[0], "video", self.producir)
                esperas = 0
                if self.pausado:
                    continue  # al reanudar se sigue con este video, antes que con otro guion
            faltan = [v for v in self.abiertos() if not self.tiene_guion(v)]
            for v in faltan[:1] if listos else faltan:
                self.esperar_turno()
                self.seguro(v, "guion", self.escribir)
            if listos or any(self.tiene_guion(v) for v in self.abiertos()):
                continue
            if not self.abiertos():
                break
            if self.sin_uso and self.usar_banco():
                continue  # entró un guion del banco de reserva: se produce sin esperar
            if self.sin_uso:
                esperas += 1
                if not self.boton and esperas > ESPERAS_USO_MAX:
                    self.log("Sigue sin haber uso de Claude: la tanda se detiene aquí")
                    break
                self.log("Esperando a que vuelva el uso de Claude (media hora)")
                self.esperar_uso()
            else:
                self.dormir(ESPERA_REINTENTO_S)
        self.guardar()
        self.revisar_videos()
        hechos = sum(e["estado"] == "listo" for e in self.estado.values())
        pruebas = sum(e["estado"] == PRUEBA for e in self.estado.values()) if self.porcentaje != 100 else 0
        self.log(
            f"=== Termina la tanda: {hechos} de {len(self.videos)} listos"
            + (f" y {pruebas} pruebas que quedan como Shorts a medias" if pruebas else "")
        )
        return hechos


def rechazo_de_la_revision(carpeta: Path) -> str:
    """Por qué la revisión de imagen rechaza el video terminado (vacío = pasa o no se midió)."""
    try:
        fallos = _leer(carpeta / "variedad.json").get("fallos") or []
    except (OSError, ValueError):
        return ""
    return "la revisión de imagen lo rechazó (" + ", ".join(str(f) for f in fallos) + ")" if fallos else ""


def avisos_de(carpeta: Path) -> list[str]:
    """Lo que las medidas del video no aprobaron (no detiene nada; es para mirarlo)."""
    avisos: list[str] = []
    try:
        voz = _leer(carpeta / "voz" / "voz.json")
        if (ritmo := voz.get("ritmo_voz")) and not 4.3 <= ritmo["silabas_s"] <= 4.8:
            avisos.append(f"voz a {ritmo['silabas_s']} sílabas/s (rango 4,3-4,8)")
        for quien, m in voz.get("tono_parejo", {}).items():
            if isinstance(m, dict) and (m["max_base_st"] > 1.5 or m["max_seguidas_st"] > 2.0):
                avisos.append(f"tono de {quien}: {m['max_base_st']} y {m['max_seguidas_st']} semitonos")
        for linea in voz.get("claridad", {}).get("para_revisar", []):
            avisos.append(f"línea {linea['frase']} se entiende poco")
        medida = carpeta / "variedad.json"
        if medida.is_file() and (fallos := _leer(medida).get("fallos")):
            avisos.append("imagen: " + ", ".join(fallos))
    except (OSError, ValueError, KeyError) as e:
        avisos.append(f"no se pudieron leer las medidas ({e})")
    return avisos


def _esperar_memoria(nombre: str, log: Callable[[str], None]) -> None:
    """Antes de cada video (también en «Hacer todo»): espera a que haya memoria libre (usuario, 10 dic 2026).
    Si no llega, se anota y el video sigue: cada paso pesado vuelve a revisar y ahí sí se detiene."""
    try:
        ram.esperar_memoria(nombre)
    except ram.SinMemoria as error:
        log(f"Memoria: {error}")


def _sistema() -> str:
    try:
        return ram.sistema()
    except (OSError, ValueError):
        return "sistema sin medir"


def _libre() -> str:
    try:
        return f"{ram.libre_gb():.1f} GB"
    except ram.SinMemoria:
        return "memoria sin medir,"


def _ultimo_error(carpeta: Path) -> str:
    for nombre in ("pasos.log", "cola.log"):
        ruta = carpeta / nombre
        if ruta.is_file():
            lineas = [x for x in ruta.read_text(encoding="utf-8", errors="replace").splitlines() if x.strip()]
            if lineas:
                return " / ".join(lineas[-3:])[-300:]
    return "sin detalle"


def ensayo_del_banco(carpeta: Path, raiz: Path = RAIZ) -> str:
    """¿El motor de hoy todavía acepta el plan de un guion guardado? Devuelve el error o vacío."""
    from fabrica.produccion import escena, guion_a_tomas, voz
    from fabrica.produccion.locucion import leer_guion

    try:
        bib = escena.cargar_biblioteca(raiz / "biblioteca")
        guion = leer_guion(_leer(carpeta / "guion.json"), voz.quienes_con_invitados(cargar_config()["voz"]))
        return guion_a_tomas.ensayar(_leer(carpeta / "plan_tomas.json"), guion, bib)
    except Exception as e:  # noqa: BLE001 - un guion guardado que ya no se puede leer simplemente no se usa
        return f"{type(e).__name__}: {e}"


def banco_campos() -> tuple[str, ...]:
    return ("titulo", "narra", "forma", "mundo", "musica", "familia", "formato")


def guion_del_banco(raiz: Path, usado_en: str, ya: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any] | None:
    """Un guion del banco de reserva que hoy pase el control de parecido, la regla de variación y el ensayo.
    `ya`: los guiones del banco tomados antes en esta misma tanda; cuentan aunque la memoria no los tenga todavía
    (el video pedido sí está en el historial, pero con lo que pedía la rotación, no con lo que trae el guion)."""
    from fabrica.cola import dia  # dia importa este módulo
    from fabrica.escritura import banco, variedad

    con = db.conectar()
    try:
        fichas = variedad.fichas_previas(con)
        en_memoria = {f.clave for f in fichas}
        nuevos = [dict(y) for y in ya if y.get("video") not in en_memoria]
        recientes = [*(f.titulo for f in fichas[:30]), *(str(y.get("titulo", "")) for y in nuevos)]
        sin = [usado_en.rsplit("/", 1)[-1], *(str(y.get("video", "")) for y in nuevos)]
        return banco.tomar_guion(
            raiz,
            [*dia.historial(con, raiz, sin=sin), *nuevos],
            dia.formatos_permitidos(con, raiz),
            recientes,
            str(cargar_config()["parecido_umbral"]),
            usado_en,
            lambda carpeta: ensayo_del_banco(carpeta, raiz),
        )
    finally:
        con.close()


def levantar(carpeta: Path, dormir: Callable[[float], None] = time.sleep) -> int:
    """Corre la tanda y, si algo inesperado la tumba, la vuelve a levantar desde donde iba."""
    from fabrica.escritura import banco

    for _ in range(CAIDAS_MAX):
        tanda = Tanda(carpeta, permiso=control.permiso)
        if banco.activo(cargar_config()):
            tanda.del_banco = guion_del_banco
        try:
            tanda.correr()
            return 0
        except Exception as e:  # noqa: BLE001 - queda escrito en el registro; el estado ya está guardado
            tanda.log(f"La cola se cayó: {type(e).__name__}: {e}; se levanta en {ESPERA_REINTENTO_S:.0f} s")
            dormir(ESPERA_REINTENTO_S)
    return 1


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args != ["--boton"]:
        print("La fábrica solo produce lo que se lanza con «Hacer todo» en el panel.")
        return 1
    from fabrica.cola import dia  # dia importa este módulo

    dia.correr_orden()
    return 0
