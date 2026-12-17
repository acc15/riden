"""Tests for connection profiles and TOML loading."""

import sys
from pathlib import Path

import pytest

from riden.config import (
    ConnectionMapping,
    default_config_base,
    default_config_path,
    parse_connections,
    resolve_profile,
    toml_loader,
)


def test_parse_connections_maps_tables_without_defaults() -> None:
    connections = parse_connections(
        {
            "bench": {
                "url": "port:/dev/ttyUSB0",
                "baudrate": 9600,
                "auto_reconnect": False,
            },
            "tcp": {
                "url": "tcp://192.168.1.250:5020",
                "address": 4,
                "timeout": 2,
            },
        }
    )

    assert connections["bench"] == {
        "url": "port:/dev/ttyUSB0",
        "baudrate": 9600,
        "auto_reconnect": False,
    }
    assert connections["tcp"] == {
        "url": "tcp://192.168.1.250:5020",
        "address": 4,
        "timeout": 2,
    }


def test_parse_connections_rejects_non_table_values() -> None:
    with pytest.raises(TypeError, match="TOML table"):
        parse_connections({"bench": "not-a-table"})


def test_resolve_profile_extends() -> None:
    profiles: dict[str, ConnectionMapping] = {
        "modbushub": {
            "url": "tcp://192.168.1.250:5020",
            "delay": 0.1,
            "timeout": 2.0,
        },
        "rd6012pw": {"extends": "modbushub", "address": 1},
    }

    resolved = resolve_profile("rd6012pw", profiles)
    assert resolved == {
        "url": "tcp://192.168.1.250:5020",
        "delay": 0.1,
        "timeout": 2.0,
        "address": 1,
    }


def test_resolve_profile_extends_chain_and_url_override() -> None:
    profiles: dict[str, ConnectionMapping] = {
        "root": {"url": "port:/dev/ttyUSB0", "timeout": 0.5, "delay": 0.1},
        "middle": {"extends": "root", "baudrate": 9600},
        "leaf": {"extends": "middle", "url": "port:/dev/ttyUSB1", "address": 4},
    }

    resolved = resolve_profile("leaf", profiles)
    assert resolved == {
        "url": "port:/dev/ttyUSB1",
        "timeout": 0.5,
        "delay": 0.1,
        "baudrate": 9600,
        "address": 4,
    }


def test_resolve_profile_extends_missing_parent() -> None:
    profiles: dict[str, ConnectionMapping] = {"child": {"extends": "missing"}}
    with pytest.raises(ValueError, match="unknown connection 'missing'.*'child'"):
        resolve_profile("child", profiles)


def test_resolve_profile_extends_cycle() -> None:
    profiles: dict[str, ConnectionMapping] = {
        "a": {"extends": "b"},
        "b": {"extends": "a"},
    }
    with pytest.raises(ValueError, match="connection cycle: a -> b -> a"):
        resolve_profile("a", profiles)


@pytest.mark.parametrize(
    ("value", "error", "match"),
    [
        (1, TypeError, "extends.*string"),
        ("", ValueError, "extends.*empty"),
        ("  ", ValueError, "extends.*empty"),
    ],
)
def test_resolve_profile_extends_invalid(
    value: object,
    error: type[Exception],
    match: str,
) -> None:
    profiles: dict[str, ConnectionMapping] = {"bad": {"extends": value}}
    with pytest.raises(error, match=match):
        resolve_profile("bad", profiles)


def test_toml_loader_returns_cached_profiles(tmp_path: Path) -> None:
    path = tmp_path / "connections.toml"
    path.write_text(
        '[bench]\nurl = "port:/dev/ttyUSB0"\naddress = 5\n',
        encoding="utf-8",
    )
    loader = toml_loader(path)
    first = loader()
    assert first["bench"]["address"] == 5

    path.write_text(
        '[bench]\nurl = "port:/dev/ttyUSB0"\naddress = 9\n',
        encoding="utf-8",
    )
    second = loader()
    assert second is first
    assert second["bench"]["address"] == 5


def test_toml_loader_missing_file_is_empty(tmp_path: Path) -> None:
    assert toml_loader(tmp_path / "missing.toml")() == {}


def test_default_config_path_xdg(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", "/tmp/custom-config")
    assert default_config_base() == Path("/tmp/custom-config")
    assert default_config_path() == Path("/tmp/custom-config/riden/connections.toml")


def test_default_config_path_windows(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    appdata = tmp_path / "AppData" / "Roaming"
    monkeypatch.setenv("APPDATA", str(appdata))
    assert default_config_base() == appdata
    assert default_config_path() == appdata / "riden" / "connections.toml"
