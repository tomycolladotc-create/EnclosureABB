"""Perfiles de rótulo guardados por el usuario (por cliente, estudio u obra).

Se persisten en la carpeta de formatos del usuario (`rutas.formats_dir() / "perfiles_rotulo.json"`),
respetando `ABB_FORMATS_DIR` en pruebas para mantener el repositorio 100 % genérico.
"""
from datetime import datetime, timezone
import json
import re
from pathlib import Path
import rutas


def profiles_file() -> Path:
    return rutas.formats_dir() / "perfiles_rotulo.json"


def _slug(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower()).strip("-")
    return base[:48] or "perfil"


def _load_raw() -> dict:
    path = profiles_file()
    if not path.exists():
        return {"profiles": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("profiles"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"profiles": {}}


def _write_raw(data: dict) -> None:
    path = profiles_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def list_profiles() -> list[dict]:
    raw = _load_raw()["profiles"]
    items = [dict(v, id=k) for k, v in raw.items() if isinstance(v, dict)]
    return sorted(items, key=lambda item: (item.get("name") or item["id"]).lower())


def save_profile(name: str, values: dict, revs: list | None = None) -> dict:
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("Indicá un nombre para el perfil de rótulo.")
    if not isinstance(values, dict):
        raise ValueError("Los valores del rótulo deben ser un objeto.")
    pid = _slug(clean_name)
    data = _load_raw()
    entry = {
        "id": pid,
        "name": clean_name,
        "values": {str(k): "" if v is None else str(v) for k, v in values.items()},
        "revs": list(revs) if isinstance(revs, list) else [],
        "updatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    data["profiles"][pid] = entry
    _write_raw(data)
    return entry


def delete_profile(profile_id: str) -> bool:
    pid = (profile_id or "").strip()
    if not pid:
        return False
    data = _load_raw()
    if pid not in data["profiles"]:
        return False
    del data["profiles"][pid]
    _write_raw(data)
    return True
