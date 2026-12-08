"""MODULE_CONTRACT: tests/test_telegram_login_log.py
PURPOSE: check that a Telegram login writes its event without the account name, phone or user id (ADR-0013)
LINKS: newsagg.sources.telegram.interactive_login, newsagg.logging_setup.setup_logging, ADR-0013
KEYWORDS: telegram login, account name, events.jsonl, privacy, fake TelegramClient
INVARIANTS: no network - TelegramClient is replaced by a fake that returns a known account name.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from loguru import logger

from newsagg.logging_setup import setup_logging
from newsagg.sources import telegram

ACCOUNT_FIRST = "Иван"
ACCOUNT_LAST = "Петров"
PHONE = "+70000000000"


class FakeTelegramClient:
    """PURPOSE: stands in for telethon.TelegramClient - signs in without network, returns a fixed account."""

    def __init__(self, session: str, api_id: int, api_hash: str, proxy: object = None) -> None:
        self.session = session

    async def connect(self) -> None:
        return None

    async def start(self) -> None:
        return None

    async def get_me(self) -> SimpleNamespace:
        return SimpleNamespace(first_name=ACCOUNT_FIRST, last_name=ACCOUNT_LAST, phone=PHONE, id=123456789)

    async def disconnect(self) -> None:
        return None


@pytest.fixture(autouse=True)
def _clean_loguru() -> Iterator[None]:
    yield
    logger.remove()


async def test_login_event_has_no_account_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PURPOSE: the login event is written, has no fields, and the events file holds no name, phone or id."""
    monkeypatch.setattr(telegram, "TelegramClient", FakeTelegramClient)
    setup_logging(tmp_path)

    name = await telegram.interactive_login(1, "hash", tmp_path / "session" / "tg.session")
    logger.complete()

    assert name == f"{ACCOUNT_FIRST} {ACCOUNT_LAST}", "the CLI still gets the name for the user"
    lines = (tmp_path / "events.jsonl").read_text(encoding="utf-8").splitlines()
    events = [json.loads(line) for line in lines]
    login = [e for e in events if e["event"] == "telegram_login_done"]
    assert len(login) == 1
    assert set(login[0]) == {"mod", "fn", "block", "event"}, "the login event carries no fields"
    for name in ("events.jsonl", "newsagg.log"):
        raw = (tmp_path / name).read_text(encoding="utf-8")
        for secret in (ACCOUNT_FIRST, ACCOUNT_LAST, PHONE, "123456789"):
            assert secret not in raw, f"{secret!r} must not reach {name}"


async def test_login_falls_back_before_prompting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str]] = []

    class Client(FakeTelegramClient):
        def __init__(self, session: str, api_id: int, api_hash: str, proxy: object = None) -> None:
            super().__init__(session, api_id, api_hash, proxy)
            self.route = "proxy" if proxy else "direct"

        async def connect(self) -> None:
            calls.append(("connect", self.route))
            if self.route == "direct":
                raise TimeoutError

        async def start(self) -> None:
            calls.append(("login", self.route))

        async def disconnect(self) -> None:
            calls.append(("disconnect", self.route))

    monkeypatch.setattr(telegram, "TelegramClient", Client)
    await telegram.interactive_login(1, "hash", tmp_path / "tg.session", proxy="socks5://127.0.0.1:10808")
    assert calls == [
        ("connect", "direct"),
        ("disconnect", "direct"),
        ("connect", "proxy"),
        ("login", "proxy"),
        ("disconnect", "proxy"),
    ]
