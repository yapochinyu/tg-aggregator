"""Ограничения загрузки и разбор адреса прокси."""

import pytest

from newsagg.pipeline.fetch import FetchOptions, select_channels
from newsagg.sources.base import ChannelInfo
from newsagg.sources.telegram import parse_proxy

CHANNELS = [
    ChannelInfo(tg_id=1, title="Первый", username="first"),
    ChannelInfo(tg_id=2, title="Второй", username="Second"),
    ChannelInfo(tg_id=3, title="Закрытый", username=None),
]


def test_no_limits_keeps_all_channels() -> None:
    assert select_channels(CHANNELS, FetchOptions()) == CHANNELS


def test_filter_by_username_ignores_case_and_at_sign() -> None:
    options = FetchOptions(only_channels=frozenset({"@First", "second"}))
    assert [c.tg_id for c in select_channels(CHANNELS, options)] == [1, 2]


def test_max_channels_applies_after_filter() -> None:
    options = FetchOptions(only_channels=frozenset({"first", "second"}), max_channels=1)
    assert [c.tg_id for c in select_channels(CHANNELS, options)] == [1]


def test_parse_proxy() -> None:
    assert parse_proxy(None) is None
    assert parse_proxy("") is None
    assert parse_proxy("socks5://127.0.0.1:10808") == {
        "proxy_type": "socks5",
        "addr": "127.0.0.1",
        "port": 10808,
    }
    with_auth = parse_proxy("http://user:pass@127.0.0.1:8080")
    assert with_auth == {
        "proxy_type": "http",
        "addr": "127.0.0.1",
        "port": 8080,
        "username": "user",
        "password": "pass",
    }
    with pytest.raises(ValueError):
        parse_proxy("ftp://127.0.0.1:21")
    with pytest.raises(ValueError):
        parse_proxy("socks5://127.0.0.1")
