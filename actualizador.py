"""Comprobador de actualizaciones contra GitHub Releases (P4.13).

Consulta la última release publicada del repositorio sin bloquear ni lanzar excepciones
cuando el equipo está sin conexión o GitHub no responde dentro del tiempo límite.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from pathlib import Path

CURRENT_VERSION = "1.1.1"
DEFAULT_REPO = "tomycolladotc-create/EnclosureABB"


def _read_build_version() -> str | None:
    """Lee la versión por defecto de packaging/build_exe.py si está disponible."""
    build_script = Path(__file__).resolve().parent / "packaging" / "build_exe.py"
    if not build_script.is_file():
        return None
    try:
        text = build_script.read_text(encoding="utf-8")
    except OSError:
        return None
    m = re.search(r'--version["\']\s*,\s*default\s*=\s*["\']([^"\']+)["\']', text)
    return m.group(1).strip() if m else None


def parse_semver(tag: str) -> tuple[int, ...]:
    """Convierte un tag semver (ej. 'v1.0.4' o '1.2.3-rc1') en una tupla de enteros."""
    cleaned = str(tag or "").strip()
    cleaned = re.sub(r"^[vV]+", "", cleaned)
    cleaned = re.split(r"[-+]", cleaned, maxsplit=1)[0]
    m = re.search(r"(\d+(?:\.\d+)*)", cleaned)
    if not m:
        return (0, 0, 0)
    return tuple(int(part) for part in m.group(1).split("."))


def _compare_semver(a: tuple[int, ...], b: tuple[int, ...]) -> int:
    length = max(len(a), len(b))
    pa = a + (0,) * (length - len(a))
    pb = b + (0,) * (length - len(b))
    return (pa > pb) - (pa < pb)


def check_latest_release(
    repo: str = DEFAULT_REPO,
    current: str = CURRENT_VERSION,
    timeout: float = 3.0,
) -> dict:
    """Consulta GitHub Releases y devuelve el estado de actualización sin lanzar excepciones."""
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "EnclosureABB",
            "Accept": "application/vnd.github+json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("Respuesta inesperada de GitHub Releases.")
        tag = str(data.get("tag_name") or "").strip()
        latest_version = re.sub(r"^[vV]+", "", tag) or tag
        update_available = bool(latest_version) and _compare_semver(
            parse_semver(latest_version), parse_semver(current)
        ) > 0
        return {
            "checked": True,
            "currentVersion": current,
            "latestVersion": latest_version,
            "updateAvailable": update_available,
            "releaseUrl": str(data.get("html_url") or ""),
            "publishedAt": str(data.get("published_at") or ""),
            "notes": str(data.get("body") or "").strip(),
        }
    except Exception as exc:
        return {
            "checked": False,
            "currentVersion": current,
            "updateAvailable": False,
            "error": str(exc),
        }
