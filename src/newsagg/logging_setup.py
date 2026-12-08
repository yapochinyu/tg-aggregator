"""MODULE_CONTRACT: logging_setup.py
PURPOSE: loguru setup - console output when a console exists, file logs/newsagg.log with rotation,
stdlib logging (Telethon, SQLAlchemy, NiceGUI) redirected into loguru; structured agent events
(log_event) additionally go to logs/events.jsonl, one JSON object per line.
LINKS: cli.main, config.Settings.logs_dir, ADR-0013
KEYWORDS: loguru, logs, rotation, pythonw, stderr is None, InterceptHandler, stdlib logging, log_event,
events.jsonl, mod fn block event
"""

from __future__ import annotations

import contextlib
import json
import logging
import sys
import traceback
from pathlib import Path
from typing import Any

from loguru import logger


class _InterceptHandler(logging.Handler):
    """PURPOSE: forward stdlib logging records to loguru, keeping the original caller frame."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            level: str | int = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno
        frame, depth = logging.currentframe(), 2
        while frame is not None and frame.f_code.co_filename == logging.__file__:
            frame = frame.f_back  # type: ignore[assignment]
            depth += 1
        logger.opt(depth=depth, exception=record.exc_info).log(level, record.getMessage())


_EVENT_KEY = "agent_event"


def _is_event(record: Any) -> bool:
    return bool(record["extra"].get(_EVENT_KEY))


_RESERVED = ("mod", "fn", "block", "event")
_EXC_MAX = 300


def _plain(value: object) -> object:
    """Make dict keys strings and Counters plain dicts, recursively (json.dumps rejects tuple keys)."""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(v) for v in value]
    return value


def _one_line(text: str, limit: int = _EXC_MAX) -> str:
    return " ".join(text.split())[:limit]


def _log_traceback(
    level: str | int, event: str, mod: str, fn: str, exc: BaseException, exc_text: bool
) -> None:
    """PURPOSE: write the traceback of `exc` to the ordinary log only - never to events.jsonl.
    INVARIANTS: exc_text=True - the full loguru traceback with the exception message (no variable values,
        see setup_logging diagnose=False); exc_text=False - one plain record "<event> in <mod>.<fn>:
        <ExcType> (message hidden)" followed by the stack frames only (File/line/in lines and source lines,
        from traceback.format_tb); the message and the __cause__/__context__ chain are never written;
        an exception without __traceback__ gives only the type name.
    RATIONALE: the text of an exception may hold a proxy address, an API hash or a channel name (Telethon),
        so with exc_text=False the message is dropped from newsagg.log as well, not only from events.jsonl.
    """
    if exc_text:
        if exc.__traceback__ is not None:
            logger.opt(depth=2, exception=exc).log(level, "traceback of {} in {}.{}", event, mod, fn)
        return
    frames = "".join(traceback.format_tb(exc.__traceback__)) if exc.__traceback__ is not None else ""
    logger.opt(depth=2).log(
        level, "{} in {}.{}: {} (message hidden)\n{}", event, mod, fn, type(exc).__name__, frames
    )


def log_event(
    event: str, *, fn: str, block: str, level: str = "INFO", exc_text: bool = True, **fields: object
) -> None:
    """PURPOSE: write one structured agent event - a single JSON line with mod, fn, block, event + fields.
    INVARIANTS: never raises - any failure falls back to a plain error record in the ordinary log;
        mod is the calling module (taken from its frame, never passed in); output is exactly one
        line (json.dumps escapes newlines), non-ASCII kept as is, unknown types via str(), dict keys are
        stringified (Counter/tuple keys are safe); an unknown level becomes INFO, case is ignored;
        fields named mod/fn/block/event are renamed to field_<name> and never overwrite the required ones;
        a field `exc` holding an exception is written as one-line str(exc) cut to 300 chars plus
        `exc_type`.
        What goes where, per mode:
        - events.jsonl always gets the JSON line only. exc_text=True: `exc` (text, 300 chars) and `exc_type`;
          exc_text=False: `exc_type` only.
        - newsagg.log (ordinary log, all records) gets the event line, and for an `exc` argument:
          exc_text=True - the full traceback with the exception message (no local variable values);
          exc_text=False - a plain record with the exception type and the stack frames only (file, line,
          function, source line), without the message and without __cause__/__context__.
          An exception without a traceback (created, not raised) gives no traceback record in either mode.
        Braces in the JSON never reach loguru's formatter (message is an argument).
    RATIONALE: fn is the OUTER function whose body holds the block; block must equal a
        `# START_BLOCK: name` marker in the calling module (ADR-0013).
        Do not log post texts, model answers, phone, session data, .env content or proxy address.
        exc_text=False exists for Telethon and LLM errors whose text can carry such data.
    """
    try:
        # START_BLOCK: build_event
        mod = str(sys._getframe(1).f_globals.get("__name__", "?"))
        lvl = level.upper() if isinstance(level, str) else "INFO"
        try:
            logger.level(lvl)
        except ValueError:
            lvl = "INFO"
        data: dict[str, object] = {"mod": mod, "fn": fn, "block": block, "event": event}
        exc = fields.get("exc")
        extra: dict[str, object] = {}
        for key, value in fields.items():
            extra[f"field_{key}" if key in _RESERVED else key] = value
        if isinstance(exc, BaseException):
            extra.pop("exc", None)
            if exc_text:
                extra["exc"] = _one_line(str(exc))
            extra["exc_type"] = type(exc).__name__
        elif isinstance(extra.get("exc"), str):
            extra["exc"] = _one_line(str(extra["exc"]))
        data.update(extra)
        # END_BLOCK: build_event
        # START_BLOCK: write_event
        line = json.dumps(_plain(data), ensure_ascii=False, default=str)
        logger.bind(**{_EVENT_KEY: True}).opt(depth=1).log(lvl, "{}", line)
        if isinstance(exc, BaseException):
            _log_traceback(lvl, event, mod, fn, exc, exc_text)
        # END_BLOCK: write_event
    except Exception as failure:
        with contextlib.suppress(Exception):  # logging must never break the caller
            logger.opt(depth=1).error("log_event failed for {!r}: {}", event, failure)


def setup_logging(logs_dir: Path, level: str = "INFO") -> None:
    """PURPOSE: configure loguru and route stdlib logging into it.
    INVARIANTS: removes all loguru handlers first; the console handler is added only when sys.stderr is not
        None (no console under pythonw); the file handler always takes DEBUG and rotates at 10 MB,
        keeping at most 10 old files; logs/events.jsonl receives only log_event records (message only,
        utf-8, same rotation); every sink has diagnose=False, so tracebacks never show the values of local
        variables; repeated calls do not duplicate handlers; stdlib logging goes to loguru at
        INFO, and httpx, httpcore, telethon.network and openai are kept at WARNING.
    RATIONALE: with loguru's default diagnose=True a traceback prints the local variables of every frame;
        the Telethon stack holds the API hash, the session data and the proxy address in locals, so the
        values must never reach the logs. The message of an exception is a separate concern, handled by
        log_event(exc_text=False). Loguru treats braces in file paths as formatting placeholders.

    Args:
        logs_dir: folder for the log file; created if missing.
        level: console level (the file always gets DEBUG).
    """
    # START_BLOCK: add_sinks
    logger.remove()
    if sys.stderr is not None:
        logger.add(sys.stderr, level=level, diagnose=False)
    logs_dir.mkdir(parents=True, exist_ok=True)
    sink_dir = Path(str(logs_dir).replace("{", "{{").replace("}", "}}"))
    logger.add(
        sink_dir / "newsagg.log",
        level="DEBUG",
        rotation="10 MB",
        retention=10,
        encoding="utf-8",
        diagnose=False,
    )
    logger.add(
        sink_dir / "events.jsonl",
        level="DEBUG",
        format="{message}",
        filter=_is_event,
        rotation="10 MB",
        retention=10,
        encoding="utf-8",
        diagnose=False,
    )
    # END_BLOCK: add_sinks
    # START_BLOCK: stdlib_bridge
    logging.basicConfig(handlers=[_InterceptHandler()], level=logging.INFO, force=True)
    for noisy in ("httpx", "httpcore", "telethon.network", "openai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    # END_BLOCK: stdlib_bridge
