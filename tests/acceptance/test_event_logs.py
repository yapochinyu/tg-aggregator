"""MODULE_CONTRACT: tests/acceptance/test_event_logs.py
PURPOSE: acceptance check of structured agent logs — one JSON event per line in logs/events.jsonl (T-007/008)
LINKS: newsagg.logging_setup.log_event, newsagg.logging_setup.setup_logging, newsagg.pipeline.runner
KEYWORDS: structured logs, events.jsonl, log_event, mod fn block event, START_BLOCK
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from loguru import logger

from newsagg.config import Settings
from newsagg.pipeline.progress import ProgressReporter
from newsagg.pipeline.runner import PipelineRunner
from newsagg.processors.embeddings import EmbedPostsStage
from newsagg.processors.labeling import LabelPostsStage
from newsagg.processors.matching import MatchPostsStage
from newsagg.processors.pages import GeneratePagesStage
from newsagg.processors.tags import NormalizeTagsStage
from newsagg.sources.base import ChannelInfo, RawPost
from newsagg.storage.db import Database
from newsagg.storage.repositories import ChannelRepository, PostRepository
from tests.conftest import FakeLLM

SRC_ROOT = Path(__file__).resolve().parents[2] / "src"
SRC = SRC_ROOT / "newsagg"
DAY = date(2026, 9, 12)
TEXTS = [
    (9, "Банк России оставил ключевую ставку 16 процентов, инфляция остаётся устойчивой"),
    (11, "Банк России ключевую ставку 16 процентов оставил: Набиуллина говорит, инфляция устойчива"),
    (13, "Открылась выставка импрессионистов из частных коллекций в Пушкинском музее"),
]
REQUIRED = ("mod", "fn", "block", "event")
FREE_TEXT_LOG = re.compile(r"\blogger\.(trace|debug|info|success|warning|error|exception|critical|log)\(")
# T-007 converts the pipeline, T-008 converts everything else.
LOG_GROUPS = {"pipeline_processors": ("pipeline/", "processors/"), "rest": ()}


@pytest.fixture
def events_file(settings: Settings) -> Iterator[Path]:
    from newsagg.logging_setup import setup_logging

    setup_logging(settings.logs_dir)
    yield settings.logs_dir / "events.jsonl"
    logger.remove()


def read_events(path: Path) -> list[dict[str, Any]]:
    """PURPOSE: parsed events; fails if any line is not a JSON object with the required fields."""
    assert path.exists(), f"{path.name} was not created by setup_logging"
    events = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        event = json.loads(line)
        missing = [k for k in REQUIRED if not isinstance(event.get(k), str) or not event[k]]
        assert not missing, f"line {n}: missing fields {missing}: {line}"
        events.append(event)
    return events


async def test_pipeline_run_writes_structured_events(
    db: Database, settings: Settings, fake_llm: FakeLLM, events_file: Path
) -> None:
    with db.session() as s:
        channel = ChannelRepository(s).upsert(ChannelInfo(tg_id=1, title="Канал"))
        for n, (hour, text) in enumerate(TEXTS, start=1):
            raw = RawPost(
                tg_msg_id=n, posted_at=datetime(2026, 9, 12, hour, tzinfo=UTC), text=text, url=f"u{n}"
            )
            PostRepository(s).add_if_new(channel.id, raw, local_date=DAY, run_id=None)

    stages = [
        EmbedPostsStage(),
        LabelPostsStage(),
        NormalizeTagsStage(),
        MatchPostsStage(),
        GeneratePagesStage(),
    ]
    runner = PipelineRunner(settings, db, ProgressReporter(), stages=stages)
    await runner.process_day(DAY, fake_llm, run_id=None)  # type: ignore[arg-type]
    logger.complete()

    events = read_events(events_file)
    for stage in stages:
        name = str(getattr(stage.name, "value", stage.name))
        for kind in ("stage_started", "stage_finished"):
            hits = [e for e in events if e["event"] == kind and e.get("stage") == name]
            assert len(hits) == 1, f"expected exactly one {kind} for stage {name}, got {len(hits)}"
    finished = [e for e in events if e["event"] == "stage_finished"]
    assert all(e.get("day") == DAY.isoformat() and "counters" in e for e in finished)

    # The `block` field must point at a real START_BLOCK marker in the module that logged the event.
    for event in events:
        module_file = SRC_ROOT / (event["mod"].replace(".", "/") + ".py")
        assert module_file.exists(), f"mod {event['mod']} is not a newsagg module"
        marker = f"# START_BLOCK: {event['block']}"
        assert marker in module_file.read_text(encoding="utf-8"), f"{event['mod']}: no '{marker}'"


def test_log_event_is_one_json_line(events_file: Path) -> None:
    from newsagg.logging_setup import log_event

    log_event("probe", fn="test", block="probe", posts=3, note="строка\nс переносом", expect="one line")
    try:
        raise ValueError("boom")
    except ValueError as exc:
        log_event("probe_failed", fn="test", block="probe", level="ERROR", exc=exc)
    logger.complete()

    raw = events_file.read_text(encoding="utf-8")
    lines = raw.splitlines()
    assert len(lines) == 2, f"two events must give two lines, got {len(lines)}"
    first, second = (json.loads(line) for line in lines)
    assert first["event"] == "probe" and first["posts"] == 3 and first["expect"] == "one line"
    assert "строка" in raw, "non-ASCII text must be written as is (ensure_ascii=False)"
    assert second["event"] == "probe_failed" and "boom" in second["exc"]
    assert first["mod"] == second["mod"] == __name__, "mod must be the calling module"


@pytest.mark.parametrize("group", list(LOG_GROUPS))
def test_no_free_text_logs(group: str) -> None:
    pipeline_dirs = LOG_GROUPS["pipeline_processors"]
    offenders = []
    for path in sorted(SRC.rglob("*.py")):
        rel = path.relative_to(SRC).as_posix()
        in_pipeline = rel.startswith(pipeline_dirs)
        if rel == "logging_setup.py" or in_pipeline != (group == "pipeline_processors"):
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if FREE_TEXT_LOG.search(line):
                offenders.append(f"{rel}:{n}: {line.strip()}")
    assert not offenders, "use log_event instead of free-text logger calls:\n" + "\n".join(offenders)
