"""Connection parameter validation and resolution."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, ClassVar, Self, cast

from bleak.backends.device import BLEDevice
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_fixed,
)
from tmodbus.transport import AsyncBaseTransport

from .config import ConnectionMapping, ConnectionsLoader, resolve_profile
from .types import ClientSource, ModbusClient

PORT_PREFIX = "port:"



def _as_url(value: Any) -> ClientSource:
    if isinstance(value, str):
        url = value.strip()
        if not url:
            raise ValueError("must not be empty")
        if url[: len(PORT_PREFIX)].lower() == PORT_PREFIX:
            target = url[len(PORT_PREFIX) :].strip()
            if not target:
                raise ValueError(f"no serial port in URL: {url!r}")
            return target
        if ":" not in url:
            raise ValueError("must include a transport scheme or 'port:' prefix")
        return url
    if isinstance(value, (BLEDevice, AsyncBaseTransport, ModbusClient)):
        return value
    raise TypeError(f"expected a URL string or client source, got {type(value).__name__}")


def _as_int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"expected an integer, got {type(value).__name__}")
    return value


def _as_positive_int(value: Any) -> int:
    number = _as_int(value)
    if number <= 0:
        raise ValueError("must be positive")
    return number


def _as_number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"expected a number, got {type(value).__name__}")
    return float(value)


def _as_positive_number(value: Any) -> float:
    number = _as_number(value)
    if number <= 0:
        raise ValueError("must be positive")
    return number


def _as_non_negative_number(value: Any) -> float:
    number = _as_number(value)
    if number < 0:
        raise ValueError("must not be negative")
    return number


def _as_bool(value: Any) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"expected a boolean, got {type(value).__name__}")
    return value


def _as_response_retry(value: Any) -> AsyncRetrying | None:
    if value is not None and not isinstance(value, AsyncRetrying):
        raise TypeError(f"expected AsyncRetrying or None, got {type(value).__name__}")
    return value


@dataclass(frozen=True, slots=True)
class ConnectionParams:
    """Validated connection parameters used to build a Modbus client."""

    url: ClientSource
    address: int
    baudrate: int
    timeout: float
    connect_timeout: float
    delay: float
    auto_reconnect: bool
    response_retry: AsyncRetrying | None

    SCHEMA: ClassVar[Mapping[str, tuple[Callable[[Any], Any], Any]]] = MappingProxyType(
        {
            "url": (_as_url, None),
            "address": (_as_int, 1),
            "baudrate": (_as_positive_int, 115200),
            "timeout": (_as_positive_number, 1.0),
            "connect_timeout": (_as_positive_number, 10.0),
            "delay": (_as_non_negative_number, 0.02),
            "auto_reconnect": (_as_bool, True),
            "response_retry": (
                _as_response_retry,
                AsyncRetrying(
                    retry=retry_if_exception_type(TimeoutError),
                    stop=stop_after_attempt(3),
                    wait=wait_fixed(0.2),
                ),
            ),
        }
    )

    @classmethod
    def from_mapping(cls, params: Mapping[str, object]) -> Self:
        """Validate a merged parameter mapping and build ConnectionParams."""
        unknown = params.keys() - cls.SCHEMA.keys()
        if unknown:
            keys = ", ".join(sorted(unknown))
            raise ValueError(f"unknown connection parameter(s): {keys}")
        missing = [
            key
            for key, (_, default) in cls.SCHEMA.items()
            if key not in params and default is None
        ]
        if missing:
            keys = ", ".join(sorted(missing))
            raise ValueError(f"missing connection parameter(s): {keys}")

        validated: dict[str, object] = {}
        for key, (parser, default) in cls.SCHEMA.items():
            value = params.get(key, default)
            try:
                validated[key] = parser(value)
            except (TypeError, ValueError) as exc:
                raise type(exc)(f"{key!r}: {exc}") from exc
        return cls(**cast(dict[str, Any], validated))

    @classmethod
    def resolve(
        cls,
        url: ClientSource,
        overrides: ConnectionMapping,
        *,
        connection_loader: ConnectionsLoader | None = None,
    ) -> Self:
        """Resolve a named profile, merge parameters and validate the result."""
        base: ConnectionMapping
        if isinstance(url, str) and ":" not in url:
            if connection_loader is None:
                raise ValueError(
                    f"unknown port {url!r}: named connections are disabled; "
                    f"use 'port:{url}' for a serial port"
                )
            base = resolve_profile(url, connection_loader())
        else:
            base = {"url": url}

        return cls.from_mapping({**base, **overrides})
