"""MODULE_CONTRACT: services/status.py
PURPOSE: state of llama.cpp and Telegram for the header indicators.
LINKS: llm.llama_cpp.ensure_ready, config.ModelsConfig, sources.telegram, ADR-0002, ADR-0014
KEYWORDS: status, header indicators, llama.cpp, Telegram API probe, session lock
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from telethon.errors import AuthKeyUnregisteredError, RPCError, SessionRevokedError, UnauthorizedError

from newsagg.config import ModelsConfig, Settings
from newsagg.llm.llama_cpp import LlamaCppUnavailableError, ensure_ready
from newsagg.pipeline.fetch import make_source
from newsagg.sources.telegram import TelegramNotAuthorizedError, TelegramSessionBusyError


@dataclass(frozen=True)
class ServiceStatus:
    """PURPOSE: result of one dependency check - an ok flag and the short text shown in the header."""

    ok: bool
    text: str


_telegram_results: dict[str, ServiceStatus] = {}


async def llama_cpp_status(cfg: ModelsConfig) -> ServiceStatus:
    """PURPOSE: show whether llama.cpp lists both configured model types without loading them."""
    try:
        await ensure_ready(cfg)
    except LlamaCppUnavailableError as exc:
        return ServiceStatus(False, str(exc))
    return ServiceStatus(True, "модели доступны")


async def port_open(host: str, port: int, timeout: float = 1.5) -> bool:
    """PURPOSE: whether host:port accepts a TCP connection within the timeout (e.g. a VPN client proxy).
    INVARIANTS: nothing is sent; the connection is closed at once; OSError and timeouts give False.
    """
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except (OSError, TimeoutError):
        return False
    writer.close()
    return True


async def telegram_status(settings: Settings) -> ServiceStatus:
    """PURPOSE: verify a fresh authorized Telegram API response for the header indicator.
    INVARIANTS: does not read posts or mark them read; uses the shared source lock and preserves the last
        result when another Telegram operation owns the session.
    LINKS: ADR-0002, DESIGN §5.2, sources.telegram.TelegramSource
    """
    if not (settings.secrets.tg_api_id and settings.secrets.tg_api_hash):
        return ServiceStatus(False, "нет TG_API_ID / TG_API_HASH в .env")
    if not settings.telegram_session_path.exists():
        return ServiceStatus(False, "нужен вход: newsagg telegram-login")
    path = str(settings.telegram_session_path.resolve()).casefold()
    previous = _telegram_results.get(path)
    try:
        source = make_source(settings, wait_for_session=False)
        async with source:
            route = source.route
        result = ServiceStatus(
            True, "Telegram доступен напрямую" if route == "direct" else "Telegram доступен через прокси"
        )
    except TelegramSessionBusyError:
        if previous is None:
            return ServiceStatus(False, "проверка отложена")
        return ServiceStatus(previous.ok, f"{previous.text} (идёт работа с Telegram)")
    except (TelegramNotAuthorizedError, UnauthorizedError, AuthKeyUnregisteredError, SessionRevokedError):
        result = ServiceStatus(False, "нужен вход: проверьте авторизацию Telegram")
    except (OSError, ConnectionError, TimeoutError):
        result = ServiceStatus(False, "Telegram не отвечает")
    except RPCError:
        result = ServiceStatus(False, "Telegram временно не отвечает")
    except ValueError:
        result = ServiceStatus(False, "ошибка настроек подключения Telegram")
    _telegram_results[path] = result
    return result
