"""MODULE_CONTRACT: llm/llama_cpp.py
PURPOSE: check llama.cpp model availability and optionally start the configured local router.
LINKS: ADR-0014, DESIGN §8, config.ModelsConfig
KEYWORDS: llama-server, router, model aliases, readiness, OpenAI-compatible
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
from urllib.parse import urlsplit

import httpx

from newsagg.config import ModelsConfig, Settings
from newsagg.llm.client import LLMClient
from newsagg.llm.schemas import EventPostOut

_PROBE_TIMEOUT_SEC = 3.0
_START_TIMEOUT_SEC = 15.0
_START_POLL_SEC = 0.25


class LlamaCppUnavailableError(RuntimeError):
    """PURPOSE: explain why a configured llama.cpp endpoint cannot be used."""


class _LlamaCppConnectionError(LlamaCppUnavailableError):
    """PURPOSE: distinguish refused connections from invalid settings or an HTTP response."""


async def _check_models(
    client: httpx.AsyncClient, endpoint: tuple[str, str], expected: set[str], role: str
) -> None:
    url, api_key = endpoint
    try:
        response = await client.get(
            f"{url.rstrip('/')}/models", headers={"Authorization": f"Bearer {api_key}"}
        )
        response.raise_for_status()
        models = response.json()["data"]
        if not isinstance(models, list):
            raise ValueError
        exposed = {model["id"] for model in models}
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        hint = "проверьте ключ API" if status in (401, 403) else "проверьте запуск и адрес сервера"
        raise LlamaCppUnavailableError(f"llama.cpp ({role}): HTTP {status}, {hint}") from None
    except httpx.ConnectError:
        raise _LlamaCppConnectionError(f"llama.cpp ({role}) не отвечает. Проверьте запуск и адрес.") from None
    except (httpx.RequestError, httpx.InvalidURL):
        raise LlamaCppUnavailableError(f"llama.cpp ({role}) не отвечает. Проверьте запуск и адрес.") from None
    except (ValueError, KeyError, TypeError):
        raise LlamaCppUnavailableError(f"llama.cpp ({role}): неверный ответ /v1/models") from None

    missing = expected - exposed
    if missing:
        aliases = ", ".join(sorted(missing))
        raise LlamaCppUnavailableError(f"llama.cpp ({role}): в /v1/models нет {aliases}")


async def ensure_ready(cfg: ModelsConfig, *, chat_stage: str | None = None) -> None:
    """PURPOSE: fail early when configured aliases are absent or a server is unreachable.
    INVARIANTS: checks both endpoints once when shared; a chat-only operation checks its effective
        stage model without requiring embeddings. The router loads models on first inference.
    """
    chat = cfg.base_url, cfg.api_key
    async with httpx.AsyncClient(timeout=_PROBE_TIMEOUT_SEC) as client:
        if chat_stage is not None:
            await _check_models(client, chat, {cfg.for_stage(chat_stage).model}, "генерация")
            return
        chat_models = {cfg.for_stage("").model, *(cfg.for_stage(stage).model for stage in cfg.stages)}
        if chat == cfg.embedding_endpoint:
            await _check_models(client, chat, chat_models | {cfg.embedding_model}, "генерация и эмбеддинги")
        else:
            await _check_models(client, chat, chat_models, "генерация")
            await _check_models(client, cfg.embedding_endpoint, {cfg.embedding_model}, "эмбеддинги")


def _start_router(settings: Settings) -> subprocess.Popen[bytes]:
    """PURPOSE: spawn the configured loopback router with its own process lifetime."""
    # START_BLOCK: validate_launch_settings
    launch = settings.models.launch
    assert launch is not None
    url = urlsplit(settings.models.base_url)
    if (
        url.scheme != "http"
        or url.netloc != f"127.0.0.1:{url.port}"
        or url.path.rstrip("/") != "/v1"
        or url.query
        or url.fragment
        or settings.models.api_key != "llama.cpp"
        or settings.models.embedding_endpoint != (settings.models.base_url, settings.models.api_key)
    ):
        raise LlamaCppUnavailableError("Автозапуск llama.cpp требует общий HTTP-адрес 127.0.0.1 без ключа")
    binary = settings.resolve(launch.executable)
    preset = settings.resolve(launch.models_preset)
    if not binary.is_file() or not preset.is_file():
        raise LlamaCppUnavailableError(
            "Не найден файл llama-server или его пресет: проверьте models.local.yaml"
        )
    # END_BLOCK: validate_launch_settings
    # START_BLOCK: spawn_router
    try:
        return subprocess.Popen(
            [
                str(binary),
                "--host",
                "127.0.0.1",
                "--port",
                str(url.port),
                "--models-preset",
                str(preset),
                "--models-max",
                "2",
                "--offline",
                "--jinja",
                "--no-webui",
                "--no-mmproj",
                "--sleep-idle-seconds",
                str(launch.idle_sleep_sec),
            ],
            cwd=preset.parent,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            start_new_session=sys.platform != "win32",
        )
    except OSError:
        raise LlamaCppUnavailableError(
            "Не удалось запустить llama-server. Проверьте установку llama.cpp."
        ) from None
    # END_BLOCK: spawn_router


async def prepare_models(settings: Settings, *, chat_stage: str | None = None) -> None:
    """PURPOSE: prepare models for processing, starting an opted-in local router if it is unreachable.
    INVARIANTS: a reachable server is reused; the status indicator probes through ensure_ready instead.
    """
    cfg = settings.models
    try:
        await ensure_ready(cfg, chat_stage=chat_stage)
        return
    except _LlamaCppConnectionError:
        if cfg.launch is None:
            raise

    process = _start_router(settings)
    deadline = asyncio.get_running_loop().time() + _START_TIMEOUT_SEC
    while asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(_START_POLL_SEC)
        try:
            await ensure_ready(cfg, chat_stage=chat_stage)
            return
        except _LlamaCppConnectionError:
            if (code := process.poll()) is not None:
                raise LlamaCppUnavailableError(f"llama-server завершился при запуске (код {code})") from None
    raise LlamaCppUnavailableError("llama-server не ответил после запуска")


async def check_inference(settings: Settings) -> None:
    """PURPOSE: check default structured chat and the vector dimension with synthetic input only."""
    await prepare_models(settings)
    async with LLMClient(settings.models) as llm:
        await llm.structured(
            "check_connections",
            system="Проверь формат. Верни пустой список событий.",
            user="Тест соединения.",
            schema=EventPostOut,
        )
        await llm.embed(["Тест соединения."])
