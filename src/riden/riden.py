"""Asynchronous client for Riden power supplies."""
import contextlib
from collections.abc import Generator, Iterable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, ClassVar, Self, override

from tenacity import AsyncRetrying

from .config import ConnectionsLoader, default_loader
from .field import Field, FieldAny, FieldLike, FieldMapping, flatten_fields, merge_fields
from .layout import Layout
from .model import Model
from .params import ConnectionParams
from .register import Registers
from .transport import make_modbus_transport
from .types import ClientSource, ModbusClient


class _Unset:
    __slots__ = ()


_UNSET = _Unset()


class Riden:
    """Async Riden power supply client.

    Construction parses the port URL and builds a tmodbus client without
    doing I/O.  ``async with`` (or ``await open()``) connects and reads the
    identity; ``read`` and ``write`` are coroutines.

    The common case is a single call:

        async with Riden.connect("bt://E1:F9:C6:24:71:C8") as rd:
            print(await rd.read("v", "i", "p"))

    A custom tmodbus client can be passed directly.
    """

    connection_loader: ClassVar[ConnectionsLoader | None] = default_loader

    @dataclass(frozen=True, slots=True)
    class State:
        """Identity of the connected device and its register map.

        ``layout`` is built once by open() from the model's layout and is
        read-only: a connected client uses exactly one map.
        """

        client: ModbusClient
        id: int
        sn: int
        fw: float
        model: Model
        layout: Layout

    def __init__(
        self,
        client: ModbusClient,
        *,
        deps: FieldMapping = MappingProxyType({}),
    ):
        self._client = client
        self._state: Riden.State | None = None
        self._deps: ContextVar[Mapping[FieldAny, Any]] = ContextVar(
            f"riden_deps_{id(self)}",
            default=MappingProxyType(merge_fields(deps)),
        )

    @property
    def state(self) -> Riden.State:
        if (state := self._state) is None:
            raise RuntimeError("Riden is not initialized")
        return state

    @contextlib.contextmanager
    def deps(self, *values: FieldMapping, **fields: Any) -> Generator[None]:
        """Apply default dependencies to calls made inside the block.

        Explicit ``deps=`` arguments override these defaults, and written
        fields override both.  Scopes nest and are isolated per asyncio task.
        """
        current = self._deps.get()
        token = self._deps.set({**current, **merge_fields(*values, fields)})
        try:
            yield
        finally:
            self._deps.reset(token)

    @classmethod
    def connect(
        cls,
        url: ClientSource,
        address: int | None = None,
        *,
        baudrate: int | None = None,
        timeout: float | None = None,
        connect_timeout: float | None = None,
        delay: float | None = None,
        auto_reconnect: bool | None = None,
        response_retry: AsyncRetrying | None | _Unset = _UNSET,
        deps: FieldMapping = MappingProxyType({}),
        connection_loader: ConnectionsLoader | None | _Unset = _UNSET,
    ) -> Self:
        """Return a client for a transport, serial port or named connection.

        Construction does no I/O; the returned client is opened by
        ``async with`` or ``await open()``.  ``timeout`` is the Modbus
        response timeout in seconds, ``delay`` the pause between transactions,
        and ``auto_reconnect`` enables tmodbus's automatic reconnect.

        ``deps`` applies default dependencies to every read and write for the
        whole session; explicit ``deps=`` arguments override them.

        A serial port must use the ``port:`` prefix, for example
        ``port:/dev/ttyUSB0`` or ``port:COM3``.  ``bt://`` URLs pass everything
        after the scheme to bleak as the BLE address; ``connect_timeout`` is a
        regular argument::

            Riden.connect("bt://E1:F9:C6:24:71:C8", connect_timeout=5)

        Other URLs such as ``tcp://host:5020`` create an async RTU client;
        ``baudrate`` applies only to serial transports.  A bare name such as
        ``rd6012pw`` is resolved through named connection profiles loaded from
        ``connections.toml``.  ``connection_loader`` overrides the loader for
        this call; ``None`` disables named connections for this call.  Explicit
        keyword arguments override values from the profile.

        A ``BLEDevice`` from one shared scan is wrapped directly; a prebuilt
        ``BleTransport`` is accepted when its UUIDs or settings need to be
        customised.
        """
        loader = cls.connection_loader if isinstance(connection_loader, _Unset) else connection_loader
        raw_params: dict[str, object] = {
            "address": address,
            "baudrate": baudrate,
            "timeout": timeout,
            "connect_timeout": connect_timeout,
            "delay": delay,
            "auto_reconnect": auto_reconnect,
        }
        overrides = {key: value for key, value in raw_params.items() if value is not None}
        if not isinstance(response_retry, _Unset):
            overrides["response_retry"] = response_retry

        params = ConnectionParams.resolve(url, overrides, connection_loader=loader)
        client = make_modbus_transport(params)
        return cls(client, deps=deps)

    async def open(self) -> Self:
        if self._state is not None:
            return self

        try:
            await self._client.connect()
            # Identification is I/O, so it belongs to open(), not __init__.
            raw = await self._client.read_holding_registers(0, 4)
            model = Model.find(raw[0])
            layout = model.value.layout()
            decoded = layout.decode(
                layout.readers(
                    layout.dependency_order((Field.ID, Field.SN, Field.FW))
                ),
                tuple(raw), 
                0
            )
            self._state = Riden.State(
                client=self._client,
                id=decoded[Field.ID],
                sn=decoded[Field.SN],
                fw=decoded[Field.FW],
                model=model,
                layout=layout,
            )
        except BaseException:
            # __aexit__ is not called when __aenter__ raises.
            with contextlib.suppress(Exception):
                await self._client.disconnect()
            raise
        return self

    async def _read(
        self,
        fields: Iterable[FieldAny],
        supplied: Mapping[FieldAny, Any],
    ) -> dict[FieldAny, Any]:
        """Decode ``fields`` and their transitive dependencies.

        The result is keyed by :class:`FieldRef`.  ``supplied`` seeds the
        decoder: fields named there are taken as-is, so neither they nor their
        own dependencies are read, and they are available to the codecs of
        their dependents.  Every other dependency is read and decoded first.
        """
        state = self.state
        layout = state.layout

        # Dependencies are decoded before their dependents; unsupported
        # fields and cycles fail here, before any I/O.
        order = layout.dependency_order(fields, supplied.keys())

        # Readability is validated (and codecs collected) by the layout,
        # before any I/O.
        readers = layout.readers(order)

        span = layout.register_span(order)
        regs: Registers = ()
        start = 0
        if span is not None:
            start, count = span
            regs = tuple(await state.client.read_holding_registers(start, count))

        return layout.decode(readers, regs, start, supplied)

    async def read(
        self,
        *fields: FieldLike | Iterable[FieldLike],
        deps: FieldMapping = MappingProxyType({}),
    ) -> dict[str, Any]:
        """Return the requested fields, keyed by name.

        Fields that are only needed to decode another one are read but are not
        part of the result, so a request for one field returns exactly it.

        ``deps`` supplies values the caller already knows.  A field named there
        is not read from the device: its value is used as-is to decode the
        other fields, and it is returned unchanged if it is requested too.
        Values are semantic (``i_range`` is 0 or 1, not a raw register), and
        the caller is responsible for their correctness: a stale or wrong
        scale produces plausible-looking but wrong readings.
        """

        # dict.fromkeys() flattens, normalizes and deduplicates in one pass,
        # while preserving the requested order.
        requested = list(dict.fromkeys(flatten_fields(fields)))
        if not requested:
            return {}

        supplied = merge_fields(self._deps.get(), deps)
        values = await self._read(requested, supplied)

        # Dependencies are not part of the result: only what was requested.
        return {field.value: values[field] for field in requested}

    async def write(
        self,
        *values: FieldMapping,
        deps: FieldMapping = MappingProxyType({}),
        **fields: Any,
    ) -> None:
        """Write fields to the device.

        ``deps`` supplies values the caller already knows, like in
        :meth:`read`.  A field named there is neither read from the device nor
        written: it is used as-is to encode the other fields.  If the same
        field is passed for writing too, the written value wins.  Values are
        semantic, and the caller is responsible for their correctness.
        """
        state = self.state
        layout = state.layout

        updates = merge_fields(*values, fields)
        if not updates:
            return

        # Written fields are authoritative: a deps value for the same field is
        # ignored when the frame is encoded.
        supplied = merge_fields(self._deps.get(), deps, updates)

        # Support and writability are validated (and codecs collected) by the
        # layout, before any I/O.
        writers = layout.writers(updates)

        # A codec is encoded with the fields it declares in deps.  Supplied
        # fields are taken as-is; everything else is read first, in one
        # transaction, together with its own transitive dependencies.
        dependencies = await self._read(updates.keys(), supplied)

        # Encode and validate everything before touching the bus, so an invalid
        # value does not leave the device partially updated.
        encoded = layout.encode(writers, updates, dependencies)

        # Adjacent registers share one transaction; a block that another block
        # depends on is written first.
        for start, regs in layout.write_blocks(encoded):
            await state.client.write_multiple_registers(start, list(regs))

    @property
    def is_open(self) -> bool:
        """Whether the client has been opened and not closed since.

        This is a local lifecycle flag, not a live transport check:
        automatic reconnect may repair the link without changing it.
        """
        return self._state is not None

    async def close(self) -> None:
        if (state := self._state) is None:
            return
        self._state = None
        await state.client.disconnect()

    @override
    def __repr__(self) -> str:
        if (state := self._state) is None:
            return f"{type(self).__name__}(closed)"
        return f"{type(self).__name__}({state.model.name})"

    async def __aenter__(self) -> Self:
        return await self.open()

    async def __aexit__(self, *_):
        await self.close()
