"""Gestión local de lista de precios y comparador de armado KD vs riel libre (GD).

- La lista de precios del usuario nunca se guarda en el repositorio durante pruebas:
  se resuelve vía `ABB_PRICES_FILE` o `rutas.user_data_dir() / "precios_usuario.json"`.
- Soporta importación desde CSV (UTF-8 / Latin-1, delimitador `,`, `;` o tabulación)
  y Excel `.xlsx` (vía `openpyxl`, importado bajo demanda).
- Enriquece la lista de materiales (`bom.build_bom`) sin mutar los renglones originales.
- Compara las dos variantes de armado automático (kit KD vs riel GD libre) por tamaño,
  reserva en rieles y costo estimado si hay precios cargados.
"""
from __future__ import annotations

import csv
import io
import json
import math
import os
import re
import tempfile
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import rutas

DEFAULT_CURRENCY = "USD"
MISSING_CODE = "FALTA CÓDIGO"

_CODE_KEYWORDS = (
    "codigo",
    "code",
    "ordercode",
    "order code",
    "sku",
    "referencia",
    "part",
    "articulo",
)
_PRICE_KEYWORDS = (
    "precio",
    "price",
    "unitario",
    "unit",
    "costo",
    "valor",
    "importe",
    "neto",
    "lista",
)
_CURRENCY_KEYWORDS = (
    "moneda",
    "currency",
    "divisa",
)
_DESC_KEYWORDS = (
    "descripcion",
    "description",
    "detalle",
    "nombre",
)


def _empty_prices(currency: str = DEFAULT_CURRENCY) -> dict[str, Any]:
    return {
        "currency": _normalize_currency(currency),
        "updatedAt": None,
        "sourceName": "",
        "items": {},
    }


def _normalize_code(code: Any) -> str:
    return str(code or "").strip().upper()


def _normalize_currency(currency: Any, fallback: str = DEFAULT_CURRENCY) -> str:
    cleaned = str(currency or "").strip().upper()
    return cleaned if cleaned else fallback


def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _normalize_header(text: Any) -> str:
    raw = _strip_accents(str(text or "").strip().lower())
    return re.sub(r"[\s_\-/]+", " ", raw).strip()


def prices_file() -> Path:
    """Ruta al archivo local de precios del usuario."""
    env = os.environ.get("ABB_PRICES_FILE")
    return Path(env) if env else rutas.user_data_dir() / "precios_usuario.json"


def load_prices() -> dict[str, Any]:
    """Carga la lista de precios local o devuelve una estructura vacía si no existe."""
    path = prices_file()
    if not path.exists():
        return _empty_prices()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _empty_prices()
    if not isinstance(raw, dict):
        return _empty_prices()

    currency = _normalize_currency(raw.get("currency"))
    items_out: dict[str, dict[str, Any]] = {}
    raw_items = raw.get("items")
    if isinstance(raw_items, dict):
        for k, v in raw_items.items():
            code = _normalize_code(k)
            if not code or not isinstance(v, dict):
                continue
            price = parse_price_number(v.get("price"))
            if price is None:
                continue
            items_out[code] = {
                "price": price,
                "currency": _normalize_currency(v.get("currency"), currency),
                "description": str(v.get("description") or "").strip(),
            }

    return {
        "currency": currency,
        "updatedAt": raw.get("updatedAt"),
        "sourceName": str(raw.get("sourceName") or ""),
        "items": items_out,
    }


def save_prices(
    items: dict[str, dict[str, Any]],
    currency: str = DEFAULT_CURRENCY,
    source_name: str = "",
) -> dict[str, Any]:
    """Guarda la lista de precios de forma atómica y devuelve el diccionario persistido."""
    norm_currency = _normalize_currency(currency)
    clean_items: dict[str, dict[str, Any]] = {}
    for k, v in (items or {}).items():
        code = _normalize_code(k)
        if not code:
            continue
        if isinstance(v, dict):
            price = parse_price_number(v.get("price"))
            item_cur = _normalize_currency(v.get("currency"), norm_currency)
            desc = str(v.get("description") or "").strip()
        else:
            price = parse_price_number(v)
            item_cur = norm_currency
            desc = ""
        if price is None:
            continue
        clean_items[code] = {
            "price": round(float(price), 6),
            "currency": item_cur,
            "description": desc,
        }

    payload = {
        "currency": norm_currency,
        "updatedAt": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "sourceName": str(source_name or ""),
        "items": clean_items,
    }

    target = prices_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".precios_", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return payload


def clear_prices() -> dict[str, Any]:
    """Elimina el archivo local de precios si existe y devuelve la estructura vacía."""
    path = prices_file()
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass
    return _empty_prices()


def parse_price_number(val: Any) -> float | None:
    """Convierte números o cadenas de precio (formatos AR/US/símbolos) a float >= 0."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        num = float(val)
        if math.isnan(num) or math.isinf(num) or num < 0:
            return None
        return num

    text = str(val).strip()
    if not text:
        return None
    if "-" in text:
        return None

    # Quitar códigos/símbolos de moneda comunes y espacios.
    cleaned = re.sub(r"(?i)\b(?:usd|ars|eur|brl|clp|uyu|us\$|u\$s)\b", "", text)
    cleaned = re.sub(r"[$€£¥\s\u00a0]", "", cleaned)
    if not cleaned:
        return None
    if not re.fullmatch(r"[0-9.,]+", cleaned):
        return None
    if not any(ch.isdigit() for ch in cleaned):
        return None

    has_dot = "." in cleaned
    has_comma = "," in cleaned

    if has_dot and has_comma:
        # El último separador determina el separador decimal.
        if cleaned.rfind(",") > cleaned.rfind("."):
            normalized = cleaned.replace(".", "").replace(",", ".")
        else:
            normalized = cleaned.replace(",", "")
    elif has_comma:
        if cleaned.count(",") > 1:
            normalized = cleaned.replace(",", "")
        else:
            normalized = cleaned.replace(",", ".")
    elif has_dot:
        if cleaned.count(".") > 1:
            normalized = cleaned.replace(".", "")
        else:
            normalized = cleaned
    else:
        normalized = cleaned

    try:
        num = float(normalized)
    except ValueError:
        return None
    if math.isnan(num) or math.isinf(num) or num < 0:
        return None
    return num


def _match_column(header_norm: str, keywords: tuple[str, ...]) -> bool:
    if not header_norm:
        return False
    compact = header_norm.replace(" ", "")
    for kw in keywords:
        kw_compact = kw.replace(" ", "")
        if kw in header_norm or kw_compact in compact:
            return True
    return False


def _detect_columns(rows: list[list[Any]]) -> tuple[int, dict[str, int]] | None:
    """Busca en las primeras filas el encabezado con columnas de código y precio."""
    max_scan = min(len(rows), 15)
    for row_idx in range(max_scan):
        row = rows[row_idx]
        mapping: dict[str, int] = {}
        for col_idx, cell in enumerate(row):
            norm = _normalize_header(cell)
            if not norm:
                continue
            if "code" not in mapping and _match_column(norm, _CODE_KEYWORDS):
                mapping["code"] = col_idx
            elif "price" not in mapping and _match_column(norm, _PRICE_KEYWORDS):
                mapping["price"] = col_idx
            elif "currency" not in mapping and _match_column(norm, _CURRENCY_KEYWORDS):
                mapping["currency"] = col_idx
            elif "description" not in mapping and _match_column(norm, _DESC_KEYWORDS):
                mapping["description"] = col_idx
        if "code" in mapping and "price" in mapping:
            return row_idx, mapping
    return None


def _decode_csv_bytes(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def _read_csv_rows(raw: bytes) -> list[list[Any]]:
    text = _decode_csv_bytes(raw)
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return []
    sample = "\n".join(lines[:20])
    delimiter = ";"
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        delimiter = dialect.delimiter
    except csv.Error:
        counts = {d: sample.count(d) for d in (";", ",", "\t")}
        best = max(counts, key=counts.get)
        delimiter = best if counts[best] > 0 else ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    return [list(r) for r in reader]


def _read_xlsx_rows(raw: bytes) -> list[list[Any]]:
    try:
        import openpyxl  # type: ignore
    except ImportError as exc:
        raise ValueError("No se puede leer archivos .xlsx porque falta la librería openpyxl.") from exc
    try:
        wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except Exception as exc:
        raise ValueError(f"No se pudo abrir el archivo Excel: {exc}") from exc
    try:
        ws = wb.active
        return [list(row) for row in ws.iter_rows(values_only=True)]
    finally:
        wb.close()


def import_prices_bytes(
    raw: bytes,
    filename: str = "precios.csv",
    default_currency: str = DEFAULT_CURRENCY,
) -> dict[str, Any]:
    """Importa precios desde bytes CSV o XLSX, reemplaza la lista guardada y devuelve resumen."""
    if not raw:
        raise ValueError("El archivo de precios está vacío.")

    ext = Path(filename or "precios.csv").suffix.lower()
    if ext == ".xlsx":
        rows = _read_xlsx_rows(raw)
    elif ext in (".csv", ".txt", ""):
        rows = _read_csv_rows(raw)
    else:
        raise ValueError(f"Formato de archivo no soportado ({ext}). Usá CSV (.csv) o Excel (.xlsx).")

    if not rows:
        raise ValueError("El archivo no contiene filas de datos.")

    detected = _detect_columns(rows)
    if detected is None:
        raise ValueError(
            "No se encontraron columnas de código y precio en el encabezado. "
            "Verificá que el archivo tenga columnas como 'Código' y 'Precio'."
        )

    header_idx, cols = detected
    base_currency = _normalize_currency(default_currency)
    items: dict[str, dict[str, Any]] = {}
    currencies: Counter[str] = Counter()
    skipped = 0

    for row in rows[header_idx + 1 :]:
        if not any(cell is not None and str(cell).strip() != "" for cell in row):
            continue
        code_raw = row[cols["code"]] if cols["code"] < len(row) else None
        price_raw = row[cols["price"]] if cols["price"] < len(row) else None
        code = _normalize_code(code_raw)
        price = parse_price_number(price_raw)
        if not code or price is None:
            skipped += 1
            continue

        cur = base_currency
        if "currency" in cols and cols["currency"] < len(row):
            cur = _normalize_currency(row[cols["currency"]], base_currency)
        desc = ""
        if "description" in cols and cols["description"] < len(row):
            desc = str(row[cols["description"]] or "").strip()

        items[code] = {
            "price": price,
            "currency": cur,
            "description": desc,
        }
        currencies[cur] += 1

    if not items:
        raise ValueError(
            "No se importó ningún precio válido. Revisá que los códigos no estén vacíos y los precios sean numéricos."
        )

    main_currency = currencies.most_common(1)[0][0] if currencies else base_currency
    saved = save_prices(items, currency=main_currency, source_name=filename)
    return {
        "ok": True,
        "imported": len(saved["items"]),
        "skipped": skipped,
        "currency": saved["currency"],
        "sourceName": saved["sourceName"],
        "data": saved,
    }


def apply_prices_to_bom(
    rows: list[dict[str, Any]],
    price_data: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Enriquece los renglones de la BOM con precios unitarios y subtotales sin mutar la entrada."""
    data = load_prices() if price_data is None else price_data
    items = (data or {}).get("items") or {}
    default_currency = _normalize_currency((data or {}).get("currency"))

    enriched: list[dict[str, Any]] = []
    total_cost = 0.0
    priced_rows = 0
    missing_rows = 0
    missing_codes: list[str] = []
    seen_missing: set[str] = set()

    for row in rows:
        copy_row = dict(row)
        raw_code = str(row.get("code") or "").strip()
        norm_code = _normalize_code(raw_code)
        entry = items.get(norm_code) if (norm_code and norm_code != MISSING_CODE) else None

        if entry is not None:
            unit_price = float(entry["price"])
            qty = float(row.get("quantity") or 0)
            subtotal = round(unit_price * qty, 2)
            row_currency = _normalize_currency(entry.get("currency"), default_currency)
            copy_row["unitPrice"] = unit_price
            copy_row["subtotal"] = subtotal
            copy_row["currency"] = row_currency
            total_cost += subtotal
            priced_rows += 1
        else:
            copy_row["unitPrice"] = None
            copy_row["subtotal"] = None
            copy_row["currency"] = default_currency
            missing_rows += 1
            if norm_code and norm_code != MISSING_CODE and norm_code not in seen_missing:
                seen_missing.add(norm_code)
                missing_codes.append(norm_code)

        enriched.append(copy_row)

    summary = {
        "loaded": bool(items),
        "currency": default_currency,
        "totalCost": round(total_cost, 2),
        "pricedRows": priced_rows,
        "missingRows": missing_rows,
        "missingCodes": missing_codes,
        "updatedAt": (data or {}).get("updatedAt"),
        "sourceName": (data or {}).get("sourceName", ""),
    }
    return enriched, summary


def _optional_thermal(project: dict[str, Any], catalog: dict[str, Any]) -> dict[str, Any] | None:
    try:
        import termico  # type: ignore
    except ImportError:
        return None
    analyze = getattr(termico, "analyze_thermal", None)
    if not callable(analyze):
        return None
    try:
        return analyze(project, catalog)
    except Exception:
        return None


def _evaluate_option(
    project: dict[str, Any],
    catalog: dict[str, Any],
    rules: dict[str, Any] | None,
    val_rules: dict[str, Any],
    price_data: dict[str, Any],
    free_rails: bool,
) -> dict[str, Any]:
    from bom import build_bom
    from layout_auto import autolayout_conforme
    from validacion import rail_reserve

    default_currency = _normalize_currency((price_data or {}).get("currency"))
    try:
        new_proj, _summary = autolayout_conforme(project, catalog, rules=rules, free_rails=free_rails)
    except Exception as exc:
        return {
            "ok": False,
            "enclosureId": None,
            "enclosureLabel": None,
            "widthMm": None,
            "heightMm": None,
            "depthMm": None,
            "areaMm2": None,
            "railsCount": 0,
            "reserveFreePct": None,
            "totalCost": None,
            "currency": default_currency,
            "pricedRows": 0,
            "missingRows": 0,
            "error": str(exc),
        }

    enc = new_proj.get("enclosure", {})
    enc_id = enc.get("id")
    spec = next((e for e in catalog.get("enclosures", []) if e.get("id") == enc_id), {})
    enc_label = spec.get("label") or enc.get("line") or enc_id
    ext = enc.get("externalBody") or {}
    width_mm = ext.get("width")
    height_mm = ext.get("height")
    depth_mm = ext.get("depth")
    area_mm2 = (width_mm * height_mm) if (width_mm is not None and height_mm is not None) else None
    rails_count = len((enc.get("mountingLayout") or {}).get("dinRails") or [])

    reserve = rail_reserve(new_proj, catalog, val_rules)
    bom_rows = build_bom(new_proj, catalog)
    _, bom_summary = apply_prices_to_bom(bom_rows, price_data)

    result: dict[str, Any] = {
        "ok": True,
        "enclosureId": enc_id,
        "enclosureLabel": enc_label,
        "widthMm": width_mm,
        "heightMm": height_mm,
        "depthMm": depth_mm,
        "areaMm2": area_mm2,
        "railsCount": rails_count,
        "reserveFreePct": reserve.get("freePercent"),
        "totalCost": bom_summary["totalCost"] if bom_summary["loaded"] else None,
        "currency": bom_summary["currency"],
        "pricedRows": bom_summary["pricedRows"],
        "missingRows": bom_summary["missingRows"],
        "error": None,
    }
    thermal = _optional_thermal(new_proj, catalog)
    if thermal is not None:
        result["thermal"] = thermal
    return result


def _build_recommendation(kd: dict[str, Any], free: dict[str, Any]) -> str:
    if not kd["ok"] and not free["ok"]:
        return "Ninguna de las dos opciones (kit KD ni riel GD libre) logra alojar el contenido con el catálogo actual."
    if kd["ok"] and not free["ok"]:
        return f"Conviene el armado con kit KD ({kd['enclosureLabel']}); la opción con riel libre no pudo ubicarse."
    if free["ok"] and not kd["ok"]:
        return f"Conviene el armado con riel libre GD ({free['enclosureLabel']}); la opción con kit KD no pudo ubicarse."

    same_enc = kd["enclosureId"] == free["enclosureId"]
    kd_area = kd["areaMm2"] or 0
    free_area = free["areaMm2"] or 0
    kd_cost = kd["totalCost"]
    free_cost = free["totalCost"]
    cur = kd["currency"]

    parts: list[str] = []
    if same_enc:
        parts.append(f"Ambas opciones usan el mismo gabinete ({kd['enclosureLabel']}).")
    elif free_area < kd_area and kd_area > 0:
        pct = round(100 * (kd_area - free_area) / kd_area, 1)
        parts.append(
            f"Riel libre GD permite un gabinete más chico ({free['enclosureLabel']}, {pct:g} % menos superficie frontal que KD)."
        )
    elif kd_area < free_area and free_area > 0:
        pct = round(100 * (free_area - kd_area) / free_area, 1)
        parts.append(
            f"Kit KD permite un gabinete más chico ({kd['enclosureLabel']}, {pct:g} % menos superficie frontal que riel libre GD)."
        )
    else:
        parts.append(f"Ambas opciones ocupan la misma superficie frontal ({kd['enclosureLabel']} vs {free['enclosureLabel']}).")

    if kd_cost is not None and free_cost is not None:
        diff = round(abs(kd_cost - free_cost), 2)
        if diff < 0.01:
            parts.append(f"El costo estimado es equivalente ({cur} {kd_cost:,.2f}).")
        elif free_cost < kd_cost:
            parts.append(f"Riel libre GD resulta más económico por {cur} {diff:,.2f} ({cur} {free_cost:,.2f} vs {cur} {kd_cost:,.2f}).")
        else:
            parts.append(f"Kit KD resulta más económico por {cur} {diff:,.2f} ({cur} {kd_cost:,.2f} vs {cur} {free_cost:,.2f}).")
    elif same_enc:
        parts.append("Se recomienda kit KD por ofrecer montaje estandarizado con paneles modulares.")

    return " ".join(parts)


def compare_layouts(
    project: dict[str, Any],
    catalog: dict[str, Any],
    rules: dict[str, Any] | None = None,
    price_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compara el armado con kit KD (`free_rails=False`) frente a riel libre GD (`free_rails=True`)."""
    prices = load_prices() if price_data is None else price_data
    val_rules = rutas.read_json("reglas_validacion.json")

    kd_opt = _evaluate_option(project, catalog, rules, val_rules, prices, free_rails=False)
    free_opt = _evaluate_option(project, catalog, rules, val_rules, prices, free_rails=True)

    return {
        "kd": kd_opt,
        "free": free_opt,
        "pricesLoaded": bool((prices or {}).get("items")),
        "recommendation": _build_recommendation(kd_opt, free_opt),
    }
