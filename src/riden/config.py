"""Named connection profiles loaded from TOML configuration."""

import os
import sys
import tomllib
from collections.abc import Callable, Mapping
from functools import cache
from pathlib import Path
from types import MappingProxyType
from typing import Any

type ConnectionMapping = Mapping[str, object]
type Connections = Mapping[str, ConnectionMapping]
type ConnectionsLoader = Callable[[], Connections]


def default_config_base() -> Path:
    """Return the standard per-user configuration directory."""
    config_home = os.environ.get("XDG_CONFIG_HOME", "")
    if config_home:
        return Path(config_home).expanduser()
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA", "")
        return Path(appdata).expanduser() if appdata else Path.home() / "AppData" / "Roaming"
    return Path.home() / ".config"


def default_config_path() -> Path:
    """Return the standard per-user connections config path."""
    return default_config_base() / "riden" / "connections.toml"


def resolve_profile(
    name: str,
    connections: Connections,
    seen: tuple[str, ...] = (),
) -> ConnectionMapping:
    """Resolve a connection profile, following ``extends`` inheritance."""
    if name in seen:
        chain = " -> ".join((*seen, name))
        raise ValueError(f"connection cycle: {chain}")
    profile = connections.get(name)
    if profile is None:
        if seen:
            raise ValueError(f"unknown connection {name!r} (referenced by {seen[-1]!r})")
        raise ValueError(f"unknown connection {name!r}; use 'port:{name}' for a serial port")

    parent_name = profile.get("extends")
    if parent_name is None:
        return profile
    if not isinstance(parent_name, str):
        raise TypeError(f"connection {name!r}: 'extends' must be a string")
    if not parent_name.strip():
        raise ValueError(f"connection {name!r}: 'extends' must not be empty")

    parent = resolve_profile(parent_name, connections, (*seen, name))
    overrides = {key: value for key, value in profile.items() if key != "extends"}
    return {**parent, **overrides}


def parse_connections(raw: Mapping[str, Any]) -> Connections:
    """Map parsed TOML tables to connection profiles."""
    profiles: dict[str, ConnectionMapping] = {}
    for profile, table in raw.items():
        if not isinstance(profile, str):
            raise TypeError(f"connection name must be a string, got {type(profile).__name__}")
        if not isinstance(table, Mapping):
            raise TypeError(f"connection {profile!r}: expected a TOML table")
        profiles[profile] = dict(table)
    return MappingProxyType(profiles)


def toml_loader(path: Path | str) -> ConnectionsLoader:
    """Return a cached loader for connection profiles in a TOML file."""
    config_path = Path(path).expanduser()

    @cache
    def load() -> Connections:
        try:
            with config_path.open("rb") as file:
                raw = tomllib.load(file)
        except FileNotFoundError:
            return MappingProxyType({})
        return parse_connections(raw)

    return load


@cache
def default_loader() -> Connections:
    """Load the standard user config once, on first use."""
    return toml_loader(default_config_path())()
