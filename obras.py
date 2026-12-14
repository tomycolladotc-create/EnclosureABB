"""Gestión de obras (carpetas de tableros), jerarquía padre-hijo y comparación de revisiones.

Módulo genérico:
- P3.9: agrupa tableros por obra, resuelve el árbol de alimentación padre → hijo
  (`feeder.from` o `feeder.upstreamTag`) y verifica coherencia básica de calibres
  entre el interruptor general del tablero hijo y la protección aguas arriba.
- P3.10: compara dos versiones de un tablero (envolvente, equipos y BOM) y
  genera snapshots compactos de revisión (máximo 5 por proyecto).
"""
from __future__ import annotations

import copy
import re

import auditoria
import bom

DEFAULT_OBRA = "Sin obra asignada"
MAX_REVISION_SNAPSHOTS = 5

_DEVICE_DIFF_FIELDS = (
    ("model", "Modelo"),
    ("poles", "Polos"),
    ("cable", "Cable"),
    ("description", "Descripción"),
    ("orderCode", "Código"),
)


def _norm(text: str | None) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip()).casefold()


def _fmt_num(val: float | int) -> str:
    f = float(val)
    if f.is_integer():
        return str(int(f))
    return f"{f:g}".replace(".", ",")


def _all_devices(project: dict) -> list[dict]:
    return list(project.get("devices") or []) + list(project.get("devicesNotDrawn") or [])


def _import_rules_from(catalog: dict | None) -> dict | None:
    if isinstance(catalog, dict) and catalog.get("importRules"):
        return catalog["importRules"]
    return None


def build_obra_tree(projects_by_id: dict[str, dict], catalog: dict) -> dict:
    """Agrupa tableros por obra, construye el árbol padre-hijo y verifica calibres aguas arriba/abajo.

    Retorna:
        {
            "obras": [{"name", "boardIds", "roots", "boardsCount", "warningsCount"}, ...],
            "nodes": [{"id", "name", "obra", "parentId", "children", "enclosureId",
                       "devicesCount", "mainInA", "feederFrom", "upstreamTag"}, ...],
            "roots": [board_id, ...],
            "coherenceWarnings": [{"parentId", "childId", "message"}, ...],
        }
    """
    rules = _import_rules_from(catalog)
    projects = projects_by_id or {}

    # Índices para resolver relaciones padre-hijo sin duplicados ni ambigüedad.
    by_norm_title: dict[str, list[str]] = {}
    by_tag: dict[str, list[str]] = {}
    obra_by_id: dict[str, str] = {}
    nodes_by_id: dict[str, dict] = {}

    for pid, proj in projects.items():
        p = proj or {}
        obra = (p.get("obra") or "").strip() or DEFAULT_OBRA
        name = (p.get("project") or "").strip() or str(pid)
        feeder = p.get("feeder") or {}
        feeder_from = str(feeder.get("from") or "").strip()
        upstream_tag = str(feeder.get("upstreamTag") or "").strip()
        enclosure_id = (p.get("enclosure") or {}).get("id") or None

        main_dev = auditoria.main_device(p, rules=rules)
        main_in = auditoria.rated_current(main_dev, rules=rules) if main_dev else None

        obra_by_id[pid] = obra
        norm_title = _norm(name)
        if norm_title:
            by_norm_title.setdefault(norm_title, []).append(pid)

        for dev in _all_devices(p):
            tag_norm = _norm(dev.get("tag"))
            if tag_norm:
                by_tag.setdefault(tag_norm, []).append(pid)

        nodes_by_id[pid] = {
            "id": pid,
            "name": name,
            "obra": obra,
            "parentId": None,
            "children": [],
            "enclosureId": enclosure_id,
            "devicesCount": len(p.get("devices") or []),
            "mainInA": main_in,
            "feederFrom": feeder_from,
            "upstreamTag": upstream_tag,
        }

    def _pick_candidate(candidates: list[str], child_id: str) -> str | None:
        valid = [cid for cid in candidates if cid != child_id]
        if not valid:
            return None
        child_obra = obra_by_id[child_id]
        same_obra = [cid for cid in valid if obra_by_id.get(cid) == child_obra]
        return same_obra[0] if same_obra else valid[0]

    # Resolver parentId por feeder.from (título normalizado) o por upstreamTag (tag de equipo en otro tablero).
    for pid, node in nodes_by_id.items():
        parent_id = None
        norm_from = _norm(node["feederFrom"])
        if norm_from and norm_from in by_norm_title:
            parent_id = _pick_candidate(by_norm_title[norm_from], pid)

        if parent_id is None:
            norm_tag = _norm(node["upstreamTag"])
            if norm_tag and norm_tag in by_tag:
                parent_id = _pick_candidate(by_tag[norm_tag], pid)

        if parent_id is not None:
            node["parentId"] = parent_id
            nodes_by_id[parent_id]["children"].append(pid)

    # Orden determinista de hijos.
    for node in nodes_by_id.values():
        node["children"].sort(key=lambda cid: (_norm(nodes_by_id[cid]["name"]), str(cid)))

    # Verificación de coherencia de calibres: general del hijo vs protección aguas arriba en el padre.
    coherence_warnings: list[dict] = []
    for child_id, child_node in nodes_by_id.items():
        parent_id = child_node["parentId"]
        child_in = child_node["mainInA"]
        if not parent_id or child_in is None:
            continue

        parent_proj = projects.get(parent_id) or {}
        parent_devs = _all_devices(parent_proj)
        upstream_dev = None

        norm_up_tag = _norm(child_node["upstreamTag"])
        if norm_up_tag:
            upstream_dev = next((d for d in parent_devs if _norm(d.get("tag")) == norm_up_tag), None)

        if upstream_dev is None:
            norm_child_name = _norm(child_node["name"])
            if norm_child_name:
                upstream_dev = next((d for d in parent_devs if _norm(d.get("circuit")) == norm_child_name), None)

        if upstream_dev is None:
            continue

        upstream_in = auditoria.rated_current(upstream_dev, rules=rules)
        if upstream_in is not None and child_in > upstream_in:
            parent_name = nodes_by_id[parent_id]["name"]
            up_label = upstream_dev.get("tag") or upstream_dev.get("circuit") or "alimentador"
            coherence_warnings.append({
                "parentId": parent_id,
                "childId": child_id,
                "message": (
                    f"Incoherencia de calibres: el general de {child_node['name']} "
                    f"({_fmt_num(child_in)} A) supera la protección aguas arriba "
                    f"{up_label} en {parent_name} ({_fmt_num(upstream_in)} A)."
                ),
            })

    # Armar listado de nodos, raíces globales y agrupación por obra.
    nodes = sorted(nodes_by_id.values(), key=lambda n: (n["obra"] == DEFAULT_OBRA, _norm(n["obra"]), _norm(n["name"]), str(n["id"])))
    roots = [n["id"] for n in nodes if n["parentId"] is None]

    obras_map: dict[str, list[dict]] = {}
    for n in nodes:
        obras_map.setdefault(n["obra"], []).append(n)

    warnings_by_child = {w["childId"] for w in coherence_warnings}
    obras = []
    for obra_name in sorted(obras_map.keys(), key=lambda o: (o == DEFAULT_OBRA, _norm(o))):
        obra_nodes = obras_map[obra_name]
        obra_ids = [n["id"] for n in obra_nodes]
        obra_id_set = set(obra_ids)
        obra_roots = [n["id"] for n in obra_nodes if n["parentId"] not in obra_id_set]
        warnings_count = sum(1 for n in obra_nodes if n["id"] in warnings_by_child)
        obras.append({
            "name": obra_name,
            "boardIds": obra_ids,
            "roots": obra_roots,
            "boardsCount": len(obra_ids),
            "warningsCount": warnings_count,
        })

    return {
        "obras": obras,
        "nodes": nodes,
        "roots": roots,
        "coherenceWarnings": coherence_warnings,
    }


def _device_key_map(project: dict) -> dict[str, dict]:
    """Indexa los equipos del proyecto por `circuit or tag` sin perder duplicados."""
    mapping: dict[str, dict] = {}
    for idx, dev in enumerate(project.get("devices") or []):
        base = str(dev.get("circuit") or dev.get("tag") or "").strip() or f"equipo-{idx + 1}"
        key = base
        if key in mapping:
            tag = str(dev.get("tag") or "").strip()
            candidate = f"{base} ({tag})" if tag and f"{base} ({tag})" not in mapping else f"{base} #{idx + 1}"
            key = candidate
        mapping[key] = dev
    return mapping


def _norm_field(val) -> str:
    if val is None:
        return ""
    return str(val).strip()


def _bom_map(project: dict, catalog: dict) -> dict[tuple[str, str, str], dict]:
    rows = bom.build_bom(project or {}, catalog or {})
    grouped: dict[tuple[str, str, str], dict] = {}
    for row in rows:
        key = (
            str(row.get("category") or ""),
            str(row.get("code") or ""),
            str(row.get("description") or ""),
        )
        qty = row.get("quantity", 0)
        if key in grouped:
            grouped[key]["quantity"] += qty
        else:
            grouped[key] = {
                "category": key[0],
                "code": key[1],
                "description": key[2],
                "quantity": qty,
                "unit": str(row.get("unit") or "u"),
            }
    return grouped


def diff_projects(old_proj: dict, new_proj: dict, catalog: dict) -> dict:
    """Compara dos versiones de un tablero (envolvente, equipos y BOM) y resume los cambios."""
    old_p = old_proj or {}
    new_p = new_proj or {}
    rules = _import_rules_from(catalog)

    old_enc = str((old_p.get("enclosure") or {}).get("id") or "")
    new_enc = str((new_p.get("enclosure") or {}).get("id") or "")
    enclosure_changed = old_enc != new_enc

    old_devs = _device_key_map(old_p)
    new_devs = _device_key_map(new_p)

    added: list[dict] = []
    removed: list[dict] = []
    modified: list[dict] = []

    for key, dev in new_devs.items():
        if key not in old_devs:
            added.append({
                "key": key,
                "tag": dev.get("tag") or "",
                "circuit": dev.get("circuit") or "",
                "model": dev.get("model") or "",
                "inA": auditoria.rated_current(dev, rules=rules),
            })

    for key, dev in old_devs.items():
        if key not in new_devs:
            removed.append({
                "key": key,
                "tag": dev.get("tag") or "",
                "circuit": dev.get("circuit") or "",
                "model": dev.get("model") or "",
                "inA": auditoria.rated_current(dev, rules=rules),
            })

    for key in new_devs:
        if key not in old_devs:
            continue
        old_d = old_devs[key]
        new_d = new_devs[key]
        changes: list[str] = []
        for field, label in _DEVICE_DIFF_FIELDS:
            old_val = _norm_field(old_d.get(field))
            new_val = _norm_field(new_d.get(field))
            if old_val != new_val:
                changes.append(f"{label}: {old_val or '—'} → {new_val or '—'}")
        if changes:
            modified.append({
                "key": key,
                "tag": new_d.get("tag") or old_d.get("tag") or "",
                "circuit": new_d.get("circuit") or old_d.get("circuit") or "",
                "changes": changes,
            })

    old_bom = _bom_map(old_p, catalog)
    new_bom = _bom_map(new_p, catalog)

    bom_added: list[dict] = []
    bom_removed: list[dict] = []
    bom_changed: list[dict] = []

    for key, item in new_bom.items():
        if key not in old_bom:
            bom_added.append(dict(item))
        else:
            old_qty = old_bom[key]["quantity"]
            new_qty = item["quantity"]
            delta = new_qty - old_qty
            if abs(delta) > 1e-9:
                bom_changed.append({
                    "category": item["category"],
                    "code": item["code"],
                    "description": item["description"],
                    "oldQty": old_qty,
                    "newQty": new_qty,
                    "delta": delta,
                    "unit": item["unit"],
                })

    for key, item in old_bom.items():
        if key not in new_bom:
            bom_removed.append(dict(item))

    has_changes = bool(
        enclosure_changed
        or added
        or removed
        or modified
        or bom_added
        or bom_removed
        or bom_changed
    )

    if not has_changes:
        summary = "Sin cambios respecto a la versión anterior"
    else:
        parts: list[str] = []
        if enclosure_changed:
            parts.append(f"Gabinete {old_enc or 'sin gabinete'} → {new_enc or 'sin gabinete'}")
        if added:
            parts.append(f"+{len(added)} equipo(s)")
        if removed:
            parts.append(f"-{len(removed)} equipo(s)")
        if modified:
            parts.append(f"{len(modified)} equipo(s) modificado(s)")
        bom_changes_count = len(bom_added) + len(bom_removed) + len(bom_changed)
        if bom_changes_count:
            parts.append(f"{bom_changes_count} cambio(s) en BOM")
        summary = "; ".join(parts)

    return {
        "enclosureChanged": enclosure_changed,
        "oldEnclosure": old_enc,
        "newEnclosure": new_enc,
        "added": added,
        "removed": removed,
        "modified": modified,
        "bomAdded": bom_added,
        "bomRemoved": bom_removed,
        "bomChanged": bom_changed,
        "hasChanges": has_changes,
        "summary": summary,
    }


def make_revision_snapshot(project: dict) -> dict:
    """Crea una instantánea compacta del proyecto para comparar revisiones futuras.

    Conserva únicamente los datos técnicos necesarios (envolvente, equipos, señales,
    térmica, elementos en puerta, bornera y accesorios) para mantener liviano el JSON.
    """
    p = project or {}
    enc = p.get("enclosure") or {}
    compact_enc: dict = {"id": enc.get("id")}
    if enc.get("mountingLayout") is not None:
        compact_enc["mountingLayout"] = copy.deepcopy(enc["mountingLayout"])

    return {
        "enclosure": compact_enc,
        "devices": copy.deepcopy(p.get("devices") or []),
        "devicesNotDrawn": copy.deepcopy(p.get("devicesNotDrawn") or []),
        "signals": copy.deepcopy(p.get("signals") or []),
        "thermal": copy.deepcopy(p.get("thermal") or {}),
        "doorElements": copy.deepcopy(p.get("doorElements") or []),
        "terminalBlock": copy.deepcopy(p.get("terminalBlock") or {}),
        "accessories": copy.deepcopy(p.get("accessories") or []),
    }


def append_revision_snapshot(project: dict, revision: str = "", date: str = "") -> dict:
    """Agrega un snapshot compacto a `project['revisionSnapshots']`, conservando los últimos 5."""
    snap = make_revision_snapshot(project)
    if revision:
        snap["revision"] = str(revision)
    if date:
        snap["date"] = str(date)
    snapshots = list(project.get("revisionSnapshots") or [])
    snapshots.append(snap)
    project["revisionSnapshots"] = snapshots[-MAX_REVISION_SNAPSHOTS:]
    return snap
