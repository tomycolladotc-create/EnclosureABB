"""Elementos configurables montados en puerta y colores de luces piloto.

Fuente única de verdad: `datos/elementos_puerta.json`.
Coordenadas de cada elemento: `(x, y)` en mm desde la esquina inferior izquierda
de la puerta (`enclosure.externalBody`), acotadas dentro del margen definido en
el catálogo para no invadir bisagras, burlete ni cerraduras.
"""
from __future__ import annotations

import unicodedata

import rutas

CATALOG_FILE = "elementos_puerta.json"


def load_door_catalog() -> dict:
    """Lee el catálogo de elementos de puerta y colores de luces piloto."""
    return rutas.read_json(CATALOG_FILE)


def _norm_key(value: str | None) -> str:
    text = str(value or "").strip().lower()
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def pilot_color_spec(color_id: str | None, catalog: dict | None = None) -> dict:
    """Devuelve `{id, label, hex, ringHex}` para un color de piloto (por defecto: rojo)."""
    cat = catalog if catalog is not None else load_door_catalog()
    colors = cat.get("pilotColors") or []
    by_id = {_norm_key(c["id"]): c for c in colors}
    default_id = _norm_key(cat.get("defaultPilotColor"))
    key = _norm_key(color_id)
    chosen = by_id.get(key) or by_id.get(default_id) or (colors[0] if colors else {})
    return dict(chosen)


def _door_size(project: dict, catalog: dict) -> tuple[float, float]:
    layout = catalog.get("layout") or {}
    body = ((project or {}).get("enclosure") or {}).get("externalBody") or {}
    width = float(body.get("width") or layout["defaultDoorWidthMm"])
    height = float(body.get("height") or layout["defaultDoorHeightMm"])
    return width, height


def _element_dims(spec: dict) -> tuple[float, float, float | None, float, float, float | None]:
    """Retorna `(cutoutW, cutoutH, cutoutD, frontW, frontH, frontD)` en mm."""
    if spec.get("cutoutType") == "circle":
        cut_d = float(spec["diameterMm"])
        front_d = float(spec["frontDiameterMm"])
        return cut_d, cut_d, cut_d, front_d, front_d, front_d
    cut_w, cut_h = float(spec["cutoutMm"][0]), float(spec["cutoutMm"][1])
    front_w, front_h = float(spec["frontMm"][0]), float(spec["frontMm"][1])
    return cut_w, cut_h, None, front_w, front_h, None


def _clamp_bounds(door_w: float, door_h: float, front_w: float, front_h: float, margin: float) -> tuple[float, float, float, float]:
    min_x = margin + front_w / 2.0
    max_x = door_w - margin - front_w / 2.0
    if min_x > max_x:
        min_x = max_x = door_w / 2.0
    min_y = margin + front_h / 2.0
    max_y = door_h - margin - front_h / 2.0
    if min_y > max_y:
        min_y = max_y = door_h / 2.0
    return min_x, max_x, min_y, max_y


def _clamp_xy(x: float, y: float, bounds: tuple[float, float, float, float]) -> tuple[float, float]:
    min_x, max_x, min_y, max_y = bounds
    return max(min_x, min(max_x, x)), max(min_y, min(max_y, y))


def resolve_door_elements(project: dict, catalog: dict | None = None) -> list[dict]:
    """Resuelve `project['doorElements']` contra el catálogo y acota coordenadas a la puerta."""
    cat = catalog if catalog is not None else load_door_catalog()
    by_id = {item["id"]: item for item in cat.get("elements") or []}
    layout = cat.get("layout") or {}
    margin = float(layout["marginMm"])
    door_w, door_h = _door_size(project, cat)
    default_y = door_h * float(layout["defaultBandYRatio"])

    resolved: list[dict] = []
    for idx, raw in enumerate((project or {}).get("doorElements") or []):
        if not isinstance(raw, dict):
            continue
        catalog_id = raw.get("catalogId")
        spec = by_id.get(catalog_id)
        if spec is None:
            continue

        cut_w, cut_h, cut_d, front_w, front_h, front_d = _element_dims(spec)
        bounds = _clamp_bounds(door_w, door_h, front_w, front_h, margin)
        raw_x = door_w / 2.0 if raw.get("x") is None else float(raw["x"])
        raw_y = default_y if raw.get("y") is None else float(raw["y"])
        cx, cy = _clamp_xy(raw_x, raw_y, bounds)

        raw_color = raw.get("color") if raw.get("color") is not None else spec.get("defaultColor")
        if raw_color:
            cspec = pilot_color_spec(raw_color, cat)
            color_id = cspec["id"]
            color_hex = cspec["hex"]
            color_ring_hex = cspec["ringHex"]
        else:
            color_id = None
            color_hex = None
            color_ring_hex = None

        text_val = raw.get("text") if raw.get("text") is not None else raw.get("label", "")
        resolved.append({
            "id": str(raw.get("id") or f"de-{idx + 1}"),
            "catalogId": catalog_id,
            "label": spec["label"],
            "text": str(text_val or "").strip(),
            "x": round(cx, 1),
            "y": round(cy, 1),
            "cutoutType": spec["cutoutType"],
            "cutoutW": cut_w,
            "cutoutH": cut_h,
            "cutoutD": cut_d,
            "frontW": front_w,
            "frontH": front_h,
            "frontD": front_d,
            "depthMm": float(spec["depthMm"]),
            "color": color_id,
            "colorHex": color_hex,
            "colorRingHex": color_ring_hex,
            "bomCategory": spec["bomCategory"],
            "description": spec["description"],
            "orderCode": spec.get("orderCode"),
            "status": spec["status"],
            "source": spec["source"],
        })
    return resolved


def _overlaps_any(cx: float, cy: float, fw: float, fh: float, existing: list[dict], gap: float) -> bool:
    for item in existing:
        if (abs(cx - item["x"]) < (fw + item["frontW"]) / 2.0 + gap - 1e-6
                and abs(cy - item["y"]) < (fh + item["frontH"]) / 2.0 + gap - 1e-6):
            return True
    return False


def _candidate_values(start: float, low: float, high: float, step: float, direction: int = 1) -> list[float]:
    values: list[float] = []
    v = max(low, min(high, start))
    if direction >= 0:
        while v <= high + 1e-6:
            values.append(min(v, high))
            v += step
    else:
        while v >= low - 1e-6:
            values.append(max(v, low))
            v -= step
    return values


def _find_free_position(
    project: dict,
    spec: dict,
    catalog: dict,
    x: float | None,
    y: float | None,
) -> tuple[float, float]:
    layout = catalog.get("layout") or {}
    margin = float(layout["marginMm"])
    gap = float(layout["gapMm"])
    min_row_step = float(layout["minRowStepMm"])
    grid_step = float(layout["gridStepMm"])

    door_w, door_h = _door_size(project, catalog)
    _, _, _, front_w, front_h, _ = _element_dims(spec)
    bounds = _clamp_bounds(door_w, door_h, front_w, front_h, margin)
    min_x, max_x, min_y, max_y = bounds

    if x is not None and y is not None:
        return _clamp_xy(float(x), float(y), bounds)

    existing = resolve_door_elements(project, catalog)
    band_y = max(min_y, min(max_y, door_h * float(layout["defaultBandYRatio"])))
    row_step = max(front_h, min_row_step) + gap
    col_step = front_w + gap

    if y is not None:
        y_candidates = [max(min_y, min(max_y, float(y)))]
    else:
        down = _candidate_values(band_y, min_y, max_y, row_step, direction=-1)
        up = _candidate_values(band_y + row_step, min_y, max_y, row_step, direction=1)
        y_candidates = down + up

    if x is not None:
        x_candidates = [max(min_x, min(max_x, float(x)))]
    else:
        x_candidates = _candidate_values(min_x, min_x, max_x, col_step, direction=1)
        fine_x = _candidate_values(min_x, min_x, max_x, grid_step, direction=1)
        x_candidates = x_candidates + [v for v in fine_x if all(abs(v - c) > 1e-6 for c in x_candidates)]

    for cy in y_candidates:
        for cx in x_candidates:
            if not _overlaps_any(cx, cy, front_w, front_h, existing, gap):
                return cx, cy

    # Último recurso si la puerta está llena: franja por defecto acotada.
    fallback_x = max(min_x, min(max_x, float(x))) if x is not None else min_x
    fallback_y = max(min_y, min(max_y, float(y))) if y is not None else band_y
    return fallback_x, fallback_y


def _next_element_id(project: dict) -> str:
    used = {str(item.get("id") or "") for item in project.get("doorElements") or [] if isinstance(item, dict)}
    n = 1
    while f"de-{n}" in used:
        n += 1
    return f"de-{n}"


def add_door_element(
    project: dict,
    catalog_id: str,
    label: str = "",
    color: str | None = None,
    x: float | None = None,
    y: float | None = None,
) -> dict:
    """Agrega un elemento de puerta al proyecto en una posición libre y devuelve el dict creado."""
    catalog = load_door_catalog()
    by_id = {item["id"]: item for item in catalog.get("elements") or []}
    spec = by_id.get(catalog_id)
    if spec is None:
        raise ValueError(f"Elemento de puerta desconocido en el catálogo: {catalog_id!r}")

    elements = project.setdefault("doorElements", [])
    px, py = _find_free_position(project, spec, catalog, x, y)

    entry: dict = {
        "id": _next_element_id(project),
        "catalogId": catalog_id,
        "text": str(label or "").strip(),
        "x": round(px, 1),
        "y": round(py, 1),
    }
    if color is not None:
        entry["color"] = pilot_color_spec(color, catalog)["id"]
    elif spec.get("defaultColor"):
        entry["color"] = pilot_color_spec(spec["defaultColor"], catalog)["id"]

    elements.append(entry)
    return entry


def door_bom_items(project: dict, catalog: dict | None = None, *, generic: bool = False) -> list[dict]:
    """Agrupa los elementos de puerta en renglones listos para `bom.build_bom`."""
    cat = catalog if catalog is not None else load_door_catalog()
    resolved = resolve_door_elements(project, cat)
    if not resolved:
        return []

    grouped: dict[tuple[str, str | None], list[dict]] = {}
    for item in resolved:
        key = (item["catalogId"], item["color"])
        grouped.setdefault(key, []).append(item)

    rows: list[dict] = []
    for (_, color_id), items in grouped.items():
        first = items[0]
        desc = first["description"]
        if color_id:
            color_label = pilot_color_spec(color_id, cat)["label"].lower()
            desc = f"{desc} · color {color_label}"
        tags = [it["text"] or it["id"] for it in items]
        order_code = first.get("orderCode")
        is_gen = generic or not order_code
        code = "" if is_gen else str(order_code)
        if generic:
            st = first["status"] if str(first["status"]).startswith("a confirmar") else "genérico"
            src = ""
        else:
            st = first["status"]
            src = first["source"]
        rows.append({
            "category": first["bomCategory"],
            "code": code,
            "description": desc,
            "quantity": len(items),
            "unit": "u",
            "tags": ", ".join(tags),
            "status": st,
            "source": src,
        })
    return rows
