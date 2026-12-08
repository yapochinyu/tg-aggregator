"""MODULE_CONTRACT: tests/test_log_event.py
PURPOSE: unit checks of log_event / setup_logging details not covered by the acceptance test
LINKS: newsagg.logging_setup, ADR-0013
KEYWORDS: events.jsonl, traceback, stdlib logging, handlers
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, date, datetime
from enum import Enum
from pathlib import Path
from typing import Any

import pytest
from loguru import logger

from newsagg import logging_setup
from newsagg.config import Settings
from newsagg.logging_setup import log_event, setup_logging
from newsagg.pipeline.progress import ProgressReporter
from newsagg.pipeline.runner import PipelineRunner
from newsagg.pipeline.stages import StageContext, StageName
from newsagg.processors.embeddings import EmbedPostsStage
from newsagg.processors.labeling import LabelPostsStage
from newsagg.sources.base import ChannelInfo, RawPost
from newsagg.storage.db import Database
from newsagg.storage.repositories import ChannelRepository, PostRepository
from tests.conftest import FakeLLM


@pytest.fixture(autouse=True)
def _clean_loguru() -> Iterator[None]:
    yield
    logger.remove()


def _events(tmp_path: Path) -> list[dict[str, Any]]:
    logger.complete()
    text = (tmp_path / "events.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]


def test_traceback_only_in_main_log(tmp_path: Path) -> None:
    setup_logging(tmp_path)
    try:
        raise ValueError("boom {x} <b>")
    except ValueError as exc:
        log_event("failed", fn="f", block="b", level="ERROR", exc=exc)
    logger.complete()
    logger.remove()
    events = (tmp_path / "events.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(events) == 1
    data = json.loads(events[0])
    assert data["exc_type"] == "ValueError" and data["exc"] == "boom {x} <b>"
    assert "Traceback" not in events[0]
    assert "Traceback" in (tmp_path / "newsagg.log").read_text(encoding="utf-8")


def test_stdlib_logging_not_in_events_and_no_duplicates(tmp_path: Path) -> None:
    setup_logging(tmp_path)
    setup_logging(tmp_path)
    logging.getLogger("some.lib").warning("plain message")
    log_event("one", fn="f", block="b")
    logger.complete()
    logger.remove()
    lines = (tmp_path / "events.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["event"] for line in lines] == ["one"]
    assert "plain message" in (tmp_path / "newsagg.log").read_text(encoding="utf-8")


def test_setup_logging_accepts_braces_in_directory(tmp_path: Path) -> None:
    logs_dir = tmp_path / "project {2026}" / "logs"
    setup_logging(logs_dir)
    log_event("one", fn="f", block="b")

    assert [record["event"] for record in _events(logs_dir)] == ["one"]
    assert "one" in (logs_dir / "newsagg.log").read_text(encoding="utf-8")


class Color(Enum):
    RED = "red"


def test_unknown_level_and_reserved_keys(tmp_path: Path) -> None:
    setup_logging(tmp_path)
    log_event("a", fn="f", block="b", level="nonsense", mod="evil")
    log_event("b", fn="f", block="b", level="warning")
    first, second = _events(tmp_path)
    assert first["mod"] == __name__ and first["event"] == "a" and first["fn"] == "f"
    assert first["field_mod"] == "evil"
    assert second["event"] == "b"


def test_unserializable_values(tmp_path: Path) -> None:
    setup_logging(tmp_path)
    log_event(
        "vals",
        fn="f",
        block="b",
        counters=Counter({"a": 2}),
        day=date(2026, 9, 12),
        color=Color.RED,
        items={3},
        odd={("x", 1): 5},
        when=datetime(2026, 1, 1, tzinfo=UTC),
    )
    (event,) = _events(tmp_path)
    assert event["counters"] == {"a": 2} and event["day"] == "2026-09-12"
    assert event["odd"] == {"('x', 1)": 5} and "red" in event["color"].lower()


def test_exc_truncated_and_one_line(tmp_path: Path) -> None:
    setup_logging(tmp_path)
    log_event("x", fn="f", block="b", exc=ValueError("a\n\n  b " + "z" * 1000))
    (event,) = _events(tmp_path)
    assert "\n" not in event["exc"] and len(event["exc"]) == 300 and event["exc"].startswith("a b z")


def test_exc_text_false_hides_message(tmp_path: Path) -> None:
    setup_logging(tmp_path)
    try:
        raise ConnectionError("socks5://127.0.0.1:10808")
    except ConnectionError as exc:
        log_event("x", fn="f", block="b", exc=exc, exc_text=False)
    (event,) = _events(tmp_path)
    assert event["exc_type"] == "ConnectionError" and "exc" not in event
    assert "10808" not in (tmp_path / "events.jsonl").read_text(encoding="utf-8")


def test_log_event_never_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    setup_logging(tmp_path)

    def boom(*args: object, **kwargs: object) -> str:
        raise RuntimeError("no json")

    monkeypatch.setattr(logging_setup.json, "dumps", boom)
    log_event("x", fn="f", block="b")
    logger.complete()
    assert "log_event failed" in (tmp_path / "newsagg.log").read_text(encoding="utf-8")


def test_setup_without_stderr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stderr", None)
    setup_logging(tmp_path)
    log_event("x", fn="f", block="b")
    assert len(_events(tmp_path)) == 1


# RATIONALE: the secrets live in constants, so the source lines that a traceback prints never contain them
_LOCAL_SECRET = "SECRET_LOCAL_VALUE"
_MESSAGE_SECRET = "SECRET_IN_MESSAGE socks5://127.0.0.1:10808"
_CAUSE_SECRET = "SECRET_CAUSE socks5://127.0.0.1:10808"
_OUTER_MESSAGE = "OUTER_MESSAGE_TEXT"


def _boom_with_local_secret() -> None:
    secret = _LOCAL_SECRET
    if secret:
        raise RuntimeError("boom")


def _raise_with_message() -> None:
    raise RuntimeError(_MESSAGE_SECRET)


def _raise_with_cause() -> None:
    try:
        raise OSError(_CAUSE_SECRET)
    except OSError as inner:
        raise RuntimeError(_OUTER_MESSAGE) from inner


def _logs(tmp_path: Path) -> tuple[str, str]:
    """PURPOSE: the full text of events.jsonl and newsagg.log after flushing the sinks."""
    logger.complete()
    return (
        (tmp_path / "events.jsonl").read_text(encoding="utf-8"),
        (tmp_path / "newsagg.log").read_text(encoding="utf-8"),
    )


def test_local_variable_values_never_reach_logs(tmp_path: Path) -> None:
    setup_logging(tmp_path)
    try:
        _boom_with_local_secret()
    except RuntimeError as exc:
        log_event("probe_failed", fn="f", block="b", level="ERROR", exc=exc)
    events, main = _logs(tmp_path)
    assert _LOCAL_SECRET not in events and _LOCAL_SECRET not in main, "diagnose=False hides locals"
    assert "boom" in main, "the exception text is kept in the ordinary log when exc_text=True"
    assert "_boom_with_local_secret" in main and "test_log_event.py" in main, "frames are kept"


def test_exc_text_false_hides_message_in_both_logs(tmp_path: Path) -> None:
    setup_logging(tmp_path)
    try:
        _raise_with_message()
    except RuntimeError as exc:
        log_event("probe_failed", fn="f", block="b", level="ERROR", exc=exc, exc_text=False)
    events, main = _logs(tmp_path)
    for text in (events, main):
        assert "SECRET_IN_MESSAGE" not in text and "10808" not in text
    assert "RuntimeError" in main and "_raise_with_message" in main, "type and frame are kept"
    assert "RuntimeError" in events and '"exc"' not in events


def test_exc_text_false_drops_cause_chain(tmp_path: Path) -> None:
    setup_logging(tmp_path)
    try:
        _raise_with_cause()
    except RuntimeError as exc:
        log_event("probe_failed", fn="f", block="b", level="ERROR", exc=exc, exc_text=False)
    events, main = _logs(tmp_path)
    for text in (events, main):
        assert "SECRET_CAUSE" not in text and "10808" not in text, "__cause__ text must not be written"
    assert _OUTER_MESSAGE not in main, "the message of the raised exception must not be written"
    assert "_raise_with_cause" in main


def test_exception_without_traceback_exc_text_false(tmp_path: Path) -> None:
    setup_logging(tmp_path)
    log_event(
        "probe_failed", fn="f", block="b", level="ERROR", exc=ValueError("SECRET_NO_TRACE"), exc_text=False
    )
    events, main = _logs(tmp_path)
    assert [json.loads(line)["exc_type"] for line in events.splitlines()] == ["ValueError"]
    assert "SECRET_NO_TRACE" not in events and "SECRET_NO_TRACE" not in main


def test_exception_without_traceback_exc_text_true(tmp_path: Path) -> None:
    setup_logging(tmp_path)
    log_event("probe_failed", fn="f", block="b", level="ERROR", exc=ValueError("no raise"))
    events, main = _logs(tmp_path)
    (event,) = [json.loads(line) for line in events.splitlines()]
    assert event["exc"] == "no raise" and "Traceback" not in main


class _Abort:
    name = StageName.GENERATE_PAGES

    async def run(self, ctx: StageContext) -> dict[str, int]:
        raise asyncio.CancelledError


async def test_stage_input_and_aborted(
    db: Database, settings: Settings, fake_llm: FakeLLM, tmp_path: Path
) -> None:
    setup_logging(tmp_path)
    day = date(2026, 9, 12)
    with db.session() as s:
        channel = ChannelRepository(s).upsert(ChannelInfo(tg_id=1, title="Канал"))
        raw = RawPost(
            tg_msg_id=1,
            posted_at=datetime(2026, 9, 12, 9, tzinfo=UTC),
            text="Банк России оставил ключевую ставку 16 процентов, инфляция устойчива",
            url="u1",
        )
        PostRepository(s).add_if_new(channel.id, raw, local_date=day, run_id=None)
    runner = PipelineRunner(
        settings,
        db,
        ProgressReporter(),
        stages=[EmbedPostsStage(), LabelPostsStage(), _Abort()],  # type: ignore[list-item]
    )
    with pytest.raises(asyncio.CancelledError):
        await runner.process_day(day, fake_llm, run_id=None)  # type: ignore[arg-type]
    events = _events(tmp_path)
    inputs = {e["stage"]: e for e in events if e["event"] == "stage_input"}
    assert inputs["embed_posts"]["pending"] == 1 and inputs["label"]["pending"] == 1
    aborted = [e for e in events if e["event"] == "stage_aborted"]
    assert len(aborted) == 1 and aborted[0]["exc_type"] == "CancelledError"
