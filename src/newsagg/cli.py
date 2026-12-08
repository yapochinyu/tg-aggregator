"""MODULE_CONTRACT: cli.py
PURPOSE: `newsagg` command line - parses argv, sets up logging, runs one command (no command = window).
LINKS: __main__.py, config.get_settings, logging_setup.setup_logging, ui.app.run_app, PipelineRunner
KEYWORDS: argparse, subcommands, --db override, reset-stage, rescore, seed-demo

    newsagg                          window (same as `newsagg ui`)
    newsagg ui --browser --port N    no window, another port (for UI checks)
    newsagg run [--no-fetch]         processing without the UI
    newsagg telegram-login           first Telegram login (the user enters the data)
    newsagg telegram-channels        list of subscribed channels, without reading posts
    newsagg check-connections        check Telegram and llama.cpp without processing posts
    newsagg channels [--sync] [--suggest-vacancies]   channels in the DB and their modes
    newsagg channel-mode MODE @name [@name ...]        set mode: auto / vacancies / ignore
    newsagg channels-only @name [@name ...]            enable only these channels, disable the rest
    newsagg migrate                  apply DB migrations
    newsagg reset-stage STAGE [--day YYYY-MM-DD]   run a stage again
    newsagg rescore [--day YYYY-MM-DD]             re-score page interest (after the criteria changed)
    newsagg seed-demo                demo posts without Telegram (for development)

The global `--db PATH` points to another database - handy for checks, so the working one is not touched:

    newsagg run --db data/test.db --max-channels 3 --fetch-days 1
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from newsagg.config import Settings, get_settings
from newsagg.logging_setup import log_event, setup_logging

if TYPE_CHECKING:
    from newsagg.storage.db import Database


def _build_parser() -> argparse.ArgumentParser:
    # START_BLOCK: common_args
    # RATIONALE: parents=[common] lets `--db` come both before and after the subcommand.
    # SUPPRESS keeps a subcommand from overwriting a value that was given before it.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", type=Path, default=argparse.SUPPRESS, help="другой файл базы данных")
    # END_BLOCK: common_args

    # START_BLOCK: add_subcommands
    parser = argparse.ArgumentParser(
        prog="newsagg", description="Локальный агрегатор новостей", parents=[common]
    )
    sub = parser.add_subparsers(dest="command")

    ui_parser = sub.add_parser("ui", help="окно приложения", parents=[common])
    ui_parser.add_argument(
        "--browser", action="store_true", help="не открывать окно: только адрес в браузере"
    )
    ui_parser.add_argument("--port", type=int, default=None, help="другой порт (по умолчанию из app.yaml)")

    run_parser = sub.add_parser("run", help="обработка без интерфейса", parents=[common])
    run_parser.add_argument("--no-fetch", action="store_true", help="не загружать посты из Telegram")
    run_parser.add_argument("--fetch-days", type=int, default=None, help="глубина истории для новых каналов")
    run_parser.add_argument("--only-channels", default=None, help="только эти каналы: @имя через запятую")
    run_parser.add_argument("--max-channels", type=int, default=None, help="не больше N каналов")

    sub.add_parser("telegram-login", help="первый вход в Telegram", parents=[common])
    sub.add_parser("telegram-channels", help="список каналов, без чтения постов", parents=[common])

    channels_parser = sub.add_parser("channels", help="каналы в базе и их режимы", parents=[common])
    channels_parser.add_argument(
        "--sync", action="store_true", help="сначала занести в базу все каналы из подписок Telegram"
    )
    channels_parser.add_argument(
        "--suggest-vacancies", action="store_true", help="показать каналы, похожие на каналы с вакансиями"
    )

    mode_parser = sub.add_parser("channel-mode", help="сменить режим каналов", parents=[common])
    mode_parser.add_argument("mode", choices=["auto", "vacancies", "ignore"])
    mode_parser.add_argument("names", nargs="+", help="@имя или точное название канала")

    only_parser = sub.add_parser(
        "channels-only",
        help="включить только эти каналы, остальные выключить",
        parents=[common],
    )
    only_parser.add_argument("names", nargs="+", help="@имя или точное название канала")

    sub.add_parser("migrate", help="применить миграции БД", parents=[common])

    reset_parser = sub.add_parser("reset-stage", help="выполнить стадию заново", parents=[common])
    reset_parser.add_argument("stage", help="имя стадии (например, vacancies) или all")
    reset_parser.add_argument("--day", type=date.fromisoformat, default=None)

    rescore_parser = sub.add_parser(
        "rescore", help="заново оценить интерес страниц по текущим критериям", parents=[common]
    )
    rescore_parser.add_argument("--day", type=date.fromisoformat, default=None, help="только этот день")

    sub.add_parser("seed-demo", help="демо-посты без Telegram", parents=[common])
    # END_BLOCK: add_subcommands
    check = sub.add_parser("check-connections", help="проверить подключения без чтения постов")
    only = check.add_mutually_exclusive_group()
    only.add_argument("--models", action="store_true", help="проверить только модели")
    only.add_argument("--telegram", action="store_true", help="проверить только Telegram")
    return parser


def _apply_db_override(settings: Settings, db_path: Path | None) -> Settings:
    if db_path is None:
        return settings
    app = settings.app.model_copy(update={"database_path": db_path})
    return settings.model_copy(update={"app": app})


async def _rescore(settings: Settings, db: Database, day: date | None) -> dict[str, int]:
    """PURPOSE: re-score page interest through processors.interest.run_rescore."""
    from newsagg.pipeline.progress import ProgressReporter
    from newsagg.processors.interest import run_rescore

    return await run_rescore(settings, db, ProgressReporter(), day=day, trigger="cli-rescore")


async def _check_connections(settings: Settings, *, models: bool, telegram: bool) -> bool:
    from openai import OpenAIError

    from newsagg.llm.client import LLMError
    from newsagg.llm.llama_cpp import LlamaCppUnavailableError, check_inference
    from newsagg.services.status import telegram_status

    ok = True
    if models:
        try:
            await check_inference(settings)
        except (LlamaCppUnavailableError, LLMError) as exc:
            print(f"llama.cpp · {exc}")
            ok = False
        except OpenAIError:
            print("llama.cpp · проверьте поддержку OpenAI API и режим эмбеддингов в журнале сервера.")
            ok = False
        else:
            print(f"llama.cpp · структурированный ответ и эмбеддинг из {settings.models.embedding_dim} чисел")
    if telegram:
        status = await telegram_status(settings)
        print(f"Telegram · {status.text}")
        ok = ok and status.ok
    return ok


def _run_ui(settings: Settings) -> None:
    """PURPOSE: start the window; start-up problems go to a message box, the shortcut has no console.
    INVARIANTS: if the UI port is already taken, the existing window is focused (or a box says the program is
        already running) and nothing else starts; an exception from run_app is written as ERROR event
        `app_start_failed` (traceback in newsagg.log), shown in a message box
        with the log file path, and re-raised.
    """
    from newsagg import winutil
    from newsagg.ui.app import run_app

    title = settings.app.ui.title
    if winutil.port_busy(settings.app.ui.host, settings.app.ui.port):
        # The program is already open - show its window instead of a second copy
        if not winutil.focus_window(title):
            winutil.message_box(title, "Программа уже запущена (или порт занят другой программой).")
        return
    # START_BLOCK: run_window
    try:
        run_app(settings)
    except Exception as exc:
        log_event("app_start_failed", fn="_run_ui", block="run_window", level="ERROR", exc=exc)
        log_file = settings.logs_dir / "newsagg.log"
        winutil.message_box(
            title, f"Программа не запустилась:\n{type(exc).__name__}: {exc}\n\nПодробности: {log_file}"
        )
        raise
    # END_BLOCK: run_window


def main(argv: list[str] | None = None) -> None:
    """PURPOSE: parse argv, set up streams and logging, then dispatch the chosen subcommand.
    INVARIANTS: no subcommand means `ui`; `--db` only replaces the database path, in memory;
        DB commands migrate the DB first; the UI migrates in run_app; connection commands skip the DB;
        exceptions propagate (run_app errors are logged by _run_ui first); telegram-login with empty
        TG_API_ID/TG_API_HASH exits with code 1 and the message on stderr.
    """
    # START_BLOCK: setup_streams_and_logging
    # RATIONALE: under pythonw sys.stdout/sys.stderr can be None, hence the check; both streams are set
    # to utf-8 so Cyrillic output does not fail on a legacy console code page (intent; no code comment)
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    args = _build_parser().parse_args(argv)
    settings = _apply_db_override(get_settings(), getattr(args, "db", None))
    setup_logging(settings.logs_dir)
    command = args.command or "ui"
    # END_BLOCK: setup_streams_and_logging

    # START_BLOCK: ui_command
    if command == "ui":
        ui_cfg = settings.app.ui
        if getattr(args, "browser", False):
            ui_cfg = ui_cfg.model_copy(update={"native": False, "open_browser": False})
        if getattr(args, "port", None):
            ui_cfg = ui_cfg.model_copy(update={"port": args.port})
        app_cfg = settings.app.model_copy(update={"ui": ui_cfg})
        _run_ui(settings.model_copy(update={"app": app_cfg}))
        return
    # END_BLOCK: ui_command

    if command == "check-connections":
        if not asyncio.run(_check_connections(settings, models=not args.telegram, telegram=not args.models)):
            sys.exit(1)
        return

    # START_BLOCK: telegram_commands
    if command == "telegram-login":
        from telethon.errors import ApiIdInvalidError, RPCError

        from newsagg.sources.telegram import TelegramSessionBusyError, interactive_login

        if not (settings.secrets.tg_api_id and settings.secrets.tg_api_hash):
            sys.exit("Заполните TG_API_ID и TG_API_HASH в .env (см. .env.example)")
        try:
            name = asyncio.run(
                interactive_login(
                    settings.secrets.tg_api_id,
                    settings.secrets.tg_api_hash,
                    settings.telegram_session_path,
                    proxy=settings.app.telegram.proxy,
                    connect_timeout_sec=settings.app.telegram.connect_timeout_sec,
                )
            )
        except ApiIdInvalidError:
            sys.exit("Telegram отклонил TG_API_ID или TG_API_HASH. Сверьте их с my.telegram.org.")
        except TelegramSessionBusyError as exc:
            sys.exit(str(exc))
        except ConnectionError:
            sys.exit("Telegram не отвечает. Проверьте сеть или TG_PROXY в .env.")
        except (RPCError, OSError, ValueError) as exc:
            sys.exit(f"Не удалось войти в Telegram ({type(exc).__name__}). Проверьте настройки подключения.")
        print(f"Вход выполнен: {name}. Сессия: {settings.telegram_session_path}")
        return

    if command == "telegram-channels":
        from newsagg.pipeline.fetch import list_channels

        channels = asyncio.run(list_channels(settings))
        print(f"Каналов в подписках: {len(channels)}\n")
        for info in sorted(channels, key=lambda c: c.title.lower()):
            username = f"@{info.username}" if info.username else "— закрытый —"
            print(f"{username:28} {info.title}")
        return
    # END_BLOCK: telegram_commands

    # START_BLOCK: db_commands
    from newsagg.storage.db import Database

    db = Database(settings.db_path)
    db.migrate()

    if command == "migrate":
        print(f"База в актуальном состоянии: {settings.db_path}")
    elif command == "run":
        from newsagg.pipeline.fetch import FetchOptions
        from newsagg.pipeline.progress import ProgressReporter
        from newsagg.pipeline.runner import PipelineRunner

        only = frozenset(c.strip() for c in (args.only_channels or "").split(",") if c.strip())
        options = FetchOptions(days=args.fetch_days, only_channels=only, max_channels=args.max_channels)
        runner = PipelineRunner(settings, db, ProgressReporter(), fetch_options=options)
        run_id = asyncio.run(runner.run(trigger="cli", fetch=not args.no_fetch))
        print(f"Запуск {run_id} завершён")
    elif command == "channels":
        from newsagg.services.channels import ChannelService

        service = ChannelService(db, settings)
        if args.sync:
            sync_result = asyncio.run(service.sync_from_telegram())
            print(f"Каналов в подписках: {sync_result.total}, новых: {sync_result.new}")
        views = service.suggest_vacancy_channels() if args.suggest_vacancies else service.all_channels()
        if args.suggest_vacancies:
            print("Похожи на каналы с вакансиями (проверьте список перед сменой режима):\n")
        for c in views:
            name = f"@{c.username}" if c.username else "— закрытый —"
            state = c.mode if c.enabled else "выключен"
            print(f"{state:10} {c.posts:6} {name:28} {c.title}")
        if args.suggest_vacancies and views:
            names = " ".join(f"@{c.username}" for c in views if c.username)
            print(f"\nПеревести все разом:\n  newsagg channel-mode vacancies {names}")
    elif command == "channels-only":
        from newsagg.services.channels import ChannelService

        result, disabled = ChannelService(db, settings).enable_only(args.names)
        print(f"Включены: {', '.join(result.changed) or '—'}")
        print(f"Выключено остальных каналов: {disabled}")
        if result.not_found:
            print(f"Не найдены в базе: {', '.join(result.not_found)} (выполните `newsagg channels --sync`)")
    elif command == "channel-mode":
        from newsagg.services.channels import ChannelService
        from newsagg.storage.enums import ChannelMode

        result = ChannelService(db, settings).set_mode(args.names, ChannelMode(args.mode))
        print(f"Режим «{args.mode}» установлен: {', '.join(result.changed) or '—'}")
        if result.not_found:
            print(f"Не найдены в базе: {', '.join(result.not_found)} (выполните `newsagg channels --sync`)")
    elif command == "reset-stage":
        from newsagg.services.runs import RunService

        removed = RunService(settings, db).reset_stage(args.stage, args.day)
        print(f"Сброшено статусов: {removed}")
    elif command == "rescore":
        print(f"Переоценено: {asyncio.run(_rescore(settings, db, args.day))}")
    elif command == "seed-demo":
        from newsagg.devtools.demo import seed_demo

        print(seed_demo(settings, db))
    # END_BLOCK: db_commands


if __name__ == "__main__":
    main()
