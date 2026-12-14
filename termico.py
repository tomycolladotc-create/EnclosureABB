"""Cálculo de disipación térmica del tablero según IEC 61439-1 e IEC TR 60890.

Todos los coeficientes, tablas de pérdidas por familia ABB, factores de montaje,
factores de diversidad (RDF) y kits de ventilación viven en datos/datos_termicos_abb.json.
"""
from __future__ import annotations

import re

import auditoria
import rutas

THERMAL_DATA_FILE = "datos_termicos_abb.json"


def load_thermal_data() -> dict:
    """Carga datos/datos_termicos_abb.json desde el directorio de datos del programa."""
    return rutas.read_json(THERMAL_DATA_FILE)


def _fmt_es(value: float, decimals: int = 1) -> str:
    return f"{value:.{decimals}f}".replace(".", ",")


def _lookup_enclosure_spec(project: dict, catalog: dict) -> dict:
    enc = project.get("enclosure") or {}
    enc_id = enc.get("id")
    enclosures = (catalog or {}).get("enclosures") or []
    if enc_id:
        for item in enclosures:
            if item.get("id") == enc_id:
                return item
    fun = enc.get("functional")
    if fun:
        for item in enclosures:
            if item.get("functional") == fun:
                return item
    return {}


def _resolve_poles(device: dict, shells: dict, default_poles: int) -> int:
    raw = device.get("poles")
    if raw is not None:
        try:
            val = int(raw)
            if val > 0:
                return val
        except (TypeError, ValueError):
            pass

    shell = shells.get(device.get("shell") or "") or {}
    if shell.get("poles"):
        try:
            val = int(shell["poles"])
            if val > 0:
                return val
        except (TypeError, ValueError):
            pass

    model = str(device.get("model") or "")
    shell_id = str(device.get("shell") or "")
    for text in (model, shell_id):
        if re.search(r"\b1P\s*\+\s*N\b|\bNA\b|\bSN\s?201|\b1pn\b", text, re.IGNORECASE):
            return 2
        m = re.search(r"(?:^|[\s._-])([1-4])P(?:$|[\s._-])", text, re.IGNORECASE)
        if m:
            return int(m.group(1))
        m_mcb = re.search(r"\b(?:S20|S80|S29|F20)([1-4])[A-Z]?\b", text, re.IGNORECASE)
        if m_mcb:
            return int(m_mcb.group(1))
        m_ot = re.search(r"\bOT\s?\d+[A-Z]+0?([1-4])\b", text, re.IGNORECASE)
        if m_ot:
            return int(m_ot.group(1))

    return int(default_poles)


def _bracket_watts(in_a: float, brackets: list[dict]) -> float:
    for entry in brackets:
        if in_a <= float(entry["maxInA"]):
            return float(entry["wattsPerPole"])
    return float(brackets[-1]["wattsPerPole"])


def _device_loss(device: dict, shells: dict, thermal_data: dict, import_rules: dict | None) -> dict:
    defaults = thermal_data["defaults"]
    loss_cfg = thermal_data["devicePowerLoss"]
    fallback_cfg = loss_cfg["fallbackWattsPerPoleByCurrent"]

    poles = _resolve_poles(device, shells, defaults["defaultPoles"])
    in_a = auditoria.rated_current(device, import_rules)
    effective_in = float(in_a) if in_a is not None else float(fallback_cfg["defaultInA"])

    model = str(device.get("model") or "").strip()
    search_text = " ".join(
        part for part in (model, str(device.get("series") or ""), str(device.get("shell") or "")) if part
    )

    matched_family = None
    for fam in loss_cfg.get("families") or []:
        if re.search(fam["pattern"], search_text, re.IGNORECASE):
            matched_family = fam
            break

    if matched_family is not None:
        w_per_pole = _bracket_watts(effective_in, matched_family["brackets"])
        source = matched_family["source"]
        status = matched_family.get("status", "catalogo-abb")
    else:
        w_per_pole = _bracket_watts(effective_in, fallback_cfg["brackets"])
        source = fallback_cfg["source"]
        status = fallback_cfg.get("status", "estimado-por-calibre")

    watts = round(w_per_pole * poles, 2)
    return {
        "tag": device.get("tag") or "",
        "circuit": device.get("circuit") or "",
        "model": model,
        "inA": in_a,
        "poles": poles,
        "watts": watts,
        "source": source,
        "status": status,
    }


def _lookup_rdf(outgoing_count: int, rdf_table) -> float:
    if outgoing_count <= 0:
        return 1.0
    entries = rdf_table.get("entries", []) if isinstance(rdf_table, dict) else list(rdf_table)
    for row in entries:
        if outgoing_count <= int(row["maxCircuits"]):
            return float(row["rdf"])
    return float(entries[-1]["rdf"]) if entries else 1.0


def _kit_conductance(kit: dict, defaults: dict) -> float:
    airflow = kit.get("airflowM3h")
    if airflow is not None and float(airflow) > 0:
        return float(defaults["airflowCoeffWPerM3hK"]) * float(airflow)
    cap_w = float(kit.get("coolingCapacityW") or 0.0)
    ref_dt = float(defaults["kitRefDeltaTK"])
    return cap_w / ref_dt if ref_dt > 0 else 0.0


def _select_kit(
    effective_loss_w: float,
    g_nat: float,
    max_delta_t: float,
    kits: list[dict],
    defaults: dict,
) -> dict | None:
    if not kits:
        return None
    ordered = sorted(kits, key=lambda k: float(k.get("coolingCapacityW") or 0.0))
    for kit in ordered:
        g_total = g_nat + _kit_conductance(kit, defaults)
        if g_total > 0 and (effective_loss_w / g_total) <= max_delta_t:
            return kit
    return ordered[-1]


def analyze_thermal(project: dict, catalog: dict, thermal_data: dict | None = None) -> dict:
    """Calcula la elevación de temperatura interior del tablero (IEC 61439-1 / IEC TR 60890)."""
    data = thermal_data if thermal_data is not None else load_thermal_data()
    defaults = data["defaults"]
    thermal_cfg = project.get("thermal") or {}

    ambient_c = float(
        thermal_cfg["ambientC"] if thermal_cfg.get("ambientC") is not None else defaults["ambientC"]
    )
    max_internal_c = float(
        thermal_cfg["maxInternalC"] if thermal_cfg.get("maxInternalC") is not None else defaults["maxInternalC"]
    )
    max_delta_t = round(max_internal_c - ambient_c, 2)
    forced_ventilation = bool(thermal_cfg.get("forcedVentilation", False))

    enc = project.get("enclosure") or {}
    enc_spec = _lookup_enclosure_spec(project, catalog)
    floor_standing = enc.get("floorStanding")
    if floor_standing is None:
        floor_standing = enc_spec.get("floorStanding", False)

    mounting_factors_map = data["mountingFactors"]
    default_mounting = "floor_wall" if floor_standing else defaults["mounting"]
    mounting = thermal_cfg.get("mounting") or default_mounting
    if mounting not in mounting_factors_map:
        mounting = default_mounting
    mounting_entry = mounting_factors_map[mounting]
    mounting_label = mounting_entry["label"]
    face_factors = mounting_entry["factors"]

    ext = enc.get("externalBody") or enc_spec.get("externalBody") or enc.get("functional") or {}
    w_m = float(ext.get("width") or 0.0) / 1000.0
    h_m = float(ext.get("height") or 0.0) / 1000.0
    d_m = float(ext.get("depth") or 0.0) / 1000.0

    face_areas = {
        "front": w_m * h_m,
        "back": w_m * h_m,
        "left": d_m * h_m,
        "right": d_m * h_m,
        "top": w_m * d_m,
        "bottom": w_m * d_m,
    }
    cooling_area_m2 = sum(float(face_factors.get(face, 0.0)) * area for face, area in face_areas.items())

    shells = {s["id"]: s for s in (catalog or {}).get("deviceShells") or []}
    import_rules = (catalog or {}).get("importRules")
    all_devices = list(project.get("devices") or []) + list(project.get("devicesNotDrawn") or [])
    main_dev = auditoria.main_device(project, import_rules)

    device_losses = []
    main_watts = 0.0
    outgoing_watts = 0.0
    outgoing_count = 0

    for dev in all_devices:
        loss = _device_loss(dev, shells, data, import_rules)
        device_losses.append(loss)
        if main_dev is not None and dev is main_dev:
            main_watts += loss["watts"]
        else:
            outgoing_watts += loss["watts"]
            outgoing_count += 1

    rdf = _lookup_rdf(outgoing_count, data["rdfTable"])
    raw_loss_w = sum(item["watts"] for item in device_losses)
    wiring_factor = float(defaults["internalWiringFactor"])
    effective_loss_w = (main_watts + outgoing_watts * (rdf ** 2)) * wiring_factor

    k_steel = float(defaults["kEnclosureSteel"])
    top_factor = float(defaults["topTemperatureFactor"])
    g_nat = (k_steel * cooling_area_m2) / top_factor if cooling_area_m2 > 0 else 0.0

    if g_nat > 0:
        natural_delta_t = effective_loss_w / g_nat
    else:
        natural_delta_t = 0.0 if effective_loss_w == 0 else float("inf")

    needs_ventilation = natural_delta_t > max_delta_t
    kits = data.get("ventilationKits") or []

    if needs_ventilation or forced_ventilation:
        recommended_kit = _select_kit(effective_loss_w, g_nat, max_delta_t, kits, defaults)
    else:
        recommended_kit = None

    if forced_ventilation and recommended_kit is not None:
        g_total = g_nat + _kit_conductance(recommended_kit, defaults)
        delta_t = (effective_loss_w / g_total) if g_total > 0 else natural_delta_t
    else:
        delta_t = natural_delta_t

    internal_top_c = ambient_c + delta_t
    warning_ratio = float(defaults["warningRatio"])

    if delta_t > max_delta_t:
        status = "overload"
        ok = False
    elif max_delta_t > 0 and delta_t >= max_delta_t * warning_ratio:
        status = "warning"
        ok = True
    else:
        status = "ok"
        ok = True

    delta_t_r = round(delta_t, 2)
    internal_top_r = round(internal_top_c, 2)
    cooling_area_r = round(cooling_area_m2, 3)
    raw_loss_r = round(raw_loss_w, 2)
    effective_loss_r = round(effective_loss_w, 2)

    vent_note = ""
    if forced_ventilation and recommended_kit:
        vent_note = f" con ventilación forzada ({recommended_kit['label']})"
    elif needs_ventilation and recommended_kit:
        vent_note = f" · requiere ventilación forzada ({recommended_kit['label']})"

    if status == "overload":
        summary = (
            f"Sobrecarga térmica: T_int {_fmt_es(internal_top_r)} °C supera {_fmt_es(max_internal_c)} °C "
            f"(ΔT {_fmt_es(delta_t_r)} K > {_fmt_es(max_delta_t)} K) · P_eff {_fmt_es(effective_loss_r)} W · "
            f"Ae {_fmt_es(cooling_area_r, 2)} m² ({mounting_label}){vent_note}."
        )
    elif status == "warning":
        summary = (
            f"Térmico al límite: T_int {_fmt_es(internal_top_r)} °C "
            f"(ΔT {_fmt_es(delta_t_r)} K / {_fmt_es(max_delta_t)} K) · P_eff {_fmt_es(effective_loss_r)} W · "
            f"Ae {_fmt_es(cooling_area_r, 2)} m² ({mounting_label}){vent_note}."
        )
    else:
        summary = (
            f"Térmico OK: T_int {_fmt_es(internal_top_r)} °C "
            f"(ΔT {_fmt_es(delta_t_r)} K ≤ {_fmt_es(max_delta_t)} K) · P_eff {_fmt_es(effective_loss_r)} W · "
            f"Ae {_fmt_es(cooling_area_r, 2)} m² ({mounting_label}){vent_note}."
        )

    return {
        "ok": ok,
        "status": status,
        "ambientC": ambient_c,
        "maxInternalC": max_internal_c,
        "maxDeltaTK": max_delta_t,
        "deltaTK": delta_t_r,
        "internalTopC": internal_top_r,
        "mounting": mounting,
        "mountingLabel": mounting_label,
        "coolingAreaM2": cooling_area_r,
        "rawLossW": raw_loss_r,
        "effectiveLossW": effective_loss_r,
        "rdf": rdf,
        "needsVentilation": needs_ventilation,
        "forcedVentilation": forced_ventilation,
        "recommendedKit": recommended_kit,
        "deviceLosses": device_losses,
        "summary": summary,
    }


def ventilation_bom_items(project: dict, catalog: dict, thermal_data: dict | None = None) -> list[dict]:
    """Devuelve renglones de lista de materiales de ventilación sólo si forcedVentilation está activo."""
    thermal_cfg = project.get("thermal") or {}
    if not thermal_cfg.get("forcedVentilation"):
        return []

    result = analyze_thermal(project, catalog, thermal_data)
    kit = result.get("recommendedKit")
    if not kit:
        return []

    category = kit.get("bomCategory", "Ventilación")
    status = kit.get("status", "genérico")
    source = kit.get("source", "")
    cutout = kit.get("cutoutMm")
    components = kit.get("components") or []

    if components:
        return [
            {
                "category": category,
                "code": comp.get("orderCode") or "",
                "description": comp["description"],
                "quantity": int(comp.get("quantity", 1)),
                "unit": comp.get("unit", "u"),
                "tags": "Térmico",
                "status": comp.get("status", status),
                "source": comp.get("source", source),
                "kitId": kit["id"],
                "cutoutMm": cutout,
            }
            for comp in components
        ]

    return [
        {
            "category": category,
            "code": kit.get("orderCode") or "",
            "description": kit["description"],
            "quantity": 1,
            "unit": "u",
            "tags": "Térmico",
            "status": status,
            "source": source,
            "kitId": kit["id"],
            "cutoutMm": cutout,
        }
    ]
