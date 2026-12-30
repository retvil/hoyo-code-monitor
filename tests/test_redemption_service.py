"""Direct tests for src.web.services.redemption.RedemptionService.

Locks in the central claim -> log -> cookie-state write path that
previously had no dedicated test (it was only exercised indirectly via
the web routes and the scheduler).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from src.web.services.redemption import RedemptionService


@dataclass
class FakeRes:
    success: bool
    reward: str
    message: str
    raw_response: dict[str, Any]


class FakeStorage:
    """Minimal Storage stand-in recording every write-path call."""

    def __init__(self, cookies: dict[str, str] | None = None, code_row: dict | None = None) -> None:
        self._cookies = cookies if cookies is not None else {"ltuid": "1", "ltoken": "2"}
        self._code_row = code_row or {}
        self.calls: list[str] = []
        self.cookie_state: dict[str, str] = {}
        self.purged = 0

    def load_account_cookies(self, _name: str) -> dict[str, str]:
        return dict(self._cookies)

    def get_code(self, _code: str, game: str = "genshin") -> dict:  # noqa: ARG002
        # `game` unused but must match the real Storage interface.
        return dict(self._code_row)

    def update_code_redemption(
        self,
        code: str,
        redeemed: bool,
        reward: str | None,
        game: str,  # noqa: ARG002
    ) -> None:
        self.calls.append(f"update:{code}:{redeemed}:{reward}")

    def add_redemption_log(
        self,
        code: str,
        account_id: Any,  # noqa: ARG002
        status: str,
        reward: str | None,  # noqa: ARG002
        error_message: str | None,
    ) -> None:
        self.calls.append(f"log:{code}:{status}:{error_message or ''}")

    def set_account_cookie_state(self, name: str, state: str) -> None:
        self.cookie_state[name] = state
        self.calls.append(f"cookie_state:{name}:{state}")

    def cleanup_dead_codes(self) -> int:
        self.purged += 1
        return 0


class FakeRedeemer:
    def __init__(self, res: FakeRes) -> None:
        self._res = res
        self.received: dict[str, Any] = {}

    async def redeem_code(self, **kwargs: Any) -> FakeRes:
        self.received = kwargs
        return self._res


async def _no_notify(*_args: Any, **_kwargs: Any) -> None:
    return None


async def _no_toast(*_args: Any, **_kwargs: Any) -> None:
    return None


def make_svc(storage: FakeStorage, res: FakeRes) -> RedemptionService:
    return RedemptionService(
        storage,
        FakeRedeemer(res),
        notify_func=_no_notify,
        toast_func=_no_toast,
    )


ACC = {
    "name": "acct1",
    "uid": "111",
    "region": "os_euro",
    "game": "genshin",
    "game_biz": "hk4e_global",
    "lang": "en-us",
    "s_lang_key": "en-us",
    "id": 7,
}


class TestRedemptionService:
    @pytest.mark.asyncio
    async def test_success_marks_ok_and_logs_success(self) -> None:
        st = FakeStorage()
        svc = make_svc(st, FakeRes(True, "160 primogems", "success", {"retcode": 0}))
        claimed, msg = await svc.redeem_code_for_account("CODE", ACC)
        assert claimed is True
        assert msg == "success"
        assert st.cookie_state["acct1"] == "ok"
        assert any(c.startswith("update:CODE:True:") for c in st.calls)
        assert "log:CODE:success:" in " ".join(st.calls)

    @pytest.mark.asyncio
    async def test_already_claimed_treated_as_claimed(self) -> None:
        st = FakeStorage()
        svc = make_svc(st, FakeRes(False, "", "already claimed", {"retcode": -2017}))
        claimed, _ = await svc.redeem_code_for_account("CODE", ACC)
        assert claimed is True  # -2017 counts as Done
        assert "update:CODE:True:✓" in " ".join(st.calls)

    @pytest.mark.asyncio
    async def test_cookie_expired_flags_state(self) -> None:
        st = FakeStorage()
        svc = make_svc(st, FakeRes(False, "", "please log in", {"retcode": -1071}))
        claimed, _ = await svc.redeem_code_for_account("CODE", ACC)
        assert claimed is False
        assert st.cookie_state["acct1"] == "expired"

    @pytest.mark.asyncio
    async def test_dead_code_triggers_purge(self) -> None:
        st = FakeStorage()
        svc = make_svc(st, FakeRes(False, "", "expired", {"retcode": -2001}))
        claimed, _ = await svc.redeem_code_for_account("CODE", ACC)
        assert claimed is False
        assert st.purged == 1

    @pytest.mark.asyncio
    async def test_no_cookies_short_circuits(self) -> None:
        st = FakeStorage(cookies={})
        svc = make_svc(st, FakeRes(True, "x", "y", {"retcode": 0}))
        claimed, msg = await svc.redeem_code_for_account("CODE", ACC)
        assert claimed is False
        assert msg == "No cookies saved"
        # No redeem attempt, no log, no state change.
        assert not any(c.startswith("log:") for c in st.calls)
