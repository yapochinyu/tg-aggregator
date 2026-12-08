"""Загрузка только непрочитанного и отметка прочитанным в Telegram (ADR-0012) — без сети."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime

from sqlalchemy import func, select

from newsagg.config import Settings
from newsagg.pipeline.days import DayClock
from newsagg.pipeline.fetch import fetch_from_source
from newsagg.pipeline.progress import ProgressReporter
from newsagg.sources.base import ChannelInfo, RawPost
from newsagg.storage.db import Database
from newsagg.storage.models import Channel, Post


class FakeSource:
    """Источник с заданными сообщениями; записывает вызовы fetch и mark_read."""

    name = "fake"

    def __init__(self, channels: list[ChannelInfo], messages: dict[int, list[int]]) -> None:
        self.channels = channels
        self.messages = messages  # tg_id канала → id сообщений
        self.fetch_calls: list[tuple[int, int | None, int | None]] = []
        self.marked: list[tuple[int, int]] = []

    async def list_channels(self) -> list[ChannelInfo]:
        return self.channels

    async def fetch(
        self, channel: ChannelInfo, *, after_id: int | None, since: datetime, newest: int | None = None
    ) -> AsyncIterator[RawPost]:
        self.fetch_calls.append((channel.tg_id, after_id, newest))
        ids = sorted(i for i in self.messages[channel.tg_id] if i > (after_id or 0))
        if newest is not None:
            ids = ids[-newest:]
        for msg_id in ids:
            yield RawPost(
                tg_msg_id=msg_id,
                posted_at=datetime(2026, 9, 30, 22, tzinfo=UTC),
                text=f"пост {msg_id}",
                url=f"u/{msg_id}",
                last_msg_id=msg_id,
            )

    async def mark_read(self, channel: ChannelInfo, max_id: int) -> None:
        self.marked.append((channel.tg_id, max_id))


def _settings(settings: Settings, **telegram: object) -> Settings:
    tg = settings.app.telegram.model_copy(update={"unread_only": True, "mark_read": True, **telegram})
    return settings.model_copy(update={"app": settings.app.model_copy(update={"telegram": tg})})


async def _run(source: FakeSource, settings: Settings, db: Database) -> dict[str, int]:
    return await fetch_from_source(
        source,
        settings,
        db,
        DayClock.from_settings(settings),
        ProgressReporter(),
        run_id=None,  # type: ignore[arg-type]
    )


def _posts(db: Database) -> dict[int, list[int]]:
    with db.session() as s:
        rows = s.execute(
            select(Channel.tg_id, Post.tg_msg_id).join(Post, Post.channel_id == Channel.id)
        ).tuples()
        result: dict[int, list[int]] = {}
        for tg_id, msg_id in rows:
            result.setdefault(tg_id, []).append(msg_id)
        return {k: sorted(v) for k, v in result.items()}


async def test_reads_only_unread_and_marks_read(db: Database, settings: Settings) -> None:
    source = FakeSource(
        channels=[
            ChannelInfo(tg_id=1, title="A", username="a", unread_count=2, read_max_id=10),
            ChannelInfo(tg_id=2, title="B", username="b", unread_count=0, read_max_id=50),
        ],
        messages={1: [8, 9, 10, 11, 12], 2: [49, 50]},
    )
    counters = await _run(source, _settings(settings), db)

    assert _posts(db) == {1: [11, 12]}, "только непрочитанное (новее read_max_id)"
    assert [call[0] for call in source.fetch_calls] == [1], "канал без непрочитанного не запрашивается"
    assert source.marked == [(1, 12)]
    assert counters["channels_marked_read"] == 1


async def test_not_marked_read_when_more_unread_than_limit(db: Database, settings: Settings) -> None:
    source = FakeSource(
        channels=[ChannelInfo(tg_id=1, title="A", username="a", unread_count=5, read_max_id=0)],
        messages={1: [1, 2, 3, 4, 5]},
    )
    counters = await _run(source, _settings(settings, max_unread_per_channel=3), db)

    assert _posts(db) == {1: [3, 4, 5]}, "самые новые в пределах лимита"
    assert source.marked == [], "загружено не всё — прочитанным не отмечаем"
    assert counters["channels_partial"] == 1


async def test_mark_read_disabled_and_no_refetch_after_watermark(db: Database, settings: Settings) -> None:
    info = ChannelInfo(tg_id=1, title="A", username="a", unread_count=2, read_max_id=10)
    source = FakeSource(channels=[info], messages={1: [11, 12]})
    no_mark = _settings(settings, mark_read=False)
    await _run(source, no_mark, db)
    assert source.marked == []
    assert _posts(db) == {1: [11, 12]}

    # В Telegram по-прежнему не прочитано, но в базе уже есть — повторно не качаем
    await _run(source, no_mark, db)
    assert source.fetch_calls[-1] == (1, 12, 301), "лимит + 1: отличаем «ровно» от «больше»"
    with db.session() as s:
        assert s.scalar(select(func.count()).select_from(Post)) == 2


async def test_disabled_channel_and_run_limit(db: Database, settings: Settings) -> None:
    channels = [
        ChannelInfo(tg_id=n, title=f"C{n}", username=f"c{n}", unread_count=3, read_max_id=0)
        for n in (1, 2, 3)
    ]
    source = FakeSource(channels=channels, messages={1: [1, 2, 3], 2: [1, 2, 3], 3: [1, 2, 3]})
    await _run(source, _settings(settings, mark_read=False), db)  # занести каналы в базу
    with db.session() as s:
        s.scalar(select(Channel).where(Channel.tg_id == 2)).enabled = False  # type: ignore[union-attr]

    fresh = FakeSource(channels=channels, messages={1: [4, 5], 2: [4], 3: [4, 5, 6]})
    counters = await _run(fresh, _settings(settings, max_posts_per_run=2), db)
    assert [c[0] for c in fresh.fetch_calls] == [1], "после 2 постов — стоп; канал 2 выключен"
    assert counters["stopped_by_limit"] == 1


class AlbumSource(FakeSource):
    """Источник, где сообщения собраны в альбомы: список (первый id, число сообщений) по порядку.
    Окно newest режет по сообщениям, как Telethon; альбом, попавший в окно частично, даёт пост
    с меньшим n_messages.
    """

    def __init__(self, channels: list[ChannelInfo], albums: list[tuple[int, int]]) -> None:
        super().__init__(channels, {})
        self.albums = albums

    async def fetch(
        self, channel: ChannelInfo, *, after_id: int | None, since: datetime, newest: int | None = None
    ) -> AsyncIterator[RawPost]:
        self.fetch_calls.append((channel.tg_id, after_id, newest))
        flat = [
            (album, msg)
            for album, (first, size) in enumerate(self.albums)
            for msg in range(first, first + size)
            if msg > (after_id or 0)
        ]
        if newest is not None:
            flat = flat[-newest:]
        groups: dict[int, list[int]] = {}
        for album, msg in flat:
            groups.setdefault(album, []).append(msg)
        for msgs in groups.values():
            yield RawPost(
                tg_msg_id=msgs[0],
                posted_at=datetime(2026, 9, 30, 22, tzinfo=UTC),
                text=f"альбом {msgs[0]}",
                url=f"u/{msgs[0]}",
                last_msg_id=msgs[-1],
                n_messages=len(msgs),
            )


async def test_album_exactly_limit_is_complete_and_marked(db: Database, settings: Settings) -> None:
    # Непрочитанное: альбом из двух сообщений (11, 12) и одиночное 13 — ровно лимит 3 сообщения
    info = ChannelInfo(tg_id=1, title="A", username="a", unread_count=3, read_max_id=10)
    source = AlbumSource([info], albums=[(11, 2), (13, 1)])
    counters = await _run(source, _settings(settings, max_unread_per_channel=3), db)
    assert _posts(db) == {1: [11, 13]}
    assert source.marked == [(1, 13)], "лимит в сообщениях: альбом из двух считается двумя"
    assert counters.get("channels_partial", 0) == 0


async def test_album_cut_at_limit_boundary_is_dropped_whole(db: Database, settings: Settings) -> None:
    # Непрочитанное: 11, альбом (12, 13), 14, альбом (15, 16) — 6 сообщений при лимите 3
    info = ChannelInfo(tg_id=1, title="A", username="a", unread_count=6, read_max_id=10)
    source = AlbumSource([info], albums=[(11, 1), (12, 2), (14, 1), (15, 2)])
    counters = await _run(source, _settings(settings, max_unread_per_channel=3), db)
    # Окно limit+1 = 4 сообщения: 13 (хвост альбома 12-13), 14, 15, 16. Хвост альбома 12-13 не влезает
    # в лимит и отбрасывается, а не сохраняется обрезанным.
    assert _posts(db) == {1: [14, 15]}, "самые новые посты в пределах лимита, альбом не режется"
    assert source.marked == []
    assert counters["channels_partial"] == 1
