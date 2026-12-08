"""MODULE_CONTRACT: sources/telegram.py
PURPOSE: Telegram source via Telethon on the main account, read-only except mark-read (ADR-0002, ADR-0012,
    DESIGN §5.2) - reads posts of the broadcast channels the account follows; optional proxy.
LINKS: ADR-0002, ADR-0012, DESIGN §5.2, sources.base.Source, pipeline.fetch
INVARIANTS: the only write to the account is `mark_read` (send_read_acknowledge), besides the one-time
    interactive login (`interactive_login`, which authorizes the session); the code never joins
    channels, sends messages or sets reactions; every `fetch` ends with a pause of
    pause_between_channels_sec; FloodWait below flood_sleep_threshold is handled by Telethon; the session
    file gives full account access and lives in `data/` (outside git); connection verifies authorization
    with a fresh API call on direct then optional proxy route; a per-path thread lock protects the SQLite
    session across UI and background event loops.
KEYWORDS: telethon, telegram, read-only, mark read, proxy, socks5, FloodWait, albums, grouped_id,
    broadcast channels, session
Login is typed by the user in the console: `newsagg telegram-login`.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from telethon import TelegramClient
from telethon.tl.types import Channel as TgChannel
from telethon.tl.types import Message, MessageEntityTextUrl, MessageEntityUrl, PeerChannel

from newsagg.logging_setup import log_event
from newsagg.sources.base import ChannelInfo, RawPost

_MEDIA_NAMES = {
    "MessageMediaPhoto": "photo",
    "MessageMediaDocument": "document",
    "MessageMediaWebPage": "webpage",
    "MessageMediaPoll": "poll",
    "MessageMediaGeo": "geo",
    "MessageMediaContact": "contact",
}

_session_locks: dict[str, threading.Lock] = {}
_session_locks_guard = threading.Lock()


def _session_lock(path: Path) -> threading.Lock:
    """Return the process-wide lock for Telethon's normalized SQLite filename."""
    filename = str(path.resolve())
    if not filename.endswith(".session"):
        filename += ".session"
    key = filename.casefold()
    with _session_locks_guard:
        return _session_locks.setdefault(key, threading.Lock())


class TelegramNotAuthorizedError(RuntimeError):
    """PURPOSE: there is no authorized session - the user must run `newsagg telegram-login`."""


class TelegramSessionBusyError(RuntimeError):
    """PURPOSE: report that another Telegram operation currently owns the session."""


def parse_proxy(value: str | None) -> dict[str, Any] | None:
    """PURPOSE: convert the proxy string from config into the `proxy` argument of Telethon.
    INVARIANTS: accepts socks5, socks4 and http schemes; host and port are required; username and password
        are passed on when present.

    Args:
        value: `socks5://127.0.0.1:10808`, `socks4://...`, `http://...`, or None.

    Returns:
        A dict for Telethon, or None if no proxy is set.

    Raises:
        ValueError: unsupported scheme, or no host or port in the address.
    """
    if not value:
        return None
    try:
        parsed = urlparse(value)
        port = parsed.port
    except ValueError:
        raise ValueError("Некорректный адрес прокси Telegram") from None
    scheme = parsed.scheme.lower()
    if scheme not in ("socks5", "socks4", "http"):
        raise ValueError("Для прокси Telegram нужен socks5://, socks4:// или http://")
    if not parsed.hostname or not port:
        raise ValueError("В адресе прокси Telegram нужен хост и порт")
    proxy: dict[str, Any] = {"proxy_type": scheme, "addr": parsed.hostname, "port": port}
    if parsed.username:
        proxy["username"] = unquote(parsed.username)
    if parsed.password:
        proxy["password"] = unquote(parsed.password)
    return proxy


def _routes(value: str | None) -> list[tuple[str, dict[str, Any] | None]]:
    proxy = parse_proxy(value)
    return [("direct", None), ("proxy", proxy)] if proxy else [("direct", None)]


class TelegramSource:
    """PURPOSE: reads posts from every broadcast channel the account follows; read-only except mark_read.
    INVARIANTS: use it only inside `async with`; route attempts include connect and fresh get_me under the
        configured timeout; only network failures trigger direct-to-proxy fallback; every failed client is
        disconnected and session ownership is held until disconnect completes.
    """

    name = "telegram"

    def __init__(
        self,
        api_id: int,
        api_hash: str,
        session_path: Path,
        *,
        pause_between_channels_sec: float = 1.0,
        flood_sleep_threshold_sec: int = 120,
        proxy: str | None = None,
        connect_timeout_sec: float = 8.0,
        wait_for_session: bool = True,
    ) -> None:
        self._api_id = api_id
        self._api_hash = api_hash
        self._session_path = session_path
        self._pause = pause_between_channels_sec
        self._flood_threshold = flood_sleep_threshold_sec
        self._routes = _routes(proxy)
        self._connect_timeout = connect_timeout_sec
        self._client: TelegramClient | None = None
        self._route: str | None = None
        self._session_lock = _session_lock(session_path)
        self._wait_for_session = wait_for_session
        self._owns_session = False

    async def __aenter__(self) -> TelegramSource:
        if not self._wait_for_session:
            if not self._session_lock.acquire(blocking=False):
                raise TelegramSessionBusyError("идёт работа с Telegram")
        else:
            while not self._session_lock.acquire(blocking=False):
                await asyncio.sleep(0.05)
        self._owns_session = True
        try:
            self._session_path.parent.mkdir(parents=True, exist_ok=True)
            # START_BLOCK: connect_routes
            last_error: Exception | None = None
            for route, proxy in self._routes:
                client = TelegramClient(
                    str(self._session_path),
                    self._api_id,
                    self._api_hash,
                    flood_sleep_threshold=self._flood_threshold,
                    proxy=proxy,
                )
                try:
                    async with asyncio.timeout(self._connect_timeout):
                        await client.connect()
                        if await client.get_me() is None:
                            raise TelegramNotAuthorizedError(
                                "Нет входа в Telegram: выполните `newsagg telegram-login`"
                            )
                except (OSError, ConnectionError, TimeoutError) as exc:
                    last_error = exc
                    await _disconnect_client(client)
                    log_event(
                        "telegram_route_failed",
                        fn="__aenter__",
                        block="connect_routes",
                        level="WARNING",
                        route=route,
                        exc_type=type(exc).__name__,
                    )
                    continue
                except BaseException:
                    await _disconnect_client(client)
                    raise
                self._client = client
                self._route = route
                log_event(
                    "telegram_route_connected",
                    fn="__aenter__",
                    block="connect_routes",
                    level="INFO",
                    route=route,
                )
                return self
            # END_BLOCK: connect_routes
            hint = "напрямую и через прокси" if len(self._routes) > 1 else "при прямом подключении"
            raise ConnectionError(f"Telegram не отвечает {hint}") from last_error
        except BaseException:
            self._release_session()
            raise

    async def __aexit__(self, *_exc: object) -> None:
        try:
            if self._client is not None:
                await _disconnect_client(self._client)
                self._client = None
        finally:
            self._release_session()

    @property
    def route(self) -> str | None:
        """PURPOSE: identify the route that passed Telegram's authorized API probe."""
        return self._route

    def _release_session(self) -> None:
        if self._owns_session:
            self._owns_session = False
            self._session_lock.release()

    @property
    def client(self) -> TelegramClient:
        if self._client is None:
            raise RuntimeError("TelegramSource используется вне `async with`")
        return self._client

    async def list_channels(self) -> list[ChannelInfo]:
        """PURPOSE: the account's broadcast channels, with their unread state from Telegram.
        INVARIANTS: only dialogs whose entity is a broadcast channel are returned; read-only (no joins).
        """
        channels = []
        async for dialog in self.client.iter_dialogs():
            entity = dialog.entity
            if isinstance(entity, TgChannel) and entity.broadcast:
                channels.append(
                    ChannelInfo(
                        tg_id=entity.id,
                        username=entity.username,
                        title=dialog.name or entity.title,
                        unread_count=dialog.unread_count,
                        read_max_id=getattr(dialog.dialog, "read_inbox_max_id", None),
                    )
                )
        return channels

    async def fetch(
        self,
        channel: ChannelInfo,
        *,
        after_id: int | None,
        since: datetime,
        newest: int | None = None,
    ) -> AsyncIterator[RawPost]:
        """PURPOSE: stream one channel's posts from oldest to newest; albums are merged into one RawPost.
        INVARIANTS: `since` is ignored when `newest` is set; the pipeline passes `newest` only in
            unread_only mode. With `newest` set, reads the newest `newest` messages with id greater than
            after_id (the min_id bound applies only if after_id is truthy); when after_id is 0 (no read state
            and no watermark) that means the newest messages of the channel with no date bound at all. Without
            `newest`, reads messages with id greater than after_id, or, if after_id is falsy, messages
            from `since` on; non-Message entries (service messages) are skipped; consecutive messages with
            the same grouped_id form one post; the generator always sleeps pause_between_channels_sec at the
            end, when the consumer iterates to the end.

        Args:
            channel: the channel.
            after_id: take messages newer than this id.
            since: lower time bound used only when `newest` is None and after_id is falsy.
            newest: if set - at most this many newest messages.

        Yields:
            Posts from oldest to newest.
        """
        # START_BLOCK: build_query
        entity = await self.client.get_input_entity(PeerChannel(channel.tg_id))
        kwargs: dict[str, Any] = {}
        if newest is not None:
            # The newest `newest` messages newer than after_id (Telethon returns them newest first)
            kwargs["limit"] = newest
            if after_id:
                kwargs["min_id"] = after_id
        else:
            kwargs["reverse"] = True
            if after_id:
                kwargs["min_id"] = after_id
            else:
                kwargs["offset_date"] = since

        # END_BLOCK: build_query
        # START_BLOCK: group_albums
        messages = [m async for m in self.client.iter_messages(entity, **kwargs) if isinstance(m, Message)]
        if newest is not None:
            messages.reverse()  # the caller needs oldest-first order

        group: list[Message] = []
        for msg in messages:
            if group and (msg.grouped_id is None or msg.grouped_id != group[0].grouped_id):
                yield _to_raw_post(group, channel)
                group = []
            group.append(msg)
            if msg.grouped_id is None:
                yield _to_raw_post(group, channel)
                group = []
        if group:
            yield _to_raw_post(group, channel)
        # END_BLOCK: group_albums
        await asyncio.sleep(self._pause)

    async def mark_read(self, channel: ChannelInfo, max_id: int) -> None:
        """PURPOSE: mark the channel's messages up to `max_id` as read in Telegram (ADR-0012).
        INVARIANTS: the only write to the account. `pipeline.fetch` calls it only after the posts are saved,
            only when `telegram.mark_read` is on, and only when the whole unread backlog was loaded.
        """
        entity = await self.client.get_input_entity(PeerChannel(channel.tg_id))
        await self.client.send_read_acknowledge(entity, max_id=max_id)


async def _disconnect_client(client: TelegramClient) -> None:
    """Finish Telethon cleanup before allowing another owner to use the SQLite session."""
    task = asyncio.ensure_future(client.disconnect())
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            if task.cancelled():
                raise
            cancelled = True
    task.result()
    if cancelled:
        raise asyncio.CancelledError


def _to_raw_post(messages: list[Message], channel: ChannelInfo) -> RawPost:
    """PURPOSE: merge an album's messages (or one message) into one RawPost.
    INVARIANTS: text parts are joined by blank lines; the post id and date are those of the first message;
        `url` is https://t.me/<username>/<id> for a public channel, else https://t.me/c/<tg_id>/<id>.
    """
    first = messages[0]
    texts = [m.message for m in messages if m.message]
    # START_BLOCK: collect_links
    links: dict[str, None] = {}
    anchors: list[tuple[str, str]] = []
    for m in messages:
        for entity, entity_text in m.get_entities_text() or []:
            if isinstance(entity, MessageEntityTextUrl):
                links.setdefault(entity.url, None)
                anchors.append((entity_text, entity.url))
            elif isinstance(entity, MessageEntityUrl):
                links.setdefault(entity_text, None)
                anchors.append((entity_text, entity_text))
    # END_BLOCK: collect_links
    # START_BLOCK: build_post
    media = next((m.media for m in messages if m.media is not None), None)
    media_type = _MEDIA_NAMES.get(type(media).__name__, type(media).__name__) if media else None
    fwd_from = None
    if first.fwd_from is not None:
        fwd_from = first.fwd_from.from_name or (
            str(first.fwd_from.from_id) if first.fwd_from.from_id else None
        )
    if channel.username:
        url = f"https://t.me/{channel.username}/{first.id}"
    else:
        url = f"https://t.me/c/{channel.tg_id}/{first.id}"
    return RawPost(
        tg_msg_id=first.id,
        posted_at=first.date,
        text="\n\n".join(texts),
        url=url,
        last_msg_id=max(m.id for m in messages),
        links=tuple(links),
        link_anchors=tuple(anchors),
        media_type=media_type,
        views=first.views,
        forwards=first.forwards,
        fwd_from=fwd_from,
        grouped_id=first.grouped_id,
        n_messages=len(messages),
    )
    # END_BLOCK: build_post


async def interactive_login(
    api_id: int,
    api_hash: str,
    session_path: Path,
    *,
    proxy: str | None = None,
    connect_timeout_sec: float = 8.0,
) -> str:
    """PURPOSE: first login in the console - the user types the phone, the code and the 2FA password.
    INVARIANTS: choose the route before requesting credentials; keep the session lock until disconnect;
        the INFO event `telegram_login_done` carries no fields.

    Returns:
        The display name of the signed-in account (shown to the user by the CLI, never logged).
    """
    lock = _session_lock(session_path)
    if not lock.acquire(blocking=False):
        raise TelegramSessionBusyError("Сессия Telegram занята. Повторите вход после завершения операции.")
    try:
        session_path.parent.mkdir(parents=True, exist_ok=True)
        client = await _connect_for_login(api_id, api_hash, session_path, _routes(proxy), connect_timeout_sec)
        try:
            # START_BLOCK: sign_in
            await client.start()
            me = await client.get_me()
            name = " ".join(filter(None, [getattr(me, "first_name", None), getattr(me, "last_name", None)]))
            log_event("telegram_login_done", fn="interactive_login", block="sign_in")
            return name
            # END_BLOCK: sign_in
        finally:
            await _disconnect_client(client)
    finally:
        lock.release()


async def _connect_for_login(
    api_id: int,
    api_hash: str,
    path: Path,
    routes: list[tuple[str, dict[str, Any] | None]],
    timeout: float,
) -> TelegramClient:
    for _, proxy in routes:
        client = TelegramClient(str(path), api_id, api_hash, proxy=proxy)
        try:
            async with asyncio.timeout(timeout):
                await client.connect()
                await client.get_me()  # A missing account here is expected on first sign-in.
        except (OSError, TimeoutError):
            await _disconnect_client(client)
        except BaseException:
            await _disconnect_client(client)
            raise
        else:
            return client
    raise ConnectionError("Telegram не отвечает. Проверьте сеть или TG_PROXY в .env.")
