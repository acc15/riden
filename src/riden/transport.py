"""Modbus transport construction."""

import tmodbus
from bleak.backends.device import BLEDevice
from tmodbus import AsyncModbusClient
from tmodbus.transport import AsyncBaseTransport
from tmodbus.transport.async_smart import AsyncSmartTransport

from .ble import BleTransport
from .params import ConnectionParams
from .types import ModbusClient

BT_PREFIX = "bt://"


def make_modbus_transport(params: ConnectionParams) -> ModbusClient:
    """Build a Modbus client from validated connection parameters."""
    base: AsyncBaseTransport
    if isinstance(params.url, str):
        if params.url.lower().startswith(BT_PREFIX):
            target = params.url[len(BT_PREFIX) :].strip()
            if not target:
                raise ValueError(f"no Bluetooth address in URL: {params.url!r}")
            base = BleTransport(
                target,
                timeout=params.timeout,
                connect_timeout=params.connect_timeout,
            )
        else:
            base = tmodbus.AsyncRtuTransport(
                params.url,
                timeout=params.timeout,
                baudrate=params.baudrate,
                connect_timeout=params.connect_timeout,
            )
    elif isinstance(params.url, BLEDevice):
        base = BleTransport(
            params.url,
            timeout=params.timeout,
            connect_timeout=params.connect_timeout,
        )
    elif isinstance(params.url, AsyncBaseTransport):
        base = params.url
    else:
        return params.url

    if params.response_retry is not None or params.delay > 0 or params.auto_reconnect:
        base = AsyncSmartTransport(
            base,
            wait_between_requests=params.delay,
            auto_reconnect=params.auto_reconnect,
            response_retry_strategy=params.response_retry,
        )
    return AsyncModbusClient(base, unit_id=params.address)
