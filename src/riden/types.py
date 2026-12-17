"""Shared type definitions for Riden clients and transports."""

from typing import Protocol, runtime_checkable

from bleak.backends.device import BLEDevice
from tmodbus.transport import AsyncBaseTransport


@runtime_checkable
class ModbusClient(Protocol):
    """Minimal tmodbus client surface used by Riden."""

    async def connect(self) -> None: ...
    async def disconnect(self) -> None: ...
    async def read_holding_registers(self, start_address: int, quantity: int) -> list[int]: ...
    async def write_multiple_registers(self, start_address: int, values: list[int]) -> int: ...


type ClientSource = str | ModbusClient | AsyncBaseTransport | BLEDevice
