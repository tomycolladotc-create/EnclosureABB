"""Borneras de salida (planilla + cómputo) y exportación de etiquetas y marcadores de cable.

Módulo genérico (ABB / TE Connectivity SNK serie ZS para borneras DIN) que resuelve:
- P2.6: Selección de bornes por sección de cable, planilla de bornera de salida (X1:1..N),
  ancho ocupado sobre riel DIN (con topes finales BAM4 y tapas finales ES4) y renglones de
  cómputo de materiales (sólo cuando `project["terminalBlock"]["enabled"]` es True).
- P2.8: Exportación de placas grabadas de puerta (`cad_export.door_features`), portaetiquetas
  de circuitos (`etiquetas.label_boxes`) y marcadores de cable origen–destino (ambos extremos)
  en CSV (UTF-8-SIG) y en PDF A4 vectorial listo para imprimir y cortar a escala 1:1 mm.
"""
from __future__ import annotations

import csv
import io
import re
from collections import OrderedDict

import rutas
from accesorios import _poles as _device_poles
from accesorios import parse_cable_conductors
from auditoria import main_device
from cad_export import door_features
from etiquetas import label_boxes

# Tabla de bornes de paso y tierra ABB / TE Connectivity Entrelec SNK serie ZS (riel DIN TH35).
# Clave: sección máxima admitida en mm².
TERMINAL_SIZES: dict[float, dict] = {
    2.5: {
        "model": "ZS4",
        "widthMm": 5.2,
        "orderCode": "1SNK505010R0000",
        "peCode": "1SNK505150R0000",
        "source": "Catálogo ABB / TE Entrelec SNK serie ZS (0,2–4 mm²)",
        "status": "a confirmar (disponibilidad Argentina)",
    },
    4: {
        "model": "ZS4",
        "widthMm": 5.2,
        "orderCode": "1SNK505010R0000",
        "peCode": "1SNK505150R0000",
        "source": "Catálogo ABB / TE Entrelec SNK serie ZS (0,2–4 mm²)",
        "status": "a confirmar (disponibilidad Argentina)",
    },
    6: {
        "model": "ZS6",
        "widthMm": 6.0,
        "orderCode": "1SNK506010R0000",
        "peCode": "1SNK506150R0000",
        "source": "Catálogo ABB / TE Entrelec SNK serie ZS (0,2–6 mm²)",
        "status": "a confirmar (disponibilidad Argentina)",
    },
    10: {
        "model": "ZS10",
        "widthMm": 8.0,
        "orderCode": "1SNK508010R0000",
        "peCode": "1SNK508150R0000",
        "source": "Catálogo ABB / TE Entrelec SNK serie ZS (0,5–10 mm²)",
        "status": "a confirmar (disponibilidad Argentina)",
    },
    16: {
        "model": "ZS16",
        "widthMm": 10.0,
        "orderCode": "1SNK510010R0000",
        "peCode": "1SNK510150R0000",
        "source": "Catálogo ABB / TE Entrelec SNK serie ZS (0,5–16 mm²)",
        "status": "a confirmar (disponibilidad Argentina)",
    },
    35: {
        "model": "ZS35",
        "widthMm": 16.0,
        "orderCode": "1SNK516010R0000",
        "peCode": "1SNK516150R0000",
        "source": "Catálogo ABB / TE Entrelec SNK serie ZS (6–35 mm²)",
        "status": "a confirmar (disponibilidad Argentina)",
    },
    70: {
        "model": "ZS70",
        "widthMm": 22.0,
        "orderCode": "1SNK522010R0000",
        "peCode": "1SNK522150R0000",
        "source": "Catálogo ABB / TE Entrelec SNK serie ZS (16–70 mm²)",
        "status": "a confirmar (disponibilidad Argentina)",
    },
}

END_STOP: dict = {
    "model": "BAM4",
    "widthMm": 10.0,
    "orderCode": "1SNK900001R0000",
    "source": "Catálogo ABB / TE Entrelec SNK (tope final BAM4, ver datos/accesorios_abb.json)",
    "status": "verificado",
}

END_PLATE: dict = {
    "model": "ES4",
    "widthMm": 2.2,
    "orderCode": "1SNK505910R0000",
    "source": "Catálogo ABB / TE Entrelec SNK (tapa final ES4 para serie ZS)",
    "status": "a confirmar (disponibilidad Argentina)",
}

DEFAULT_SECTION_MM2 = 2.5
CABLE_MARKER_WIDTH_MM = 58.0
CABLE_MARKER_HEIGHT_MM = 12.0
CABLE_MARKER_FONT_MM = 3.0


def _label_rules() -> dict:
    return rutas.read_json("reglas_layout.json")["labels"]


def select_terminal(section_mm2: float) -> dict:
    """Elige el borne SNK/ZS más chico cuya sección máxima sea >= `section_mm2`."""
    sec = float(section_mm2) if section_mm2 is not None else DEFAULT_SECTION_MM2
    ordered = sorted(TERMINAL_SIZES.items(), key=lambda kv: float(kv[0]))
    for max_sec, spec in ordered:
        if sec <= float(max_sec) + 1e-9:
            return {"maxSectionMm2": float(max_sec), **spec}
    max_sec, spec = ordered[-1]
    return {"maxSectionMm2": float(max_sec), **spec, "oversized": True}


def _outgoing_devices(project: dict) -> list[dict]:
    """Equipos de circuitos de salida: los que tienen `circuit` o los no-principales con `shell`."""
    main = main_device(project)
    out = []
    for d in project.get("devices") or []:
        if d.get("circuit") or (d is not main and d.get("shell")):
            out.append(d)
    return out


def _active_pole_labels(count: int) -> list[str]:
    if count <= 0:
        return []
    if count == 1:
        return ["L1"]
    if count == 2:
        return ["L1", "N"]
    if count == 3:
        return ["L1", "L2", "L3"]
    if count == 4:
        return ["L1", "L2", "L3", "N"]
    base = ["L1", "L2", "L3", "N"]
    return base + [f"C{i}" for i in range(5, count + 1)]


def _count_pe_conductors(cable_str: str) -> int:
    """Cuenta cuántos conductores de tierra (token G, ej. 1G2.5 / G10) declara la formación de cable."""
    if not cable_str or not isinstance(cable_str, str):
        return 0
    text = cable_str.strip().replace("×", "x").replace("X", "x").replace(",", ".")
    pe = 0
    for part in re.split(r"\s*\+\s*", text):
        m = re.match(r"^(\d*)\s*[gG]\s*(\d+(?:\.\d+)?)$", part.strip())
        if m:
            pe += min(int(m.group(1)) if m.group(1) else 1, 40)
    return pe


def _device_conductors(device: dict) -> list[tuple[str, float]]:
    """Devuelve [(polo, seccion_mm2), ...] para un circuito de salida."""
    cable_str = str(device.get("cable") or "").strip()
    if cable_str:
        sections = parse_cable_conductors(cable_str, DEFAULT_SECTION_MM2)
        if sections:
            pe_count = min(_count_pe_conductors(cable_str), len(sections))
            active_count = len(sections) - pe_count
            poles = _active_pole_labels(active_count) + ["PE"] * pe_count
            return list(zip(poles, sections))
    poles_n = _device_poles(device) or 2
    active = _active_pole_labels(int(poles_n))
    return [(p, DEFAULT_SECTION_MM2) for p in active] + [("PE", DEFAULT_SECTION_MM2)]


def build_terminal_schedule(project: dict, catalog: dict) -> dict:
    """Arma la planilla de bornera de salida del tablero.

    Retorna dict con `prefix`, `rows`, `totalWidthMm`, `summary`, `sectionGroups`, `endStops`, `endPlates`.
    """
    tb_cfg = project.get("terminalBlock") or {}
    prefix = str(tb_cfg.get("prefix") or "X1").strip() or "X1"
    rows: list[dict] = []
    summary: dict[str, int] = OrderedDict()
    section_models: set[str] = set()
    terminals_width = 0.0
    seq = 1

    for d in _outgoing_devices(project):
        circuit = str(d.get("circuit") or d.get("tag") or "")
        device_tag = str(d.get("tag") or "")
        cable = str(d.get("cable") or "")
        destination = str(d.get("destination") or d.get("load") or d.get("circuit") or "")
        for pole, sec in _device_conductors(d):
            spec = select_terminal(sec)
            is_pe = pole == "PE"
            model = f"{spec['model']}-PE" if is_pe else spec["model"]
            code = spec["peCode"] if is_pe else spec["orderCode"]
            rows.append({
                "terminalNo": f"{prefix}:{seq}",
                "circuit": circuit,
                "deviceTag": device_tag,
                "pole": pole,
                "cable": cable,
                "sectionMm2": float(sec),
                "terminalModel": model,
                "orderCode": code,
                "destination": destination,
            })
            summary[model] = summary.get(model, 0) + 1
            section_models.add(spec["model"])
            terminals_width += float(spec["widthMm"])
            seq += 1

    if not rows:
        return {
            "prefix": prefix,
            "rows": [],
            "totalWidthMm": 0.0,
            "summary": {},
            "sectionGroups": 0,
            "endStops": 0,
            "endPlates": 0,
        }

    section_groups = len(section_models)
    end_stops = 2
    end_plates = section_groups
    total_width = round(
        terminals_width + end_stops * END_STOP["widthMm"] + end_plates * END_PLATE["widthMm"],
        1,
    )
    return {
        "prefix": prefix,
        "rows": rows,
        "totalWidthMm": total_width,
        "summary": dict(summary),
        "sectionGroups": section_groups,
        "endStops": end_stops,
        "endPlates": end_plates,
    }


def _spec_by_model(base_model: str) -> dict:
    """Devuelve la ficha de mayor sección correspondiente al modelo base (p. ej. ZS4 -> 4 mm²)."""
    matches = [
        (float(max_sec), spec)
        for max_sec, spec in TERMINAL_SIZES.items()
        if spec["model"] == base_model
    ]
    if not matches:
        return {"maxSectionMm2": 0.0, "widthMm": 0.0, "source": "", "status": "a confirmar"}
    max_sec, spec = max(matches, key=lambda kv: kv[0])
    return {"maxSectionMm2": max_sec, **spec}


def terminal_bom_items(project: dict, catalog: dict) -> list[dict]:
    """Devuelve los renglones de cómputo de bornera de salida (categoría 'Bornera de salida')
    ÚNICAMENTE cuando `(project.get('terminalBlock') or {}).get('enabled')` es True."""
    if not (project.get("terminalBlock") or {}).get("enabled"):
        return []
    schedule = build_terminal_schedule(project, catalog)
    rows = schedule["rows"]
    if not rows:
        return []

    prefix = schedule["prefix"]
    power_groups: dict[tuple[str, str], dict] = OrderedDict()
    pe_groups: dict[tuple[str, str], dict] = OrderedDict()

    for r in rows:
        is_pe = r["pole"] == "PE"
        bucket = pe_groups if is_pe else power_groups
        key = (r["terminalModel"], r["orderCode"])
        g = bucket.setdefault(key, {"qty": 0, "tags": []})
        g["qty"] += 1
        tag = r["deviceTag"] or r["circuit"]
        if tag and tag not in g["tags"]:
            g["tags"].append(tag)

    items: list[dict] = []
    for (model, code), g in power_groups.items():
        spec = _spec_by_model(model)
        items.append({
            "category": "Bornera de salida",
            "code": code,
            "description": (
                f"Borne de paso {model} hasta {spec['maxSectionMm2']:g} mm² "
                f"({spec['widthMm']:g} mm, riel DIN) · bornera de salida {prefix}"
            ),
            "quantity": g["qty"],
            "unit": "u",
            "tags": ", ".join(g["tags"]),
            "status": spec["status"],
            "source": spec["source"],
        })

    for (model, code), g in pe_groups.items():
        base_model = model[:-3] if model.endswith("-PE") else model
        spec = _spec_by_model(base_model)
        items.append({
            "category": "Bornera de salida",
            "code": code,
            "description": (
                f"Borne de tierra {model} hasta {spec['maxSectionMm2']:g} mm² "
                f"({spec['widthMm']:g} mm, verde-amarillo, riel DIN) · bornera de salida {prefix}"
            ),
            "quantity": g["qty"],
            "unit": "u",
            "tags": ", ".join(g["tags"]),
            "status": spec["status"],
            "source": spec["source"],
        })

    items.append({
        "category": "Bornera de salida",
        "code": END_STOP["orderCode"],
        "description": (
            f"Tope final de bornera {END_STOP['model']} ({END_STOP['widthMm']:g} mm, riel DIN) "
            f"· bornera de salida {prefix}"
        ),
        "quantity": schedule["endStops"],
        "unit": "u",
        "tags": prefix,
        "status": END_STOP["status"],
        "source": END_STOP["source"],
    })

    items.append({
        "category": "Bornera de salida",
        "code": END_PLATE["orderCode"],
        "description": (
            f"Tapa final de bornera {END_PLATE['model']} ({END_PLATE['widthMm']:g} mm) "
            f"· una por grupo de sección ({prefix})"
        ),
        "quantity": schedule["endPlates"],
        "unit": "u",
        "tags": prefix,
        "status": END_PLATE["status"],
        "source": END_PLATE["source"],
    })
    return items


def _enclosure_spec(project: dict, catalog: dict) -> dict:
    cab = project.get("enclosure") or {}
    enclosures = (catalog or {}).get("enclosures") or []
    return (
        next((e for e in enclosures if e.get("id") == cab.get("id")), None)
        or next((e for e in enclosures if cab.get("functional") and e.get("functional") == cab.get("functional")), None)
        or {}
    )


def _collect_labels(projects: dict[str, dict], catalog: dict) -> list[dict]:
    """Reúne en una única fuente las 3 familias de etiquetas para CSV y PDF:
    1) Placa puerta (`cad_export.door_features`)
    2) Portaetiqueta (`etiquetas.label_boxes`)
    3) Marcador cable (origen -> destino + formación de cable, 2 unidades por cable: ambos extremos).
    """
    rules = _label_rules()
    rows: list[dict] = []

    for board, project in (projects or {}).items():
        cab = project.get("enclosure") or {}
        body = cab.get("externalBody") or {"width": 600, "height": 800}
        spec = _enclosure_spec(project, catalog)

        # 1) Placa grabada de puerta
        door = door_features(project, spec.get("structure"), body)
        pl = door["plate"]
        rows.append({
            "board": board,
            "type": "Placa puerta",
            "tag": "Puerta",
            "text": pl["text"],
            "detail": "Placa grabada de puerta",
            "quantity": 1,
            "widthMm": round(float(pl["w"]), 1),
            "heightMm": round(float(pl["h"]), 1),
            "fontMm": round(float(pl["font"]), 1),
        })

        # 2) Portaetiquetas de circuitos / equipos
        devices = project.get("devices") or []
        plate_w = (cab.get("functional") or {}).get("width") or body.get("width") or 600
        boxes = label_boxes(devices, plate_w, rules) if devices else []
        for d, b in zip(devices, boxes):
            text = str(d.get("circuit") or d.get("tag") or "")
            rows.append({
                "board": board,
                "type": "Portaetiqueta",
                "tag": str(d.get("tag") or ""),
                "text": text,
                "detail": str(d.get("model") or ""),
                "quantity": 1,
                "widthMm": round(float(b["w"]), 1),
                "heightMm": round(float(rules["heightMm"]), 1),
                "fontMm": round(float(b["font"]), 1),
            })

        # 3) Marcadores de cable (origen -> destino, 2 por cable: ambos extremos)
        for d in _outgoing_devices(project):
            circuit = str(d.get("circuit") or d.get("tag") or "")
            dest = str(d.get("destination") or d.get("load") or circuit)
            cable = str(d.get("cable") or "").strip()
            detail = f"{cable} (ambos extremos)" if cable else "Cable sin definir (ambos extremos)"
            rows.append({
                "board": board,
                "type": "Marcador cable",
                "tag": str(d.get("tag") or ""),
                "text": f"{board} / {circuit} -> {dest}",
                "detail": detail,
                "cable": cable,
                "quantity": 2,
                "widthMm": CABLE_MARKER_WIDTH_MM,
                "heightMm": CABLE_MARKER_HEIGHT_MM,
                "fontMm": CABLE_MARKER_FONT_MM,
            })

    return rows


def build_labels_csv(projects: dict[str, dict], catalog: dict) -> bytes:
    """Exporta un CSV UTF-8-SIG (delimitador ';') con placas de puerta, portaetiquetas y marcadores de cable."""
    labels = _collect_labels(projects, catalog)
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow([
        "Tablero",
        "Tipo",
        "Equipo / Tag",
        "Texto",
        "Detalle / Cable",
        "Cantidad",
        "Ancho (mm)",
        "Alto (mm)",
        "Letra (mm)",
    ])
    for item in labels:
        writer.writerow([
            item["board"],
            item["type"],
            item["tag"],
            item["text"],
            item["detail"],
            item["quantity"],
            item["widthMm"],
            item["heightMm"],
            item["fontMm"],
        ])
    return buf.getvalue().encode("utf-8-sig")


def build_labels_pdf(projects: dict[str, dict], catalog: dict) -> bytes:
    """Genera un PDF A4 vectorial listo para imprimir y cortar a escala 1:1 mm
    (o claramente escalado si supera 180 mm) con placas de puerta, portaetiquetas y marcadores de cable."""
    try:
        import pymupdf as fitz  # PyMuPDF (importación diferida)
    except ImportError:
        import fitz  # pragma: no cover

    mm = 72.0 / 25.4
    page_w_mm = 210.0
    page_h_mm = 297.0
    margin_x = 12.0
    margin_top = 14.0
    margin_bottom = 14.0
    usable_w = page_w_mm - 2.0 * margin_x  # 186 mm
    max_unscaled_w = 180.0
    gap_x = 3.0
    gap_y = 4.0

    labels = _collect_labels(projects, catalog)
    doc = fitz.open()
    page_num = 0
    page = None
    cur_y = margin_top

    def new_page():
        nonlocal page, page_num, cur_y
        page_num += 1
        page = doc.new_page(width=page_w_mm * mm, height=page_h_mm * mm)
        # Encabezado de hoja
        page.insert_text(
            fitz.Point(margin_x * mm, (margin_top - 4.0) * mm),
            "ETIQUETAS, PLACAS DE PUERTA Y MARCADORES DE CABLE · ESCALA 1:1 (mm)",
            fontsize=8.5,
            fontname="hebo",
            color=(0.12, 0.16, 0.22),
        )
        page.insert_text(
            fitz.Point((page_w_mm - margin_x - 16.0) * mm, (margin_top - 4.0) * mm),
            f"Pág. {page_num}",
            fontsize=8.0,
            fontname="helv",
            color=(0.35, 0.4, 0.46),
        )
        page.draw_line(
            fitz.Point(margin_x * mm, (margin_top - 2.0) * mm),
            fitz.Point((page_w_mm - margin_x) * mm, (margin_top - 2.0) * mm),
            color=(0.75, 0.78, 0.82),
            width=0.5,
        )
        cur_y = margin_top + 3.0

    def ensure_space(needed_mm: float):
        nonlocal cur_y
        if page is None or cur_y + needed_mm > page_h_mm - margin_bottom:
            new_page()

    def fit_fontsize_pt(text: str, max_w_pt: float, start_pt: float, fontname: str = "hebo", min_pt: float = 4.5) -> float:
        size = max(start_pt, min_pt)
        while size > min_pt and fitz.get_text_length(text, fontname=fontname, fontsize=size) > max_w_pt:
            size = round(size - 0.3, 2)
        return max(size, min_pt)

    def draw_centered_text(rect_mm: tuple[float, float, float, float], text: str, font_mm: float, fontname: str = "hebo", color=(0.05, 0.07, 0.1)):
        x0, y0, x1, y1 = rect_mm
        bw_pt = max((x1 - x0) * mm - 4.0, 6.0)
        bh_pt = (y1 - y0) * mm
        fs_pt = fit_fontsize_pt(text, bw_pt, min(font_mm * mm, bh_pt * 0.72), fontname=fontname)
        tw = fitz.get_text_length(text, fontname=fontname, fontsize=fs_pt)
        tx = (x0 + x1) * 0.5 * mm - tw * 0.5
        ty = (y0 + y1) * 0.5 * mm + fs_pt * 0.35
        page.insert_text(fitz.Point(tx, ty), text, fontsize=fs_pt, fontname=fontname, color=color)

    def draw_section_title(title: str):
        nonlocal cur_y
        ensure_space(10.0)
        page.insert_text(
            fitz.Point(margin_x * mm, (cur_y + 4.0) * mm),
            title,
            fontsize=9.0,
            fontname="hebo",
            color=(0.08, 0.2, 0.38),
        )
        cur_y += 7.0

    # Agrupar por tablero manteniendo el orden
    by_board: dict[str, list[dict]] = OrderedDict()
    for item in labels:
        by_board.setdefault(item["board"], []).append(item)

    if not by_board:
        new_page()
        page.insert_text(
            fitz.Point(margin_x * mm, (cur_y + 6.0) * mm),
            "Sin etiquetas para exportar.",
            fontsize=10.0,
            fontname="helv",
            color=(0.3, 0.3, 0.3),
        )
        data = doc.tobytes()
        doc.close()
        return data

    new_page()
    for board, items in by_board.items():
        ensure_space(14.0)
        # Banda de tablero
        banner = fitz.Rect(margin_x * mm, cur_y * mm, (page_w_mm - margin_x) * mm, (cur_y + 6.5) * mm)
        page.draw_rect(banner, color=(0.8, 0.84, 0.9), fill=(0.93, 0.95, 0.98), width=0.5)
        page.insert_text(
            fitz.Point((margin_x + 2.5) * mm, (cur_y + 4.6) * mm),
            f"Tablero: {board}",
            fontsize=9.5,
            fontname="hebo",
            color=(0.08, 0.12, 0.2),
        )
        cur_y += 9.5

        # 1) Placas de puerta
        plates = [it for it in items if it["type"] == "Placa puerta"]
        if plates:
            draw_section_title("1. Placa de puerta (grabado)")
            for pl in plates:
                real_w, real_h, real_font = pl["widthMm"], pl["heightMm"], pl["fontMm"]
                scale = (max_unscaled_w / real_w) if real_w > max_unscaled_w else 1.0
                draw_w = round(real_w * scale, 2)
                draw_h = round(real_h * scale, 2)
                draw_font = round(real_font * scale, 2)
                ensure_space(draw_h + 9.0)
                outer = fitz.Rect(margin_x * mm, cur_y * mm, (margin_x + draw_w) * mm, (cur_y + draw_h) * mm)
                page.draw_rect(outer, color=(0.05, 0.05, 0.05), fill=(1, 1, 1), width=0.9)
                inset = min(2.0 * scale, draw_h * 0.15)
                inner = fitz.Rect(
                    (margin_x + inset) * mm,
                    (cur_y + inset) * mm,
                    (margin_x + draw_w - inset) * mm,
                    (cur_y + draw_h - inset) * mm,
                )
                page.draw_rect(inner, color=(0.25, 0.25, 0.25), width=0.45)
                draw_centered_text((margin_x, cur_y, margin_x + draw_w, cur_y + draw_h), pl["text"], draw_font)
                scale_note = f"Escala 1:{1.0 / scale:.2f} (supera 180 mm)" if scale < 1.0 else "Escala 1:1"
                caption = f"{scale_note} · Real: {real_w:g} × {real_h:g} mm · Letra {real_font:g} mm"
                page.insert_text(
                    fitz.Point(margin_x * mm, (cur_y + draw_h + 3.5) * mm),
                    caption,
                    fontsize=7.0,
                    fontname="helv",
                    color=(0.35, 0.38, 0.42),
                )
                cur_y += draw_h + 7.5

        # 2) Portaetiquetas de circuitos (1:1 mm)
        strips = [it for it in items if it["type"] == "Portaetiqueta"]
        if strips:
            draw_section_title("2. Portaetiquetas de circuitos (escala 1:1 mm · cortar por el borde)")
            cur_x = margin_x
            row_h = 0.0
            for st in strips:
                w = min(st["widthMm"], max_unscaled_w)
                h = st["heightMm"]
                cell_h = h + 3.2  # incluye pie con tag y medida
                if cur_x > margin_x and cur_x + w > margin_x + usable_w + 1e-6:
                    cur_y += row_h + gap_y
                    cur_x = margin_x
                    row_h = 0.0
                if cur_y + cell_h > page_h_mm - margin_bottom:
                    new_page()
                    cur_x = margin_x
                    row_h = 0.0
                box = fitz.Rect(cur_x * mm, cur_y * mm, (cur_x + w) * mm, (cur_y + h) * mm)
                page.draw_rect(box, color=(0.1, 0.1, 0.1), fill=(1, 1, 1), width=0.6)
                draw_centered_text((cur_x, cur_y, cur_x + w, cur_y + h), st["text"], st["fontMm"])
                meta = f"{st['tag']} · {st['widthMm']:g}×{st['heightMm']:g}"
                page.insert_text(
                    fitz.Point(cur_x * mm, (cur_y + h + 2.5) * mm),
                    meta,
                    fontsize=5.5,
                    fontname="helv",
                    color=(0.45, 0.48, 0.52),
                )
                cur_x += w + gap_x
                row_h = max(row_h, cell_h)
            if row_h > 0:
                cur_y += row_h + 5.0

        # 3) Marcadores de cable (2 por cable: ambos extremos)
        markers = [it for it in items if it["type"] == "Marcador cable"]
        if markers:
            draw_section_title("3. Marcadores de cable (2 unidades por cable: origen y destino)")
            cur_x = margin_x
            row_h = 0.0
            for mk in markers:
                w = mk["widthMm"]
                h = mk["heightMm"]
                qty = int(mk.get("quantity") or 2)
                for end_idx in range(1, qty + 1):
                    if cur_x > margin_x and cur_x + w > margin_x + usable_w + 1e-6:
                        cur_y += row_h + gap_y
                        cur_x = margin_x
                        row_h = 0.0
                    if cur_y + h + 2.0 > page_h_mm - margin_bottom:
                        new_page()
                        cur_x = margin_x
                        row_h = 0.0
                    box = fitz.Rect(cur_x * mm, cur_y * mm, (cur_x + w) * mm, (cur_y + h) * mm)
                    page.draw_rect(box, color=(0.15, 0.15, 0.15), fill=(1.0, 0.99, 0.92), width=0.55)
                    # Línea 1: Tablero / Circuito -> Destino
                    draw_centered_text((cur_x, cur_y + 0.5, cur_x + w, cur_y + h * 0.55), mk["text"], 2.8, fontname="hebo")
                    # Línea 2: cable + extremo
                    cable_txt = mk.get("cable") or "cable s/d"
                    end_lbl = "Ext. 1 (tablero)" if end_idx == 1 else "Ext. 2 (campo)"
                    sub_txt = f"{cable_txt} · {end_lbl}"
                    draw_centered_text(
                        (cur_x, cur_y + h * 0.52, cur_x + w, cur_y + h - 0.5),
                        sub_txt,
                        2.3,
                        fontname="helv",
                        color=(0.3, 0.34, 0.4),
                    )
                    cur_x += w + gap_x
                    row_h = max(row_h, h)
            if row_h > 0:
                cur_y += row_h + 5.0

    data = doc.tobytes()
    doc.close()
    return data
