"""Personajes que se atraviesan (PROMPT 5.6, prueba 40). Sin Blender: solo cuentas sobre el plan.

Cada personaje y cada figurante lleva un cilindro invisible alrededor del cuerpo. Si dos cilindros se meten uno en
otro más de 5 cm en algún cuadro, se marca. No cuentan los contactos que pide la lista de tomas (`plan["contactos"]`:
golpe, empujón, dar la mano…), y solo entre esos dos personajes y durante esos cuadros.

Solo librería estándar (también lo puede importar Blender).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

RADIO = 0.5  # medio ancho del torso, la cabeza y los peinados (`movimiento.MEDIO_ANCHO_CUERPO`)
ALTO = 3.0
MAXIMO = 0.05
TUMBADO_GRADOS = 45.0  # más inclinado que esto: el cuerpo está acostado
CENTRO_TUMBADO = 1.4  # de los pies al centro del cuerpo acostado

Cilindro = tuple[float, float, float, float, float]  # x, y, z de abajo, z de arriba, radio


def cilindro(fila: Sequence[float], radio: float = RADIO) -> Cilindro:
    """El cilindro de un personaje desde una fila de `lugares` del plan: [cuadro, x, y, z, giro, inclinación, estira]."""
    x, y, z, giro = fila[1], fila[2], fila[3], fila[4]
    ix = fila[5] if len(fila) > 5 else 0.0
    estira = fila[6] if len(fila) > 6 else 1.0
    if abs(ix) > TUMBADO_GRADOS:  # acostado: un cilindro bajo sobre el centro del cuerpo
        lado = 1.0 if ix > 0 else -1.0
        fx, fy = math.sin(math.radians(giro)), -math.cos(math.radians(giro))
        return (x + fx * lado * CENTRO_TUMBADO, y + fy * lado * CENTRO_TUMBADO, z, z + 2 * radio, radio)
    return (x, y, z, z + ALTO * estira, radio)


def penetracion(a: Cilindro, b: Cilindro) -> float:
    """Cuánto se mete un cilindro en el otro, en metros (0 si no se tocan o uno pasa por encima del otro)."""
    if min(a[3], b[3]) - max(a[2], b[2]) <= 0:
        return 0.0
    return max(0.0, a[4] + b[4] - math.hypot(a[0] - b[0], a[1] - b[1]))


def _visibles(cambios: Iterable[Sequence[Any]], total: int) -> list[bool]:
    por_cuadro = {int(f): bool(v) for f, v in cambios}
    estado, salida = False, []
    for f in range(total):
        estado = por_cuadro.get(f, estado)
        salida.append(estado)
    return salida


def por_cuadro(plan: Mapping[str, Any], radio: float = RADIO) -> dict[str, dict[int, Cilindro]]:
    """El cilindro de cada personaje en cada cuadro en que sale (un lugar fijo dura hasta el siguiente)."""
    total = int(plan["total"])
    salida: dict[str, dict[int, Cilindro]] = {}
    for pid, p in plan["personajes"].items():
        visible = _visibles(p["visible"], total)
        filas = sorted(p["lugares"], key=lambda fila: fila[0])
        suyo: dict[int, Cilindro] = {}
        k = -1
        for f in range(total):
            while k + 1 < len(filas) and filas[k + 1][0] <= f:
                k += 1
            if k >= 0 and visible[f]:
                suyo[f] = cilindro(filas[k], radio)
        salida[pid] = suyo
    return salida


def _en_contacto(contactos: Sequence[Mapping[str, Any]], a: str, b: str, f: int) -> bool:
    return any({a, b} == set(c["quienes"]) and c["desde"] <= f < c["hasta"] for c in contactos)


def revisar(plan: Mapping[str, Any], maximo: float = MAXIMO, radio: float = RADIO) -> list[dict[str, Any]]:
    """Cada vez que dos personajes se atraviesan: quiénes, de qué cuadro a cuál y cuántos centímetros como máximo."""
    cilindros = por_cuadro(plan, radio)
    contactos = plan.get("contactos", ())
    toma_de = {f: t["n"] for t in plan["tomas"] for f in range(t["inicio"], t["fin"])}
    ids = sorted(cilindros)
    salida: list[dict[str, Any]] = []
    for i, a in enumerate(ids):
        for b in ids[i + 1 :]:
            abierto: dict[str, Any] | None = None
            for f in sorted(cilindros[a].keys() & cilindros[b].keys()):
                hondo = penetracion(cilindros[a][f], cilindros[b][f])
                if hondo > maximo and not _en_contacto(contactos, a, b, f):
                    if abierto is not None and f == abierto["hasta"] and toma_de.get(f) == abierto["toma"]:
                        abierto["hasta"] = f + 1
                        abierto["cm"] = max(abierto["cm"], round(hondo * 100, 1))
                    else:
                        abierto = {
                            "a": a, "b": b, "toma": toma_de.get(f), "desde": f, "hasta": f + 1,
                            "cm": round(hondo * 100, 1),
                        }  # fmt: skip
                        salida.append(abierto)
    return sorted(salida, key=lambda x: (x["desde"], x["a"], x["b"]))


def resumen(cruces: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return {
        "cruces": len(cruces),
        "cuadros": sum(c["hasta"] - c["desde"] for c in cruces),
        "peor_cm": max((c["cm"] for c in cruces), default=0.0),
    }
