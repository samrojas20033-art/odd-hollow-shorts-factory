"""Fase 8: conexión de solo lectura con mi canal y estadísticas. Nunca se llama a Google de verdad."""

from __future__ import annotations

import http.client
import json
import sqlite3
import threading
import urllib.parse
from collections.abc import Mapping
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from fabrica import calculos_cierre
from fabrica.canal import estadisticas, oauth, permiso

HOY = date(2026, 12, 20)
VIDEO = "abcDEF12345"


def _cliente(carpeta: Path) -> None:
    (carpeta / "client_secret_prueba.json").write_text(
        json.dumps({"installed": {"client_id": "id-de-prueba", "client_secret": "secreto-de-prueba"}}),
        encoding="utf-8",
    )


# ---------- conexión


def test_permisos_solo_de_lectura_y_direccion_con_pkce() -> None:
    assert all(p.endswith(".readonly") for p in oauth.PERMISOS) and len(oauth.PERMISOS) == 2
    secreto, reto = oauth.verificador()
    assert 43 <= len(secreto) <= 128 and "=" not in reto
    direccion = oauth.direccion_de_permiso(oauth.Cliente("id", "s"), 5555, reto, "estado")
    datos = urllib.parse.parse_qs(urllib.parse.urlparse(direccion).query)
    assert direccion.startswith(oauth.AUTORIZAR)
    assert datos["redirect_uri"] == ["http://127.0.0.1:5555"] and datos["code_challenge_method"] == ["S256"]
    assert datos["code_challenge"] == [reto] and datos["state"] == ["estado"]
    assert "s" not in datos.get("client_secret", [])


def test_codigo_de_revisa_el_estado() -> None:
    assert oauth.codigo_de("/?state=e&code=abc", "e") == "abc"
    for mala in ("/?state=otro&code=abc", "/?state=e&error=access_denied", "/?state=e", "/"):
        with pytest.raises(oauth.ErrorConexion):
            oauth.codigo_de(mala, "e")


def test_archivo_del_cliente(tmp_path: Path) -> None:
    assert oauth.buscar_cliente(tmp_path) is None
    _cliente(tmp_path)
    archivo = oauth.buscar_cliente(tmp_path)
    assert archivo is not None and oauth.leer_cliente(archivo) == oauth.Cliente(
        "id-de-prueba", "secreto-de-prueba"
    )
    (tmp_path / "client_secret_web.json").write_text(json.dumps({"web": {}}), encoding="utf-8")
    with pytest.raises(oauth.ErrorConexion, match="escritorio"):
        oauth.leer_cliente(tmp_path / "client_secret_web.json")


def test_token_se_guarda_se_reusa_y_se_renueva(tmp_path: Path) -> None:
    _cliente(tmp_path)
    ruta = tmp_path / oauth.ARCHIVO_TOKEN
    envios: list[Mapping[str, str]] = []

    def enviar(direccion: str, formulario: Mapping[str, str]) -> tuple[int, Any]:
        assert direccion == oauth.TOKEN
        envios.append(formulario)
        if formulario["grant_type"] == "authorization_code":
            return 200, {"access_token": "acceso-1", "expires_in": 3600, "refresh_token": "refresco"}
        return 200, {"access_token": "acceso-2", "expires_in": 3600}

    assert not oauth.conectado(tmp_path)
    with pytest.raises(oauth.ErrorConexion, match="no está conectado"):
        oauth.token_de_acceso(tmp_path, enviar)
    oauth.canjear(oauth.Cliente("id-de-prueba", "s"), "codigo", "verificador", 5555, ruta, enviar)
    assert (
        envios[0]["code_verifier"] == "verificador" and envios[0]["redirect_uri"] == "http://127.0.0.1:5555"
    )
    assert oauth.conectado(tmp_path)
    guardado = json.loads(ruta.read_text(encoding="utf-8"))
    ahora = float(guardado["vence"]) - 3600
    assert oauth.token_de_acceso(tmp_path, enviar, lambda: ahora) == "acceso-1" and len(envios) == 1
    assert oauth.token_de_acceso(tmp_path, enviar, lambda: ahora + 3550) == "acceso-2"
    assert envios[1]["grant_type"] == "refresh_token" and envios[1]["refresh_token"] == "refresco"
    assert (
        json.loads(ruta.read_text(encoding="utf-8"))["refresh_token"] == "refresco"
    )  # no se pierde al renovar


def test_si_el_permiso_caduca_hay_que_reconectar(tmp_path: Path) -> None:
    _cliente(tmp_path)
    (tmp_path / oauth.ARCHIVO_TOKEN).write_text(
        json.dumps({"access_token": "viejo", "vence": 0, "refresh_token": "r"}), encoding="utf-8"
    )
    with pytest.raises(oauth.Reconectar):
        oauth.token_de_acceso(tmp_path, lambda d, f: (400, {"error": "invalid_grant"}))
    with pytest.raises(oauth.ErrorConexion, match="no respondió"):
        oauth.token_de_acceso(tmp_path, lambda d, f: (0, {}))
    with pytest.raises(oauth.ErrorConexion):
        oauth.canjear(oauth.Cliente("i", "s"), "c", "v", 1, tmp_path / "t.json", lambda d, f: (400, {}))
    (tmp_path / oauth.ARCHIVO_TOKEN).write_text("{roto", encoding="utf-8")
    assert oauth.leer_token(tmp_path / oauth.ARCHIVO_TOKEN) is None


def test_el_clic_de_permitir_de_punta_a_punta(tmp_path: Path) -> None:
    _cliente(tmp_path)
    visto: list[str] = []
    hilo: list[threading.Thread] = []

    def navegador(direccion: str) -> None:
        datos = urllib.parse.parse_qs(urllib.parse.urlparse(direccion).query)
        puerto = int(datos["redirect_uri"][0].rsplit(":", 1)[1])
        camino = f"/?state={datos['state'][0]}&code=codigo-de-google"

        def visitar() -> None:
            conexion = http.client.HTTPConnection("127.0.0.1", puerto, timeout=10)  # solo este PC
            conexion.request("GET", camino)
            visto.append(conexion.getresponse().read().decode())
            conexion.close()

        hilo.append(threading.Thread(target=visitar, daemon=True))
        hilo[0].start()

    def enviar(direccion: str, formulario: Mapping[str, str]) -> tuple[int, Any]:
        assert formulario["code"] == "codigo-de-google"
        return 200, {"access_token": "acceso", "expires_in": 3600, "refresh_token": "refresco"}

    permiso.pedir(tmp_path, navegador, enviar, espera_s=10)
    assert oauth.conectado(tmp_path)
    hilo[0].join(timeout=10)
    assert visto and "Listo" in visto[0]


def test_sin_archivo_del_cliente_o_sin_respuesta_no_conecta(tmp_path: Path) -> None:
    with pytest.raises(oauth.ErrorConexion, match="Falta el archivo"):
        permiso.pedir(tmp_path, lambda d: None)
    _cliente(tmp_path)
    with pytest.raises(oauth.ErrorConexion, match="No llegó"):
        permiso.pedir(tmp_path, lambda d: None, espera_s=0.2)
    assert not oauth.conectado(tmp_path)


# ---------- estadísticas


def _con() -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    return con


def _tabla(nombres: list[str], filas: list[list[Any]]) -> dict[str, Any]:
    return {"columnHeaders": [{"name": n} for n in nombres], "rows": filas}


def test_las_vistas_que_deciden_son_las_de_interaccion() -> None:
    fila = {"vistas": 6000, "vistas_con_interaccion": 1500}
    assert estadisticas.vistas_que_deciden(fila) == 1500 and estadisticas.vistas_para_mostrar(fila) == 6000
    filas = [{"vistas": 9999, "vistas_con_interaccion": v} for v in (800, 1000, 1200, 1000)]
    assert estadisticas.mediana_que_decide(filas) == 1000 and estadisticas.mediana_que_decide([]) == 0
    assert estadisticas.mediana_que_decide(filas[:3]) == 1000
    # prueba 75: con 6.000 públicas y 1.500 con interacción no hay secuela; con 2.000 sí
    mediana = estadisticas.mediana_que_decide(filas)
    assert not calculos_cierre.pide_secuela(estadisticas.vistas_que_deciden(fila), mediana, 70)
    assert calculos_cierre.pide_secuela(2000, mediana, 70)


def test_cifras_de_un_video_y_retraso_de_analytics() -> None:
    pedidos: list[Mapping[str, str]] = []

    def pedir(direccion: str, parametros: Mapping[str, str], token: str) -> tuple[int, Any]:
        assert direccion == estadisticas.ANALYTICS and token == "t"
        pedidos.append(parametros)
        return 200, _tabla(list(estadisticas.METRICAS), [[6000, 1500, 71.5, 38.2, 955.0, 120, 14, 9, 3]])

    cifras = estadisticas.de_un_video(VIDEO, date(2026, 12, 1), HOY, "t", pedir)
    assert cifras is not None and cifras["vistas_con_interaccion"] == 1500 and cifras["visto_pct"] == 71.5
    assert pedidos[0]["endDate"] == "2026-12-17" and pedidos[0]["filters"] == f"video=={VIDEO}"
    assert "engagedViews" in pedidos[0]["metrics"] and pedidos[0]["ids"] == "channel==MINE"
    # publicado hace 1 día: Analytics todavía no lo tiene y ni se pregunta
    assert estadisticas.de_un_video(VIDEO, date(2026, 12, 19), HOY, "t", pedir) is None and len(pedidos) == 1
    assert estadisticas.de_un_video(VIDEO, date(2026, 12, 1), HOY, "t", lambda d, p, t: (200, {})) is None
    with pytest.raises(estadisticas.ErrorCanal):
        estadisticas.de_un_video("no es un id; rm", date(2026, 12, 1), HOY, "t", pedir)
    for codigo, texto in ((401, "Reconectar"), (403, "no dejó"), (0, "no respondió")):
        with pytest.raises(estadisticas.ErrorCanal, match=texto):
            estadisticas.de_un_video(VIDEO, date(2026, 12, 1), HOY, "t", lambda d, p, t, c=codigo: (c, {}))


def test_retencion_shorts_y_largos_por_separado_y_parte_2() -> None:
    def pedir(direccion: str, parametros: Mapping[str, str], token: str) -> tuple[int, Any]:
        if parametros.get("dimensions") == "elapsedVideoTimeRatio":
            return 200, _tabla(["elapsedVideoTimeRatio", "audienceWatchRatio"], [[0.5, 0.6], [0.01, 1.1]])
        if parametros.get("dimensions") == "day,creatorContentType":
            return 200, _tabla(
                ["day", "creatorContentType", "engagedViews", "estimatedMinutesWatched"],
                [
                    ["2026-12-10", "SHORTS", 900, 300.0],
                    ["2026-12-10", "VIDEO_ON_DEMAND", 80, 600.0],
                    ["2026-12-10", "LIVE_STREAM", 5, 9.0],
                ],
            )
        hilos = ["PART 2 please!!", "necesito la parte 2", "pt. 2?", "great video", "part 20 of my day"]
        return 200, {
            "items": [{"snippet": {"topLevelComment": {"snippet": {"textDisplay": t}}}} for t in hilos]
        }

    assert estadisticas.retencion(VIDEO, date(2026, 12, 1), HOY, "t", pedir) == [(0.01, 1.1), (0.5, 0.6)]
    assert estadisticas.retencion(VIDEO, HOY, HOY, "t", pedir) == []
    dias = estadisticas.por_tipo(date(2026, 12, 1), HOY, "t", pedir)
    assert dias == [("2026-12-10", "shorts", 900, 300.0), ("2026-12-10", "largos", 80, 600.0)]
    assert estadisticas.por_tipo(HOY, HOY, "t", pedir) == []
    assert estadisticas.piden_parte_2(VIDEO, "t", pedir) == 3
    assert estadisticas.piden_parte_2(VIDEO, "t", lambda d, p, t: (403, {})) == 0
    con = _con()
    estadisticas.guardar_dias(con, dias)
    estadisticas.guardar_dias(con, dias)  # leer dos veces el mismo día no lo suma dos veces
    assert estadisticas.horas_por_tipo(con, date(2026, 12, 1)) == {"shorts": 5.0, "largos": 10.0}
    assert float(calculos_cierre.horas_de_reproduccion(600)) == 10.0


def test_subidas_programados_y_pareja_con_las_carpetas() -> None:
    otro = "zzzYYY98765"

    def pedir(direccion: str, parametros: Mapping[str, str], token: str) -> tuple[int, Any]:
        if direccion.endswith("channels"):
            return 200, {"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UUlista"}}}]}
        if direccion.endswith("playlistItems"):
            if "pageToken" not in parametros:
                return 200, {"items": [{"contentDetails": {"videoId": VIDEO}}], "nextPageToken": "p2"}
            return 200, {
                "items": [{"contentDetails": {"videoId": otro}}, {"contentDetails": {"videoId": "malo"}}]
            }
        assert parametros["id"] == f"{VIDEO},{otro}"
        return 200, {
            "items": [
                {
                    "id": VIDEO,
                    "snippet": {"title": "Warm Toast!", "publishedAt": "2026-12-08T17:00:00Z"},
                    "contentDetails": {"duration": "PT1M12S"},
                    "status": {"privacyStatus": "public"},
                },
                {
                    "id": otro,
                    "snippet": {"title": "Heavy Kid", "publishedAt": "2026-12-09T01:00:00Z"},
                    "contentDetails": {"duration": "PT58S"},
                    "status": {"privacyStatus": "private", "publishAt": "2026-12-12T17:00:00Z"},
                },
            ]
        }

    lista = estadisticas.subidas("t", pedir)
    assert [(s.video, s.duracion_s, bool(s.publicado), s.programado) for s in lista] == [
        (VIDEO, 72, True, ""),
        (otro, 58, False, "2026-12-12T17:00:00Z"),
    ]
    assert estadisticas.subidas("t", lambda d, p, t: (200, {"items": []})) == []
    carpetas = {
        "2026-12-07_01_warm-toast": ("Warm Toast", 72.4),
        "2026-12-08_03_heavy-kid": ("Heavy Kid", 58.0),
        "2026-12-08_09_heavy-kid-largo": ("Heavy Kid", 300.0),
    }
    parejas = estadisticas.emparejar(lista, carpetas)
    assert parejas == {VIDEO: "2026-12-07_01_warm-toast", otro: "2026-12-08_03_heavy-kid"}
    assert estadisticas.emparejar(lista, {"x": ("Warm Toast", 90.0)}) == {}  # mismo título, otra duración
    assert estadisticas.segundos("PT1H2M3S") == 3723 and estadisticas.segundos("basura") == 0
    con = _con()
    ahora = datetime(2026, 12, 20, 9, 0)
    estadisticas.guardar_subidas(con, lista, parejas, ahora)
    estadisticas.guardar_subidas(con, lista, {}, ahora)  # una lectura sin pareja no borra la que ya había
    fila = con.execute("SELECT * FROM canal_videos WHERE video = ?", (otro,)).fetchone()
    assert fila["carpeta"] == "2026-12-08_03_heavy-kid" and fila["programado"] and fila["publicado"] is None
    assert estadisticas.cifras_de(con, VIDEO) is None
    cifras = {
        "vistas": 6000, "vistas_con_interaccion": 1500, "visto_pct": 71.5, "duracion_vista_s": 38.2,
        "minutos": 955.0, "me_gusta": 120, "comentarios": 14, "compartidos": 9, "suscriptores": 3,
    }  # fmt: skip
    estadisticas.guardar_cifras(con, VIDEO, cifras, [(0.01, 1.1)], 3, ahora)
    guardada = estadisticas.cifras_de(con, VIDEO)
    assert guardada is not None and estadisticas.vistas_que_deciden(guardada) == 1500
    assert guardada["piden_parte_2"] == 3 and json.loads(guardada["retencion"]) == [[0.01, 1.1]]


# ---------- lectura diaria


def test_lectura_diaria_una_vez_al_dia_y_sin_detener_nada(tmp_path: Path) -> None:
    from fabrica.canal import lectura
    from fabrica.datos import db

    con = db.conectar(tmp_path / "datos.db")
    ahora = datetime(2026, 12, 20, 9, 0)
    salida = tmp_path / "salida"
    assert lectura.leer(con, tmp_path, salida, ahora).estado == lectura.SIN_CONECTAR
    _cliente(tmp_path)
    (tmp_path / oauth.ARCHIVO_TOKEN).write_text(
        json.dumps({"access_token": "t", "vence": 9e12, "refresh_token": "r"}), encoding="utf-8"
    )
    video = salida / "2026-12-07_01_warm-toast"
    video.mkdir(parents=True)
    (video / "titulo.txt").write_text("Warm Toast\n", encoding="utf-8")
    (video / "ficha.json").write_text(json.dumps({"duracion_s": 72.3}), encoding="utf-8")
    (salida / "sin_titulo").mkdir()
    sin_duracion = salida / "2026-12-08_02_otro"
    sin_duracion.mkdir()
    (sin_duracion / "titulo.txt").write_text("Otro", encoding="utf-8")
    assert lectura.carpetas_de_salida(salida) == {"2026-12-07_01_warm-toast": ("Warm Toast", 72.3)}
    assert lectura.carpetas_de_salida(tmp_path / "no_hay") == {}
    nuevo = "nuevoVIDEO1"
    llamadas: list[str] = []

    def pedir(direccion: str, parametros: Mapping[str, str], token: str) -> tuple[int, Any]:
        llamadas.append(direccion.rsplit("/", 1)[-1] + ":" + parametros.get("dimensions", ""))
        if direccion.endswith("channels"):
            return 200, {"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UUlista"}}}]}
        if direccion.endswith("playlistItems"):
            return 200, {
                "items": [{"contentDetails": {"videoId": VIDEO}}, {"contentDetails": {"videoId": nuevo}}]
            }
        if direccion.endswith("videos"):
            return 200, {
                "items": [
                    {
                        "id": VIDEO,
                        "snippet": {"title": "Warm Toast", "publishedAt": "2026-12-08T17:00:00Z"},
                        "contentDetails": {"duration": "PT1M12S"},
                        "status": {"privacyStatus": "public"},
                    },
                    {
                        "id": nuevo,
                        "snippet": {"title": "Recién salido", "publishedAt": "2026-12-19T17:00:00Z"},
                        "contentDetails": {"duration": "PT1M"},
                        "status": {"privacyStatus": "public"},
                    },
                ]
            }
        if direccion.endswith("commentThreads"):
            return 200, {"items": []}
        if parametros.get("dimensions") == "elapsedVideoTimeRatio":
            return 200, _tabla(["elapsedVideoTimeRatio", "audienceWatchRatio"], [[0.5, 0.6]])
        if parametros.get("dimensions") == "day,creatorContentType":
            return 200, _tabla(
                ["day", "creatorContentType", "engagedViews", "estimatedMinutesWatched"],
                [["2026-12-10", "SHORTS", 900, 300.0]],
            )
        return 200, _tabla(list(estadisticas.METRICAS), [[6000, 1500, 71.5, 38.2, 955.0, 120, 14, 9, 3]])

    hecho = lectura.leer(con, tmp_path, salida, ahora, pedir)
    assert hecho.estado == lectura.LEIDO and hecho.publicados == 2 and hecho.programados == 0
    assert hecho.con_cifras == 1  # el de ayer todavía no tiene datos en Analytics
    assert hecho.parejas == {VIDEO: "2026-12-07_01_warm-toast"}
    assert estadisticas.vistas_que_deciden(estadisticas.cifras_de(con, VIDEO) or {}) == 1500
    assert estadisticas.cifras_de(con, nuevo) is None
    # solo se piden cifras del video que coincide con una carpeta de `salida/`: una vez cada consulta
    assert llamadas.count("reports:elapsedVideoTimeRatio") == 1 and llamadas.count("commentThreads:") == 1
    antes = len(llamadas)
    assert (
        lectura.leer(con, tmp_path, salida, ahora, pedir).estado == lectura.YA_LEIDO
        and len(llamadas) == antes
    )
    manana = datetime(2026, 12, 21, 9, 0)
    caido = lectura.leer(con, tmp_path, salida, manana, lambda d, p, t: (0, {}))
    assert caido.estado == lectura.FALLO and "no se pudieron leer" in caido.aviso
    assert not lectura.ya_se_leyo(con, manana.date())  # un día fallido se vuelve a intentar
    (tmp_path / oauth.ARCHIVO_TOKEN).write_text(
        json.dumps({"access_token": "t", "vence": 0, "refresh_token": "r"}), encoding="utf-8"
    )
    vencido = lectura.leer(
        con, tmp_path, salida, manana, pedir, lambda d, f: (400, {"error": "invalid_grant"})
    )
    assert vencido.estado == lectura.RECONECTAR and "Reconectar" in vencido.aviso


# ---------- decisiones con las cifras


def _mp4(ruta: Path, segundos: float, version: int = 0) -> None:
    import struct

    if version == 1:
        cuerpo = bytes([1, 0, 0, 0]) + struct.pack(">QQIQ", 0, 0, 1000, int(segundos * 1000))
    else:
        cuerpo = bytes([0, 0, 0, 0]) + struct.pack(">IIII", 0, 0, 1000, int(segundos * 1000))
    mvhd = struct.pack(">I4s", 8 + len(cuerpo), b"mvhd") + cuerpo
    ruta.write_bytes(
        struct.pack(">I4s", 16, b"ftyp")
        + b"isom\0\0\0\0"
        + struct.pack(">I4s", 8 + len(mvhd), b"moov")
        + mvhd
    )


def test_duracion_de_un_mp4_y_carpetas_viejas_sin_ficha(tmp_path: Path) -> None:
    from fabrica.canal import decisiones, lectura

    _mp4(tmp_path / "a.mp4", 72.5)
    _mp4(tmp_path / "b.mp4", 301.0, version=1)
    (tmp_path / "roto.mp4").write_bytes(b"\0\0\0\2mo")
    assert decisiones.duracion_mp4(tmp_path / "a.mp4") == 72.5
    assert decisiones.duracion_mp4(tmp_path / "b.mp4") == 301.0
    assert decisiones.duracion_mp4(tmp_path / "roto.mp4") == 0.0
    assert decisiones.duracion_mp4(tmp_path / "no_hay.mp4") == 0.0
    vieja = tmp_path / "salida" / "2026-12-08_03_heavy-kid"
    vieja.mkdir(parents=True)
    (vieja / "titulo.txt").write_text("Heavy Kid", encoding="utf-8")
    _mp4(vieja / "video.mp4", 58.0)
    assert lectura.carpetas_de_salida(tmp_path / "salida") == {"2026-12-08_03_heavy-kid": ("Heavy Kid", 58.0)}


def test_secuelas_y_tres_largos_deciden_con_vistas_con_interaccion(tmp_path: Path) -> None:
    from fabrica.canal import decisiones, lectura
    from fabrica.datos import db

    con = db.conectar(tmp_path / "datos.db")  # la base de verdad: las tablas del canal conviven con las demás
    ahora = datetime(2026, 12, 20, 9, 0)
    assert not lectura.ya_se_leyo(con, ahora.date())

    def subir(
        video: str, titulo: str, dia: str, duracion: int, publicas: int, interaccion: int, pct: float
    ) -> None:
        s = estadisticas.Subida(video, titulo, duracion, f"{dia}T17:00:00Z", "", "public")
        estadisticas.guardar_subidas(con, [s], {video: f"carpeta_{video}"}, ahora)
        cifras = {
            "vistas": publicas, "vistas_con_interaccion": interaccion, "visto_pct": pct, "duracion_vista_s": 30.0,
            "minutos": 100.0, "me_gusta": 1, "comentarios": 1, "compartidos": 1, "suscriptores": 1,
        }  # fmt: skip
        estadisticas.guardar_cifras(con, video, cifras, [], 0, ahora)

    for n in range(4):
        subir(f"shortNORM0{n}", f"Normal {n}", "2026-12-05", 60, 9000, 1000, 60.0)
    subir("shortPUBLIC", "Muchas públicas", "2026-12-06", 60, 6000, 1500, 70.0)
    subir("shortENGAGE", "Mucha interacción", "2026-12-06", 60, 2500, 2000, 70.0)
    subir("shortNUEVO1", "Muy nuevo", "2026-12-16", 60, 9000, 5000, 70.0)
    assert decisiones.mediana_de_mis_shorts(con) == 1000
    piden = [p.video for p in decisiones.piden_secuela(con, ahora.date())]
    assert piden == [
        "shortENGAGE"
    ]  # 6.000 públicas con 1.500 de interacción no alcanza; el muy nuevo espera 7 días
    assert decisiones.piden_secuela(con, ahora.date(), frozenset({"shortENGAGE"})) == []
    assert not decisiones.tres_largos_por_semana(con, ahora.date())
    subir("largoBUENO1", "What If You Never Slept?", "2026-12-09", 540, 900, 1200, 41.0)
    assert decisiones.tres_largos_por_semana(con, ahora.date())
    subir("largoPUBLIC", "Largo flojo", "2026-12-13", 540, 5000, 900, 50.0)  # 5.000 públicas no cuentan
    assert not decisiones.tres_largos_por_semana(con, ahora.date())
    con.execute(
        "INSERT INTO videos(titulo, estado, creado, carpeta) VALUES('Mucha interacción', 'listo', '2026-12-05', ?)",
        (str(tmp_path / "salida" / "carpeta_shortENGAGE"),),
    )
    assert decisiones.para_el_aprendizaje(con) == [(1, 70.0, 2000, "2026-12-06")]
    con.close()


def test_pantalla_aprendizaje_sin_canal_y_con_canal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from streamlit.testing.v1 import AppTest

    from fabrica.canal import lectura
    from fabrica.datos import db

    monkeypatch.setenv("FABRICA_RAIZ", str(tmp_path))
    monkeypatch.setenv("FABRICA_DB", str(tmp_path / "datos.db"))
    app = Path(__file__).resolve().parents[1] / "src" / "fabrica" / "panel" / "app.py"
    at = AppTest.from_file(str(app), default_timeout=60).run()
    at.sidebar.radio[0].set_value("Aprendizaje").run()
    assert not at.exception
    assert any("no está conectado" in str(i.value) for i in at.info)
    boton = next(b for b in at.button if b.key == "conectar_canal")
    assert boton.label == "Conectar mi canal" and boton.disabled  # falta el archivo del cliente
    _cliente(tmp_path)
    (tmp_path / oauth.ARCHIVO_TOKEN).write_text(
        json.dumps({"access_token": "t", "vence": 9e12, "refresh_token": "r"}), encoding="utf-8"
    )
    con = db.conectar(tmp_path / "datos.db")
    lectura._poner_meta(con, lectura.CLAVE, datetime.now().date().isoformat())  # pyright: ignore[reportPrivateUsage]
    estadisticas.guardar_dias(con, [(datetime.now().date().isoformat(), "largos", 80, 600.0)])
    con.close()
    at.run()
    assert not at.exception
    assert {m.label: m.value for m in at.metric}["Horas vistas en largos (28 días)"] == "10.0"
    assert not [b for b in at.button if b.key == "conectar_canal"]


def test_la_forma_de_largo_en_prueba_se_decide_con_las_cifras_del_canal(tmp_path: Path) -> None:
    from fabrica.canal import decisiones
    from fabrica.cola import control
    from fabrica.datos import db
    from fabrica.tendencias import largos as tendencias_largos

    con = db.conectar(tmp_path / "datos.db")
    ahora = datetime(2027, 3, 20, 9, 0)
    assert decisiones.decidir_forma_de_largo(con, tmp_path, ahora.date()) == ""  # no hay forma en prueba
    tendencias_largos.detectar_formas(con, [f"I survived 100 days in town {n}" for n in range(5)], ahora)
    forma = tendencias_largos.forma_para(con, 5)
    assert forma is not None
    pedidos = []

    def episodio(
        n: int, dia: str, interaccion: int, pct: float, de_prueba: bool, tipo: str = "episodio"
    ) -> None:
        clave, video = f"largo_{n:03d}", f"largoVID{n:03d}"
        s = estadisticas.Subida(video, f"Episodio {n}", 540, f"{dia}T15:00:00Z", "", "public")
        estadisticas.guardar_subidas(con, [s], {video: f"salida_{clave}"}, ahora)
        cifras = {
            "vistas": 99999, "vistas_con_interaccion": interaccion, "visto_pct": pct, "duracion_vista_s": 200.0,
            "minutos": 100.0, "me_gusta": 1, "comentarios": 1, "compartidos": 1, "suscriptores": 1,
        }  # fmt: skip
        estadisticas.guardar_cifras(con, video, cifras, [], 0, ahora)
        pedidos.append({"clave": clave, "tipo": tipo, "estado": "listo", "salida": f"salida_{clave}"})
        if de_prueba:
            marca = tmp_path / "runtime" / "largos" / clave / "forma_en_prueba.txt"
            marca.parent.mkdir(parents=True)
            marca.write_text(str(forma["comienzo"]), encoding="utf-8")
        control.guardar_json(tmp_path / "runtime" / "largos" / "pedidos.json", pedidos)

    for n in range(1, 5):
        episodio(n, "2027-02-01", 1000, 40.0, False)
    episodio(5, "2027-02-10", 9000, 40.0, False, tipo="antologia")  # las antologías no cuentan
    for n in range(6, 9):
        episodio(n, "2027-03-01", 1300, 39.0, True)
    assert decisiones.decidir_forma_de_largo(con, tmp_path, ahora.date()) == ""  # solo 3 de sus 4 episodios
    episodio(9, "2027-03-18", 1300, 39.0, True)
    assert decisiones.decidir_forma_de_largo(con, tmp_path, ahora.date()) == ""  # el cuarto salió hace 2 días
    aviso = decisiones.decidir_forma_de_largo(con, tmp_path, datetime(2027, 3, 26).date())
    assert "ganó" in aviso and "1300 contra 1000" in aviso
    assert tendencias_largos.forma_por_defecto(con) == forma["comienzo"]
    con.close()


def test_monetizacion_avance_ritmo_e_ingreso(tmp_path: Path) -> None:
    from decimal import Decimal

    from fabrica.canal import monetizacion
    from fabrica.datos import db

    con = db.conectar(tmp_path / "datos.db")
    hoy = datetime(2027, 3, 1).date()
    vacio = monetizacion.resumen(con, {}, hoy)
    assert vacio.suscriptores is None and vacio.vistas_por_episodio is None and not vacio.avisos
    dias = [((hoy - timedelta(days=n)).isoformat(), "shorts", 40_000, 500.0) for n in range(1, 91)]
    dias += [((hoy - timedelta(days=n)).isoformat(), "largos", 100, 600.0) for n in range(1, 301)]
    dias.append(((hoy - timedelta(days=200)).isoformat(), "shorts", 9_000_000, 1.0))  # fuera de los 90 días
    estadisticas.guardar_dias(con, dias)
    monetizacion.guardar_dato(con, "suscriptores", 620)
    for n in range(3):
        s = estadisticas.Subida(f"videoPUBL{n:02d}", f"Video {n}", 60, "2027-02-10T17:00:00Z", "", "public")
        estadisticas.guardar_subidas(
            con, [s], {s.video: f"2027-02-10_0{n}_video"}, datetime(2027, 3, 1, 9, 0)
        )
    viejo = estadisticas.Subida(
        "videoVIEJO1", "De antes de Odd Hollow", 60, "2027-02-11T17:00:00Z", "", "public"
    )
    estadisticas.guardar_subidas(
        con, [viejo], {}, datetime(2027, 3, 1, 9, 0)
    )  # no es de la fábrica: no cuenta
    r = monetizacion.resumen(con, {"monetizacion": {"metas": {"fans": {"vistas_shorts": 3_600_000}}}}, hoy)
    assert r.suscriptores == 620 and r.vistas_shorts == 3_600_000 and r.horas_largos == 3000.0
    socios, cobro, fans = r.metas
    vistas = {p.clave: p for p in socios.partes}["vistas_shorts"]
    assert vistas.avance_pct == Decimal("18.0") and vistas.ritmo_necesario == 222_222
    assert vistas.ritmo_actual == 40_000
    assert not socios.cumplida and not cobro.cumplida
    assert fans.cumplida and len(r.avisos) == 1 and "apoyo de los fans" in r.avisos[0]
    assert r.ingreso_shorts == (Decimal("36.00"), Decimal("252.00"))
    assert r.ingreso_largos == (Decimal("9.00"), Decimal("36.00"))
    assert r.vistas_por_episodio == 769  # 8.000 h × 60 ÷ 6 min por vista ÷ 104 episodios
    con.close()


def test_suscriptores_del_canal() -> None:
    def pedir(direccion: str, parametros: Mapping[str, str], token: str) -> tuple[int, Any]:
        assert parametros["part"] == "statistics"
        return 200, {"items": [{"statistics": {"subscriberCount": "1234"}}]}

    assert estadisticas.suscriptores("t", pedir) == 1234
    assert estadisticas.suscriptores("t", lambda d, p, t: (200, {"items": [{"statistics": {}}]})) is None


def test_el_ganador_de_una_segunda_parte_entra_a_la_cola_de_ideas(tmp_path: Path) -> None:
    from fabrica.cola import dia
    from fabrica.datos import db

    con = db.conectar(tmp_path / "datos.db")
    assert dia.pedir_secuela(con, tmp_path) == ""  # sin cifras del canal no toca
    cuando = datetime(2026, 11, 1, 9, 0)
    for n, interaccion in enumerate([1000, 1000, 1000, 5000]):
        video = f"shortSECU{n:02d}"
        s = estadisticas.Subida(video, f"Frown Key {n}", 60, "2026-11-01T17:00:00Z", "", "public")
        estadisticas.guardar_subidas(con, [s], {video: f"carpeta_{n}"}, cuando)
        cifras = {
            "vistas": 9000, "vistas_con_interaccion": interaccion, "visto_pct": 50.0, "duracion_vista_s": 30.0,
            "minutos": 100.0, "me_gusta": 1, "comentarios": 1, "compartidos": 1, "suscriptores": 1,
        }  # fmt: skip
        estadisticas.guardar_cifras(con, video, cifras, [], 0, cuando)
    carpeta = tmp_path / "salida" / "carpeta_3"
    carpeta.mkdir(parents=True)
    (carpeta / "descripcion.txt").write_text("Vera cannot smile in a reef town.", encoding="utf-8")
    assert dia.pedir_secuela(con, tmp_path) == "Frown Key 3"
    (idea,) = dia.ideas_pendientes(tmp_path)
    assert "Segunda parte del Short «Frown Key 3»" in idea and "reef town" in idea
    assert dia.pedir_secuela(con, tmp_path) == ""  # una sola secuela por video
    con.close()


def test_donde_se_va_la_gente_y_que_se_decia(tmp_path: Path) -> None:
    from fabrica.canal import retencion
    from fabrica.datos import db

    curva = [(0.0, 1.0), (0.05, 0.82), (0.25, 0.78), (0.5, 0.74), (0.55, 0.52), (0.75, 0.5), (1.0, 0.45)]
    assert retencion.gancho_pct(curva, 60) == 82.0  # el primer punto pasado el segundo 3
    assert retencion.gancho_pct([], 60) == 0.0
    assert retencion.donde_se_van(curva, 60) == (31.5, 22.0)  # la caída del gancho (0 a 3 s) no cuenta
    assert retencion.donde_se_van([(0.0, 1.0), (1.0, 1.0)], 60) == (0.0, 0.0)
    palabras = [[28.0, "old"], [29.5, "the"], [30.2, "banker"], [31.4, "arrives"], [40.0, "later"]]
    assert retencion.que_se_decia(palabras, 31.5) == "the banker arrives"
    assert "mitad" in retencion.consejo(31.5, 60, 22.0, "excelente")
    assert "principio" in retencion.consejo(8, 60, 10.0, "bueno")
    assert "final" in retencion.consejo(55, 60, 10.0, "bueno")
    assert "gancho" in retencion.consejo(31.5, 60, 22.0, "débil")
    assert "poco a poco" in retencion.consejo(0, 60, 0.0, "bueno")

    trabajo, salida = tmp_path / "trabajo", tmp_path / "salida"
    (trabajo / "tiempos").mkdir(parents=True)
    (salida / "carpeta_a").mkdir(parents=True)
    tiempos = {"palabras": [{"texto": t, "inicio_s": i} for i, t in palabras]}
    (trabajo / "tiempos" / "tiempos.json").write_text(json.dumps(tiempos), encoding="utf-8")
    assert retencion.guardar_palabras(trabajo, salida / "carpeta_a")
    assert not retencion.guardar_palabras(tmp_path / "no_hay", salida / "carpeta_a")
    con = db.conectar(tmp_path / "datos.db")
    cuando = datetime(2026, 12, 20, 9, 0)
    cifras = {
        "vistas": 10, "vistas_con_interaccion": 10, "visto_pct": 50.0, "duracion_vista_s": 30.0,
        "minutos": 1.0, "me_gusta": 1, "comentarios": 1, "compartidos": 1, "suscriptores": 1,
    }  # fmt: skip
    for video, carpeta, puntos in [("videoCURVA1", "carpeta_a", curva), ("videoSINCUR", "carpeta_b", [])]:
        s = estadisticas.Subida(video, f"Titulo {video}", 60, "2026-12-10T17:00:00Z", "", "public")
        estadisticas.guardar_subidas(con, [s], {video: carpeta}, cuando)
        estadisticas.guardar_cifras(con, video, cifras, puntos, 0, cuando)
    (uno,) = retencion.analizar(con, salida)
    assert uno.gancho == "excelente" and uno.segundo == 31.5 and uno.se_decia == "the banker arrives"
    con.close()


def test_los_largos_anteriores_llegan_al_siguiente_episodio(tmp_path: Path) -> None:
    from fabrica.canal import decisiones, retencion
    from fabrica.datos import db
    from fabrica.escritura import episodios

    con = db.conectar(tmp_path / "datos.db")
    assert retencion.de_los_largos(con) == ""
    cuando = datetime(2027, 1, 20, 9, 0)
    cifras = {
        "vistas": 10, "vistas_con_interaccion": 10, "visto_pct": 38.4, "duracion_vista_s": 200.0,
        "minutos": 1.0, "me_gusta": 1, "comentarios": 1, "compartidos": 1, "suscriptores": 1,
    }  # fmt: skip
    curva = [(0.0, 1.0), (0.1, 0.8), (0.4, 0.7), (0.5, 0.45), (1.0, 0.3)]
    for video, duracion in [("largoCURVA1", 540), ("shortNOCUE1", 60)]:
        s = estadisticas.Subida(video, "Titulo", duracion, "2027-01-10T15:00:00Z", "", "public")
        estadisticas.guardar_subidas(con, [s], {video: f"2027-01-10_{video}"}, cuando)
        estadisticas.guardar_cifras(con, video, cifras, curva, 0, cuando)
    # un video viejo del canal, de antes de la fábrica (sin carpeta en `salida/`), nunca cuenta
    viejo = estadisticas.Subida("largoVIEJO1", "Viejo", 900, "2027-01-11T15:00:00Z", "", "public")
    estadisticas.guardar_subidas(con, [viejo], {}, cuando)
    estadisticas.guardar_cifras(con, "largoVIEJO1", cifras, curva, 0, cuando)
    assert [p.video for p in decisiones.publicados(con)] == ["largoCURVA1", "shortNOCUE1"]
    texto = retencion.de_los_largos(con)
    assert texto.count("\n- ") == 1 and "el 38% del episodio de 9 minutos" in texto and "minuto 4:03" in texto
    assert "minuto 4:03" in episodios.pedido("hipotesis", resultados=texto)
    con.close()


def test_el_resultado_vota_con_el_sustituto_calibrado_y_el_numero_de_studio_manda(tmp_path: Path) -> None:
    from fabrica.aprendizaje import automatico
    from fabrica.canal import decisiones, lectura
    from fabrica.datos import db

    # los cortes salen de los primeros 20: el tercio de arriba es «bueno» y el de abajo «malo»
    assert calculos_cierre.umbrales_del_sustituto(range(41, 60)) is None  # 19 no alcanzan
    assert calculos_cierre.umbrales_del_sustituto([*range(41, 61), 500]) == (47, 55)  # el 21.º ya no cuenta
    assert calculos_cierre.voto_por_sustituto(55, (47, 55)) == "bueno"
    assert calculos_cierre.voto_por_sustituto(46.9, (47, 55)) == "malo"
    assert calculos_cierre.voto_por_sustituto(54, (47, 55)) is None
    assert calculos_cierre.voto_por_sustituto(99, None) is None  # sin calibrar no vota
    assert calculos_cierre.voto_por_sustituto(70, (70, 70)) is None  # todos iguales: nadie es «bueno»

    con = db.conectar(tmp_path / "datos.db")
    ahora = datetime(2026, 12, 30, 9, 0)

    def subir(n: int, pct: float) -> int:
        video = f"shortNUM{n:03d}"
        s = estadisticas.Subida(video, f"Short {n}", 60, f"2026-12-{n:02d}T17:00:00Z", "", "public")
        estadisticas.guardar_subidas(con, [s], {video: f"carpeta_{n:03d}"}, ahora)
        cifras = {
            "vistas": 900, "vistas_con_interaccion": 500, "visto_pct": pct, "duracion_vista_s": 30.0,
            "minutos": 100.0, "me_gusta": 1, "comentarios": 1, "compartidos": 1, "suscriptores": 1,
        }  # fmt: skip
        estadisticas.guardar_cifras(con, video, cifras, [], 0, ahora)
        cur = con.execute(
            "INSERT INTO videos(titulo, estado, creado, carpeta) VALUES(?, 'listo', '2026-12-01', ?)",
            (f"Short {n}", str(tmp_path / "salida" / f"carpeta_{n:03d}")),
        )
        return int(cur.lastrowid or 0)

    ids = [subir(n, 40.0 + n) for n in range(1, 20)]  # 19 publicados: 41 a 59
    assert decisiones.umbrales_del_sustituto(con) is None
    assert lectura.registrar_resultados(con, ahora) == 0  # sin calibrar, el sustituto no vota
    assert con.execute("SELECT COUNT(*) FROM resultados").fetchone()[0] == 19  # pero el número queda guardado
    ids.append(subir(20, 130.0))  # visto en bucle: más de 100% no tumba la lectura
    assert decisiones.umbrales_del_sustituto(con) == (47.0, 55.0)
    assert (
        lectura.registrar_resultados(con, ahora) == 12
    )  # 6 malos (41 a 46) y 6 buenos (55 a 59 y el de 130)
    votos = dict(con.execute("SELECT video_id, bueno FROM votos WHERE origen = 'resultado'").fetchall())
    assert votos[ids[0]] == 0 and votos[ids[19]] == 1 and ids[9] not in votos
    assert (
        con.execute("SELECT visto_pct FROM resultados WHERE video_id = ?", (ids[19],)).fetchone()[0] == 100.0
    )

    # el creador copió «visto vs. deslizado» del mejor por el sustituto: 55% es «malo», y manda
    decisiones.guardar_manual(con, ids[19], 55.0, 130.0)
    assert decisiones.manuales(con) == {ids[19]: {"visto_vs_deslizado": 55.0, "pct_visto": 130.0}}
    lectura.registrar_resultados(con, ahora)
    assert con.execute("SELECT bueno FROM votos WHERE video_id = ?", (ids[19],)).fetchone()[0] == 0
    with pytest.raises(ValueError, match="0 a 100"):
        decisiones.guardar_manual(con, ids[0], 101.0, 50.0)
    assert automatico.registrar_resultado(con, ids[0], 250, "2026-12-01", sustituto=True) is None
    con.close()


def test_el_cuadro_de_studio_es_opcional_y_guarda_los_dos_numeros(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from streamlit.testing.v1 import AppTest

    from fabrica.canal import decisiones
    from fabrica.datos import db

    monkeypatch.setenv("FABRICA_RAIZ", str(tmp_path))
    monkeypatch.setenv("FABRICA_DB", str(tmp_path / "datos.db"))
    con = db.conectar(tmp_path / "datos.db")
    ahora = datetime(2026, 12, 30, 9, 0)
    s = estadisticas.Subida("shortNUM001", "Heavy Kid", 60, "2026-12-01T17:00:00Z", "", "public")
    estadisticas.guardar_subidas(con, [s], {"shortNUM001": "carpeta_001"}, ahora)
    cifras = {
        "vistas": 900, "vistas_con_interaccion": 500, "visto_pct": 61.0, "duracion_vista_s": 30.0,
        "minutos": 100.0, "me_gusta": 1, "comentarios": 1, "compartidos": 1, "suscriptores": 1,
    }  # fmt: skip
    estadisticas.guardar_cifras(con, "shortNUM001", cifras, [], 0, ahora)
    con.execute(
        "INSERT INTO videos(titulo, estado, creado, carpeta) VALUES('Heavy Kid', 'listo', '2026-12-01', ?)",
        (str(tmp_path / "salida" / "carpeta_001"),),
    )
    con.commit()
    app = Path(__file__).resolve().parents[1] / "src" / "fabrica" / "panel" / "app.py"
    at = AppTest.from_file(str(app), default_timeout=60).run()
    at.sidebar.radio[0].set_value("Aprendizaje").run()
    assert not at.exception
    assert any("empieza a votar cuando haya 20 Shorts" in c.value for c in at.caption)
    visto = next(n for n in at.number_input if n.label.startswith("Visto vs. deslizado"))
    visto.set_value(72.0)
    next(b for b in at.button if b.label == "Guardar").click().run()
    assert not at.exception and any("Guardado" in x.value for x in at.success)
    assert decisiones.manuales(con)[1]["visto_vs_deslizado"] == 72.0
    con.close()
