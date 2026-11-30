r"""Writable app data directory resolution for source and frozen (PyInstaller) modes.

Frozen exe: %LOCALAPPDATA%\HoYo Code Monitor — data always lives in the
user's LOCALAPPDATA, never in the install directory. The install dir
may be read-only (e.g. Program Files, or %LOCALAPPDATA%\Programs\...)
and is not the right place for user data regardless of where the user
chose to install.

Source mode: current working directory (repo root) — unchanged for dev/tests.
Override with HCM_DATA_DIR env var.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_DIR_NAME = "HoYo Code Monitor"


def app_data_dir() -> Path:
    """Return the writable base directory for db/config/logs/key/lock.

    Returns:
        Writable directory path (created on demand).
    """
    env = os.environ.get("HCM_DATA_DIR")
    if env:
        d = Path(env)
    elif getattr(sys, "frozen", False):
        # Frozen: ALWAYS use %LOCALAPPDATA% for user data.
        # The fallback (when LOCALAPPDATA is somehow missing — extremely
        # unlikely on Windows) uses the user's home directory, NOT the
        # install directory, so we never write to a read-only location.
        local = os.environ.get("LOCALAPPDATA")
        if local:
            d = Path(local) / APP_DIR_NAME
        else:
            home = Path.home()
            d = home / APP_DIR_NAME
    else:
        d = Path.cwd()
    d.mkdir(parents=True, exist_ok=True)
    return d


def default_db_path() -> str:
    """Default SQLite database path inside the app data dir."""
    return str(app_data_dir() / "monitor.db")


def default_config_path() -> str:
    """Default config.toml path inside the app data dir."""
    return str(app_data_dir() / "config.toml")


def default_log_path() -> str:
    """Default log file path inside the app data dir."""
    return str(app_data_dir() / "logs" / "app.log")
