"""Сбой загрузки из Telegram не ломает обработку; индикатор Telegram видит выключенный VPN."""

import socket
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select

from newsagg.config import Settings
from newsagg.pipeline.progress import ProgressReporter
from newsagg.pipeline.runner import PipelineRunner
from newsagg.processors.labeling import LabelPostsStage
from newsagg.services.status import port_open
from newsagg.sources.base import ChannelInfo, RawPost
from newsagg.storage.db import Database
from newsagg.storage.enums import RunStatus
from newsagg.storage.models import PostLabel
from newsagg.storage.repositories import ChannelRepository, PostRepository, RunRepository
from tests.conftest import FakeLLM


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def test_port_open_detects_listener_and_closed_port() -> None:
    server = await __import__("asyncio").start_server(lambda r, w: w.close(), "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        assert await port_open("127.0.0.1", port) is True
    finally:
        server.close()
        await server.wait_closed()
    assert await port_open("127.0.0.1", _free_port(), timeout=0.5) is False


async def test_run_survives_fetch_failure(
    db: Database, settings: Settings, fake_llm: FakeLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken_fetch(*_args: object, **_kwargs: object) -> dict[str, int]:
        raise ConnectionError("Connection to Telegram failed 5 time(s)")

    monkeypatch.setattr("newsagg.pipeline.runner.fetch_new_posts", broken_fetch)
    monkeypatch.setattr("newsagg.pipeline.runner.prepare_models", lambda _settings: _noop())
    monkeypatch.setattr("newsagg.pipeline.runner.LLMClient", lambda *_a, **_k: _FakeContext(fake_llm))

    with db.session() as s:
        channel = ChannelRepository(s).upsert(ChannelInfo(tg_id=1, title="Канал"))
        raw = RawPost(
            tg_msg_id=1,
            posted_at=datetime(2020, 1, 1, 10, tzinfo=UTC),
            text="Банк России сообщил о сохранении ключевой ставки и стабильной инфляции в экономике.",
            url="u",
        )
        PostRepository(s).add_if_new(channel.id, raw, local_date=date(2020, 1, 1), run_id=None)

    runner = PipelineRunner(settings, db, ProgressReporter(), stages=[LabelPostsStage()])
    run_id = await runner.run(trigger="test", fetch=True)

    with db.session() as s:
        run = RunRepository(s).recent(1)[0]
        assert run.id == run_id
        assert run.status == RunStatus.DONE, "сбой сети не должен ронять запуск"
        assert run.error is not None and "Telegram" in run.error
        assert run.stats["fetch"] == {"failed": 1}
        label = s.scalar(select(PostLabel))
        assert label is not None and label.gist
    assert "labeling" in fake_llm.calls


async def _noop() -> None:
    return None


class _FakeContext:
    def __init__(self, llm: FakeLLM) -> None:
        self.llm = llm

    async def __aenter__(self) -> FakeLLM:
        return self.llm

    async def __aexit__(self, *_exc: object) -> None:
        return None
