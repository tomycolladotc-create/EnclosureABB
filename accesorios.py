"""Propone los accesorios que exige la normativa (bornes de tierra, cubrebornes, peines) para un proyecto.

Los datos de cada accesorio salen de datos/accesorios_abb.json; las reglas, de normativa_argentina.json.
Todo lo que arma este módulo es una PROPUESTA marcada con auto=True: se reemplaza al volver a proponer.
La geometría es esquemática (rectángulos con las medidas del catálogo) hasta tener el CAD de cada pieza.
"""
import json
import math
import re
from pathlib import Path
import rutas

ROOT = rutas.BUNDLE_ROOT
CATALOG_FILE = rutas.data_file("accesorios_abb.json")
# Criterios de armado: datos/reglas_layout.json (contiguousGapMm, railTerminalBandMm, busbarMarginMm, combFaceFallbackMm, labelHolderMm).


def load_accessory_catalog(path=CATALOG_FILE):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _in_amps(device):
    """Corriente nominal: la del frente (marking.In) o, si falta, la del modelo (p. ej. E2.2N 2000, OT100F4, T4S 320 ... 320A)."""
    try:
        return float(str(device.get("marking", {}).get("In", "")).replace(",", "."))
    except ValueError:
        from auditoria import rated_current
        return rated_current(device)


def pe_input_max_mm2(terminal):
    """Sección máxima de entrada de la bornera PE (de su ficha: «10…35 mm²»). None si la ficha no la trae."""
    text = str(((terminal or {}).get("entradas") or {}).get("seccion") or "")
    nums = [float(n.replace(",", ".")) for n in re.findall(r"\d+(?:[.,]\d+)?", text)]
    return max(nums) if nums else None


def suggested_signal_poles(project):
    """Polos sugeridos para los testigos de tensión: primero la entrada del tablero; si no hay entrada
    (p. ej. entrada directa a barras o tablero armado a mano), el máximo de polos entre los equipos, o 3F."""
    from auditoria import main_device
    main = main_device(project)
    if main:
        p = _poles(main)
        if p:
            return min(int(p), 4)
    all_poles = [_poles(d) for d in (project.get("devices") or [])]
    all_poles = [int(p) for p in all_poles if p]
    if any(p >= 3 for p in all_poles):
        return 3
    if all_poles:
        return 2
    return 3


def default_signals(project, catalog=None, poles=None):
    """Testigos de fase que se proponen cuando el usuario los agrega a mano: una luz por fase
    (3 o 4 polos → R-S-T; 2 polos → una luz en la fase). Tensión y fusible de signalDefaults (accesorios_abb.json).
    Única fuente de esta regla (la interfaz la pide a /api/signals-default).
    - poles=None: exige detectar los polos del equipo de entrada (lanza ValueError si falta).
    - poles='auto': deduce de la entrada y, si no existe, sugiere según los equipos presentes (3F/1F).
    - poles=2|3|4: arma los testigos explícitamente para esa cantidad de polos."""
    from auditoria import main_device
    catalog = catalog or load_accessory_catalog()
    defaults = catalog.get("signalDefaults", {})
    if poles == "auto":
        poles = suggested_signal_poles(project)
    elif poles is None:
        main = main_device(project)
        if not main:
            raise ValueError("No se encontró el equipo de entrada del tablero: no se puede saber cuántas fases tiene")
        poles = main.get("poles")
        if not poles:
            found = re.search(r"\.(\d)p", str(main.get("shell", "")))
            poles = int(found.group(1)) if found else None
        if not poles:
            raise ValueError(f"No se sabe cuántos polos tiene {main.get('tag')}: cargalos para proponer los testigos")
    else:
        poles = int(poles)
    phases = defaults.get("phasesByPoles", {}).get(str(min(int(poles), 4)))
    if not phases:
        raise ValueError(f"signalDefaults.phasesByPoles no define {poles} polos")
    return {"pilotLights": [{"label": p, "function": "presencia de tensión", "voltage": defaults["voltage"]} for p in phases],
            "fuses": {"count": len(phases), "type": "tabaquera", "rating": f"{defaults['fuseA']:g} A"}, "origin": "agregado en el editor"}


def _abb(item):
    """Sólo productos ABB (o de la ex ABB Entrelec): el catálogo guarda otras marcas como referencia, nunca para proponer."""
    return "ABB" in str(item.get("marca", "ABB"))


def _poles(d):
    """Polos del equipo: el dato cargado, o el que dice la carcasa (1pn = 1P+N = 2 polos; 2p/3p/4p). None si no se puede saber."""
    if d.get("poles"):
        return d["poles"]
    m = re.search(r"\.(1pn|[234]p)\.", d.get("shell", ""))
    return None if not m else 2 if m.group(1) == "1pn" else int(m.group(1)[0])


def _free_x(devices, rail, width, height=None):
    """Primer hueco libre de `width` mm sobre el riel, buscando desde el extremo derecho. None si no entra."""
    band = max(_load_rules()["railTerminalBandMm"], (height or 0) / 2)
    lo, hi = rail["y"] - band, rail["y"] + band
    busy = sorted((d["x"], d["x"] + d["w"]) for d in devices if d["y"] < hi and d["y"] + d["h"] > lo)
    cursor = rail["x"] + rail["length"]
    for start, end in reversed(busy):
        if end <= rail["x"] or start >= cursor:
            continue
        if cursor - max(end, rail["x"]) >= width:
            return cursor - width
        cursor = min(cursor, start)
    return cursor - width if cursor - rail["x"] >= width else None


def _describe(item, catalog):
    """Datos para el cómputo de materiales (bom.py): categoría, descripción, código y cantidad. El dibujo NO lleva estos textos."""
    t = item["type"]
    by = lambda key: next((x for x in catalog.get(key, []) if x["id"] == item.get("catalogId")), {})
    if t == "pe_terminal" and item.get("style") == "repartidor":
        pe = by("earthTerminals")
        stop = pe.get("tope") or {}
        item.update(bomCategory="Bornera de tierra (PE)", orderCode=pe.get("orderCode"), quantity=item.get("blocks", 1),
                    description=f"Repartidor unipolar {pe.get('tipo')} {pe.get('corrienteA')} A como bornera equipotencial PE: {pe['entradas']['cantidad']} entrada {pe['entradas']['seccion']} + {pe['salidas']['cantidad']} salidas {pe['salidas']['seccion']}, marcador PE ({pe.get('marca')})",
                    bomExtra=[{"bomCategory": "Bornera de tierra (PE)", "orderCode": stop.get("orderCode"), "quantity": 2,
                               "description": f"Tope de fin de bornera {stop.get('tipo')} ({stop.get('anchoMm')} mm), uno en cada punta"}] if stop else [])
    elif t == "pe_terminal":
        pe = by("earthTerminals")
        item.update(bomCategory="Borne PE", orderCode=pe.get("orderCode"), quantity=item.get("count", 1),
                    description=f"Borne de tierra {pe.get('tipo', '')} {pe.get('seccionMm2', '')} mm² para riel DIN ({pe.get('marca', '')})".replace("  ", " "))
    elif t == "terminal_cover":
        item.update(bomCategory="Cubrebornes", orderCode=None, quantity=1, description="Cubrebornes transparente (barrera aislante); código por definir")
    elif t == "comb":
        comb = by("combs")
        pins = comb.get("modulos")  # pines por pieza (PS2/12 = 12): un grupo más largo lleva más de una pieza
        item.update(bomCategory="Peine", quantity=-(-int(item.get("poleCount") or 1) // pins) if pins else 1, orderCode=item.get("orderCode") or comb.get("orderCode"),
                    description=f"Peine de conexión {comb.get('familia', '')}/{pins} ({pins} pines por pieza) para {item.get('poleCount', '?')} polos (paso {item.get('pitchMm', 17.5)} mm), equipos: {', '.join(item.get('devices', []))}".replace("  ", " "))
    elif t == "distribution_block":
        blk = by("distributionBlocks")
        if blk:
            item.update(bomCategory="Bloque de distribución", quantity=1, orderCode=blk.get("orderCode"), description=f"Bloque de distribución {blk.get('tipo', '')} {blk.get('corrienteA', '')} A ({blk.get('marca', '')})".replace("  ", " "))
        else:  # sin pieza en el catálogo: igual se pide, con la corriente que tiene que soportar (no queda un renglón vacío)
            item.update(bomCategory="Barra de distribución", quantity=1, orderCode=None,
                        description=f"Barra/juego de barras de distribución de al menos {item.get('needA', 0):g} A (lo que entra por el general), a dimensionar")
    elif t == "copper_busbar":
        bar = by("distributionBars")
        n_bar = bar.get("neutro") or {}
        sup = bar.get("soportes") or {}
        extra = []
        if n_bar:
            extra.append({"bomCategory": "Barra de distribución", "orderCode": n_bar.get("orderCode"), "quantity": 1,
                          "description": f"Barra horizontal de neutro {n_bar.get('tipo', '')}: {n_bar.get('descripcion', '')}".strip()})
        elif sup:
            extra.append({"bomCategory": "Barra de distribución", "orderCode": sup.get("orderCode"), "quantity": 1,
                          "description": f"Soportes para barra de cobre {sup.get('orderCode', '')} ({sup.get('descripcion', '')})"})
        item.update(bomCategory="Barra de distribución", quantity=1, orderCode=bar.get("orderCode"),
                    description=f"Barra de distribución {bar.get('tipo', '')} {bar.get('corrienteA', '')} A" + (f" (Icw {bar['icwKA']} kA)" if bar.get("icwKA") else ""),
                    **({"bomExtra": extra} if extra else {}))
    elif t == "signal_fuses":
        holder = by("signalFuseHolders")
        phases = "-".join(p for p in item.get("phases", []) if p)
        item.update(bomCategory="Señalización", orderCode=holder.get("orderCode"), quantity=item.get("count", 1),
                    description=f"Portafusible {holder.get('tipo', '')} 1P 10x38 (tabaquera) para los testigos de fase {phases} ({holder.get('marca', 'ABB')})",
                    **({"purchaseCheck": holder["purchaseCheck"]} if holder.get("purchaseCheck") else {}))
    elif t == "pe_bar":
        bar = by("distributionBars")
        if bar:
            sup = bar.get("soportes") or {}
            extra = [{"bomCategory": "Barra de tierra (PE)", "orderCode": sup.get("orderCode"), "quantity": 1,
                      "description": f"Juego de {sup.get('cantidad', 5)} soportes aislantes {sup.get('orderCode', '')} para barra de tierra (PE)"}] if sup else []
            item.update(bomCategory="Barra de tierra (PE)", quantity=1, orderCode=bar.get("orderCode"),
                        **({"bomExtra": extra} if extra else {}))
        else:
            item.update(quantity=1)
    elif t == "wiring_duct":
        item.update(bomCategory="Canaleta", quantity=1,
                    description=f"Canaleta ranurada {item.get('sectionMm', item['h']):g}x{item['depthMm']:g} mm, gris RAL 7035, ranura {item['slot']}; largo a cortar {item['lengthMm']:g} mm (tira de 2000 mm)")


def _manual_duct(item, catalog):
    """Canaleta dibujada por el usuario: sección estándar del catálogo ABB (ancho visible x profundidad), horizontal o vertical."""
    spec = catalog.get("wiringDucts") or {}
    vertical = item.get("orientation") == "v"
    width = item.get("sectionMm") or (item["w"] if vertical else item["h"])
    sec = next((x for x in spec.get("sections", []) if x["widthMm"] == width and x["heightMm"] == item.get("depthMm")), None) \
        or next((x for x in spec.get("sections", []) if x["widthMm"] == width), None)
    if sec is None:
        raise ValueError(f"Sección de canaleta {width} mm no está en el catálogo ABB")
    slot = item.get("slot") or _load_rules().get("ductSlot", "8x12")
    length = item["h"] if vertical else item["w"]
    code = sec["code8x12"] if slot == "8x12" else sec["code4x6"]
    if vertical:
        item["w"] = sec["widthMm"]
    else:
        item["h"] = sec["widthMm"]
    item.update(auto=False, manual=True, provisional=False, catalogId="wiringDucts", sectionMm=sec["widthMm"], depthMm=sec["heightMm"],
                slot=slot, orderCode=code, lengthMm=round(length, 2), label=f"Canaleta {sec['widthMm']}x{sec['heightMm']} {code}")
    item.pop("note", None)
    _describe(item, catalog)


def _load_rules():
    return json.loads((ROOT / "datos" / "reglas_layout.json").read_text(encoding="utf-8"))


def _overlap_x(a, b):
    return a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"]


def _propose_ducts(project, catalog, rails, devices, placed_acc):
    """Canaletas automáticas con el criterio de un armador (ejemplo de Thomas, 2026-11-17):
    - una vertical a cada lado de la placa, de arriba abajo, si hay lugar entre el borde y los equipos/rieles;
    - horizontales arriba y abajo de cada fila de equipos (cajas moldeadas, seccionadores o DIN), de vertical a vertical;
      entre dos filas cercanas la canaleta es compartida; si el hueco es grande, una pegada a cada fila;
    - siempre la más ancha del catálogo ABB que entra (hasta ductMaxWidthMm), profundidad lo más cercana a ductPreferredDepthMm.
    Criterios en datos/reglas_layout.json (propuesta de diseño); secciones y códigos de datos/accesorios_abb.json."""
    spec = catalog.get("wiringDucts")
    if not spec:
        return []
    rules = _load_rules()
    clear, max_w, pref_h, edge = rules.get("ductClearanceMm", 5), rules.get("ductMaxWidthMm", 80), rules.get("ductPreferredDepthMm", 40), rules.get("ductEdgeMm", 15)
    side_max = rules.get("ductSideMaxWidthMm", max_w)
    slot = rules.get("ductSlot", "8x12")
    fw, fh = project["enclosure"]["functional"]["width"], project["enclosure"]["functional"]["height"]
    holder = rules["labelHolderMm"]  # portaetiqueta bajo cada equipo (la misma regla que usan el armado y la auditoría)
    boxes = [{"x": d["x"], "y": d["y"] - holder, "w": d["w"], "h": d["h"] + holder} for d in devices]
    # Barras de fase y PE van al borde inferior de la placa: reservan esa franja sin convertirse en fila de equipos.
    bottom_bars = [a for a in placed_acc if a.get("type") in ("pe_bar", "copper_busbar") and a.get("placed", True) and a.get("y") is not None and a.get("h")]
    bar_top = max((a["y"] + a["h"] for a in bottom_bars), default=0.0)
    y_bot = max(edge, bar_top + clear) if bar_top > 0 else edge
    boxes += [{"x": a["x"], "y": a["y"], "w": a["w"], "h": a["h"]} for a in placed_acc
              if a.get("placed", True) and a.get("x") is not None and a.get("w") and a.get("h")
              and a.get("type") not in ("pe_bar", "copper_busbar")]
    if not boxes:
        return []

    def pick(gap, limit):
        fits = [x for x in spec["sections"] if rules.get("ductMinWidthMm", 25) <= x["widthMm"] <= min(gap, limit)]
        return max(fits, key=lambda x: (x["widthMm"], -abs(x["heightMm"] - pref_h))) if fits else None

    def duct(sec, x, y, w, h, orientation):
        code = sec["code8x12"] if slot == "8x12" else sec["code4x6"]
        length = h if orientation == "v" else w
        return {"type": "wiring_duct", "auto": True, "provisional": True, "catalogId": "wiringDucts", "orderCode": code, "orientation": orientation,
                "label": f"Canaleta {sec['widthMm']}x{sec['heightMm']} {code}", "x": round(x, 2), "y": round(y, 2), "w": round(w, 2), "h": round(h, 2),
                "sectionMm": sec["widthMm"], "depthMm": sec["heightMm"], "slot": slot, "lengthMm": round(length, 2),
                "note": "canaleta propuesta; sección no dimensionada por llenado de cables"}

    out = []
    # 1) Verticales laterales: el hueco entre el borde (menos ductEdgeMm) y lo más cercano (equipos, accesorios, rieles).
    spans = boxes + [{"x": r["x"], "w": r["length"]} for r in rails]
    left_free = min(b["x"] for b in spans) - edge - clear
    right_free = fw - edge - max(b["x"] + b["w"] for b in spans) - clear
    x0, x1 = edge, fw - edge  # tramo horizontal disponible
    v_h = max(0.0, fh - edge - y_bot)
    sec = pick(left_free, side_max)
    if sec and v_h >= sec["widthMm"]:
        out.append(duct(sec, edge, y_bot, sec["widthMm"], v_h, "v"))
        x0 = edge + sec["widthMm"]
    sec = pick(right_free, side_max)
    if sec and v_h >= sec["widthMm"]:
        out.append(duct(sec, fw - edge - sec["widthMm"], y_bot, sec["widthMm"], v_h, "v"))
        x1 = fw - edge - sec["widthMm"]

    # 2) Filas de equipos: cajas que se solapan en altura forman una fila.
    rows = []
    for b in sorted(boxes, key=lambda b: b["y"]):
        if rows and b["y"] < rows[-1][1] - 1e-6:
            rows[-1][1] = max(rows[-1][1], b["y"] + b["h"])
        else:
            rows.append([b["y"], b["y"] + b["h"]])
    # 3) Huecos: bajo la primera fila, entre filas y sobre la última. Cada fila lleva canaleta arriba y abajo.
    gaps = [(y_bot, rows[0][0], "below")] + [(rows[k][1], rows[k + 1][0], "between") for k in range(len(rows) - 1)] + [(rows[-1][1], fh - edge, "above")]
    for lo, hi, kind in gaps:
        free = hi - lo - 2 * clear
        sec = pick(free, max_w)
        if not sec:
            continue
        w = sec["widthMm"]
        if kind == "between" and free >= 2 * w + clear + rules.get("ductMinFreeBetweenMm", 50):
            # hueco grande: una canaleta pegada a cada fila
            out.append(duct(sec, x0, hi - clear - w, x1 - x0, w, "h"))
            out.append(duct(sec, x0, lo + clear, x1 - x0, w, "h"))
        elif kind == "below":
            out.append(duct(sec, x0, hi - clear - w, x1 - x0, w, "h"))  # pegada bajo la fila de abajo
        elif kind == "above":
            out.append(duct(sec, x0, lo + clear, x1 - x0, w, "h"))  # pegada sobre la fila de arriba
        else:
            out.append(duct(sec, x0, lo + clear + (free - w) / 2, x1 - x0, w, "h"))  # compartida, centrada
    return out


def propose(project, catalog=None):
    """Devuelve la lista completa de accesorios propuestos para `project`."""
    catalog = catalog or load_accessory_catalog()
    rules = _load_rules()
    devices = [d for d in project.get("devices", []) if d.get("shell")]
    rails = project.get("enclosure", {}).get("mountingLayout", {}).get("dinRails", [])
    out = []

    # 1) Bornes de puesta a tierra: uno por circuito de salida (QF). Simplificación declarada.
    circuits = [d for d in project.get("devices", []) if str(d.get("tag", "")).startswith("QF")]
    pe_id = _load_rules().get("peTerminalId", "entrelec-m4-6p")
    pe = next((t for t in catalog["earthTerminals"] if t["id"] == pe_id), None) or next(t for t in catalog["earthTerminals"] if t["id"] == "entrelec-m4-6p")
    if circuits:
        if pe.get("estilo") == "repartidor":
            # Bornera equipotencial: bloques repartidores agrupados (cada uno con N salidas) y un tope en cada punta.
            outs = pe["salidas"]["cantidad"]
            blocks = -(-len(circuits) // outs)
            stop = (pe.get("tope") or {}).get("anchoMm", 0)
            width, height = blocks * pe["anchoMm"] + 2 * stop, pe["altoFrenteMm"]
            item = {"type": "pe_terminal", "style": "repartidor", "auto": True, "catalogId": pe["id"], "count": blocks * outs, "blocks": blocks,
                    "blockW": pe["anchoMm"], "stopW": stop, "outputs": outs, "inputs": pe["entradas"]["cantidad"], "w": width, "h": height,
                    "label": f"Bornera PE {pe['tipo']} x{blocks}", "provisional": True}
        else:
            width, height = len(circuits) * pe["pasoMm"], pe["alturaMm"]
            item = {"type": "pe_terminal", "auto": True, "catalogId": pe["id"], "count": len(circuits), "w": width, "h": height,
                    "label": f"PE x{len(circuits)}", "provisional": True}
        spot = next(((x, r) for r in rails if (x := _free_x(devices, r, width)) is not None), None)  # primer riel con hueco
        if spot is None:
            item.update(placed=False)
        else:
            item.update(placed=True, x=spot[0], y=spot[1]["y"] - height / 2)
        out.append(item)

    # 1a) Fusibles de los testigos de fase (luces en la puerta): un portafusible por luz, sobre el riel (pedido de Thomas 2026-11-19).
    lights = (project.get("signals") or {}).get("pilotLights") or []
    holder = next(iter(catalog.get("signalFuseHolders", [])), None)
    if lights and holder:
        n = len(lights)
        width, height = n * holder["anchoMm"], holder["altoMm"]
        item = {"type": "signal_fuses", "auto": True, "catalogId": holder["id"], "count": n, "poleW": holder["anchoMm"],
                "phases": [l.get("label") for l in lights], "w": width, "h": height, "label": f"Fusibles testigos x{n}", "provisional": False}
        taken = devices + [a for a in out if a.get("placed") and a.get("x") is not None and a.get("w")]
        spot = next(((x, r) for r in rails if (x := _free_x(taken, r, width, height)) is not None), None)
        if spot is None:
            item.update(placed=False, note="no entra en el riel")
        else:
            item.update(placed=True, x=spot[0], y=spot[1]["y"] - height / 2)
        out.append(item)

    # 1b) PE de alimentación más grueso que lo que admite la bornera: barra colectora de tierra PE del catálogo ABB (lección 2026-11-19).
    feeder = project.get("feeder") or {}
    pe_max = pe_input_max_mm2(pe)
    enc = project.get("enclosure") or {}
    fw, fh = enc.get("functional", {}).get("width", 0), enc.get("functional", {}).get("height", 0)
    is_floor = bool(enc.get("floorStanding"))
    bar_edge = rules.get("ductEdgeMm", 15)
    if circuits and feeder.get("peMm2") and pe_max and feeder["peMm2"] > pe_max:
        n = feeder.get("peParallel") or 1
        pe_total = float(feeder["peMm2"]) * int(n)
        pe_label_sec = f"{(str(n) + '×') if n > 1 else ''}{feeder['peMm2']:g} mm²"
        pe_bars = [b for b in catalog.get("distributionBars", [])
                   if _abb(b) and b.get("uso") in ("tierra", "neutro-tierra")
                   and (not b.get("floorStandingOnly") or is_floor)
                   and (not b.get("maxPeMm2") or b["maxPeMm2"] >= pe_total)]
        # Preferir barra dedicada de piso en tableros autosoportados y barra SR2 en murales
        pe_bars.sort(key=lambda b: (0 if (bool(b.get("floorStandingOnly")) == is_floor) else 1, b.get("seccionMm2") or 9999))
        if pe_bars and fw > 2 * bar_edge and fh > 0:
            pbar = pe_bars[0]
            face = float(re.match(r"(\d+(?:[.,]\d+)?)", str(pbar.get("seccion", "20"))).group(1).replace(",", "."))
            w_bar = min(float(pbar.get("largoMm") or (fw - 2 * bar_edge)), fw - 2 * bar_edge)
            x_bar = round((fw - w_bar) / 2.0, 2)
            y_bar = float(bar_edge)
            pitch = re.search(r"cada (\d+) mm", str(pbar.get("paso", "")))
            min_dev_y = min((d["y"] - rules.get("labelHolderMm", 14) for d in devices), default=fh)
            fits_bottom = (y_bar + face + rules.get("ductClearanceMm", 5) + rules.get("ductMinWidthMm", 25) <= min_dev_y)
            out.append({
                "type": "pe_bar", "auto": True, "provisional": False, "catalogId": pbar["id"],
                "placed": bool(fits_bottom), "orderCode": pbar.get("orderCode"),
                "x": x_bar, "y": y_bar, "w": round(w_bar, 2), "h": face,
                "holePitchMm": float(pitch.group(1)) if pitch else 25.0,
                "supports": (pbar.get("soportes") or {}).get("cantidad") or 2,
                "seccion": pbar.get("seccion"), "seccionMm2": pbar.get("seccionMm2"),
                "largoMm": round(w_bar, 2), "feederPe": pe_label_sec,
                "label": f"Barra PE {pbar.get('seccion', '')} ({pe_label_sec})".strip(),
                "bomCategory": "Barra de tierra (PE)",
                "description": f"Barra colectora de tierra (PE) {pbar.get('tipo', '')} · recibe PE de alimentación {pe_label_sec} y reparte a los circuitos",
                "note": None if fits_bottom else "sin lugar libre en la franja inferior de la placa para ubicar la barra PE",
            })
        else:
            out.append({"type": "pe_bar", "auto": True, "provisional": True, "catalogId": None, "placed": False, "orderCode": None,
                        "label": "Barra de tierra PE", "bomCategory": "Barra de tierra (PE)",
                        "description": f"Barra de cobre de tierra (PE) para recibir el PE de alimentación {pe_label_sec} y repartir a los circuitos",
                        "note": f"la bornera {pe.get('tipo')} admite hasta {pe_max:g} mm² de entrada: dimensionar la barra según IEC 61439-1 / AEA 90364 (no hay barra de tierra en el catálogo)"})

    # 2) Cubrebornes transparentes (barrera aislante): uno general; sin geometría hasta tener el CAD.
    if devices:
        out.append({"type": "terminal_cover", "auto": True, "catalogId": None, "label": "Cubrebornes", "provisional": True})

    # 3) Peines entre equipos S200 contiguos, mismo riel y misma serie (sólo si el usuario los habilitó: project.useCombs).
    use_combs = bool(project.get("useCombs", rules.get("proposeCombsByDefault", False)))
    combs = {c["id"]: c for c in catalog["combs"]}
    s200 = sorted((d for d in devices if "s200" in d["shell"]), key=lambda d: (round(d["y"]), d["x"])) if use_combs else []
    group = []
    groups = []
    for d in s200:
        if group and abs(group[-1]["y"] - d["y"]) <= 0.5 and 0 <= d["x"] - (group[-1]["x"] + group[-1]["w"]) <= rules["contiguousGapMm"] and _poles(d) == _poles(group[-1]):  # un peine sólo une equipos con los mismos polos
            group.append(d)
        else:
            if len(group) > 1:
                groups.append(group)
            group = [d]
    if len(group) > 1:
        groups.append(group)
    for g in groups:
        poles = {_poles(d) for d in g}
        comb = combs["abb-ps3-12"] if poles == {3} else combs["abb-ps2"] if poles == {2} else combs["abb-ps4"] if poles == {4} else None
        # El peine se apoya sobre la cara superior de los equipos; la altura visible sale del catálogo (alturaMm, o ancho si falta): la cara de frente no está cotada.
        face = (comb.get("alturaMm") or comb.get("anchoMm") or rules["combFaceFallbackMm"]) if comb else rules["combFaceFallbackMm"]
        span = g[-1]["x"] + g[-1]["w"] - g[0]["x"]
        out.append({"type": "comb", "auto": True, "catalogId": comb["id"] if comb else None, "corrienteA": comb.get("corrienteA") if comb else None,
                    "orderCode": comb.get("orderCode") if comb else None,
                    "devices": [d["tag"] for d in g], "x": g[0]["x"], "y": g[0]["y"] + g[0]["h"], "w": span, "h": face,
                    "pitchMm": (comb or {}).get("pasoMm") or 17.5, "poleCount": round(span / ((comb or {}).get("pasoMm") or 17.5)),
                    "label": "Peine " + (comb.get("orderCode") or "") if comb else "Peine", "provisional": True,
                    "note": (None if comb else "mezcla de polos: sin peine definido") if comb else "mezcla de polos: sin peine definido"})
    # 4) Bloque de distribución cuando algún equipo supera la corriente de los peines (corrientes elevadas).
    comb_limit = max((c["corrienteA"] for c in catalog["combs"] if c.get("corrienteA") and "S200" in c.get("compatibleCon", [])), default=None)  # sólo peines de la línea S200: un peine de S800 (250 A) no sirve para S200
    amps = [(a, d["tag"]) for d in devices if (a := _in_amps(d)) is not None]
    heavy = [(a, tag) for a, tag in amps if comb_limit is not None and a > comb_limit]
    from auditoria import main_device, rated_current
    entry = main_device(project)
    feed = rated_current(entry) if entry else None
    if heavy:
        # La barra/bloque reparte lo que entra por el general: se dimensiona por la entrada, no por la salida más grande
        # (lección 2026-11-19: en el TGBT de 2000 A se había propuesto una barra de 320 A).
        need = max([a for a, _ in heavy] + ([feed] if feed else []))
        # sólo bloques con medidas de frente (se pueden dibujar y ubicar); si no hay, barra de cobre del catálogo
        usable = sorted((b for b in catalog.get("distributionBlocks", []) if _abb(b) and b.get("corrienteA") and b["corrienteA"] >= need and b.get("anchoMm") and b.get("alturaFrenteMm")),
                        key=lambda b: b["corrienteA"])
        item = {"type": "distribution_block", "auto": True, "provisional": True, "needsConfirmation": True, "decision": None, "devices": [tag for _, tag in heavy], "needA": need}
        if not usable:
            # Sin bloque que alcance: barra de cobre del catálogo (distributionBars) si su corriente alcanza; el usuario confirma o descarta.
            bars = sorted((b for b in catalog.get("distributionBars", [])
                           if _abb(b) and b.get("uso", "fase") == "fase"
                           and (not b.get("floorStandingOnly") or is_floor)
                           and b.get("corrienteA") and b["corrienteA"] >= need),
                          key=lambda b: b["corrienteA"])
            if not bars:
                item.update(catalogId=None, label="Barra de distribución", placed=False,
                            note=f"el catálogo no tiene bloque ni barra de {need:g} A o más: dimensionar la barra según IEC 61439 o tabla del fabricante")
            else:
                bar = bars[0]
                margin = rules["busbarMarginMm"]
                face = float(bar.get("altoDibujoMm") or float(re.match(r"(\d+(?:[.,]\d+)?)", str(bar.get("seccion", ""))).group(1).replace(",", ".")))
                width, height = min(float(bar["largoMm"]), fw - 2 * margin), face
                x_bar = round((fw - width) / 2.0, 2)
                pe_top = max((a["y"] + a["h"] for a in out if a.get("type") == "pe_bar" and a.get("placed")), default=0.0)
                y = round(pe_top + 25.0, 2) if pe_top > 0 else float(margin)
                if any(d["y"] < y + height + 10 and d["x"] < x_bar + width and x_bar < d["x"] + d["w"] for d in devices):
                    y = fh - margin - height  # el borde inferior está ocupado: va arriba
                pitch = re.search(r"cada (\d+) mm", str(bar.get("paso", "")))
                item.update(type="copper_busbar", catalogId=bar["id"], corrienteA=bar["corrienteA"], icwKA=bar.get("icwKA"),
                            seccion=bar.get("seccion"), poles=bar.get("polos"), largoMm=round(width, 2),
                            holePitchMm=float(pitch.group(1)) if pitch else None, supports=(bar.get("soportes") or {}).get("cantidad") or 3,
                            label=f"{bar['orderCode']} {bar['corrienteA']:g} A", x=x_bar, y=y, w=round(width, 2), h=height, placed=True,
                            provisional=False,
                            note=("barra de cobre propuesta: confirmar o descartar. " + ("Se acortó a la placa; el catálogo no dice que se corte a medida. " if width < bar["largoMm"] else "")
                                  + bar.get("status", "")))
        else:
            block = usable[0]
            width, height = block.get("anchoMm"), block.get("alturaFrenteMm")
            item.update(catalogId=block["id"], corrienteA=block["corrienteA"], label=f"{block.get('tipo', block['id'])} {block['corrienteA']:g} A",
                        poles=block.get("polos") if isinstance(block.get("polos"), int) else None, inputsPerPole=block.get("entradasPorPolo"), outputsPerPole=block.get("salidasPorPolo"))
            taken = devices + [a for a in out if a.get("placed") and a.get("x") is not None and a.get("w")]  # los bornes PE ya puestos también ocupan el riel
            spot = next(((x, r) for r in rails if (x := _free_x(taken, r, width, height)) is not None), None) if width and height else None
            if spot is None:
                item.update(placed=False, note="sin lugar en el riel o sin medidas de frente en el catálogo")
            else:
                item.update(placed=True, x=spot[0], y=spot[1]["y"] - height / 2, w=width, h=height)
        out.append(item)
    if project.get("ductMode") != "manual":  # en modo manual las canaletas las dibuja el usuario
        out.extend(_propose_ducts(project, catalog, rails, devices, out))
    for item in out:
        _describe(item, catalog)
    compute_duct_fill(project, [a for a in out if a.get("type") == "wiring_duct"], rules)
    return out


def parse_cable_conductors(cable_str, default_section=2.5):
    """Convierte una formación de cable e-Design (ej. '3x(1x240)+1x120+1G120', '4x10+1G10', '2x2,5+1G2,5')
    en la lista de secciones de cobre (mm²) de cada conductor individual."""
    if not cable_str or not isinstance(cable_str, str):
        return []
    text = cable_str.strip().replace("×", "x").replace("X", "x").replace(",", ".")
    out = []
    for part in re.split(r"\s*\+\s*", text):
        p = part.strip()
        if not p:
            continue
        # 3x(2x150) o 3x(1x240)
        m = re.match(r"^(\d+)\s*x\s*\(\s*(\d+)\s*x\s*(\d+(?:\.\d+)?)\s*\)$", p)
        if m:
            count = int(m.group(1)) * int(m.group(2))
            sec = float(m.group(3))
            out.extend([sec] * min(count, 40))
            continue
        # 1G120 o G10 o 2G50 (tierra)
        m = re.match(r"^(\d*)\s*[gG]\s*(\d+(?:\.\d+)?)$", p)
        if m:
            count = int(m.group(1)) if m.group(1) else 1
            sec = float(m.group(2))
            out.extend([sec] * min(count, 40))
            continue
        # 4x10 o 2x2.5
        m = re.match(r"^(\d+)\s*x\s*(\d+(?:\.\d+)?)$", p)
        if m:
            count = int(m.group(1))
            sec = float(m.group(2))
            out.extend([sec] * min(count, 40))
            continue
    return out


def _outer_diameter_mm(section_mm2, diam_table):
    """Diámetro exterior estimado (mm) para una sección en mm², interpolando linealmente en la tabla de reglas_layout.json."""
    pts = sorted((float(k), float(v)) for k, v in (diam_table or {}).items())
    if not pts:
        return math.sqrt(4.0 * max(section_mm2, 0.5) / math.pi) * 1.65
    if section_mm2 <= pts[0][0]:
        return pts[0][1]
    if section_mm2 >= pts[-1][0]:
        return pts[-1][1] * math.sqrt(section_mm2 / pts[-1][0])
    for i in range(len(pts) - 1):
        s0, d0 = pts[i]
        s1, d1 = pts[i + 1]
        if s0 <= section_mm2 <= s1:
            t = (section_mm2 - s0) / max(s1 - s0, 1e-9)
            return d0 + t * (d1 - d0)
    return pts[-1][1]


def cable_area_mm2(cable_str, rules=None):
    """Devuelve (area_total_mm2, cantidad_conductores) del cable usando los diámetros de datos/reglas_layout.json -> ductFill."""
    cfg = (rules or _load_rules()).get("ductFill") or {}
    diam_table = cfg.get("outerDiameterMmBySection") or {}
    conductors = parse_cable_conductors(cable_str, cfg.get("defaultSectionMm2", 2.5))
    area = sum(math.pi * (_outer_diameter_mm(sec, diam_table) / 2.0) ** 2 for sec in conductors)
    return area, len(conductors)


def compute_duct_fill(project, ducts=None, rules=None):
    """Calcula el % de llenado real de cada canaleta según los cables cargados en los equipos del tablero.
    Enriquece cada canaleta en el lugar con usefulAreaMm2, cableAreaMm2, fillPct, cableCount, conductorCount, overfilled."""
    rules = rules or _load_rules()
    cfg = rules.get("ductFill") or {}
    max_fill = float(cfg.get("maxFillPercent", 50))
    useful_factor = float(cfg.get("usefulAreaFactor", 0.85))
    if ducts is None:
        ducts = [a for a in project.get("accessories", []) if a.get("type") == "wiring_duct"]
    if not ducts:
        return {"maxFillPct": 0.0, "overfilledCount": 0, "maxAllowedPct": max_fill, "ductsEvaluated": 0}

    devices = [d for d in project.get("devices", []) if d.get("shell")]
    h_ducts = [d for d in ducts if d.get("orientation") != "v"]
    v_ducts = [d for d in ducts if d.get("orientation") == "v"]

    # Precalcular área de cable por equipo (el cable de salida del circuito; si es cabecera sin cable propio, usa feeder.cable)
    dev_cables = []
    feeder_cable = (project.get("feeder") or {}).get("cable")
    for d in devices:
        cstr = d.get("cable")
        if not cstr and not d.get("circuit") and feeder_cable:
            cstr = feeder_cable
        area, conds = cable_area_mm2(cstr, rules) if cstr else (0.0, 0)
        if area > 0:
            dev_cables.append((d, area, conds))

    # Mapear cada equipo con cable a su canaleta horizontal más cercana (que solape en X) y a la vertical de su lado.
    h_acc = {id(dt): [0.0, 0, 0] for dt in h_ducts}  # [area, circuits, conductors]
    v_acc = {id(dt): [0.0, 0, 0] for dt in v_ducts}
    fw = (project.get("enclosure") or {}).get("functional", {}).get("width") or 600.0
    mid_x = fw / 2.0

    for d, area, conds in dev_cables:
        dx0, dx1 = d.get("x", 0.0), d.get("x", 0.0) + d.get("w", 0.0)
        dy0, dy1 = d.get("y", 0.0), d.get("y", 0.0) + d.get("h", 0.0)
        dcx = (dx0 + dx1) / 2.0
        # Canaleta horizontal más cercana (arriba o abajo) que solape en X
        cands_h = []
        for dt in h_ducts:
            if dt["x"] < dx1 and dx0 < dt["x"] + dt["w"]:
                dist = min(abs((dt["y"] + dt["h"]) - dy0), abs(dt["y"] - dy1))
                cands_h.append((dist, dt))
        if cands_h:
            best_h = min(cands_h, key=lambda t: t[0])[1]
            h_acc[id(best_h)][0] += area
            h_acc[id(best_h)][1] += 1
            h_acc[id(best_h)][2] += conds
        # Canaleta vertical más cercana al lado del equipo
        if v_ducts:
            best_v = min(v_ducts, key=lambda dt: abs((dt["x"] + dt["w"] / 2.0) - dcx))
            v_acc[id(best_v)][0] += area
            v_acc[id(best_v)][1] += 1
            v_acc[id(best_v)][2] += conds

    max_pct = 0.0
    overfilled = 0
    for dt in ducts:
        sec_w = float(dt.get("sectionMm") or (dt["w"] if dt.get("orientation") == "v" else dt["h"]) or 25)
        sec_d = float(dt.get("depthMm") or 40)
        useful = max(sec_w * sec_d * useful_factor, 1.0)
        area, cnt, conds = (v_acc if dt.get("orientation") == "v" else h_acc).get(id(dt), [0.0, 0, 0])
        pct = round(100.0 * area / useful, 1) if area > 0 else 0.0
        over = pct > max_fill
        dt["usefulAreaMm2"] = round(useful, 1)
        dt["cableAreaMm2"] = round(area, 1)
        dt["fillPct"] = pct
        dt["cableCount"] = cnt
        dt["conductorCount"] = conds
        dt["maxFillPct"] = max_fill
        dt["overfilled"] = over
        if dt.get("auto"):
            if cnt > 0:
                dt["note"] = f"llenado estimado {pct:.0f} % ({cnt} circuitos; máx. {max_fill:g} %)"
            else:
                dt["note"] = "canaleta propuesta; sin secciones de cable cargadas"
        if pct > max_pct:
            max_pct = pct
        if over:
            overfilled += 1

    return {"maxFillPct": round(max_pct, 1), "overfilledCount": overfilled, "maxAllowedPct": max_fill, "ductsEvaluated": len(ducts)}


def complete(project, catalog=None, auto_confirm=False):
    """Reemplaza las propuestas anteriores (auto) y conserva los accesorios cargados a mano."""
    catalog = catalog or load_accessory_catalog()
    manual = [a for a in project.get("accessories", []) if not a.get("auto")]
    for a in manual:
        if a.get("type") == "wiring_duct":
            _manual_duct(a, catalog)
    # Las decisiones del usuario (confirmar/descartar una propuesta) se conservan al recalcular.
    key = lambda a: (a.get("type"), tuple(a.get("devices", [])))
    decided = {key(a): a["decision"] for a in project.get("accessories", []) if a.get("auto") and a.get("decision")}
    new = propose(project, catalog)
    for a in new:
        if a.get("needsConfirmation") and key(a) in decided:
            a["decision"] = decided[key(a)]
        elif auto_confirm and a.get("needsConfirmation"):
            a["decision"] = "confirmed"
    project["accessories"] = manual + new
    compute_duct_fill(project, [a for a in project["accessories"] if a.get("type") == "wiring_duct"])
    return project
