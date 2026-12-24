"""Automatic cookie capture via browser login.

Opens HoYoLAB login page in a visible browser window. The user logs in
manually once; the app watches the browser context, captures auth cookies
(ltuid/ltoken, incl. _v2 variants) and stores them encrypted.
Local-only: browser opens on the user's own PC.
"""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

LOGIN_URL = "https://www.hoyolab.com/"
# Skip junk/consent cookies, keep everything else (auth needs full set:
# ltuid_v2, ltoken_v2, cookie_token_v2, account_id_v2, account_mid_v2, ...)
SKIP_PREFIXES = ("_ga", "_gid", "_gat", "_hj", "intercom-", "cf_", "__cf")
SKIP_EXACT: frozenset[str] = frozenset({"mi18nLang", "DEVICEFP", "_MHYUUID", "Hm_lvt_", "Hm_lpvt_"})
POLL_SECONDS = 2.0

# Domains whose cookies carry the HoYoLAB/HoYoverse login session. When the
# user forces a fresh re-login, these are cleared first so the browser shows
# a real login form instead of silently "restoring" a server-side-dead
# session (which is what makes re-login useless and keeps -1071 coming back).
HOYO_SESSION_DOMAINS = (".hoyolab.com", ".hoyo-tech.com", ".hoyoverse.com", ".genshin.com")


def profile_dir(account_slug: str = "default") -> str:
    """Persistent browser profile dir, isolated per account.

    Each account gets its own Chromium profile so that logging in as
    account B in the shared profile cannot overwrite account A's session.

    Args:
        account_slug: Account name (sanitised). Defaults to "default"
            for legacy single-account setups or CLI calls without a
            specific account context.

    Returns:
        Path string to the per-account profile directory.
    """
    from src.paths import (
        app_data_dir,
    )

    slug = account_slug.strip().lower().replace(" ", "-")
    d = app_data_dir() / "browser-profile" / slug
    d.mkdir(parents=True, exist_ok=True)
    return str(d)


def browsers_dir() -> Path:
    """Directory Playwright downloads browsers to.

    Frozen exe: persistent app-data dir (the bundle temp dir is wiped on exit,
    so the default driver-relative lookup fails). Source: respect
    PLAYWRIGHT_BROWSERS_PATH or Playwright's own default on Windows, which is
    %LOCALAPPDATA%\\ms-playwright (not %USERPROFILE%\\.cache\\ms-playwright).
    """
    env = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if env:
        return Path(env)
    if getattr(sys, "frozen", False):
        from src.paths import (
            app_data_dir,
        )

        d = app_data_dir() / "ms-playwright"
        d.mkdir(parents=True, exist_ok=True)
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(d)
        return d
    # Playwright's actual default on Windows is %LOCALAPPDATA%\ms-playwright.
    localappdata = os.environ.get("LOCALAPPDATA")
    if localappdata:
        return Path(localappdata) / "ms-playwright"
    return Path.home() / ".cache" / "ms-playwright"


def chromium_executable() -> Path | None:
    """Find a downloaded full Chromium executable, if any.

    Playwright stores Chromium as <dir>/chrome-win/chrome.exe (older) or
    <dir>/chrome-win64/chrome.exe (newer). Search both layouts and pick
    the highest-numbered revision.
    """

    def _rev(p: Path) -> int:
        try:
            return int(p.parent.parent.name.split("-")[-1])
        except (ValueError, IndexError):
            return 0

    candidates = sorted(
        (
            p
            for pattern in (
                "chromium-*/chrome-win/chrome.exe",
                "chromium-*/chrome-win64/chrome.exe",
            )
            for p in browsers_dir().glob(pattern)
            if p.is_file()
        ),
        key=_rev,
        reverse=True,
    )
    return candidates[0] if candidates else None


def ensure_chromium() -> None:
    """Download Chromium via the bundled Playwright driver if missing.

    Raises:
        RuntimeError: If Playwright is unavailable or the download fails.
    """
    if chromium_executable():
        return
    try:
        from playwright._impl._driver import (
            compute_driver_executable,
            get_driver_env,
        )

    except ImportError as e:
        # Surface the real reason: a missing bundled _driver module (PyInstaller
        # build that omitted playwright._impl), a missing node.exe, etc. The
        # old generic message hid all of that behind "not installed".
        raise RuntimeError(f"Playwright driver unavailable in this build: {e}") from e
    target = browsers_dir()
    logger.info("Chromium not found, downloading to %s (~170MB, one-time)", target)
    env = dict(get_driver_env())
    env["PLAYWRIGHT_BROWSERS_PATH"] = str(target)
    try:
        driver_executable, driver_cli = compute_driver_executable()
        proc = subprocess.run(
            [driver_executable, driver_cli, "install", "chromium"],
            env=env,
            capture_output=True,
            text=True,
            timeout=900,
            check=False,
        )
    except Exception as e:
        raise RuntimeError(f"Chromium download failed to start: {e}") from e
    if proc.returncode != 0 or not chromium_executable():
        tail = (proc.stderr or proc.stdout or "")[-500:]
        raise RuntimeError(f"Chromium download failed: {tail}") from None
    logger.info("Chromium downloaded")


def _cookie_skip_filters() -> tuple[tuple[str, ...], frozenset[str]]:
    """Read cookie skip-filters from config, falling back to the defaults.

    HoYoLAB adds tracking cookies over time; the skip lists live in
    config.toml ([cookies] skip_cookie_prefixes / skip_cookies) so new
    noise can be filtered without a code update.
    """
    try:
        from src.config import (
            ConfigManager,
        )

        raw = ConfigManager().get_all()
    except Exception:
        return SKIP_PREFIXES, SKIP_EXACT
    cookie_conf = raw.get("cookies") or {}
    prefixes = cookie_conf.get("skip_cookie_prefixes")
    exact = cookie_conf.get("skip_cookies")
    exact_frozen: frozenset[str] = frozenset(exact) if exact else frozenset(SKIP_EXACT)
    return (
        tuple(prefixes) if prefixes else SKIP_PREFIXES,
        exact_frozen,
    )


def _normalize(cookies: Any) -> dict[str, str]:
    """Pick auth cookies from Playwright cookie list.

    Keeps the full auth set plus normalized ltuid/ltoken aliases
    so the redeemer works regardless of _v2 suffix.
    """
    skip_prefixes, skip_exact = _cookie_skip_filters()
    out: dict[str, str] = {}
    for c in cookies:
        name = c.get("name", "")
        value = c.get("value", "")
        if not name or not value:
            continue
        if name in skip_exact or name.startswith(skip_prefixes):
            continue
        out[name] = value
    if "ltuid" not in out and "ltuid_v2" in out:
        out["ltuid"] = out["ltuid_v2"]
    if "ltoken" not in out and "ltoken_v2" in out:
        out["ltoken"] = out["ltoken_v2"]
    return out


async def capture_cookies(
    timeout_seconds: int = 300,
    headless: bool = False,
    prefer_saved_session: bool = False,
    account_slug: str = "default",
    force_login: bool = False,
) -> dict[str, str]:
    """Open login page and wait until auth cookies appear.

    Args:
        timeout_seconds: Max time to wait for user login.
        headless: Run the browser without a visible window.
        prefer_saved_session: When headless is set, skip opening the login
            page if the persistent profile already holds valid auth cookies.
            This is the fast path for automatic cookie refresh.
        account_slug: Account name — each account gets its own browser
            profile directory so sessions don't collide.
        force_login: When True, always open the login page even if the
            profile already has cookies. Set this for manual re-login from
            the Web UI so the user can refresh a dead session.

    Returns:
        Dict with at least ltuid + ltoken.

    Raises:
        TimeoutError: If user did not log in within timeout.
        RuntimeError: If Playwright is unavailable.
    """
    try:
        from playwright.async_api import (
            async_playwright,
        )

    except ImportError as e:
        # Distinguish "the Python module isn't bundled at all" (PyInstaller
        # build bug) from "it's bundled but the driver is missing".
        raise RuntimeError(
            f"Cannot import playwright.async_api in this build: {e}. "
            "Rebuild the exe with playwright._impl submodules included."
        ) from e

    deadline = time.time() + timeout_seconds
    # Blocking download (~170MB first run) must not stall the event loop
    await asyncio.to_thread(ensure_chromium)
    async with async_playwright() as p:
        # Persistent profile: login survives restarts, user logs in once.
        # If the bundled Chromium is missing or corrupted (partial download,
        # disk error), fall back to the system Chrome so re-login still works.
        launch_kwargs: dict[str, Any] = {
            "headless": headless,
            "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "locale": "en-US",
        }
        exe = chromium_executable()
        if exe is None or exe.stat().st_size < 50_000_000:
            logger.warning(
                "Bundled Chromium missing or too small (%s); using system Chrome",
                exe,
            )
            sys_chrome = (
                Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
                / "Google"
                / "Chrome"
                / "Application"
                / "chrome.exe"
            )
            if sys_chrome.is_file():
                launch_kwargs["executable_path"] = str(sys_chrome)
            else:
                logger.warning("System Chrome not found; letting Playwright pick whatever it can")
        context = await p.chromium.launch_persistent_context(
            profile_dir(account_slug),
            **launch_kwargs,
        )
        try:
            if force_login:
                # The saved profile holds ltuid/ltoken that HoYoLAB has
                # already invalidated server-side (that's why we're
                # re-logging in). If we let them sit, the login page
                # auto-restores the dead session and the captured cookies
                # are the same stale ones. Wipe the HoYo session domains
                # so the browser shows a genuine password form.
                for domain in HOYO_SESSION_DOMAINS:
                    try:
                        await context.clear_cookies(domain=domain)
                    except Exception:
                        logger.debug("clear_cookies(%s) failed; continuing", domain, exc_info=True)
                logger.info("Cleared HoYoLAB session cookies for a forced re-login")
            # Already logged in from previous run? Skip the login page
            # unless force_login is set (manual re-login from the Web UI).
            found = _normalize(await context.cookies())
            if not force_login and found.get("ltuid") and found.get("ltoken"):
                logger.info("Already logged in via saved profile (headless=%s)", headless)
                return found
            if headless and prefer_saved_session:
                # Refresh-only path: if the saved profile has no valid
                # session there is nothing we can do headless — the user
                # must log in through the visible Auto-login flow.
                logger.info("Saved profile session missing/expired; headless refresh not possible")
                return {}
            page = await context.new_page()
            await page.goto(LOGIN_URL, wait_until="domcontentloaded")
            logger.info("Browser opened, waiting for HoYoLAB login (timeout %ds)", timeout_seconds)
            while time.time() < deadline:
                found = _normalize(await context.cookies())
                if found.get("ltuid") and found.get("ltoken"):
                    logger.info("Auth cookies captured (%d keys)", len(found))
                    return found
                await asyncio.sleep(POLL_SECONDS)
            raise TimeoutError(f"No login within {timeout_seconds}s")
        finally:
            await context.close()


def capture_cookies_sync(
    timeout_seconds: int = 300,
    account_slug: str = "default",
) -> dict[str, str]:
    """Sync wrapper for capture_cookies."""
    return asyncio.run(capture_cookies(timeout_seconds=timeout_seconds, account_slug=account_slug))
