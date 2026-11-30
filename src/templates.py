"""Jinja2 templates singleton (shared across web UI modules)."""

from __future__ import annotations

import sys
from pathlib import Path

from fastapi.templating import Jinja2Templates


def _templates_dir() -> str:
    """Resolve templates directory (frozen-aware for PyInstaller).

    In PyInstaller onedir mode, _MEIPASS is the folder that contains the exe,
    and data files (including templates) are placed in _MEIPASS/_internal/.
    """
    base = getattr(sys, "_MEIPASS", None)
    if getattr(sys, "frozen", False) and base:
        # Onedir: data files live in _internal/ subdirectory.
        internal = Path(base) / "_internal"
        if internal.exists():
            return str(internal / "templates")
        # One-file fallback: data files are in _MEIPASS directly.
        return str(Path(base) / "templates")
    return str(Path(__file__).resolve().parent.parent / "templates")


templates = Jinja2Templates(directory=_templates_dir())
