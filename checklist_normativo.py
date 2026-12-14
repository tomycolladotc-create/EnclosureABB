"""Checklist de verificación normativa y generación de Acta en PDF (P4.14).

Combina validacion.validate, normativa.check_project, termico.analyze_thermal y
datos/normativa_argentina.json en un listado estructurado por norma y cláusula,
y genera un Acta / Checklist A4 en PDF con PyMuPDF.
"""
from __future__ import annotations

from datetime import date

import normativa
import rutas
import termico
import validacion

STATUS_OK = "CUMPLE"
STATUS_OBS = "OBSERVACIÓN"
STATUS_FAIL = "NO CUMPLE"
STATUS_MANUAL = "POR VERIFICAR"


def _enclosure_label(project: dict) -> str:
    enc = project.get("enclosure") or {}
    parts = []
    if enc.get("manufacturer"):
        parts.append(str(enc["manufacturer"]))
    if enc.get("line"):
        parts.append(str(enc["line"]))
    fun = enc.get("functional") or {}
    if fun.get("width") and fun.get("height"):
        dims = f"{fun['width']:g}×{fun['height']:g}"
        if fun.get("depth"):
            dims += f"×{fun['depth']:g}"
        parts.append(f"{dims} mm")
    return " · ".join(parts) if parts else "Envolvente sin definir"


def _norma_display(raw_norma: str | None) -> str:
    if not raw_norma:
        return "Buena práctica / Proyecto"
    mapping = {
        "AEA-90364": "AEA 90364",
        "IEC-61439": "IEC 61439",
        "RES-169-2018": "Res. SC 169/2018",
    }
    return mapping.get(raw_norma, str(raw_norma))


def build_checklist(project: dict, catalog: dict) -> dict:
    """Construye el checklist normativo estructurado del tablero."""
    val_rules = rutas.read_json("reglas_validacion.json")
    norm_rules = normativa.load_rules()
    val = validacion.validate(project, catalog, val_rules)
    norm_findings = normativa.check_project(project, rules=norm_rules)
    thermal = val.get("thermal") or termico.analyze_thermal(project, catalog)

    findings_by_rule: dict[str, list[dict]] = {}
    for f in norm_findings:
        findings_by_rule.setdefault(f["rule"], []).append(f)

    items: list[dict] = []

    # 1) Reglas de datos/normativa_argentina.json
    for rule in norm_rules:
        rid = rule["id"]
        rf = findings_by_rule.get(rid, [])
        is_manual = rule.get("check") in normativa.MANUAL or any(x.get("manual") for x in rf)
        clausula = rule.get("clause") or (
            "Por confirmar" if rule.get("status") != "verificada" else "Control interno"
        )
        if is_manual:
            estado = STATUS_MANUAL
            detalle = "; ".join(x["message"] for x in rf) or "Requiere verificación manual en obra/taller."
        elif rf:
            sev = str(rule.get("severity") or "").lower()
            estado = STATUS_FAIL if sev == "error" else STATUS_OBS
            detalle = "; ".join(x["message"] for x in rf)
        else:
            estado = STATUS_OK
            detalle = "Verificado automáticamente en el proyecto."
            if rule.get("status") != "verificada":
                detalle += " (Cláusula pendiente de confirmación con texto oficial.)"

        items.append({
            "id": f"norm-{rid}",
            "norma": _norma_display(rule.get("norma")),
            "clausula": str(clausula),
            "descripcion": str(rule.get("descripcion") or rid),
            "estado": estado,
            "detalle": detalle,
        })

    # 2) Disipación térmica (IEC 61439-1 / IEC TR 60890)
    t_status = thermal.get("status")
    if t_status == "overload":
        t_estado = STATUS_FAIL
    elif t_status == "warning":
        t_estado = STATUS_OBS
    else:
        t_estado = STATUS_OK
    items.append({
        "id": "termico-iec61439",
        "norma": "IEC 61439-1 / IEC TR 60890",
        "clausula": "10.10 (Límites de calentamiento)",
        "descripcion": "Verificación de disipación térmica y sobretemperatura interna admisible.",
        "estado": t_estado,
        "detalle": str(thermal.get("summary") or "Sin datos térmicos."),
    })

    # 3) Validación geométrica y de montaje
    val_findings = val.get("findings") or []
    geo_findings = [f for f in val_findings if f.get("group") == "geometric"]
    geo_errors = [f for f in geo_findings if f.get("level") == "error"]
    geo_warns = [f for f in geo_findings if f.get("level") != "error"]
    if geo_errors:
        geo_estado = STATUS_FAIL
        geo_detalle = "; ".join(f["message"] for f in geo_errors[:4])
        if len(geo_errors) > 4:
            geo_detalle += f" (+{len(geo_errors) - 4} más)."
    elif geo_warns:
        geo_estado = STATUS_OBS
        geo_detalle = "; ".join(f["message"] for f in geo_warns[:4])
        if len(geo_warns) > 4:
            geo_detalle += f" (+{len(geo_warns) - 4} más)."
    else:
        geo_estado = STATUS_OK
        geo_detalle = "Sin colisiones, fuera de placa ni errores de profundidad o rieles."
    items.append({
        "id": "validacion-geometria",
        "norma": "IEC 61439-1",
        "clausula": "Disposición mecánica y montaje",
        "descripcion": "Equipos dentro de placa, sin superposición, sobre riel DIN y dentro de profundidad útil.",
        "estado": geo_estado,
        "detalle": geo_detalle,
    })

    # 4) Validación eléctrica y de auditoría (excluyendo térmico y canaletas ya informados aparte)
    excluded_codes = {"thermal_overload", "thermal_warning", "duct_overfilled"}
    elec_findings = [
        f for f in val_findings
        if f.get("group") == "electrical" and f.get("code") not in excluded_codes
    ]
    elec_errors = [f for f in elec_findings if f.get("level") == "error"]
    elec_warns = [f for f in elec_findings if f.get("level") != "error"]
    if elec_errors:
        elec_estado = STATUS_FAIL
        elec_detalle = "; ".join(f["message"] for f in elec_errors[:4])
        if len(elec_errors) > 4:
            elec_detalle += f" (+{len(elec_errors) - 4} más)."
    elif elec_warns:
        elec_estado = STATUS_OBS
        elec_detalle = "; ".join(f["message"] for f in elec_warns[:4])
        if len(elec_warns) > 4:
            elec_detalle += f" (+{len(elec_warns) - 4} más)."
    else:
        elec_estado = STATUS_OK
        elec_detalle = "Sin desvíos en poder de corte, barras, PE ni correspondencia con unifilar."
    items.append({
        "id": "validacion-electrica",
        "norma": "AEA 90364 / IEC 61439",
        "clausula": "Protecciones, barras y conductores",
        "descripcion": "Coherencia eléctrica de calibres, poder de corte, barras de distribución y puesta a tierra.",
        "estado": elec_estado,
        "detalle": elec_detalle,
    })

    # 5) Llenado de canaletas
    duct = val.get("ductFill") or {}
    ducts_eval = int(duct.get("ductsEvaluated") or 0)
    overfilled = int(duct.get("overfilledCount") or 0)
    max_fill = duct.get("maxFillPct", 0.0)
    max_allowed = duct.get("maxAllowedPct", 50.0)
    if overfilled > 0:
        duct_estado = STATUS_OBS
        duct_detalle = f"{overfilled} canaleta(s) superan el {max_allowed:g} % admitido (máx. {max_fill:g} %)."
    elif ducts_eval == 0:
        duct_estado = STATUS_MANUAL
        duct_detalle = "Sin secciones de cable cargadas en canaletas para calcular el porcentaje de llenado."
    else:
        duct_estado = STATUS_OK
        duct_detalle = f"Llenado máximo estimado {max_fill:g} % ≤ {max_allowed:g} % en {ducts_eval} canaleta(s)."
    items.append({
        "id": "validacion-canaletas",
        "norma": "AEA 90364-5",
        "clausula": "Canalizaciones internas",
        "descripcion": "Factor de llenado de canaletas ranuradas dentro del límite admisible.",
        "estado": duct_estado,
        "detalle": duct_detalle,
    })

    # 6) Reserva de espacio en rieles DIN
    reserve = val.get("reserve") or {}
    free_pct = reserve.get("freePercent")
    req_pct = reserve.get("requested") or 0
    if free_pct is None:
        res_estado = STATUS_MANUAL
        res_detalle = "El tablero no cuenta con rieles DIN configurados para calcular reserva."
    elif req_pct and free_pct < req_pct:
        res_estado = STATUS_OBS
        res_detalle = f"Reserva libre {free_pct:g} % por debajo del {req_pct:g} % solicitado."
    else:
        res_estado = STATUS_OK
        res_detalle = (
            f"Reserva libre en rieles DIN: {free_pct:g} % "
            f"({reserve.get('usedMm', 0):g} / {reserve.get('railMm', 0):g} mm)."
        )
    items.append({
        "id": "validacion-reserva",
        "norma": "AEA 90364-7-771",
        "clausula": "Reserva de espacio",
        "descripcion": "Espacio disponible de reserva sobre rieles DIN para futuras ampliaciones.",
        "estado": res_estado,
        "detalle": res_detalle,
    })

    summary = {
        "cumple": sum(1 for it in items if it["estado"] == STATUS_OK),
        "observacion": sum(1 for it in items if it["estado"] == STATUS_OBS),
        "noCumple": sum(1 for it in items if it["estado"] == STATUS_FAIL),
        "porVerificar": sum(1 for it in items if it["estado"] == STATUS_MANUAL),
    }

    return {
        "board": str(project.get("project") or "Tablero sin nombre"),
        "enclosure": _enclosure_label(project),
        "ok": summary["noCumple"] == 0,
        "summary": summary,
        "items": items,
    }


def _wrap_text(text: str, max_chars: int) -> list[str]:
    words = str(text or "").split()
    if not words:
        return [""]
    lines: list[str] = []
    current = words[0]
    for word in words[1:]:
        if len(current) + 1 + len(word) <= max_chars:
            current += " " + word
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


def build_checklist_pdf(project: dict, catalog: dict) -> bytes:
    """Genera el Acta / Checklist de Verificación Normativa en formato PDF A4."""
    try:
        import pymupdf as fitz  # importación diferida
    except ImportError:
        import fitz  # type: ignore[no-redef]

    data = build_checklist(project, catalog)
    doc = fitz.open()

    page_w, page_h = 595.28, 841.89  # A4 vertical en puntos PDF
    margin = 36.0
    usable_w = page_w - 2 * margin

    col_norma = 108.0
    col_desc = 175.0
    col_estado = 76.0
    col_detalle = usable_w - col_norma - col_desc - col_estado

    ink = (0.11, 0.14, 0.20)
    muted = (0.40, 0.45, 0.52)
    border = (0.82, 0.85, 0.89)
    header_bg = (0.10, 0.19, 0.34)
    thead_bg = (0.93, 0.95, 0.97)
    zebra_bg = (0.98, 0.99, 1.00)

    badge_colors = {
        STATUS_OK: ((0.88, 0.97, 0.91), (0.09, 0.45, 0.22)),
        STATUS_OBS: ((1.00, 0.96, 0.84), (0.62, 0.40, 0.03)),
        STATUS_FAIL: ((0.99, 0.89, 0.89), (0.68, 0.11, 0.11)),
        STATUS_MANUAL: ((0.90, 0.94, 0.99), (0.14, 0.35, 0.62)),
    }

    def _new_page(is_first: bool = False):
        page = doc.new_page(width=page_w, height=page_h)
        y = margin
        if is_first:
            # Banda superior
            banner = fitz.Rect(margin, y, page_w - margin, y + 54)
            page.draw_rect(banner, color=header_bg, fill=header_bg)
            page.insert_text(
                (margin + 12, y + 23),
                "ACTA / CHECKLIST DE VERIFICACIÓN NORMATIVA",
                fontsize=13,
                fontname="hebo",
                color=(1, 1, 1),
            )
            page.insert_text(
                (margin + 12, y + 40),
                "AEA 90364 · IEC 61439-1 / IEC TR 60890",
                fontsize=9,
                fontname="helv",
                color=(0.82, 0.88, 0.96),
            )
            estado_global = "CONFORME" if data["ok"] else "NO CONFORME"
            g_bg, g_fg = badge_colors[STATUS_OK if data["ok"] else STATUS_FAIL]
            pill = fitz.Rect(page_w - margin - 104, y + 14, page_w - margin - 12, y + 38)
            page.draw_rect(pill, color=g_fg, fill=g_bg, width=0.8)
            page.insert_textbox(
                pill,
                estado_global,
                fontsize=8.5,
                fontname="hebo",
                color=g_fg,
                align=1,
            )
            y += 64

            # Datos del tablero
            info_rect = fitz.Rect(margin, y, page_w - margin, y + 44)
            page.draw_rect(info_rect, color=border, fill=(0.98, 0.99, 1.0), width=0.6)
            page.insert_text((margin + 10, y + 16), f"Tablero: {data['board']}", fontsize=9.5, fontname="hebo", color=ink)
            page.insert_text((margin + 10, y + 32), f"Envolvente: {data['enclosure']}", fontsize=8.5, fontname="helv", color=muted)
            page.insert_text(
                (page_w - margin - 120, y + 16),
                f"Fecha: {date.today().strftime('%d/%m/%Y')}",
                fontsize=8.5,
                fontname="helv",
                color=muted,
            )
            y += 54

            # Tarjetas resumen
            summary = data["summary"]
            cards = [
                (STATUS_OK, summary["cumple"]),
                (STATUS_OBS, summary["observacion"]),
                (STATUS_FAIL, summary["noCumple"]),
                (STATUS_MANUAL, summary["porVerificar"]),
            ]
            gap = 8.0
            card_w = (usable_w - gap * 3) / 4.0
            for idx, (label, count) in enumerate(cards):
                cx = margin + idx * (card_w + gap)
                c_bg, c_fg = badge_colors[label]
                crect = fitz.Rect(cx, y, cx + card_w, y + 36)
                page.draw_rect(crect, color=c_fg, fill=c_bg, width=0.7)
                page.insert_text((cx + 10, y + 16), str(count), fontsize=13, fontname="hebo", color=c_fg)
                page.insert_text((cx + 10, y + 29), label, fontsize=7.5, fontname="hebo", color=c_fg)
            y += 46

        # Cabecera de tabla
        th_rect = fitz.Rect(margin, y, page_w - margin, y + 20)
        page.draw_rect(th_rect, color=border, fill=thead_bg, width=0.6)
        x = margin
        for title, w in (
            ("Norma / Cláusula", col_norma),
            ("Ítem de verificación", col_desc),
            ("Estado", col_estado),
            ("Detalle / Observaciones", col_detalle),
        ):
            page.insert_text((x + 5, y + 13), title, fontsize=8, fontname="hebo", color=ink)
            x += w
        return page, y + 20

    page, y = _new_page(is_first=True)
    line_h = 10.5
    bottom_limit = page_h - margin - 22

    for idx, item in enumerate(data["items"]):
        norma_lines = _wrap_text(item["norma"], 20) + _wrap_text(item["clausula"], 20)
        desc_lines = _wrap_text(item["descripcion"], 34)
        det_lines = _wrap_text(item["detalle"], 34)
        max_lines = max(len(norma_lines), len(desc_lines), len(det_lines), 2)
        row_h = max_lines * line_h + 10

        if y + row_h > bottom_limit:
            page, y = _new_page(is_first=False)

        row_rect = fitz.Rect(margin, y, page_w - margin, y + row_h)
        bg = zebra_bg if idx % 2 else (1, 1, 1)
        page.draw_rect(row_rect, color=border, fill=bg, width=0.5)

        # Norma / Cláusula
        x = margin
        cy = y + 12
        for li, ln in enumerate(norma_lines):
            font = "hebo" if li < len(_wrap_text(item["norma"], 20)) else "helv"
            col = ink if font == "hebo" else muted
            page.insert_text((x + 5, cy), ln, fontsize=7.5, fontname=font, color=col)
            cy += line_h

        # Descripción
        x += col_norma
        cy = y + 12
        for ln in desc_lines:
            page.insert_text((x + 5, cy), ln, fontsize=7.8, fontname="helv", color=ink)
            cy += line_h

        # Estado (pill)
        x += col_desc
        s_bg, s_fg = badge_colors.get(item["estado"], ((0.93, 0.94, 0.96), ink))
        pill = fitz.Rect(x + 4, y + 6, x + col_estado - 4, y + 21)
        page.draw_rect(pill, color=s_fg, fill=s_bg, width=0.6)
        page.insert_textbox(pill, item["estado"], fontsize=6.8, fontname="hebo", color=s_fg, align=1)

        # Detalle
        x += col_estado
        cy = y + 12
        for ln in det_lines:
            page.insert_text((x + 5, cy), ln, fontsize=7.5, fontname="helv", color=muted)
            cy += line_h

        y += row_h

    # Pie de página
    total_pages = len(doc)
    for pno, p in enumerate(doc, start=1):
        p.insert_text(
            (margin, page_h - 18),
            "EnclosureABB · Acta de verificación normativa (AEA 90364 / IEC 61439)",
            fontsize=7.5,
            fontname="helv",
            color=muted,
        )
        p.insert_text(
            (page_w - margin - 60, page_h - 18),
            f"Página {pno} / {total_pages}",
            fontsize=7.5,
            fontname="helv",
            color=muted,
        )

    try:
        return doc.tobytes()
    finally:
        doc.close()
