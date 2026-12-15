"""Frozen-safe path resolution and subprocess command builders for source and PyInstaller .exe modes."""
from __future__ import annotations

import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def get_app_dir() -> Path:
    """Return writable workspace directory (next to DumpTruckAgent.exe when frozen, repo root in source mode)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def get_bundle_dir() -> Path:
    """Return read-only bundled assets directory (_MEIPASS when frozen, repo root in source mode)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if is_frozen() and meipass:
        return Path(meipass)
    return Path(__file__).resolve().parent


def get_ui_dir(base_dir: Path | None = None) -> Path:
    """Prefer external `ui/` beside the executable if present, otherwise fall back to bundled `ui/`."""
    app_ui = (Path(base_dir) if base_dir else get_app_dir()) / "ui"
    if app_ui.exists():
        return app_ui
    return get_bundle_dir() / "ui"


def build_subcommand(module_key: str, args: list[str], base_dir: Path | None = None) -> list[str]:
    """Build subprocess argv that works identically in Python venv mode and PyInstaller frozen .exe mode."""
    if is_frozen():
        return [sys.executable, module_key, *args]
    root = Path(base_dir) if base_dir else get_app_dir()
    py = root / ".venv" / "Scripts" / "python.exe"
    exe = str(py) if py.exists() else sys.executable
    script_map = {
        "agent": "dumptruck_agent.py",
        "jobs": "dumptruck_jobs.py",
        "proxy": "dumptruck_proxy.py",
        "ui": "dumptruck_ui.py",
    }
    script = script_map[module_key]
    return [exe, str(root / script), *args]
