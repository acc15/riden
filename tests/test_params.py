"""Tests for connection parameter resolution and validation."""

from typing import Any

import pytest
from tenacity import AsyncRetrying, stop_after_attempt

from riden.config import ConnectionMapping
from riden.params import ConnectionParams


@pytest.mark.parametrize(
    ("raw", "error", "match"),
    [
        ({"url": "port:/dev/ttyUSB0", "wat": 1}, ValueError, "unknown connection parameter"),
        ({"address": 1}, ValueError, "missing connection parameter"),
        ({"url": 1}, TypeError, "URL string or client source"),
        ({"url": "/dev/ttyUSB0"}, ValueError, "transport scheme"),
        ({"url": "port:"}, ValueError, "no serial port"),
        ({"url": "port:/dev/ttyUSB0", "baudrate": True}, TypeError, "integer"),
        ({"url": "port:/dev/ttyUSB0", "baudrate": 0}, ValueError, "positive"),
        ({"url": "port:/dev/ttyUSB0", "timeout": 0}, ValueError, "positive"),
        ({"url": "port:/dev/ttyUSB0", "delay": -1}, ValueError, "negative"),
        ({"url": "port:/dev/ttyUSB0", "response_retry": "bad"}, TypeError, "AsyncRetrying"),
    ],
)
def test_final_validation_rejects_invalid_parameters(
    raw: dict[str, Any],
    error: type[Exception],
    match: str,
) -> None:
    with pytest.raises(error, match=match):
        ConnectionParams.resolve("bench", {}, connection_loader=lambda: {"bench": raw})


def test_connection_schema_is_public() -> None:
    assert {
        "url",
        "address",
        "baudrate",
        "timeout",
        "connect_timeout",
        "delay",
        "auto_reconnect",
        "response_retry",
    } == set(ConnectionParams.SCHEMA)


def test_defaults_are_stored_in_schema() -> None:
    schema = ConnectionParams.SCHEMA
    assert {key: default for key, (_, default) in schema.items() if key != "url"} == {
        "address": 1,
        "baudrate": 115200,
        "timeout": 1.0,
        "connect_timeout": 10.0,
        "delay": 0.02,
        "auto_reconnect": True,
        "response_retry": schema["response_retry"][1],
    }
    assert isinstance(schema["response_retry"][1], AsyncRetrying)


def test_resolve_merges_defaults_profile_and_overrides() -> None:
    profile: ConnectionMapping = {
        "url": "port:/dev/ttyUSB0",
        "address": 5,
        "baudrate": 9600,
        "timeout": 1.5,
    }
    overrides: ConnectionMapping = {"address": 7, "timeout": 0.25}
    params = ConnectionParams.resolve(
        "bench",
        overrides,
        connection_loader=lambda: {"bench": profile},
    )

    assert isinstance(params, ConnectionParams)
    assert params.url == "/dev/ttyUSB0"
    assert params.address == 7
    assert params.baudrate == 9600
    assert params.timeout == 0.25
    assert params.connect_timeout == 10.0
    assert params.delay == 0.02
    assert params.auto_reconnect is True
    assert params.response_retry is ConnectionParams.SCHEMA["response_retry"][1]


def test_resolve_uses_defaults_for_explicit_transport() -> None:
    params = ConnectionParams.resolve("tcp://192.168.1.250:5020", {"address": 3})

    assert params.url == "tcp://192.168.1.250:5020"
    assert params.address == 3
    assert params.baudrate == 115200
    assert params.response_retry is ConnectionParams.SCHEMA["response_retry"][1]


def test_resolve_merges_response_retry() -> None:
    profile: ConnectionMapping = {"url": "port:/dev/ttyUSB0", "response_retry": None}
    params = ConnectionParams.resolve(
        "bench",
        {},
        connection_loader=lambda: {"bench": profile},
    )
    assert params.response_retry is None

    custom = AsyncRetrying(stop=stop_after_attempt(1))
    overrides: ConnectionMapping = {"response_retry": custom}
    params = ConnectionParams.resolve(
        "bench",
        overrides,
        connection_loader=lambda: {"bench": profile},
    )
    assert params.response_retry is custom


def test_resolve_extends_profile() -> None:
    profiles: dict[str, ConnectionMapping] = {
        "modbushub": {
            "url": "tcp://192.168.1.250:5020",
            "delay": 0.1,
            "timeout": 2.0,
        },
        "rd6012pw": {"extends": "modbushub", "address": 1},
        "rd6012pw2": {"extends": "modbushub", "address": 2},
    }
    loader = lambda: profiles

    params = ConnectionParams.resolve("rd6012pw", {}, connection_loader=loader)
    assert params.url == "tcp://192.168.1.250:5020"
    assert params.delay == 0.1
    assert params.timeout == 2.0
    assert params.address == 1

    params = ConnectionParams.resolve("rd6012pw2", {"address": 9}, connection_loader=loader)
    assert params.url == "tcp://192.168.1.250:5020"
    assert params.delay == 0.1
    assert params.address == 9
