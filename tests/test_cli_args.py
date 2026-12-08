"""Разбор аргументов командной строки: `--db` должен работать до и после подкоманды."""

from pathlib import Path

from newsagg.cli import _apply_db_override, _build_parser
from newsagg.config import load_settings


def test_db_option_before_and_after_subcommand() -> None:
    parser = _build_parser()
    before = parser.parse_args(["--db", "data/test.db", "run", "--no-fetch"])
    after = parser.parse_args(["run", "--db", "data/test.db", "--no-fetch"])
    assert before.db == Path("data/test.db")
    assert after.db == Path("data/test.db")
    assert before.command == after.command == "run"


def test_db_option_is_optional_and_overrides_settings() -> None:
    args = _build_parser().parse_args(["run"])
    settings = load_settings()
    assert _apply_db_override(settings, getattr(args, "db", None)).db_path == settings.db_path
    overridden = _apply_db_override(settings, Path("data/test.db"))
    assert overridden.db_path == settings.root / "data" / "test.db"


def test_fetch_limits_are_parsed() -> None:
    args = _build_parser().parse_args(
        ["run", "--only-channels", "@a, b", "--max-channels", "3", "--fetch-days", "1"]
    )
    assert args.only_channels == "@a, b"
    assert args.max_channels == 3
    assert args.fetch_days == 1
