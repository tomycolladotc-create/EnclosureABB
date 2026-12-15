"""Asignación gráfica de fases (R, S, T, N) y balance de cargas por fase según AEA 90364 / IRAM 2183.

- Equipos 4P → R-S-T-N (`RSTN`).
- Equipos 3P → R-S-T (`RST`).
- Equipos 2P / 1P+N → una fase (`R`, `S` o `T`) + Neutro (`N`). Si el equipo no tiene
  fase explícita (`device["phase"]`), se asigna de forma determinista / equilibrada.
- Colores y umbral de desbalance salen de `datos/reglas_layout.json -> phases`.
"""
from __future__ import annotations

import copy
import re
import auditoria
import rutas

VALID_MONO = ("R", "S", "T")
VALID_PHASES = ("R", "S", "T", "RST", "RSTN")


def _device_in_a(device: dict) -> float:
    val = auditoria.rated_current(device)
    if val:
        return float(val)
    model = str(device.get("model") or "")
    m = re.search(r"\b[BCDK]\s*(\d+(?:[.,]\d+)?)", model, re.I)
    if m:
        return float(m.group(1).replace(",", "."))
    return 0.0


def load_phase_rules() -> dict:
    return (rutas.read_json("reglas_layout.json") or {}).get("phases") or {}


def _poles_of(device: dict, shells: dict) -> int:
    p = device.get("poles")
    if isinstance(p, (int, float)) and p >= 2:
        return int(p)
    spec = shells.get(device.get("shell") or "", {})
    if spec.get("poles"):
        return int(spec["poles"])
    model = str(device.get("model") or "").upper()
    if "4P" in model or "3P+N" in model:
        return 4
    if "3P" in model:
        return 3
    return 2


def device_phase(device: dict, catalog: dict | None = None, default_mono: str = "R") -> str:
    """Devuelve la asignación de fase de un equipo: 'R', 'S', 'T', 'RST' o 'RSTN'."""
    shells = {s["id"]: s for s in (catalog or {}).get("deviceShells", [])}
    poles = _poles_of(device, shells)
    explicit = str(device.get("phase") or "").strip().upper()
    if poles >= 4:
        return "RSTN"
    if poles == 3:
        return "RST"
    if explicit in VALID_MONO:
        return explicit
    return default_mono if default_mono in VALID_MONO else "R"


def pole_sequence(device: dict, catalog: dict | None = None, default_mono: str = "R") -> list[str]:
    """Devuelve la secuencia exacta de conductores por polo del equipo (para dibujar bornes/conductores)."""
    ph = device_phase(device, catalog, default_mono=default_mono)
    if ph == "RSTN":
        return ["R", "S", "T", "N"]
    if ph == "RST":
        return ["R", "S", "T"]
    return [ph, "N"]


def analyze_phases(project: dict, catalog: dict | None = None) -> dict:
    """Analiza la distribución de fases (R, S, T) en los circuitos de salida del tablero.

    Devuelve cargas en A, cantidad de circuitos por fase, % de desbalance y mapa por equipo.
    """
    rules = load_phase_rules()
    max_imb = float(rules.get("maxImbalancePercent", 20))
    conductors = rules.get("conductors") or {}
    shells = {s["id"]: s for s in (catalog or {}).get("deviceShells", [])}
    devices = project.get("devices") or []
    main = auditoria.main_device(project)
    main_tag = main.get("tag") if main else None

    loads = {"R": 0.0, "S": 0.0, "T": 0.0}
    counts = {"R": 0, "S": 0, "T": 0}
    tri_count = 0
    mono_idx = 0
    by_tag = {}

    for d in devices:
        poles = _poles_of(d, shells)
        in_a = _device_in_a(d)
        is_main = bool(main_tag and d.get("tag") == main_tag and not d.get("circuit"))
        if poles >= 3:
            ph = "RSTN" if poles >= 4 else "RST"
            seq = ["R", "S", "T", "N"] if poles >= 4 else ["R", "S", "T"]
            if not is_main:
                tri_count += 1
                for p in VALID_MONO:
                    loads[p] += in_a
                    counts[p] += 1
        else:
            default_ph = VALID_MONO[mono_idx % 3]
            ph = device_phase(d, catalog, default_mono=default_ph)
            mono_idx += 1
            seq = [ph, "N"]
            if not is_main:
                loads[ph] += in_a
                counts[ph] += 1
        by_tag[d.get("tag") or ""] = {
            "phase": ph,
            "poles": poles,
            "sequence": seq,
            "inA": round(in_a, 1),
            "isMain": is_main,
            "editable": poles == 2,
        }

    vals = [loads["R"], loads["S"], loads["T"]]
    max_v, min_v = max(vals), min(vals)
    avg_v = sum(vals) / 3.0
    imbalance_pct = round(100.0 * (max_v - min_v) / max_v, 1) if max_v > 0 else 0.0
    status = "warning" if (imbalance_pct > max_imb and max_v > 0) else "ok"

    return {
        "loadsA": {k: round(v, 1) for k, v in loads.items()},
        "counts": counts,
        "trifasicos": tri_count,
        "averageA": round(avg_v, 1),
        "imbalancePct": imbalance_pct,
        "maxImbalancePct": max_imb,
        "status": status,
        "byTag": by_tag,
        "conductors": conductors,
        "source": rules.get("source", "AEA 90364-7-771 / IRAM 2183"),
    }


def balance_phases(project: dict, catalog: dict | None = None) -> tuple[dict, dict]:
    """Asigna automáticamente las fases R, S, T a todos los circuitos monofásicos (2P / 1P+N)
    para minimizar el desbalance de corriente entre fases (algoritmo LPT).
    Devuelve (proyecto_actualizado, analisis_fases)."""
    updated = copy.deepcopy(project)
    shells = {s["id"]: s for s in (catalog or {}).get("deviceShells", [])}
    main = auditoria.main_device(updated)
    main_tag = main.get("tag") if main else None

    mono_devs = []
    for d in updated.get("devices") or []:
        poles = _poles_of(d, shells)
        if poles >= 4:
            d["phase"] = "RSTN"
        elif poles == 3:
            d["phase"] = "RST"
        else:
            is_main = bool(main_tag and d.get("tag") == main_tag and not d.get("circuit"))
            if is_main:
                d["phase"] = d.get("phase") if d.get("phase") in VALID_MONO else "R"
            else:
                mono_devs.append((_device_in_a(d), d))

    # Ordenar de mayor a menor corriente (LPT) para óptimo equilibrio
    mono_devs.sort(key=lambda item: -item[0])
    acc = {"R": 0.0, "S": 0.0, "T": 0.0}
    for in_a, d in mono_devs:
        target = min(VALID_MONO, key=lambda p: (acc[p], VALID_MONO.index(p)))
        d["phase"] = target
        acc[target] += in_a if in_a > 0 else 1.0

    return updated, analyze_phases(updated, catalog)
