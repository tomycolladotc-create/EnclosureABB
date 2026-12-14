"""Importador de circuitos desde planillas Excel (.xlsx) o CSV sin ABB e-Design (P4.12).

Permite cargar un listado tabular de circuitos (circuito, descripción, tipo, polos, In, curva,
Icu/kA, cable y longitud), aplica las reglas del catálogo ABB (mínimo 2 polos según
datos/catalogo_abb.json -> scope.minPoles) y construye un proyecto listo para el editor.
"""
from __future__ import annotations

import copy
import csv
import io
import re
import unicodedata
from pathlib import Path

import bom
import importador
import proyectos
import rutas

_COLUMN_ALIASES = {
    "circuit": {
        "circuito", "circuit", "cto", "nro", "numero", "codigo", "tag", "id", "referencia",
    },
    "description": {
        "descripcion", "carga", "destino", "nombre", "detalle", "servicio", "uso",
    },
    "poles": {
        "polos", "poles", "polo", "p", "fases",
    },
    "in_a": {
        "in", "in a", "in_a", "corriente", "calibre", "amperes", "amperios", "a", "intensidad",
    },
    "curve": {
        "curva", "curve", "disparo", "caracteristica",
    },
    "ka": {
        "icu", "icn", "ka", "cortocircuito", "poder de corte", "icc", "icu ka", "icn ka", "ka icu",
    },
    "type": {
        "tipo", "type", "aparato", "categoria", "equipo", "proteccion",
    },
    "cable": {
        "cable", "conductor", "seccion", "formacion", "conductores",
    },
    "length_m": {
        "longitud", "largo", "m", "longitud m", "largo m", "metros", "length", "length m",
    },
}

_CATEGORY_MAP = (
    (re.compile(r"\b(dif|diferencial|rcd|rccb|id|disyuntor)\b", re.I), "rcd"),
    (re.compile(r"\b(mccb|moldeada|caja\s+moldeada|tmax|xt\d|t[24]|a1)\b", re.I), "mccb"),
    (re.compile(r"\b(secc|seccionador|switch|corte\s+en\s+carga|ot\d)\b", re.I), "switch"),
    (re.compile(r"\b(acb|abierto|emax|e\d\.\d)\b", re.I), "acb"),
    (re.compile(r"\b(termo|termomagnetica|mcb|pia|llave|tm|s20\d|s80\d|sn201)\b", re.I), "mcb"),
)


def _norm_header(text: object) -> str:
    raw = str(text or "").strip().lower()
    raw = unicodedata.normalize("NFKD", raw)
    raw = "".join(ch for ch in raw if not unicodedata.combining(ch))
    raw = re.sub(r"[^a-z0-9]+", " ", raw).strip()
    return raw


def _detect_columns(headers: list[object]) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for idx, header in enumerate(headers):
        norm = _norm_header(header)
        if not norm:
            continue
        for canonical, aliases in _COLUMN_ALIASES.items():
            if canonical in mapping:
                continue
            if norm in aliases:
                mapping[canonical] = idx
                break
        else:
            # Coincidencia parcial suave (ej. "In (A)", "Longitud (m)", "Icu (kA)")
            for canonical, aliases in _COLUMN_ALIASES.items():
                if canonical in mapping:
                    continue
                if any(norm.startswith(alias + " ") or norm.endswith(" " + alias) for alias in aliases if len(alias) >= 2):
                    mapping[canonical] = idx
                    break
    return mapping


def _decode_csv_bytes(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def _detect_delimiter(sample: str) -> str:
    first_lines = "\n".join(sample.splitlines()[:10])
    counts = {sep: first_lines.count(sep) for sep in (";", ",", "\t")}
    best = max(counts, key=lambda sep: counts[sep])
    if counts[best] > 0:
        return best
    try:
        dialect = csv.Sniffer().sniff(first_lines, delimiters=";,\t")
        return dialect.delimiter
    except csv.Error:
        return ";"


def _read_rows(raw: bytes, filename: str) -> tuple[list[object], list[list[object]]]:
    ext = Path(filename or "").suffix.lower()
    if ext == ".xlsx":
        import openpyxl  # importación diferida

        wb = openpyxl.load_workbook(io.BytesIO(raw), data_only=True, read_only=True)
        try:
            ws = wb.active
            all_rows = [list(row) for row in ws.iter_rows(values_only=True)]
        finally:
            wb.close()
    elif ext in (".csv", ".txt", ""):
        text = _decode_csv_bytes(raw)
        delim = _detect_delimiter(text)
        reader = csv.reader(io.StringIO(text), delimiter=delim)
        all_rows = [list(row) for row in reader]
    else:
        raise ValueError(f"Formato de archivo no soportado: '{ext}'. Usá .csv o .xlsx.")

    # Buscar la primera fila no vacía como cabecera
    non_empty = [r for r in all_rows if any(str(c or "").strip() for c in r)]
    if not non_empty:
        return [], []
    return non_empty[0], non_empty[1:]


def _parse_float(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", ".")
    m = re.search(r"(\d+(?:\.\d+)?)", text)
    return float(m.group(1)) if m else None


def _parse_poles(value: object, min_poles: int, row_label: str, warnings: list[str]) -> tuple[int, bool]:
    """Devuelve (polos, es_1pn). Aplica mínimo `min_poles` del catálogo."""
    text = str(value or "").strip().upper()
    if not text:
        warnings.append(f"{row_label}: polos sin indicar; se asumió {min_poles}P (1P+N).")
        return min_poles, min_poles == 2

    if re.search(r"1\s*P?\s*\+\s*N|1PN|NA\b", text):
        return max(2, min_poles), True
    if re.search(r"3\s*P?\s*\+\s*N|3PN", text):
        return max(4, min_poles), False

    m = re.search(r"(\d+)", text)
    if not m:
        warnings.append(f"{row_label}: polos '{value}' no reconocidos; se asumió {min_poles}P.")
        return min_poles, min_poles == 2

    poles = int(m.group(1))
    if poles < min_poles:
        warnings.append(
            f"{row_label}: se indicó {poles}P, pero el catálogo exige mínimo {min_poles}P "
            f"(sin equipos monopolares); se promovió a 1P+N ({min_poles}P)."
        )
        return min_poles, True
    if poles > 4:
        warnings.append(f"{row_label}: polos {poles}P fuera de rango habitual; se ajustó a 4P.")
        return 4, False
    return poles, False


def _parse_category(value: object, in_a: float | None) -> str:
    text = _norm_header(value)
    if text:
        for regex, cat in _CATEGORY_MAP:
            if regex.search(text):
                return cat
    if in_a is not None and in_a > 63:
        return "mccb"
    return "mcb"


def _parse_curve(value: object) -> str | None:
    text = str(value or "").strip().upper()
    if not text:
        return None
    m = re.search(r"\b(TMD|TMF|MA|AC|A|B|C|D|K|Z)\b", text)
    return m.group(1) if m else text


def _score_candidate(
    cand: dict,
    category: str,
    poles: int,
    prefer_1pn: bool,
    in_a: float | None,
    curve: str | None,
    ka: float | None,
) -> tuple:
    cat_penalty = 0 if cand.get("category") == category else 10
    cand_poles = cand.get("poles") or 0
    poles_penalty = 0 if cand_poles == poles else abs(cand_poles - poles) * 5 + 3

    poles_label = str(cand.get("polesLabel") or "").upper()
    is_1pn = "1P+N" in poles_label
    pn_penalty = 0 if (prefer_1pn == is_1pn or poles != 2) else 1

    cand_in = cand.get("inA")
    if in_a is not None and cand_in is not None:
        if abs(float(cand_in) - in_a) < 1e-6:
            in_tier, in_diff = 0, 0.0
        elif float(cand_in) > in_a:
            in_tier, in_diff = 1, float(cand_in) - in_a
        else:
            in_tier, in_diff = 2, in_a - float(cand_in)
    elif in_a is not None:
        in_tier, in_diff = 3, in_a
    else:
        in_tier, in_diff = 0, float(cand_in or 0)

    cand_ka = cand.get("ka")
    if ka is not None and cand_ka is not None:
        if abs(float(cand_ka) - ka) < 1e-6:
            ka_tier, ka_diff = 0, 0.0
        elif float(cand_ka) >= ka:
            ka_tier, ka_diff = 1, float(cand_ka) - ka
        else:
            ka_tier, ka_diff = 2, ka - float(cand_ka)
    elif ka is not None:
        ka_tier, ka_diff = 2, ka
    else:
        ka_tier, ka_diff = 0, 0.0

    cand_curve = (cand.get("curve") or "").upper()
    if curve:
        curve_penalty = 0 if cand_curve == curve.upper() else 1
    else:
        curve_penalty = 0 if cand_curve in ("C", "TMD", "") else 1

    verified_penalty = 0 if cand.get("status") == "catálogo ABB verificado" else 1
    return (cat_penalty, poles_penalty, in_tier, in_diff, ka_tier, ka_diff, curve_penalty, pn_penalty, verified_penalty)


def _fallback_shell(catalog: dict, poles: int, prefer_1pn: bool) -> tuple[str, float, float, str]:
    shells = {s["id"]: s for s in catalog.get("deviceShells", [])}
    preferred_ids = (
        ("abb-s200-2p", "abb.s200m.1pn.front", "abb.s200m.1p.front")
        if poles <= 2
        else ("abb-s200-4p", "abb.s200m.1p.front", "abb.s200m.1pn.front")
    )
    for sid in preferred_ids:
        sh = shells.get(sid)
        if sh:
            w, h = importador.shell_size(sh, poles)
            return sid, w, h, sh.get("mounting") or "din"
    # Último recurso si un catálogo de prueba no trae las carcasas S200
    fallback_id = "abb-s200-2p" if poles <= 2 else "abb-s200-4p"
    return fallback_id, round(17.5 * poles, 1), 88.0, "din"


def _match_device(
    catalog: dict,
    catalog_devs: list[dict],
    category: str,
    poles: int,
    prefer_1pn: bool,
    in_a: float | None,
    curve: str | None,
    ka: float | None,
    row_label: str,
    warnings: list[str],
) -> dict:
    pool = [d for d in catalog_devs if d.get("category") == category and d.get("poles") == poles]
    if not pool:
        pool = [d for d in catalog_devs if d.get("category") == category]
    if not pool:
        pool = list(catalog_devs)

    if pool:
        best = min(
            pool,
            key=lambda c: _score_candidate(c, category, poles, prefer_1pn, in_a, curve, ka),
        )
        # Sólo aceptar si coincide categoría y polos; si no, avisar y usar respaldo
        if best.get("category") == category and best.get("poles") == poles:
            if in_a is not None and best.get("inA") is not None and abs(float(best["inA"]) - in_a) > 1e-6:
                warnings.append(
                    f"{row_label}: calibre exacto {in_a:g} A no figura en el catálogo verificado; "
                    f"se seleccionó {best['model']} ({best['inA']} A)."
                )
            if ka is not None and best.get("ka") is not None and float(best["ka"]) < ka:
                warnings.append(
                    f"{row_label}: poder de corte pedido {ka:g} kA supera el disponible en catálogo "
                    f"({best['model']}, {best['ka']} kA)."
                )
            dev = {
                "model": best["model"],
                "orderCode": best["orderCode"],
                "poles": best["poles"],
                "shell": best["shell"],
                "w": best["w"],
                "h": best["h"],
                "mounting": best.get("mounting") or "din",
                "marking": copy.deepcopy(best.get("marking") or {}),
                "status": best.get("status") or "catálogo ABB verificado",
            }
            if best.get("mountingKit"):
                dev["mountingKit"] = copy.deepcopy(best["mountingKit"])
            return dev

    shell_id, w, h, mounting = _fallback_shell(catalog, poles, prefer_1pn)
    in_txt = f"{in_a:g}" if in_a is not None else "16"
    curve_txt = curve or "C"
    model = f"S20{poles}-{curve_txt}{in_txt}" if not prefer_1pn else f"S201-{curve_txt}{in_txt}NA"
    warnings.append(
        f"{row_label}: sin coincidencia exacta en el catálogo verificado ({category}, {poles}P, {in_txt} A); "
        f"se usó carcasa de respaldo '{shell_id}'."
    )
    marking = {"serie": f"S20{poles}" if not prefer_1pn else "S201", "curva": curve_txt, "In": in_txt}
    if ka is not None:
        marking["kA"] = f"{ka:g}".replace(".", ",")
        marking["Icn"] = str(int(round(ka * 1000)))
    return {
        "model": model,
        "poles": poles,
        "shell": shell_id,
        "w": w,
        "h": h,
        "mounting": mounting,
        "marking": marking,
        "status": "aproximado desde planilla (verificar código ABB)",
    }


def _tag_prefix(category: str) -> str:
    if category == "rcd":
        return "ID"
    if category == "switch":
        return "QS"
    return "QF"


def import_circuits_bytes(raw: bytes, filename: str, catalog: dict, board_name: str = "") -> dict:
    """Importa circuitos desde bytes CSV o XLSX y devuelve {project, imported, warnings}."""
    if not raw:
        raise ValueError("El archivo está vacío.")

    headers, rows = _read_rows(raw, filename)
    if not headers:
        raise ValueError("La planilla no contiene filas con datos.")

    cols = _detect_columns(headers)
    if not cols:
        raise ValueError(
            "No se reconocieron columnas de circuitos (ej.: Circuito, Descripción, Polos, In, Curva, Icu, Tipo, Cable)."
        )

    min_poles = int((catalog.get("scope") or {}).get("minPoles", 2))
    catalog_devs = bom.catalog_devices(catalog)
    warnings: list[str] = []
    drawn: list[dict] = []
    tag_counters: dict[str, int] = {}

    def _cell(row: list[object], key: str) -> object:
        idx = cols.get(key)
        if idx is None or idx >= len(row):
            return None
        return row[idx]

    for row_num, row in enumerate(rows, start=2):
        if not any(str(c or "").strip() for c in row):
            continue

        circuit_val = str(_cell(row, "circuit") or "").strip()
        desc_val = str(_cell(row, "description") or "").strip()
        row_label = f"Fila {row_num}" + (f" ({circuit_val})" if circuit_val else "")

        in_a = _parse_float(_cell(row, "in_a"))
        ka = _parse_float(_cell(row, "ka"))
        curve = _parse_curve(_cell(row, "curve"))
        category = _parse_category(_cell(row, "type"), in_a)
        poles, prefer_1pn = _parse_poles(_cell(row, "poles"), min_poles, row_label, warnings)
        cable_val = str(_cell(row, "cable") or "").strip()
        length_m = _parse_float(_cell(row, "length_m"))

        matched = _match_device(
            catalog=catalog,
            catalog_devs=catalog_devs,
            category=category,
            poles=poles,
            prefer_1pn=prefer_1pn,
            in_a=in_a,
            curve=curve,
            ka=ka,
            row_label=row_label,
            warnings=warnings,
        )

        prefix = _tag_prefix(category)
        tag_counters[prefix] = tag_counters.get(prefix, 0) + 1
        tag = f"{prefix}{tag_counters[prefix]}"

        device = {
            "tag": tag,
            "circuit": circuit_val or desc_val or tag,
            **matched,
            "x": 150,
            "y": 150,
            "unplaced": True,
        }
        if desc_val:
            device["description"] = desc_val
        if cable_val:
            device["cable"] = cable_val
        if length_m is not None:
            device["cableLengthM"] = length_m
        drawn.append(device)

    if not drawn:
        raise ValueError("No se encontraron filas de circuitos válidas para importar.")

    template = rutas.read_json("ts4_topografia.json")
    proj = copy.deepcopy(template)
    for key in proyectos.TEMPLATE_CONTENT_KEYS:
        proj.pop(key, None)

    title = str(board_name or "").strip() or (Path(filename).stem if filename else "") or "Tablero importado"
    proj.update(
        project=title,
        source=filename or "planilla_circuitos",
        devices=drawn,
        accessories=[],
    )

    return {
        "project": proj,
        "imported": len(drawn),
        "warnings": warnings,
    }


def sample_template_csv() -> bytes:
    """Devuelve una plantilla CSV (UTF-8 con BOM) lista para descargar y completar."""
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    writer.writerow(["Circuito", "Descripción", "Tipo", "Polos", "In (A)", "Curva", "Icu (kA)", "Cable", "Longitud (m)"])
    writer.writerow(["C0", "Interruptor general tablero", "MCCB", "4P", "100", "TMD", "25", "4x25+1G16", "12"])
    writer.writerow(["ID1", "Protección diferencial circuitos terminales", "Diferencial", "4P", "40", "AC", "", "4x10+1G10", "2"])
    writer.writerow(["C1", "Iluminación oficina planta baja", "Termomagnética", "1P+N", "10", "C", "6", "2x1,5+1G1,5", "28"])
    writer.writerow(["C2", "Tomacorrientes uso general", "Termomagnética", "1P+N", "16", "C", "6", "2x2,5+1G2,5", "22"])
    writer.writerow(["C3", "Aire acondicionado trifásico", "Termomagnética", "4P", "25", "C", "10", "4x4+1G4", "35"])
    return buf.getvalue().encode("utf-8-sig")
