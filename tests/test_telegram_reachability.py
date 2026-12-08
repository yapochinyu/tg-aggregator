"""MODULE_CONTRACT: tests/test_telegram_reachability.py
PURPOSE: protect Telegram route selection, timeout, cancellation, and cross-loop session ownership.
LINKS: sources.telegram.TelegramSource, services.status.telegram_status, tasks/T-021
KEYWORDS: Telegram, fallback, timeout, cancellation, session lock, fake client
"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any, ClassVar

import pytest
from telethon.errors import FloodWaitError, ServerError, UnauthorizedError

from newsagg.services import status as status_module
from newsagg.sources import telegram


class FakeClient:
    instances: ClassVar[list[FakeClient]] = []
    behavior: ClassVar[dict[str, str]] = {}
    cleanup_started: ClassVar[asyncio.Event | None] = None
    cleanup_gate: ClassVar[asyncio.Event | None] = None

    def __init__(self, *_args: Any, proxy: Any = None, **_kwargs: Any) -> None:
        self.route = "proxy" if proxy else "direct"
        self.closed = False
        self.get_me_calls = 0
        self.instances.append(self)

    async def connect(self) -> None:
        action = self.behavior.get(self.route)
        if action == "error":
            raise OSError("network")
        if action == "timeout":
            await asyncio.sleep(1)

    async def get_me(self) -> object:
        self.get_me_calls += 1
        if self.behavior.get(self.route) == "getme_timeout":
            await asyncio.sleep(1)
        if self.behavior.get(self.route) == "getme_unauthorized":
            raise UnauthorizedError(request=None, message="auth revoked")
        if self.behavior.get(self.route) == "getme_none":
            return None
        if self.behavior.get(self.route) == "server_error":
            raise ServerError(request=None, message="temporary server error")
        if self.behavior.get(self.route) == "flood_wait":
            raise FloodWaitError(request=None, capture=30)
        return object()

    def disconnect(self) -> Any:
        async def finish() -> None:
            if self.cleanup_started is not None:
                self.cleanup_started.set()
            if self.cleanup_gate is not None:
                await self.cleanup_gate.wait()
            self.closed = True

        return asyncio.shield(asyncio.create_task(finish()))


@pytest.fixture(autouse=True)
def fake_telethon(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeClient.instances = []
    FakeClient.behavior = {}
    FakeClient.cleanup_started = None
    FakeClient.cleanup_gate = None
    monkeypatch.setattr(telegram, "TelegramClient", FakeClient)


def _source(tmp_path: Path, **kwargs: object) -> telegram.TelegramSource:
    return telegram.TelegramSource(
        1, "hash", tmp_path / "session.db", proxy="socks5://127.0.0.1:1", connect_timeout_sec=0.04, **kwargs
    )


async def test_direct_success_skips_proxy(tmp_path: Path) -> None:
    async with _source(tmp_path):
        assert FakeClient.instances[-1].route == "direct"
    assert len(FakeClient.instances) == 1
    assert FakeClient.instances[0].get_me_calls == 1


async def test_network_failure_falls_back_and_closes_failed_client(tmp_path: Path) -> None:
    FakeClient.behavior = {"direct": "error"}
    async with _source(tmp_path) as source:
        assert source.route == "proxy"
    assert FakeClient.instances[0].closed
    assert FakeClient.instances[1].closed


async def test_timeout_falls_back(tmp_path: Path) -> None:
    FakeClient.behavior = {"direct": "timeout"}
    async with _source(tmp_path) as source:
        assert source.route == "proxy"
    assert FakeClient.instances[0].closed


async def test_api_timeout_falls_back_within_route_deadline(tmp_path: Path) -> None:
    FakeClient.behavior = {"direct": "getme_timeout"}
    async with _source(tmp_path) as source:
        assert source.route == "proxy"
    assert FakeClient.instances[0].closed


async def test_cancellation_closes_client_without_fallback(tmp_path: Path) -> None:
    FakeClient.behavior = {"direct": "timeout"}
    task = asyncio.create_task(_source(tmp_path).__aenter__())
    await asyncio.sleep(0.005)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(FakeClient.instances) == 1
    assert FakeClient.instances[0].closed
    async with _source(tmp_path):
        pass


async def test_repeated_exit_cancellation_waits_for_shielded_disconnect(tmp_path: Path) -> None:
    source = _source(tmp_path)
    await source.__aenter__()
    FakeClient.cleanup_started = asyncio.Event()
    FakeClient.cleanup_gate = asyncio.Event()
    exit_task = asyncio.create_task(source.__aexit__())
    await FakeClient.cleanup_started.wait()

    exit_task.cancel()
    await asyncio.sleep(0)
    exit_task.cancel()
    await asyncio.sleep(0)
    assert not exit_task.done()

    contender = telegram.TelegramSource(1, "hash", tmp_path / "session.db.session", wait_for_session=False)
    with pytest.raises(telegram.TelegramSessionBusyError):
        await contender.__aenter__()

    FakeClient.cleanup_gate.set()
    with pytest.raises(asyncio.CancelledError):
        await exit_task
    assert FakeClient.instances[0].closed
    async with telegram.TelegramSource(1, "hash", tmp_path / "session.db", wait_for_session=False):
        pass


async def test_session_lock_matches_telethon_implicit_suffix(tmp_path: Path) -> None:
    owner = telegram.TelegramSource(1, "hash", tmp_path / "same")
    await owner.__aenter__()
    probe = telegram.TelegramSource(1, "hash", tmp_path / "same.session", wait_for_session=False)
    try:
        with pytest.raises(telegram.TelegramSessionBusyError):
            await probe.__aenter__()
    finally:
        await owner.__aexit__()


def _settings_with_session(
    settings: Any,
    tmp_path: Path,
    *,
    keys: bool = True,
    proxy: str | None = "socks5://127.0.0.1:1",
) -> Any:
    session = tmp_path / "telegram.session"
    session.write_bytes(b"fake")
    secrets = settings.secrets.model_copy(
        update={"tg_api_id": 1 if keys else None, "tg_api_hash": "h" if keys else None}
    )
    app_tg = settings.app.telegram.model_copy(
        update={"session_path": session, "proxy": proxy, "connect_timeout_sec": 0.04}
    )
    return settings.model_copy(
        update={"secrets": secrets, "app": settings.app.model_copy(update={"telegram": app_tg})}
    )


async def test_status_uses_route_and_distinguishes_unavailable(settings: Any, tmp_path: Path) -> None:
    cfg = _settings_with_session(settings, tmp_path)
    direct = await status_module.telegram_status(cfg)
    assert direct.ok and direct.text == "Telegram доступен напрямую"
    FakeClient.behavior = {"direct": "error"}
    fallback = await status_module.telegram_status(cfg)
    assert fallback.ok and fallback.text == "Telegram доступен через прокси"
    FakeClient.behavior = {"direct": "error", "proxy": "error"}
    unavailable = await status_module.telegram_status(cfg)
    assert not unavailable.ok and unavailable.text == "Telegram не отвечает"


async def test_status_reports_missing_and_revoked_authorization(settings: Any, tmp_path: Path) -> None:
    no_keys = await status_module.telegram_status(_settings_with_session(settings, tmp_path, keys=False))
    assert not no_keys.ok and ".env" in no_keys.text
    cfg = _settings_with_session(settings, tmp_path)
    Path(cfg.telegram_session_path).unlink()
    no_session = await status_module.telegram_status(cfg)
    assert not no_session.ok and "вход" in no_session.text
    cfg.telegram_session_path.parent.mkdir(parents=True, exist_ok=True)
    cfg.telegram_session_path.write_bytes(b"session")
    FakeClient.behavior = {"direct": "getme_unauthorized"}
    revoked = await status_module.telegram_status(cfg)
    assert not revoked.ok and "вход" in revoked.text
    assert len(FakeClient.instances) == 1
    assert FakeClient.instances[0].closed


@pytest.mark.parametrize(
    ("response", "expected_text"),
    [
        ("getme_none", "вход"),
        ("getme_unauthorized", "вход"),
        ("server_error", "временно не отвечает"),
        ("flood_wait", "временно не отвечает"),
    ],
)
async def test_api_errors_are_not_misreported_as_auth_or_fallback(
    settings: Any, tmp_path: Path, response: str, expected_text: str
) -> None:
    cfg = _settings_with_session(settings, tmp_path)
    FakeClient.behavior = {"direct": response}
    status = await status_module.telegram_status(cfg)
    assert not status.ok and expected_text in status.text
    assert len(FakeClient.instances) == 1
    assert FakeClient.instances[0].closed


async def test_open_proxy_port_without_telegram_api_response_is_negative(
    settings: Any, tmp_path: Path
) -> None:
    server = await asyncio.start_server(lambda _reader, writer: writer.close(), "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    cfg = _settings_with_session(settings, tmp_path, proxy=f"socks5://127.0.0.1:{port}")
    FakeClient.behavior = {"direct": "getme_timeout", "proxy": "getme_timeout"}
    try:
        assert await status_module.port_open("127.0.0.1", port)
        status = await status_module.telegram_status(cfg)
        assert not status.ok and status.text == "Telegram не отвечает"
    finally:
        server.close()
        await server.wait_closed()


async def test_busy_status_preserves_last_result(settings: Any, tmp_path: Path) -> None:
    cfg = _settings_with_session(settings, tmp_path)
    previous = await status_module.telegram_status(cfg)
    owner = telegram.TelegramSource(1, "h", cfg.telegram_session_path, proxy="socks5://127.0.0.1:1")
    await owner.__aenter__()
    try:
        busy = await status_module.telegram_status(cfg)
        assert busy.ok == previous.ok
        assert "идёт работа с Telegram" in busy.text
    finally:
        await owner.__aexit__()


async def test_two_status_checks_do_not_overlap(settings: Any, tmp_path: Path) -> None:
    cfg = _settings_with_session(settings, tmp_path)
    first, second = await asyncio.gather(
        status_module.telegram_status(cfg), status_module.telegram_status(cfg)
    )
    assert first.ok
    assert second == first or second.text == "проверка отложена"
    assert len(FakeClient.instances) == 1


async def test_thread_lock_blocks_another_event_loop(tmp_path: Path) -> None:
    path = tmp_path / "shared.session"
    owner = telegram.TelegramSource(1, "h", path, proxy="socks5://127.0.0.1:1")
    await owner.__aenter__()
    result: list[bool] = []

    def check_from_other_loop() -> None:
        async def check() -> None:
            probe = telegram.TelegramSource(
                1, "h", path, proxy="socks5://127.0.0.1:1", wait_for_session=False
            )
            try:
                await probe.__aenter__()
            except telegram.TelegramSessionBusyError:
                result.append(True)

        asyncio.run(check())

    thread = threading.Thread(target=check_from_other_loop)
    thread.start()
    thread.join()
    assert result == [True]
    await owner.__aexit__()
