"""MODULE_CONTRACT: pipeline/fetch.py
PURPOSE: loads new posts from Telegram into the database (DESIGN §5.2, §7, ADR-0012). Two modes, set by
    telegram.unread_only in config/app.yaml.
    Unread only (default): each channel gives only messages newer than the last one read in Telegram;
    channels without unread messages are not requested. With telegram.mark_read on, a channel is marked read
    in Telegram after its posts are saved to the database, and only if all of its unread messages were loaded.
    History: new channels get the last initial_backfill_days days; known channels get everything newer than
    the watermark last_message_id. History posts are saved in batches; the watermark moves after
    each batch,
    so an interrupted load resumes where it stopped. Unread mode saves each channel in one call.
    FetchOptions limits the load for checks on a live account.
LINKS: DESIGN §5.2, DESIGN §7, ADR-0012, sources.telegram.TelegramSource, pipeline.runner.PipelineRunner
KEYWORDS: fetch, unread_only, mark_read, watermark, backfill, batches, FetchOptions, read-only Telegram
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from newsagg.config import Settings, TelegramConfig
from newsagg.logging_setup import log_event
from newsagg.pipeline.days import DayClock
from newsagg.pipeline.progress import ProgressReporter
from newsagg.sources.base import ChannelInfo, RawPost, Source
from newsagg.sources.telegram import TelegramSource
from newsagg.storage.db import Database
from newsagg.storage.repositories import ChannelRepository, PostRepository

BATCH_SIZE = 100


@dataclass(frozen=True)
class FetchOptions:
    """PURPOSE: limits of one fetch, for careful first runs on a live account (CLI --fetch-days,
    --only-channels, --max-channels).
    """

    days: int | None = None  # history depth for new channels; None - from config
    only_channels: frozenset[str] = field(default_factory=frozenset)  # @names; empty - all channels
    max_channels: int | None = None


def select_channels(channels: list[ChannelInfo], options: FetchOptions) -> list[ChannelInfo]:
    """PURPOSE: keep the channels that match options.only_channels (usernames, case-insensitive, with or
    without '@'), then cut the list to options.max_channels.
    """
    wanted = {name.lower().lstrip("@") for name in options.only_channels}
    selected = [c for c in channels if not wanted or (c.username or "").lower() in wanted]
    if options.max_channels is not None:
        selected = selected[: options.max_channels]
    return selected


def make_source(settings: Settings, *, wait_for_session: bool = True) -> TelegramSource:
    """PURPOSE: build the Telegram source from settings.
    Raises:
        RuntimeError: TG_API_ID or TG_API_HASH is missing from .env.
    """
    secrets = settings.secrets
    if not (secrets.tg_api_id and secrets.tg_api_hash):
        raise RuntimeError("TG_API_ID/TG_API_HASH не заданы в .env")
    tg = settings.app.telegram
    return TelegramSource(
        secrets.tg_api_id,
        secrets.tg_api_hash,
        settings.telegram_session_path,
        pause_between_channels_sec=tg.pause_between_channels_sec,
        flood_sleep_threshold_sec=tg.flood_sleep_threshold_sec,
        proxy=tg.proxy,
        connect_timeout_sec=tg.connect_timeout_sec,
        wait_for_session=wait_for_session,
    )


async def list_channels(settings: Settings) -> list[ChannelInfo]:
    """PURPOSE: channels of the account's subscriptions, without reading posts
    (CLI `newsagg telegram-channels`).
    Raises:
        RuntimeError: Telegram keys are missing (raised by make_source).
    """
    async with make_source(settings) as source:
        return await source.list_channels()


async def fetch_new_posts(
    settings: Settings,
    db: Database,
    clock: DayClock,
    progress: ProgressReporter,
    run_id: int,
    options: FetchOptions | None = None,
) -> dict[str, int]:
    """PURPOSE: fetch new posts from Telegram; without Telegram keys nothing is loaded
    and {"skipped": 1} is returned.
    Returns:
        {"skipped": 1} without Telegram keys; otherwise the counters of fetch_from_source.
    Raises:
        Any Telegram error propagates; PipelineRunner.run catches it and still processes
        the posts already loaded.
    """
    secrets = settings.secrets
    # START_BLOCK: check_secrets
    if not (secrets.tg_api_id and secrets.tg_api_hash):
        log_event(
            "telegram_keys_missing",
            fn="fetch_new_posts",
            block="check_secrets",
            level="WARNING",
            expect="TG_API_ID and TG_API_HASH set in .env; fetch skipped",
        )
        return {"skipped": 1}
    # END_BLOCK: check_secrets
    async with make_source(settings) as source:
        return await fetch_from_source(source, settings, db, clock, progress, run_id, options)


async def fetch_from_source(
    source: Source,
    settings: Settings,
    db: Database,
    clock: DayClock,
    progress: ProgressReporter,
    run_id: int,
    options: FetchOptions | None = None,
) -> dict[str, int]:
    """PURPOSE: load new posts from an already open source; split out so tests can run without Telegram.
    INVARIANTS: `since` is the start of the user day (today minus the backfill days) in UTC; the source
        ignores it in unread_only mode, where only unread messages are read. Channels with enabled False are
        counted in channels_disabled and skipped; with unread_only only channels with unread_count > 0 are
        requested; max_posts_per_run is checked before each channel - when it is reached, stopped_by_limit
        is set and the rest waits for the next run.
    RATIONALE: the limit is checked between channels, so the last channel is loaded in full and the total can
        exceed the limit by that channel's posts.
    Returns:
        Counters. `channels` is present once the loop reached a channel; `posts` (new posts saved) is present
        once an enabled channel was loaded, even when its value is 0; `channels_disabled` only when a
        disabled channel was met; `stopped_by_limit` only when the limit stopped the loop; `channels_partial`
        and `channels_marked_read` only in unread_only mode, when they happen.
    """
    options = options or FetchOptions()
    tg = settings.app.telegram
    backfill_days = options.days if options.days is not None else settings.app.initial_backfill_days
    since = clock.day_start_utc(clock.today() - timedelta(days=backfill_days))
    counters: Counter[str] = Counter()

    # START_BLOCK: load_channels
    channels = select_channels(await source.list_channels(), options)
    if tg.unread_only:
        channels = [c for c in channels if (c.unread_count or 0) > 0]
    log_event("channels_selected", fn="fetch_from_source", block="load_channels", channels=len(channels))
    # END_BLOCK: load_channels

    # START_BLOCK: fetch_channels
    for index, info in enumerate(channels, start=1):
        if tg.max_posts_per_run and counters["posts"] >= tg.max_posts_per_run:
            counters["stopped_by_limit"] = 1
            log_event(
                "posts_limit_reached",
                fn="fetch_from_source",
                block="fetch_channels",
                limit=tg.max_posts_per_run,
                posts=counters["posts"],
            )
            break
        progress.update(message=f"Telegram: {info.title}", current=index, total=len(channels))
        with db.session() as s:
            channel = ChannelRepository(s).upsert(info)
            channel_id, watermark, enabled = channel.id, channel.last_message_id, channel.enabled
        counters["channels"] += 1
        if not enabled:
            counters["channels_disabled"] += 1
            continue

        if tg.unread_only:
            await _fetch_unread(source, db, clock, info, channel_id, watermark, run_id, since, tg, counters)
        else:
            counters["posts"] += await _fetch_batches(
                source, db, clock, info, channel_id, run_id, after_id=watermark, since=since
            )
    # END_BLOCK: fetch_channels

    # START_BLOCK: finish_fetch
    log_event("fetch_finished", fn="fetch_from_source", block="finish_fetch", counters=dict(counters))
    # END_BLOCK: finish_fetch
    return dict(counters)


async def _fetch_unread(
    source: Source,
    db: Database,
    clock: DayClock,
    info: ChannelInfo,
    channel_id: int,
    watermark: int | None,
    run_id: int,
    since: datetime,
    tg: TelegramConfig,
    counters: Counter[str],
) -> None:
    """PURPOSE: unread posts of one channel - load, save to the database, then mark the channel read
    in Telegram if mark_read is on and all unread messages were loaded.
    INVARIANTS: the Telegram mark is set strictly after _save; at most max_unread_per_channel newest messages
        are saved; the request asks for limit + 1 messages, so complete means "at most limit unread messages
        exist" (messages <= limit); a channel with more unread messages (messages > limit) is saved with its
        newest posts only, counted in channels_partial and not marked read; a channel with exactly the limit
        is complete and is marked read.
    RATIONALE: the extra message in the request is what tells "exactly limit" from "more than limit";
        the count is in messages (RawPost.n_messages), the same unit as Telethon's limit, so an album
        counts for all of its messages.
    """
    # RATIONALE: max - if a previous run saved posts but did not mark them read (mark_read is off,
    # or it failed), they are not downloaded again.
    # START_BLOCK: save_and_mark_read
    after_id = max(info.read_max_id or 0, watermark or 0)
    limit = tg.max_unread_per_channel
    raw_posts: list[RawPost] = [
        raw async for raw in source.fetch(info, after_id=after_id, since=since, newest=limit + 1)
    ]
    messages = sum(p.n_messages for p in raw_posts)
    complete = messages <= limit
    posts = raw_posts if complete else _newest_within(raw_posts, limit)
    counters["posts"] += _save(db, clock, channel_id, info, posts, run_id)
    if not complete:
        counters["channels_partial"] += 1
        log_event(
            "unread_channel_partial",
            fn="_fetch_unread",
            block="save_and_mark_read",
            level="WARNING",
            channel_id=channel_id,
            limit=limit,
            messages=messages,
            expect="channel is not marked read: more unread than the limit, only the newest were saved",
        )
    if tg.mark_read and complete and posts:
        max_id = max(p.last_msg_id or p.tg_msg_id for p in posts)
        await source.mark_read(info, max_id)
        counters["channels_marked_read"] += 1
    # END_BLOCK: save_and_mark_read


def _newest_within(posts: list[RawPost], limit: int) -> list[RawPost]:
    """PURPOSE: keep the newest whole posts whose messages fit into limit (counted in messages, not posts).
    INVARIANTS: returns posts oldest-first; a post is never split, so an album is kept whole or dropped;
        the scan stops at the first post that does not fit, so the kept posts are a contiguous newest suffix.
    RATIONALE: called only when the request returned more than limit messages. The source window is cut by
        message count, so the oldest post may be an album with its head missing from the window; that post
        can never fit (the total already exceeds limit), so it is dropped here, not saved half-empty.
    """
    kept: list[RawPost] = []
    used = 0
    for raw in reversed(posts):
        if used + raw.n_messages > limit:
            break
        kept.append(raw)
        used += raw.n_messages
    kept.reverse()
    return kept


async def _fetch_batches(
    source: Source,
    db: Database,
    clock: DayClock,
    info: ChannelInfo,
    channel_id: int,
    run_id: int,
    *,
    after_id: int | None,
    since: datetime,
) -> int:
    """PURPOSE: history mode for one channel: save posts in batches of BATCH_SIZE (the watermark moves after
    each batch); returns the number of new posts saved.
    """
    saved = 0
    batch: list[RawPost] = []
    async for raw in source.fetch(info, after_id=after_id, since=since):
        batch.append(raw)
        if len(batch) >= BATCH_SIZE:
            saved += _save(db, clock, channel_id, info, batch, run_id)
            batch = []
    return saved + _save(db, clock, channel_id, info, batch, run_id)


def _save(
    db: Database, clock: DayClock, channel_id: int, info: ChannelInfo, batch: list[RawPost], run_id: int
) -> int:
    """PURPOSE: save a batch of posts (only new ones are added) and move the channel watermark to the newest
    message of the batch, in one database session; returns the number of new posts.
    """
    if not batch:
        return 0
    saved = 0
    # START_BLOCK: save_batch
    with db.session() as s:
        posts = PostRepository(s)
        for raw in batch:
            if posts.add_if_new(channel_id, raw, local_date=clock.local_date(raw.posted_at), run_id=run_id):
                saved += 1
        ChannelRepository(s).set_watermark(channel_id, max(r.last_msg_id or r.tg_msg_id for r in batch))
    log_event(
        "posts_saved", fn="_save", block="save_batch", level="DEBUG", channel_id=channel_id, saved=saved
    )
    # END_BLOCK: save_batch
    return saved
