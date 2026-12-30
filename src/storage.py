"""SQLite storage wrapper for Genshin code monitor.

Provides CRUD operations for codes, sources, accounts, sessions, and config.
Uses versioned migrations for schema management.
"""

import contextlib
import json
import logging
import os
import sqlite3
import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet

from src.checkin import STATUS_FAILED, CheckinResult
from src.constants import GAMES
from src.exceptions import ConfigError
from src.migrations import CURRENT_VERSION, run_migrations
from src.paths import default_db_path

logger = logging.getLogger(__name__)

# Module-level lock protecting the Fernet key initialization sequence so
# two Storage instances racing at startup cannot both generate new keys.
_FERNET_KEY_LOCK = threading.Lock()


class Storage:
    """SQLite storage for codes, sources, accounts, sessions, and configuration.

    Attributes:
        db_path: Path to the SQLite database file.
    """

    def __init__(self, db_path: str | None = None) -> None:
        """Initialize storage with database path.

        Args:
            db_path: Path to SQLite database file. Defaults to the app data dir
                (repo `data/` in source mode, %LOCALAPPDATA% when frozen).
        """
        self.db_path = Path(db_path) if db_path else Path(default_db_path())
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._fernet = self._get_or_create_fernet()
        run_migrations(str(self.db_path), CURRENT_VERSION)

    def _get_or_create_fernet(self) -> Fernet:
        """Get or create Fernet instance for cookie encryption.

        Tries in order:
        1. Environment variable GENSHIN_ENCRYPTION_KEY
        2. Keyring (system credential store)
        3. File data/.key (600 perms)
        4. Generate and persist to file + keyring

        Returns:
            Fernet instance for encryption/decryption.
        Raises:
            ConfigError: If GENSHIN_ENCRYPTION_KEY is set but invalid.
        """
        # 1. Env — if the user explicitly set a key, it must be valid.
        # Falling through to a freshly-generated key would silently make all
        # previously-encrypted cookies permanently undecryptable.
        key_env = os.environ.get("GENSHIN_ENCRYPTION_KEY")
        if key_env:
            try:
                return Fernet(key_env.encode() if isinstance(key_env, str) else key_env)
            except Exception as e:
                raise ConfigError(
                    f"GENSHIN_ENCRYPTION_KEY is set but invalid: {e}. "
                    "Fix or unset the variable; do not leave a malformed value."
                ) from e

        # Try keyring (optional dependency, kept lazy so missing it never blocks storage)
        try:
            import keyring

            key = keyring.get_password("genshin-code-monitor", "encryption-key")
            if key:
                return Fernet(key.encode())
        except Exception:
            pass

        # 3. File fallback data/.key
        try:
            key_path = self.db_path.parent / ".key"
            alt_path = Path("data") / ".key"
            for p in (key_path, alt_path):
                if p.exists():
                    return Fernet(p.read_text(encoding="utf-8").strip().encode())
        except Exception:
            pass

        # 4. Generate new key and persist — serialize so concurrent Storage()
        #    instances cannot race and each generate a different key (which
        #    would silently invalidate all previously-encrypted cookies).
        with _FERNET_KEY_LOCK:
            # Re-check inside the lock: another thread may have persisted
            # a key while we were waiting.
            key_path = self.db_path.parent / ".key"
            alt_path = Path("data") / ".key"
            for p in (key_path, alt_path):
                if p.exists():
                    return Fernet(p.read_text(encoding="utf-8").strip().encode())
            key = Fernet.generate_key().decode()
            try:
                import keyring

                keyring.set_password("genshin-code-monitor", "encryption-key", key)
                logger.info("Generated new encryption key and stored in keyring")
            except Exception:
                pass
            try:
                key_path = self.db_path.parent / ".key"
                key_path.parent.mkdir(parents=True, exist_ok=True)
                key_path.write_text(key, encoding="utf-8")
                with contextlib.suppress(OSError):
                    key_path.chmod(0o600)
                logger.info("Stored encryption key at %s", key_path)
            except Exception as e:
                logger.warning("Could not persist encryption key: %s; using ephemeral key", e)
            return Fernet(key.encode())

    @contextlib.contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        """Context manager for database connections.

        Yields:
            sqlite3.Connection: Database connection with row factory set.

        Uses DEFERRED transaction, timeout 30s, and proper commit/rollback.
        """
        conn = sqlite3.connect(
            str(self.db_path), timeout=30.0, check_same_thread=False, isolation_level=None
        )
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA wal_autocheckpoint=1000;")
            conn.execute("PRAGMA busy_timeout=30000;")
            conn.execute("PRAGMA foreign_keys=ON;")
        except Exception:
            pass
        try:
            conn.execute("BEGIN")
            yield conn
            conn.commit()
        except Exception:
            with contextlib.suppress(Exception):
                conn.rollback()
            raise
        finally:
            with contextlib.suppress(Exception):
                conn.close()

    # --- Codes CRUD ---

    def add_code(
        self,
        code: str,
        source: str,
        attempted_at: datetime | None = None,
        published_at: datetime | str | None = None,
        expires_at: datetime | str | None = None,
        game: str = "genshin",
    ) -> int:
        """Add a new code to the database.

        Args:
            code: The promotional code string.
            source: Name of the source where code was found.
            attempted_at: Timestamp when code was attempted. Defaults to now.

        Returns:
            The ID of the inserted or existing code row. The ID is the same for
            the winner and a racing loser; a loser just links its source.

        Raises:
            sqlite3.IntegrityError: If code already exists from the same source.
        """
        if attempted_at is None:
            # Store tz-aware UTC so codes_per_day's date('now') UTC cutoff and
            # the local-clock writes don't drift against each other.
            attempted_at = datetime.now(UTC)

        def _ts(v: datetime | str | None) -> str | None:
            if v is None:
                return None
            return v.isoformat() if isinstance(v, datetime) else str(v)

        with self._connection() as conn:
            # Check if code already exists for this game ((code, game) identity)
            existing = conn.execute(
                "SELECT id FROM codes WHERE code = ? AND game = ?", (code, game)
            ).fetchone()

            if existing:
                code_id = int(existing[0])
                # Skip re-adding a code already proven dead by the API
                # (expired / invalid, and never redeemed). The last failed
                # attempt's retcode is recorded in redemption_log. This stops
                # scans from re-adding and re-testing the same dead code.
                log = conn.execute(
                    "SELECT error_message FROM redemption_log WHERE code = ? "
                    "ORDER BY id DESC LIMIT 1",
                    (code,),
                ).fetchone()
                err = (log[0] or "") if log else ""
                row = conn.execute("SELECT redeemed FROM codes WHERE id = ?", (code_id,)).fetchone()
                redeemed = bool(row[0]) if row else False
                if not redeemed and ("retcode -2001" in err or "retcode -2003" in err):
                    raise sqlite3.IntegrityError(
                        f"Code '{code}' is dead (expired/invalid); skipped"
                    )
                # Check if this source is already associated
                existing_source = conn.execute(
                    "SELECT 1 FROM code_sources WHERE code_id = ? AND source = ?",
                    (code_id, source),
                ).fetchone()
                if existing_source:
                    raise sqlite3.IntegrityError(
                        f"Code '{code}' already exists from source '{source}'"
                    )
                # Add new source association
                conn.execute(
                    "INSERT OR IGNORE INTO code_sources (code_id, source) VALUES (?, ?)",
                    (code_id, source),
                )
                return code_id

            # Insert new code; a concurrent source may have created the same
            # (code, game) row between the check above and this insert (WAL
            # read-then-write race), so fall back to linking our source on the
            # row that now exists.
            try:
                cursor = conn.execute(
                    """
                    INSERT INTO codes (code, attempted_at, published_at, expires_at, game)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (code, attempted_at.isoformat(), _ts(published_at), _ts(expires_at), game),
                )
            except sqlite3.IntegrityError:
                existing = conn.execute(
                    "SELECT id FROM codes WHERE code = ? AND game = ?", (code, game)
                ).fetchone()
                if existing is None:
                    raise
                code_id = int(existing[0])
                conn.execute(
                    "INSERT OR IGNORE INTO code_sources (code_id, source) VALUES (?, ?)",
                    (code_id, source),
                )
                return code_id

            code_id = cursor.lastrowid or 0

            # Insert into code_sources junction table
            conn.execute(
                "INSERT INTO code_sources (code_id, source) VALUES (?, ?)",
                (code_id, source),
            )
            return code_id

    def set_code_dates(
        self,
        code: str,
        published_at: datetime | str | None = None,
        expires_at: datetime | str | None = None,
    ) -> bool:
        """Set known publish/expiry dates for a code (when source provides them)."""

        def _ts(v: datetime | str | None) -> str | None:
            if v is None:
                return None
            return v.isoformat() if isinstance(v, datetime) else str(v)

        with self._connection() as conn:
            cursor = conn.execute(
                "UPDATE codes SET published_at = ?, expires_at = ? WHERE code = ?",
                (_ts(published_at), _ts(expires_at), code),
            )
            return cursor.rowcount > 0

    @staticmethod
    def display_status(code_row: dict[str, Any]) -> str:
        """Human status for UI: done / expired / invalid / failed / pending.

        NOTE: `expires_at` is stored on the codes table but NOT consulted here —
        expiry is detected solely from the redeemer's `retcode` in `last_error`.
        A future source-date-parsing feature should fill published_at/expires_at
        and extend this method to use them.
        """
        if code_row.get("redeemed"):
            return "done"
        err = str(code_row.get("last_error") or "")
        if "retcode -2001" in err:
            return "expired"
        if "retcode -2003" in err:
            return "invalid"
        if code_row.get("last_status") == "failed":
            return "failed"
        return "pending"

    def get_code(self, code: str, game: str | None = None) -> dict[str, Any] | None:
        """Retrieve a code by its code string (optionally scoped to a game).

        Args:
            code: The promotional code to look up.
            game: Game id to scope lookup; None = first match any game.

        Returns:
            Dictionary with code data including sources list, or None if not found.
        """
        with self._connection() as conn:
            if game:
                row = conn.execute(
                    "SELECT * FROM codes WHERE code = ? AND game = ?", (code, game)
                ).fetchone()
            else:
                row = conn.execute("SELECT * FROM codes WHERE code = ?", (code,)).fetchone()
            if not row:
                return None
            data = dict(row)
            src_rows = conn.execute(
                "SELECT source FROM code_sources WHERE code_id = ?", (data["id"],)
            ).fetchall()
            data["sources"] = [r[0] for r in src_rows]
            log = conn.execute(
                "SELECT status, error_message FROM redemption_log WHERE code = ? ORDER BY id DESC LIMIT 1",
                (code,),
            ).fetchone()
            if log:
                data["last_status"] = log[0]
                data["last_error"] = log[1] or ""
            else:
                data["last_status"] = None
                data["last_error"] = ""
            data["display_status"] = self.display_status(data)
            return data

    def update_code_redemption(
        self,
        code: str,
        redeemed: bool,
        reward: str | None = None,
        redeemed_at: datetime | None = None,
        game: str | None = None,
    ) -> bool:
        """Update redemption status for a code (optionally scoped to a game).

        Args:
            code: The promotional code to update.
            redeemed: Whether the code was successfully redeemed.
            reward: Description of the reward received.
            redeemed_at: Timestamp of redemption. Defaults to now if redeemed.
            game: Game id to scope update; None = all rows with this code.

        Returns:
            True if row was updated, False if code not found.
        """
        if redeemed_at is None and redeemed:
            redeemed_at = datetime.now(UTC)

        with self._connection() as conn:
            if game:
                cursor = conn.execute(
                    """
                    UPDATE codes
                    SET redeemed = ?, reward = ?, redeemed_at = ?
                    WHERE code = ? AND game = ?
                    """,
                    (
                        int(redeemed),
                        reward,
                        redeemed_at.isoformat() if redeemed_at else None,
                        code,
                        game,
                    ),
                )
            else:
                cursor = conn.execute(
                    """
                    UPDATE codes
                    SET redeemed = ?, reward = ?, redeemed_at = ?
                    WHERE code = ?
                    """,
                    (int(redeemed), reward, redeemed_at.isoformat() if redeemed_at else None, code),
                )
            return cursor.rowcount > 0

    def list_codes(
        self,
        limit: int = 100,
        offset: int = 0,
        only_unredeemed: bool = False,
        source: str | None = None,
        search: str | None = None,
        status: str | None = None,
        game: str | None = None,
        order_by_redeemed: bool = False,
    ) -> list[dict[str, Any]]:
        """List codes with pagination and filters.

        Args:
            limit: Maximum number of codes to return.
            offset: Number of codes to skip.
            only_unredeemed: If True, only return codes not yet redeemed.
            source: Filter by source name (exact match).
            search: Case-insensitive substring filter on code/reward.
            status: One of done/expired/invalid/failed/pending (computed).

        Returns:
            List of code dictionaries with sources.
        """
        query = "SELECT * FROM codes"
        conds: list[str] = []
        params: list[Any] = []

        if only_unredeemed:
            conds.append("redeemed = 0")
        if game:
            conds.append("game = ?")
            params.append(game)
        if source:
            conds.append("id IN (SELECT code_id FROM code_sources WHERE source = ?)")
            params.append(source)
        if search:
            conds.append("(code LIKE ? ESCAPE '\\' OR reward LIKE ? ESCAPE '\\')")
            like = f"%{search.replace('%', '').replace('_', '')}%"
            params.extend([like, like])

        if conds:
            query += " WHERE " + " AND ".join(conds)

        # Fetch extra for status filtering in Python (local-scale DBs).
        # NOTE: status filtering requires joining with redemption_log to compute
        # display_status, which is done in Python after _attach_sources_and_status.
        # For large databases (>10k codes), this should be pushed into SQL via a
        # computed column or a view. Current limit of 5000 is acceptable for
        # typical local usage.
        fetch_limit = limit + offset
        need_status_filter = status and status != "all"
        if need_status_filter:
            fetch_limit = min(5000, max(fetch_limit, limit + offset))

        order_clause = "redeemed_at DESC" if order_by_redeemed else "attempted_at DESC"
        query += f" ORDER BY {order_clause} LIMIT ? OFFSET ?"
        if need_status_filter:
            rows_query = query.replace("LIMIT ? OFFSET ?", "LIMIT ?")
            with self._connection() as conn:
                rows = conn.execute(rows_query, [*params, fetch_limit]).fetchall()
                if not rows:
                    return []
                result = self._attach_sources_and_status(conn, rows)
            filtered = [d for d in result if d.get("display_status") == status]
            return filtered[offset : offset + limit]

        params.extend([limit, offset])

        with self._connection() as conn:
            rows = conn.execute(query, params).fetchall()
            if not rows:
                return []
            return self._attach_sources_and_status(conn, rows)

    def _attach_sources_and_status(
        self, conn: sqlite3.Connection, rows: list[sqlite3.Row]
    ) -> list[dict[str, Any]]:
        """Attach sources + last log status to code rows (batch, no N+1)."""
        result: list[dict[str, Any]] = [dict(r) for r in rows]
        ids = [r["id"] for r in result]
        placeholders = ",".join("?" for _ in ids)
        src_rows = conn.execute(
            f"SELECT code_id, source FROM code_sources WHERE code_id IN ({placeholders})",
            ids,
        ).fetchall()
        mapping: dict[int, list[str]] = {i: [] for i in ids}
        for cid, src in src_rows:
            mapping[cid].append(src)
        codes = [r["code"] for r in result]
        cph = ",".join("?" for _ in codes)
        log_rows = conn.execute(
            f"""SELECT code, status, error_message FROM redemption_log
            WHERE id IN (SELECT MAX(id) FROM redemption_log GROUP BY code)
            AND code IN ({cph})""",
            codes,
        ).fetchall()
        last = {r[0]: (r[1], r[2] or "") for r in log_rows}
        for d in result:
            d["sources"] = mapping.get(d["id"], [])
            st, err = last.get(d["code"], (None, ""))
            d["last_status"] = st
            d["last_error"] = err
            d["display_status"] = self.display_status(d)
        return result

    def count_codes(
        self,
        only_unredeemed: bool = False,
        source: str | None = None,
        search: str | None = None,
        status: str | None = None,
        game: str | None = None,
    ) -> int:
        """Count codes matching filters (for pagination)."""
        query = "SELECT id, code, redeemed FROM codes"
        conds: list[str] = []
        params: list[Any] = []
        if only_unredeemed:
            conds.append("redeemed = 0")
        if game:
            conds.append("game = ?")
            params.append(game)
        if source:
            conds.append("id IN (SELECT code_id FROM code_sources WHERE source = ?)")
            params.append(source)
        if search:
            conds.append("(code LIKE ? ESCAPE '\\' OR reward LIKE ? ESCAPE '\\')")
            like = f"%{search.replace('%', '').replace('_', '')}%"
            params.extend([like, like])
        if conds:
            query += " WHERE " + " AND ".join(conds)
        with self._connection() as conn:
            rows = conn.execute(query, params).fetchall()
            if not status or status == "all":
                return len(rows)
            full = self._attach_sources_and_status(conn, rows)
            return sum(1 for d in full if d.get("display_status") == status)

    def delete_code(self, code: str) -> bool:
        """Delete a code and its source associations (logs are kept)."""
        with self._connection() as conn:
            row = conn.execute("SELECT id FROM codes WHERE code = ?", (code,)).fetchone()
            if not row:
                return False
            conn.execute("DELETE FROM code_sources WHERE code_id = ?", (row[0],))
            conn.execute("DELETE FROM codes WHERE id = ?", (row[0],))
            return True

    def delete_codes_by_id(self, ids: list[int]) -> int:
        """Delete codes and their source associations in one transaction.

        Returns the number of code rows actually deleted. Logs are kept.
        """
        if not ids:
            return 0
        ph = ",".join("?" for _ in ids)
        with self._connection() as conn:
            conn.execute(f"DELETE FROM code_sources WHERE code_id IN ({ph})", ids)
            cur = conn.execute(f"DELETE FROM codes WHERE id IN ({ph})", ids)
            return cur.rowcount or 0

    def cleanup_dead_codes(self) -> int:
        """Delete unredeemed codes proven dead by API (expired/invalid)."""
        doomed_ids = [
            c["id"]
            for c in self.list_codes(limit=5000)
            if not c.get("redeemed") and c.get("display_status") in ("expired", "invalid")
        ]
        return self.delete_codes_by_id(doomed_ids)

    def codes_per_day(self, days: int = 14) -> list[dict[str, Any]]:
        """Codes found per day for the last N days (for sparkline)."""
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT substr(attempted_at, 1, 10) AS day, COUNT(*) AS n
                FROM codes
                WHERE attempted_at >= date('now', ?)
                GROUP BY day ORDER BY day
                """,
                (f"-{int(days)} days",),
            ).fetchall()
            return [{"day": r[0], "count": r[1]} for r in rows]

    def get_stats(self, game: str | None = None) -> dict[str, Any]:
        """Get redemption statistics.

        Returns:
            Dictionary with total_codes, successful, failed, and by_source counts.
        """
        filt = " WHERE game = ?" if game else ""
        params: list[Any] = [game] if game else []
        with self._connection() as conn:
            total = conn.execute(f"SELECT COUNT(*) FROM codes{filt}", params).fetchone()[0]
            successful = conn.execute(
                f"SELECT COUNT(*) FROM codes{filt}{' AND' if filt else ' WHERE'} redeemed = 1",
                params,
            ).fetchone()[0]
            failed = conn.execute(
                f"SELECT COUNT(*) FROM codes{filt}{' AND' if filt else ' WHERE'} redeemed = 0",
                params,
            ).fetchone()[0]
            by_source_rows = conn.execute(
                "SELECT cs.source, COUNT(*) FROM codes c JOIN code_sources cs ON c.id = cs.code_id"
                + (" WHERE c.game = ?" if game else "")
                + " GROUP BY cs.source",
                params,
            ).fetchall()
            by_source = {row[0]: row[1] for row in by_source_rows}
            return {
                "total_codes": total,
                "successful": successful,
                "failed": failed,
                "by_source": by_source,
            }

    def get_all_stats_single_query(self) -> dict[str, dict[str, Any]]:
        """Get redemption stats for all games in one query (replaces 5 get_stats calls).

        Returns:
            Dictionary keyed by game id with stats matching ``get_stats()``
            (minus ``by_source`` which requires a join per game).
        """
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT game, COUNT(*), SUM(redeemed) FROM codes GROUP BY game"
            ).fetchall()
        result: dict[str, dict[str, Any]] = {}
        for gid in GAMES:
            row = next((r for r in rows if r[0] == gid), None)
            if row:
                result[gid] = {
                    "total_codes": row[1],
                    "successful": row[2] or 0,
                    "failed": (row[1] or 0) - (row[2] or 0),
                    "by_source": {},
                }
            else:
                result[gid] = {
                    "total_codes": 0,
                    "successful": 0,
                    "failed": 0,
                    "by_source": {},
                }
        return result

    # --- Sources CRUD ---

    def add_source(
        self,
        name: str,
        url: str,
        selector_type: str,
        selector: str,
        enabled: bool = True,
        headers: dict[str, str] | None = None,
        timeout_seconds: int = 30,
        rate_limit_seconds: float = 1.0,
        requires_browser: bool = False,
        browser_wait_selector: str | None = None,
        browser_wait_seconds: int = 5,
        max_retries: int = 3,
        retry_base_delay: float = 1.0,
        game: str = "genshin",
    ) -> int:
        """Add a new source to the database."""
        headers_json = json.dumps(headers or {})
        with self._connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO sources (name, url, selector_type, selector, enabled, headers, timeout_seconds, rate_limit_seconds, requires_browser, browser_wait_selector, browser_wait_seconds, max_retries, retry_base_delay, game)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    name,
                    url,
                    selector_type,
                    selector,
                    int(enabled),
                    headers_json,
                    timeout_seconds,
                    rate_limit_seconds,
                    int(requires_browser),
                    browser_wait_selector,
                    browser_wait_seconds,
                    max_retries,
                    retry_base_delay,
                    game,
                ),
            )
            return int(cursor.lastrowid or 0)

    def get_source(self, name: str) -> dict[str, Any] | None:
        """Retrieve a source by name.

        Args:
            name: Name of the source to look up.

        Returns:
            Dictionary with source data or None if not found.
        """
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM sources WHERE name = ?", (name,)).fetchone()
            return self._decode_source_row(row) if row else None

    def list_sources(
        self, enabled_only: bool = False, game: str | None = None
    ) -> list[dict[str, Any]]:
        """List all sources.

        Args:
            enabled_only: If True, only return enabled sources.
            game: Filter by game id (e.g. "genshin", "hsr").

        Returns:
            List of source dictionaries.
        """
        query = "SELECT * FROM sources"
        conds: list[str] = []
        params: list[Any] = []

        if enabled_only:
            conds.append("enabled = 1")
        if game:
            conds.append("game = ?")
            params.append(game)

        if conds:
            query += " WHERE " + " AND ".join(conds)
        query += " ORDER BY name"

        with self._connection() as conn:
            rows = conn.execute(query, params).fetchall()
            return [self._decode_source_row(r) for r in rows]

    @staticmethod
    def _decode_source_row(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        try:
            data["headers"] = json.loads(data.get("headers") or "{}")
        except Exception:
            data["headers"] = {}
        data["enabled"] = bool(data.get("enabled", 1))
        data["requires_browser"] = bool(data.get("requires_browser", 0))
        return data

    def update_source(
        self,
        name: str,
        url: str | None = None,
        selector_type: str | None = None,
        selector: str | None = None,
        enabled: bool | None = None,
        headers: dict[str, str] | None = None,
        timeout_seconds: int | None = None,
        rate_limit_seconds: float | None = None,
        requires_browser: bool | None = None,
        browser_wait_selector: str | None = None,
        browser_wait_seconds: int | None = None,
        max_retries: int | None = None,
        retry_base_delay: float | None = None,
    ) -> bool:
        """Update a source's fields.

        Args:
            name: Name of the source to update.
            url: New URL (optional).
            selector_type: New selector type (optional).
            selector: New selector (optional).
            enabled: New enabled status (optional).

        Returns:
            True if row was updated, False if source not found.
        """
        fields = []
        params: list[Any] = []

        if url is not None:
            fields.append("url = ?")
            params.append(url)
        if selector_type is not None:
            fields.append("selector_type = ?")
            params.append(selector_type)
        if selector is not None:
            fields.append("selector = ?")
            params.append(selector)
        if enabled is not None:
            fields.append("enabled = ?")
            params.append(int(enabled))
        if headers is not None:
            fields.append("headers = ?")
            params.append(json.dumps(headers))
        if timeout_seconds is not None:
            fields.append("timeout_seconds = ?")
            params.append(timeout_seconds)
        if rate_limit_seconds is not None:
            fields.append("rate_limit_seconds = ?")
            params.append(rate_limit_seconds)
        if requires_browser is not None:
            fields.append("requires_browser = ?")
            params.append(int(requires_browser))
        if browser_wait_selector is not None:
            fields.append("browser_wait_selector = ?")
            params.append(browser_wait_selector)
        if browser_wait_seconds is not None:
            fields.append("browser_wait_seconds = ?")
            params.append(browser_wait_seconds)
        if max_retries is not None:
            fields.append("max_retries = ?")
            params.append(max_retries)
        if retry_base_delay is not None:
            fields.append("retry_base_delay = ?")
            params.append(retry_base_delay)

        if not fields:
            return False

        params.append(name)

        with self._connection() as conn:
            cursor = conn.execute(
                f"UPDATE sources SET {', '.join(fields)} WHERE name = ?",
                params,
            )
            return cursor.rowcount > 0

    def increment_source_error(self, name: str) -> None:
        """Increment the error counter for a source."""
        with self._connection() as conn:
            conn.execute(
                "UPDATE sources SET error_count = error_count + 1 WHERE name = ?",
                (name,),
            )

    def clear_source_error(self, name: str) -> None:
        """Reset a source's ``error_count`` back to 0.

        The success-path counterpart to :meth:`increment_source_error`: when a
        fetch just succeeded we want a previously-accumulated error count (from
        earlier, now-recovered failures) to stop dragging the dashboard's
        source-health status down to "error"/"degraded" indefinitely. Call this
        immediately after :meth:`mark_source_success` in the success path.
        """
        with self._connection() as conn:
            conn.execute(
                "UPDATE sources SET error_count = 0 WHERE name = ?",
                (name,),
            )

    def mark_source_success(self, name: str, at: str | None = None) -> None:
        """Record the current UTC time as the source's last successful fetch.

        Symmetric counterpart to :meth:`increment_source_error`: the error
        counter tracks *how many* consecutive failures, while ``last_success``
        tracks *when* the source last succeeded. ``web_ui``/``web_views`` read
        this to drive the source "active" status (a source with a recent
        ``last_success`` shows "active" instead of "idle"/"warning").

        Args:
            name: The source's unique name.
            at: ISO-8601 timestamp to store. Defaults to the current UTC time
                if omitted (matches the tz-aware-UTC convention used for the
                ``attempted_at`` write side elsewhere in this module).
        """
        stamp = at or datetime.now(UTC).isoformat()
        with self._connection() as conn:
            conn.execute(
                "UPDATE sources SET last_success = ? WHERE name = ?",
                (stamp, name),
            )

    def clear_source_success(self, name: str) -> None:
        """Reset a source's ``last_success`` back to NULL (never succeeded).

        The failure-path counterpart to :meth:`mark_source_success`: when a
        fetch just failed we want the dashboard's "active" status to drop
        immediately rather than keep showing a stale success timestamp from
        before the failure.
        """
        with self._connection() as conn:
            conn.execute(
                "UPDATE sources SET last_success = NULL WHERE name = ?",
                (name,),
            )

    def delete_source(self, name: str) -> bool:
        """Delete a source by name.

        Args:
            name: Name of the source to delete.

        Returns:
            True if row was deleted, False if source not found.
        """
        with self._connection() as conn:
            cursor = conn.execute("DELETE FROM sources WHERE name = ?", (name,))
            return cursor.rowcount > 0

    # --- Accounts CRUD ---

    def add_account(
        self,
        name: str,
        uid: str,
        region: str,
        game_biz: str = "hk4e_global",
        lang: str = "en-us",
        s_lang_key: str = "en-us",
        game: str = "genshin",
    ) -> int:
        """Add a new account.

        Args:
            name: Unique name for the account.
            uid: Hoyolab user ID.
            region: Server region (e.g., "os_usa", "os_euro", "os_asia", "os_cht").
            game_biz: Game business identifier.
            lang: Language code.
            s_lang_key: Secondary language key.

        Returns:
            The ID of the inserted row.

        Raises:
            sqlite3.IntegrityError: If account name already exists.
        """
        with self._connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO accounts (name, uid, region, game_biz, lang, s_lang_key, game)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (name, uid, region, game_biz, lang, s_lang_key, game),
            )
            return int(cursor.lastrowid or 0)

    def get_account(self, name: str) -> dict[str, Any] | None:
        """Retrieve an account by name."""
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM accounts WHERE name = ?", (name,)).fetchone()
            return dict(row) if row else None

    def list_accounts(self, game: str | None = None) -> list[dict[str, Any]]:
        """List all accounts, optionally filtered by game."""
        with self._connection() as conn:
            if game:
                rows = conn.execute(
                    "SELECT * FROM accounts WHERE game = ? ORDER BY name", (game,)
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM accounts ORDER BY name").fetchall()
            return [dict(row) for row in rows]

    def update_account(
        self,
        name: str,
        uid: str | None = None,
        region: str | None = None,
        game_biz: str | None = None,
        lang: str | None = None,
        s_lang_key: str | None = None,
    ) -> bool:
        """Update an account's fields."""
        fields = []
        params: list[Any] = []

        if uid is not None:
            fields.append("uid = ?")
            params.append(uid)
        if region is not None:
            fields.append("region = ?")
            params.append(region)
        if game_biz is not None:
            fields.append("game_biz = ?")
            params.append(game_biz)
        if lang is not None:
            fields.append("lang = ?")
            params.append(lang)
        if s_lang_key is not None:
            fields.append("s_lang_key = ?")
            params.append(s_lang_key)

        if not fields:
            return False

        fields.append("updated_at = CURRENT_TIMESTAMP")
        params.append(name)

        with self._connection() as conn:
            cursor = conn.execute(
                f"UPDATE accounts SET {', '.join(fields)} WHERE name = ?",
                params,
            )
            return cursor.rowcount > 0

    def update_account_games(self, name: str, games: list[str] | None) -> bool:
        """Set the per-account "enabled games" filter.

        Args:
            name: Account name.
            games: JSON-serialisable list of game ids, or None to reset to the
                "all games" default.

        Returns:
            True if a row was updated, False if the account was not found.
        """
        encoded = json.dumps(games) if games is not None else None
        with self._connection() as conn:
            cursor = conn.execute(
                "UPDATE accounts SET games = ?, updated_at = CURRENT_TIMESTAMP WHERE name = ?",
                (encoded, name),
            )
            return cursor.rowcount > 0

    def get_account_games(self, name: str) -> list[str] | None:
        """Read the per-account games filter (None = all games)."""
        with self._connection() as conn:
            row = conn.execute("SELECT games FROM accounts WHERE name = ?", (name,)).fetchone()
        if row is None:
            return None
        raw = row["games"]
        if raw is None:
            return None
        try:
            parsed = json.loads(raw)
        except Exception:
            return None
        return parsed if isinstance(parsed, list) else None

    def delete_account(self, name: str) -> bool:
        """Delete an account by name (cascades to sessions)."""
        with self._connection() as conn:
            cursor = conn.execute("DELETE FROM accounts WHERE name = ?", (name,))
            return cursor.rowcount > 0

    # --- Sessions CRUD ---

    # --- Redemption Log CRUD ---

    def add_redemption_log(
        self,
        code: str,
        account_id: int,
        status: str,
        reward: str | None = None,
        error_message: str | None = None,
        attempted_at: datetime | None = None,
        redeemed_at: datetime | None = None,
    ) -> int:
        """Add a redemption log entry."""
        if attempted_at is None:
            # UTC-aware so codes_per_day's date('now') UTC cutoff lines up with
            # what we write here. Legacy local-clock rows are accepted forward-
            # only; no backfill.
            attempted_at = datetime.now(UTC)

        # Truncate error_message to 300 chars with ellipsis if needed
        if error_message and len(error_message) > 300:
            error_message = error_message[:297] + "..."

        with self._connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO redemption_log (code, account_id, status, reward, error_message, attempted_at, redeemed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    code,
                    account_id,
                    status,
                    reward,
                    error_message,
                    attempted_at.isoformat(),
                    redeemed_at.isoformat() if redeemed_at else None,
                ),
            )
            return int(cursor.lastrowid or 0)

    def get_redemption_logs(
        self,
        limit: int = 100,
        offset: int = 0,
        account_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """Get redemption logs with pagination."""
        query = "SELECT * FROM redemption_log"
        params: list[Any] = []

        if account_id is not None:
            query += " WHERE account_id = ?"
            params.append(account_id)

        query += " ORDER BY attempted_at DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        with self._connection() as conn:
            rows = conn.execute(query, params).fetchall()
            return [dict(row) for row in rows]

    # --- Config CRUD ---

    def set_config(self, key: str, value: str) -> None:
        """Set a configuration value.

        Args:
            key: Configuration key.
            value: Configuration value (stored as text).
        """
        with self._connection() as conn:
            conn.execute(
                """
                INSERT INTO config (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )

    def get_config(self, key: str, default: str | None = None) -> str | None:
        """Get a configuration value.

        Args:
            key: Configuration key.
            default: Default value if key not found.

        Returns:
            Configuration value or default.
        """
        with self._connection() as conn:
            row = conn.execute("SELECT value FROM config WHERE key = ?", (key,)).fetchone()
            return row["value"] if row else default

    def delete_config(self, key: str) -> bool:
        """Delete a configuration key.

        Args:
            key: Configuration key to delete.

        Returns:
            True if key was deleted, False if not found.
        """
        with self._connection() as conn:
            cursor = conn.execute("DELETE FROM config WHERE key = ?", (key,))
            return cursor.rowcount > 0

    def list_config(self) -> dict[str, str]:
        """List all configuration key-value pairs.

        Returns:
            Dictionary of all config entries.
        """
        with self._connection() as conn:
            rows = conn.execute("SELECT key, value FROM config").fetchall()
            return {row["key"]: row["value"] for row in rows}

    # --- Cookie encryption ---

    def encrypt_cookies(self, cookies: dict[str, str]) -> str:
        """Encrypt cookies for storage using Fernet.

        Args:
            cookies: Dictionary of cookie name-value pairs.

        Returns:
            Encrypted string representation (base64 encoded).
        """
        data = json.dumps(cookies, separators=(",", ":")).encode()
        return self._fernet.encrypt(data).decode()

    def decrypt_cookies(self, encrypted: str) -> dict[str, str]:
        """Decrypt cookies from storage using Fernet.

        Args:
            encrypted: Encrypted string from storage.

        Returns:
            Dictionary of cookie name-value pairs.
        """
        try:
            data = self._fernet.decrypt(encrypted.encode())
            return json.loads(data.decode()) or {}
        except Exception:
            logger.warning("Failed to decrypt cookies; returning empty dict")
            return {}

    def store_cookies(self, cookies: dict[str, str]) -> None:
        """Store encrypted cookies in config.

        Args:
            cookies: Dictionary of cookie name-value pairs.
        """
        encrypted = self.encrypt_cookies(cookies)
        self.set_config("cookies", encrypted)

    def load_cookies(self) -> dict[str, str]:
        """Load and decrypt cookies from config.

        Returns:
            Dictionary of cookie name-value pairs, empty if not found.
        """
        encrypted = self.get_config("cookies")
        if encrypted is None:
            return {}
        return self.decrypt_cookies(encrypted)

    # --- Account cookies (per-account, encrypted) ---

    def _decrypt_maybe(self, value: str) -> dict[str, str]:
        """Try Fernet decrypt, fallback to plain JSON for legacy rows.

        Kept for backwards compatibility; new code should call
        `load_account_cookies` which also flags the account's
        cookie_state when plaintext is detected.
        """
        if not value:
            return {}
        try:
            return self.decrypt_cookies(value)
        except Exception:
            pass
        try:
            parsed = json.loads(value)
        except Exception:
            logger.warning("Failed to decode account cookies; returning empty")
            return {}
        if not isinstance(parsed, dict):
            return {}
        logger.warning(
            "Loaded plaintext cookies from storage; expected encrypted data. "
            "If this is unexpected, check for database corruption."
        )
        return parsed

    def store_account_cookies(self, account_name: str, cookies: dict[str, str]) -> None:
        """Store encrypted per-account cookies."""
        enc = self.encrypt_cookies(cookies)
        self.set_config(f"account_cookies_{account_name}", enc)

    def load_account_cookies(self, account_name: str) -> dict[str, str]:
        """Load per-account cookies (handles legacy plain JSON).

        When the stored value is plaintext JSON (legacy, pre-encryption)
        rather than Fernet, the account's cookie_state is flagged
        "expired" so the UI surfaces the unencrypted-session badge and the
        user is prompted to re-login (which re-encrypts the cookies).
        """
        val = self.get_config(f"account_cookies_{account_name}")
        if val is None:
            return {}
        # Try Fernet first. decrypt_cookies returns {} on failure (does not
        # raise), so detect the "not actually encrypted" case explicitly:
        # valid Fernet tokens start with "gAAAAA".
        if val.startswith("gAAAAA"):
            return self.decrypt_cookies(val)
        # Legacy plaintext JSON — load it, but flag the account so the user
        # re-logs in to re-encrypt.
        try:
            parsed = json.loads(val)
        except Exception:
            logger.warning(
                "Account cookies for %s are not valid Fernet or JSON; returning empty",
                account_name,
            )
            return {}
        if not isinstance(parsed, dict):
            return {}
        logger.warning(
            "Loaded PLAINTEXT cookies for %s; expected Fernet-encrypted data. "
            "Flagging cookie_state='expired' so the user can re-login to re-encrypt.",
            account_name,
        )
        self.set_account_cookie_state(account_name, "expired")
        return parsed

    # --- Per-account cookie state ---
    # "ok" | "expired": surfaced in the Web UI so a stale session is visible
    # without having to read the redemption log. Written by the scheduler and
    # the redeem path when the Hoyolab API reports a cookie failure; reset to
    # "ok" on a successful re-login / cookie store.

    def set_account_cookie_state(self, account_name: str, state: str) -> None:
        """Record the account's cookie state ("ok" or "expired")."""
        self.set_config(f"account_cookie_state_{account_name}", state)

    def get_account_cookie_state(self, account_name: str) -> str:
        """Read the account's cookie state; defaults to "ok" when unset."""
        val = self.get_config(f"account_cookie_state_{account_name}")
        return val if val in ("ok", "expired") else "ok"

    def is_account_redeem_enabled(self, account_name: str) -> bool:
        """Check per-account auto-redeem flag (falls back to global flag)."""
        val = self.get_config(f"account_redeem_{account_name}")
        if val is None:
            return (self.get_config("redemption_enabled", "false") or "").lower() == "true"
        return val.lower() == "true"

    def set_account_redeem(self, account_name: str, enabled: bool) -> None:
        """Set per-account auto-redeem flag."""
        self.set_config(f"account_redeem_{account_name}", "true" if enabled else "false")

    # --- Check-in log CRUD ---

    def add_checkin_log(self, account_id: int, result: CheckinResult) -> int:
        """Persist one CheckinResult (one account x game x date).

        Args:
            account_id: Account row id.
            result: Classified check-in outcome to store.

        Returns:
            The ID of the inserted row.

        Raises:
            sqlite3.IntegrityError: On duplicate (account_id, game, claimed_date).
        """
        error = result.message if result.status == STATUS_FAILED else None
        with self._connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO checkin_log
                    (account_id, game, claimed_date, status,
                     reward_name, reward_amount, error_message)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    account_id,
                    result.game,
                    result.claimed_date,
                    result.status,
                    result.reward_name,
                    result.reward_amount,
                    error,
                ),
            )
            return int(cursor.lastrowid or 0)

    def get_checkin_logs(
        self,
        limit: int = 100,
        offset: int = 0,
        account_id: int | None = None,
        game: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        """Get check-in logs with pagination and filters.

        Args:
            limit: Maximum number of entries to return.
            offset: Number of entries to skip.
            account_id: Filter by account row id.
            game: Filter by game id.
            status: Filter by status.

        Returns:
            List of check-in log dictionaries, newest first.
        """
        query = "SELECT * FROM checkin_log"
        conds: list[str] = []
        params: list[Any] = []
        if account_id is not None:
            conds.append("account_id = ?")
            params.append(account_id)
        if game:
            conds.append("game = ?")
            params.append(game)
        if status:
            conds.append("status = ?")
            params.append(status)
        if conds:
            query += " WHERE " + " AND ".join(conds)
        query += " ORDER BY claimed_date DESC, id DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])
        with self._connection() as conn:
            rows = conn.execute(query, params).fetchall()
            return [dict(row) for row in rows]

    def upsert_checkin_log(
        self,
        account_id: int,
        game: str,
        claimed_date: str,
        status: str,
        reward_name: str | None = None,
        reward_amount: int = 0,
        error_message: str | None = None,
    ) -> int:
        """Insert or update one check-in entry in a single atomic statement.

        Replaces the delete-then-insert pattern the scheduler used for retries;
        the UNIQUE(account_id, game, claimed_date) constraint keys the conflict
        so the row id is stable across retries.

        Returns:
            The id of the inserted or updated row.
        """
        with self._connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO checkin_log
                    (account_id, game, claimed_date, status,
                     reward_name, reward_amount, error_message)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (account_id, game, claimed_date)
                DO UPDATE SET
                    status        = excluded.status,
                    reward_name   = excluded.reward_name,
                    reward_amount = excluded.reward_amount,
                    error_message = excluded.error_message
                """,
                (
                    account_id,
                    game,
                    claimed_date,
                    status,
                    reward_name,
                    reward_amount,
                    error_message,
                ),
            )
            if cursor.lastrowid:
                return int(cursor.lastrowid)
            # UPDATE path: lastrowid can be 0, so fetch the existing row id.
            row = conn.execute(
                "SELECT id FROM checkin_log WHERE account_id = ? AND game = ? AND claimed_date = ?",
                (account_id, game, claimed_date),
            ).fetchone()
            return int(row[0]) if row else 0

    def delete_checkin_log(self, account_id: int, game: str, claimed_date: str) -> bool:
        """Delete one check-in entry (used to clear failed/skipped rows before retry).

        Returns:
            True if a row was deleted.
        """
        with self._connection() as conn:
            cursor = conn.execute(
                """
                DELETE FROM checkin_log
                WHERE account_id = ? AND game = ? AND claimed_date = ?
                """,
                (account_id, game, claimed_date),
            )
            return cursor.rowcount > 0

    def last_checkin_status(self, account_id: int, game: str) -> dict[str, Any] | None:
        """Get the most recent check-in entry for one account x game."""
        with self._connection() as conn:
            row = conn.execute(
                """
                SELECT * FROM checkin_log
                WHERE account_id = ? AND game = ?
                ORDER BY claimed_date DESC, id DESC LIMIT 1
                """,
                (account_id, game),
            ).fetchone()
            return dict(row) if row else None

    def is_account_checkin_enabled(self, account_name: str) -> bool:
        """Check per-account auto-check-in flag (falls back to global flag)."""
        val = self.get_config(f"account_checkin_{account_name}")
        if val is not None:
            return val.lower() == "true"
        fallback = self.get_config("checkin_enabled", "true")
        return fallback is not None and fallback.lower() == "true"

    def set_account_checkin(self, account_name: str, enabled: bool) -> None:
        """Set per-account auto-check-in flag."""
        self.set_config(f"account_checkin_{account_name}", "true" if enabled else "false")

    def get_account_device_id(self, account_name: str) -> str:
        """Get the stable per-account device id, generating it on first use.

        HoYoLAB binds sessions to x-rpc-device_id; a stable id avoids re-login
        prompts on every check-in run.
        """
        key = f"account_device_{account_name}"
        existing = self.get_config(key)
        if existing:
            return existing
        device_id = uuid.uuid4().hex
        self.set_config(key, device_id)
        return device_id
