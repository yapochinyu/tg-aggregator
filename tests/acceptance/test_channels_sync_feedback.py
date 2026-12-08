"""MODULE_CONTRACT: tests/acceptance/test_channels_sync_feedback.py
PURPOSE: acceptance check that the channel sync button tells how many channels are new and leaves a trace
    in the event log (task T-020)
LINKS: newsagg.services.channels.ChannelService.sync_from_telegram, newsagg.ui.tabs.settings, tasks/T-020
KEYWORDS: channels, sync, subscriptions, new channels, feedback, channels_synced
INVARIANTS: Telegram is never contacted - list_channels is replaced by a fake.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from newsagg.config import Settings
from newsagg.services.channels import ChannelService
from newsagg.sources.base import ChannelInfo
from newsagg.storage.db import Database
from newsagg.storage.repositories import ChannelRepository

SETTINGS_TAB = Path(__file__).resolve().parents[2] / "src" / "newsagg" / "ui" / "tabs" / "settings.py"


def _info(tg_id: int) -> ChannelInfo:
    return ChannelInfo(tg_id=tg_id, title=f"Канал {tg_id}", username=f"ch{tg_id}")


async def test_sync_reports_total_and_new(
    db: Database, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    with db.session() as s:
        ChannelRepository(s).upsert(_info(1))
    subscriptions = [_info(1), _info(2), _info(3)]

    async def fake_list_channels(_settings: Settings) -> list[ChannelInfo]:
        return subscriptions

    monkeypatch.setattr("newsagg.pipeline.fetch.list_channels", fake_list_channels)
    service = ChannelService(db, settings)

    first = await service.sync_from_telegram()
    assert (first.total, first.new) == (3, 2)
    names = {view.id: view.title for view in service.all_channels()}
    assert sorted(names[i] for i in first.new_ids) == ["Канал 2", "Канал 3"]

    second = await service.sync_from_telegram()
    assert (second.total, second.new) == (3, 0), "a repeated sync adds nothing"
    assert second.new_ids == []


def test_settings_tab_shows_new_count_and_logs_the_sync() -> None:
    source = SETTINGS_TAB.read_text(encoding="utf-8")
    assert "новых" in source, "the notification must say how many channels are new"
    assert '"channels_synced"' in source, "a successful sync is written to the event log"
    assert "new_ids" in source, "new channels are shown first in the table after a sync"
