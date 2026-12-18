# riden

An asynchronous client for Riden laboratory power supplies (RD6006, RD6006P,
RD6006-Max, RD6012, RD6012P, RD6012H, RD6018, RD6018P, RD6024, RD6030, RK6006,
RK6006H, RK6012, RK6018, RK4206H, RK8009).

It speaks Modbus RTU over a regular serial port, Bluetooth Low Energy (BLE),
or through a separate [`modbushub`](https://pypi.org/project/modbushub/0.1.0/)
TCP hub for WiFi modules.

## Features

- asyncio API: `async with Riden.connect(...) as rd: ...`;
- named connection profiles from TOML with inheritance via `extends`;
- Bluetooth LE via `bt://` URLs on Linux, macOS and Windows (`bleak`);
- WiFi through the separate `modbushub` TCP hub (`tcp://` URLs);
- Modbus RTU through `tmodbus`, including CRC/framing, timeouts and automatic
  reconnect;
- batched I/O instead of one transaction per field: any set of fields is read
  in one Modbus transaction, and written in one transaction per contiguous
  register block;
- automatic model detection and per-model voltage/current scaling, including
  the RD6012P switchable current range;
- read-only model metadata as regular fields: nominal limits, raw scales and
  write tolerances.

## Requirements

- Python 3.14 or newer;
- `tmodbus[async-serial]` for Modbus RTU (installed automatically);
- `bleak` for Bluetooth LE (installed automatically);
- `modbushub` 0.1.0 for WiFi modules (a separate service, not a Python dependency);
- Linux with BlueZ, macOS, or Windows for BLE; any OS supported by `serialx`
  for USB serial.

## Install

```sh
uv add riden
```

or with pip:

```sh
pip install riden
```

From source:

```sh
git clone https://github.com/acc15/riden
cd riden
uv sync
```

## Quick start

```python
import asyncio

from riden import Riden


async def main() -> None:
    async with Riden.connect("bt://E1:F9:C6:24:71:C8") as rd:
        print(await rd.read("v", "i", "p", "v_in"))

        # Several fields — a single device transaction.
        v, i, p = (await rd.read("v", "i", "p")).values()
        print(v, i, p)

        # Adjacent registers — a single write transaction.
        await rd.write(v_set=5.0, i_set=0.1)
        await rd.write(en=True)


if __name__ == "__main__":
    asyncio.run(main())
```

The address above is the BLE address, not the Classic SPP MAC. All Riden
modules advertise under the same name (`RK6006`), so the URL takes an address;
a device name cannot tell several supplies apart.

For USB serial, prefix the device path with `port:`:

```python
async with Riden.connect("port:/dev/ttyUSB0") as rd:
    ...
```

Use `port:COM3` on Windows. The USB port is opened at 115200 baud, the
factory setting. If the baud rate was changed in the device menu (9600, 19200,
38400, 57600), pass it explicitly. `timeout` is the Modbus response timeout in
seconds (default `1.0`), and `delay` is the pause between transactions (default
`0.02`):

```python
async with Riden.connect("port:/dev/ttyUSB0", baudrate=9600, timeout=0.5) as rd:
    ...
```

BLE has no baud rate; `baudrate` applies only to serial ports. The BLE
connection timeout is the `connect_timeout` argument of `Riden.connect`.

`auto_reconnect` (default `True`) enables tmodbus's automatic reconnect.
Set it to `False` for a strict one-shot session.

Construction parses the URL and builds the tmodbus client without I/O.
`async with` connects and reads the identity; a failed open closes the client
again. `close()` is idempotent.

USB works only when the USB interface is selected in the device menu.

### Several supplies in one loop

All clients share the caller's asyncio loop; no threads are involved:

```python
import asyncio

from riden import Riden


async def main() -> None:
    async with (
        Riden.connect("bt://<MAC1>") as master,
        Riden.connect("bt://<MAC2>") as follower1,
        Riden.connect("bt://<MAC3>") as follower2,
    ):
        while True:
            values = await master.read("v", "i")
            v, i = values["v"], values["i"]

            await asyncio.gather(
                follower1.write({"v_set": v, "i_set": i}),
                follower2.write({"v_set": v, "i_set": i}),
            )
            await asyncio.sleep(2)


if __name__ == "__main__":
    asyncio.run(main())
```

`async with` opens the clients sequentially, which also avoids BlueZ's
`InProgress` error from simultaneous discoveries. To connect several supplies
in parallel, scan once and pass the discovered `BLEDevice` objects directly:

```python
import asyncio

from bleak import BleakScanner
from riden import Riden

MAC1, MAC2, MAC3 = "E1:F9:C6:24:71:C8", "26:05:E9:A3:00:37", "AA:BB:CC:DD:EE:FF"


async def main() -> None:
    found = await BleakScanner.discover(timeout=5, return_adv=True)
    devices = [
        device for address, (device, _adv) in found.items()
        if address in {MAC1, MAC2, MAC3}
    ]

    rds = [Riden.connect(device) for device in devices]
    await asyncio.gather(*(rd.open() for rd in rds))
    try:
        ...
    finally:
        await asyncio.gather(*(rd.close() for rd in rds))


asyncio.run(main())
```

`BleTransport` is still exported for custom UUIDs or timeouts; `Riden.connect`
accepts a prebuilt transport as well.

### Example: voltage sweep + status

```python
import asyncio

from riden import Riden


async def main() -> None:
    async with Riden.connect("bt://E1:F9:C6:24:71:C8") as rd:
        try:
            await rd.write(v_set=0.0, i_set=0.1, en=True)

            for voltage in range(0, 60, 5):
                await rd.write(v_set=float(voltage))
                await asyncio.sleep(2)
                print(await rd.read("v", "i", "p", "v_in"))
        finally:
            await rd.write(v_set=0.0, en=False)


asyncio.run(main())
```

### Tk UI

The repository ships a small Tkinter demo in `scripts/tk_ui.py`: live readings,
setpoints applied with Enter, an output toggle and a `12 A` current-range
checkbox on switchable models, polled every 500 ms. The window title comes
from the connection URL or profile name. It is not part of the installed
package; run it from a source checkout:

```sh
uv run scripts/tk_ui.py
```

Without an argument the script uses `DEFAULT_URL` from `scripts/config.py`
(`"default"`), so it connects to the `[default]` connection profile. Pass a
profile name or a `bt://` / `port:` URL to override it:

```sh
uv run scripts/tk_ui.py rd6012pw
uv run scripts/tk_ui.py "bt://E1:F9:C6:24:71:C8"
```

The seven-segment digits use the DSEG7 font when it is installed and plain
monospace otherwise.

Example — controlling multiple PSUs with `scripts/tk_ui.py`:

![Riden rk6012](https://raw.githubusercontent.com/acc15/riden/master/assets/tk_ui_rk6012.png)

![Riden rd6012pw](https://raw.githubusercontent.com/acc15/riden/master/assets/tk_ui_rd6012pw.png)

## Bluetooth LE

The BLE transport uses `bleak` and works on Linux, macOS and Windows. The
Riden module does not require pairing: power the supply on and connect. All
modules advertise under the same name (`RK6006`), so use the BLE address, not
the name. On the tested RK6006/RK6012 the BLE address is the Classic SPP MAC
minus one; a scan (`bluetoothctl`, `BleakScanner`) shows the exact address. On
macOS the BLE address is a CoreBluetooth UUID rather than a MAC.

### Finding the BLE address

On Linux, use `bluetoothctl`:

```sh
bluetoothctl
# inside the interactive prompt:
scan on
# look for a line like:
# Device E1:F9:C6:24:71:C8 RK6006
```

On any OS supported by bleak, scan from the machine that will connect:

```sh
uv run python - <<'EOF'
import asyncio
from bleak import BleakScanner


async def main() -> None:
    found = await BleakScanner.discover(timeout=5, return_adv=True)
    for address, (device, _adv) in found.items():
        print(address, device.name)


asyncio.run(main())
EOF
```

All Riden BLE modules advertise as `RK6006`; if several are nearby, turn the
others off or compare the address/signal. On Android, a BLE scanner app such
as nRF Connect or BLE Scanner shows the advertised name and MAC address. On
iPhone, scanner apps usually show a CoreBluetooth UUID instead of the MAC
because iOS hides hardware addresses.

The `bt://` scheme is accepted. Everything after `://` is passed to bleak as
the BLE address; there is no URL query parsing:

```python
async with Riden.connect("bt://E1:F9:C6:24:71:C8", connect_timeout=5) as rd:
    ...
```

`timeout`, `delay` and `connect_timeout` are regular arguments of
`Riden.connect`, as with any other port.

No keepalive is needed: both tested Riden BLE modules keep an idle link for at
least a minute. If a particular adapter drops an idle link, tmodbus's
automatic reconnect opens it again on the next transaction.

## WiFi

The stock WiFi module is a **TCP client**, not a server: it connects to a
configured server on port `8080` and exchanges Modbus RTU frames over that
socket. `riden` therefore does not connect to the power supply directly.
Instead, run [`modbushub` 0.1.0](https://pypi.org/project/modbushub/0.1.0/)
— a small TCP hub that accepts the module's connection, keeps it open, and
exposes it as RTU over TCP:

![Riden PSU connected through modbushub](https://raw.githubusercontent.com/acc15/riden/master/assets/wifi.svg)

*PlantUML source: [`assets/wifi.puml`](https://github.com/acc15/riden/blob/master/assets/wifi.puml).*

`modbushub` has two independent listeners:

- device listener: `8080` (where the WiFi module connects);
- client listener: `5020` by default (where `riden` connects);
- mappings are `IP -> unit ID` in `modbushub.toml`.

### What you need

- A PSU with the stock WiFi module. Use **2.4 GHz WiFi only**, WPA2; disable
  router AP isolation and WMM.
- A machine for `modbushub` that stays reachable from the PSU. It can be a
  Linux/Windows/macOS host or a small always-on device; `modbushub` requires
  Python 3.14+ (or install it on another suitable machine).
- A machine with a WiFi adapter connected to the same 2.4 GHz network for
  provisioning. It can be the hub host if it has WiFi, another laptop/Mac, or
  a machine with a USB WiFi dongle. The hub host itself does not need WiFi if
  provisioning is done from another device.

### 1. Install and start modbushub

On the machine that will keep the connection:

```sh
pip install modbushub==0.1.0
# or, with uv:
uv tool install modbushub==0.1.0
```

Create `modbushub.toml`:

```toml
[server]
device_port = 8080
client_port = 5020

[devices]
"192.168.1.51" = 1
```

`192.168.1.51` is the supply's LAN address and `1` is the Modbus unit ID set
in its menu. Keep device IPs stable (DHCP reservations): unknown IPs are
logged and rejected. Start the hub on the machine that will hold the
connection:

```sh
modbushub modbushub.toml
```

### 2. Provision the WiFi module

Provisioning uses ESP-Touch and therefore needs a device with a WiFi adapter
on the same 2.4 GHz network that can run Python: a laptop/Mac, a WiFi dongle,
or in principle Android via Termux / iPhone via Pythonista or a-Shell (see
the note below). It can be a different machine from the hub host.

On the PSU:

1. Enter the menu (`Shift+0`), open `Communication Interface`, select
   `WiFi`, set `Address = <unit ID>`, and exit the menu.
2. Power-cycle the PSU. When the `WiFi Config` screen appears, if a reset
   button is offered for a previously saved network, press the left arrow and
   then Enter to clear the old network configuration.
3. Find the WiFi adapter address on the provisioning machine (`ip addr` /
   `hostname -I` on Linux, `ipconfig getifaddr en0` on macOS, `ipconfig` on
   Windows; in Termux `termux-wifi-connectioninfo` or `ip addr`).
4. Run the included provisioning script:

```sh
python3 scripts/provision.py 'SSID' 'password' '<hub_ip>' --adapter_ip '<wifi_ip>'
```

`<hub_ip>` is the hub host's LAN IP (advertised to the supply as its Server
IP); `<wifi_ip>` is the local WiFi adapter address of the machine sending the
ESP-Touch packets. It is not the hub IP unless that machine's WiFi adapter is
the hub address.

Follow the script prompts: press Enter when the supply shows the advertised
server IP / `Connecting wifi`, then wait for `Connecting server` and press
Enter again. The script is adapted from
[pgreenland/RidenRD60xxMQTT](https://github.com/pgreenland/RidenRD60xxMQTT/blob/main/provisioning/provision.py)
and is GPL-3.0. Allow Local Network access for the terminal on macOS.

Android/iPhone note: `provision.py` uses only the Python standard library and
UDP broadcast, so Android via Termux and iPhone via Pythonista/a-Shell can
run it in principle if the app has Local Network permission and is on the
same 2.4 GHz network. These phone paths are not the primary tested setup. The
official Riden mobile app uses the same ESP-Touch mechanism but advertises
the phone's IP, so it is not a substitute when the hub runs on another host.

### 3. Watch the modbushub log

With the hub running, the successful connection appears in its log:

```text
device 192.168.1.51 -> unit 1
```

If using the systemd user service, watch it with `journalctl --user -u modbushub -f`;
otherwise check the terminal running `modbushub`.

If no line appears: check that the PSU menu has `Communication Interface = WiFi`
and the expected `Address`, that the provisioned Server IP is the hub host,
that the hub was started before the PSU, and that the PSU and hub are on the
same LAN. Some WiFi modules need another power cycle or re-provisioning.

### 4. Connect through riden

Once the supply is connected, connect through the hub:

```python
async with Riden.connect("tcp://<hub_ip>:<hub_port>", address=<psu_address>) as rd:
    print(await rd.read("v", "i", "p", "en"))
```

For example, with the config above:

```python
async with Riden.connect("tcp://192.168.1.24:5020", address=1) as rd:
    ...
```

Or define a profile in `connections.toml` (see [Named connections](#named-connections)):

```toml
[rd6012pw]
url = "tcp://192.168.1.24:5020"
address = 1
```

and connect by name:

```python
async with Riden.connect("rd6012pw") as rd:
    ...
```

`address` is the unit ID configured in the supply's menu and in
`modbushub.toml`. The hub routes the connection by the first byte of the
first RTU frame; after that it is a transparent byte bridge. The hub keeps the
supply connection open across client sessions and allows one client per
supply. It speaks **Modbus RTU over TCP**, not Modbus TCP (no MBAP).

Start the hub before powering the supply. If the supply does not reconnect
after a hub restart, power-cycle it.

## Named connections

A bare string names a connection profile loaded lazily from
`$XDG_CONFIG_HOME/riden/connections.toml`, or
`~/.config/riden/connections.toml` by default (on Windows:
`%APPDATA%\riden\connections.toml`). The file is parsed once and cached; it is
not touched for `bt://`, `tcp://` or `port:` URLs.

```toml
[modbushub]
url = "tcp://192.168.1.250:5020"
delay = 0.1

[rd6012pw]
extends = "modbushub"
address = 1

[rd6012pw2]
extends = "modbushub"
address = 2

[default]
extends = "rd6012pw"

[bench-usb]
url = "port:/dev/ttyUSB0"
baudrate = 9600
timeout = 0.5
```

`[default]` is a convention used by the repository scripts:
`scripts/config.py` sets `DEFAULT_URL = "default"`, so
`uv run scripts/tk_ui.py` connects to the PSU selected by `[default]` without
extra arguments. Change `extends` on `[default]` to choose another default
profile.

Supported TOML fields are `url` (required), `address`, `baudrate`, `timeout`,
`connect_timeout`, `delay` and `auto_reconnect`. Omitted fields use the same
defaults as `Riden.connect`. A profile can inherit from another profile with
`extends = "<name>"` and override any fields; the parent's `url` is inherited
unless overridden. The profile's `url` must be a transport URL such as
`port:/dev/ttyUSB0`, `bt://...`, `tcp://...` or another `scheme://` URL.
A programmatic loader may additionally set `response_retry`
(`AsyncRetrying | None`); TOML cannot express it.

```python
async with Riden.connect("rd6012pw") as rd:
    ...

# Explicit arguments override values from the profile:
async with Riden.connect("rd6012pw", address=2) as rd:
    ...
```

The loader can be overridden per call, or disabled with `None`:

```python
from riden.config import toml_loader

Riden.connect("rd6012pw", connection_loader=toml_loader("~/other.toml"))
Riden.connect("rd6012pw", connection_loader=None)
```

The process-wide default loader can be replaced or disabled too:

```python
Riden.connection_loader = toml_loader("~/other.toml")
Riden.connection_loader = None
```

## Fields

The source of truth for field names is [`src/riden/field.py`](https://github.com/acc15/riden/blob/master/src/riden/field.py);
model-specific register maps and scaling live in
[`src/riden/spec.py`](https://github.com/acc15/riden/blob/master/src/riden/spec.py).

Field names are case-insensitive on input, so `"V"`, `"v"`, `"M1_V"` and
`"m1_v"` all refer to the same field.  Results are keyed by the canonical
lowercase name (`"v"`, `"m1_v"`), not by the spelling that was passed in.

### Basic fields

| Field | Meaning | Units / values | Access |
|-------|---------|----------------|--------|
| `ID` | Model code reported by the device | integer | read |
| `SN` | Serial number | integer | read |
| `FW` | Firmware version | float (e.g. `1.55`) | read |
| `TEMP_C`, `TEMP_F` | Internal temperature | °C / °F | read |
| `V_SET` | Output voltage setpoint | V | read/write |
| `I_SET` | Output current setpoint | A | read/write |
| `V` | Measured output voltage | V | read |
| `I` | Measured output current | A | read |
| `P` | Measured output power | W | read |
| `V_IN` | Input voltage | V | read |
| `LOCK` | Front-panel lock | bool | read/write |
| `PROTECTION` | Protection state | `Protection.NONE` / `OVP` / `OCP` | read |
| `MODE` | Output mode | `Mode.CV` / `Mode.CC` | read |
| `EN` | Output enable | bool | read/write |
| `PRESET` | Selected preset | integer index | read/write |
| `I_RANGE` | Current range | `False`/`0` = 6 A, `True`/`1` = 12 A | read/write |
| `BAT_EN` | Battery mode enabled | bool | read |
| `BAT_V` | Battery voltage | V | read |
| `EXT_TEMP_C`, `EXT_TEMP_F` | External temperature | °C / °F | read |
| `AH`, `WH` | Battery charge / energy | Ah / Wh | read |
| `YEAR` … `SECOND` | Device clock fields | integers | read/write |
| `TAKE_OK`, `TAKE_OUT`, `BOOT_EN`, `VOLUME`, `LOGO`, `LANG`, `BACKLIGHT` | Device settings | see `field.py` | read/write |

The `Field` enum also contains calibration fields (`CAL_*`) and other
low-level/service fields. Treat the enum in
[`src/riden/field.py`](https://github.com/acc15/riden/blob/master/src/riden/field.py) and the register map in
[`src/riden/spec.py`](https://github.com/acc15/riden/blob/master/src/riden/spec.py) as the authoritative reference.

### Model metadata

Models expose their nominal limits, raw scales and write tolerances as
ordinary read-only fields. They are virtual: reading them costs no I/O.
The exception is RD6012P, where `I_MAX`/`I_SCALE` and the per-preset
`m*_i_max`/`m*_i_scale` fields read the current range registers they follow;
see the RD6012P section below.

| Field | Meaning |
|-------|---------|
| `V_MAX` | nominal voltage limit, V |
| `V_SCALE` | raw units per volt (`1000` means 1 mV) |
| `V_TOLERANCE` | extra volts accepted by `V_SET` and preset V |
| `OVP_TOLERANCE` | extra volts accepted by preset OVP |
| `I_MAX` | current limit of the selected output range, A |
| `I_SCALE` | raw units per ampere of the selected output range |
| `I_TOLERANCE` | extra amperes accepted by `I_SET` and preset I |
| `OCP_TOLERANCE` | extra amperes accepted by preset OCP |
| `I_RANGE_SWITCHABLE` | whether the model has a selectable current range |
| `P_MAX` | nominal rated power, W (`v_max * max(i_max)`) |
| `P_SCALE` | raw units per watt |
| `m*_i_max`, `m*_i_scale` | current limit and scale of one preset |

`I_MAX`/`I_SCALE` follow the output range, while each preset's
`m*_i_max`/`m*_i_scale` pair follows that preset's own range. `P_MAX` is
nominal and does not change with the range: for RD6012P it is 720 W even in
the 6 A range.

Tolerance is the margin the device accepts above the nominal limit for a
write, not measurement accuracy. The actual encoding limits are
`V_MAX + V_TOLERANCE` for voltage setpoints, `V_MAX + OVP_TOLERANCE` for OVP,
`I_MAX + I_TOLERANCE` for current setpoints and `I_MAX + OCP_TOLERANCE` for
OCP.

```python
meta = await rd.read("v_max", "v_scale", "i_max", "i_scale", "p_max")

# The selected range limit and its write margin, in one read.
limits = await rd.read("i_max", "i_tolerance")
max_current = limits["i_max"] + limits["i_tolerance"]
```

Metadata fields are read-only: passing one to `write()` raises `ValueError`
before any I/O. They can still be supplied in `deps` to override how another
field is decoded or encoded; as with any `deps`, the caller is responsible for
the values.

### Presets

Preset fields can be named as strings (`"m1_v"`, `"m1_i_range"`) or built
from a preset number and a `PresetParam`:

```python
from riden import PresetField, PresetParam

v = PresetField(1, PresetParam.V)       # m1_v
i = PresetField(1, PresetParam.I)       # m1_i
ovp = PresetField(1, PresetParam.OVP)   # m1_ovp

# A PresetField is a str, so it indexes the name-keyed result directly.
value = (await rd.read(v))[v]

await rd.write({i: 1.0, ovp: 60.0})
```

`PresetParam` is the parameter inside a preset (`V`, `I`, `OVP`, `OCP`,
`I_RANGE`, `I_MAX`, `I_SCALE`); `PresetField` adds the preset number. Both
forms work in `read()`, `write()` and `deps=`.

A whole preset can be handled with `Preset`:

```python
from riden import Preset

# Read every field of M1 in one transaction.
preset = await rd.read(Preset(1))

# Read only selected fields.
values = await rd.read(Preset(1).only("v", "i"))

# Build the write mapping from parameter names or PresetParam members.
await rd.write(Preset(1).params(v=12.0, i=1.0, ocp=5.0))
await rd.write(Preset(1).params({PresetParam.V: 12.0}, i=1.0))
```

`Preset.params()` maps parameter names/enums to `PresetField` keys of that
preset. Later mappings override earlier ones, and keyword arguments override
mappings, just like `Riden.write()`.

### RD6012P / RD6012PW current range

These models have two current ranges, switched on the front panel: 6 A with
0.1 mA resolution and 12 A with 1 mA resolution. The selected range is
reported in register 20 (`Field.I_RANGE`: `0` is 6 A, otherwise 12 A), and
the library scales every output current by the range that is actually
selected: `10000` for 6 A, `1000` for 12 A. The selected limit and scale are
also available as `I_MAX`/`I_SCALE`, and per preset as `m*_i_max`/`m*_i_scale`.
Reading `I_MAX`/`I_SCALE` reads `I_RANGE` (register 20) in the same
transaction; a preset's `m*_i_max`/`m*_i_scale` reads that preset's
`m*_i_range` (register 84 for M0, 89 for M1, and so on). On models without a
range switch these fields are constants and need no I/O.

Reading a current also reads the range, in the same transaction:

```python
# I (11) and I_RANGE (20): one read, registers 11-20
i = (await rd.read("i"))["i"]
```

If the range is already known, pass it as `deps`: the range register is not
read, its value is used to decode the other fields, and the result keeps the
same shape. This is useful in a loop that reads currents while the range stays
fixed:

```python
# I_RANGE is unknown: read I_SET (9), I (11) and I_RANGE (20)
values = await rd.read("i_set", "i", "i_range")

# I_RANGE is known: read only I_SET (9) and I (11); I_RANGE is taken from deps
values = await rd.read(
    "i_set", "i", "i_range", deps={"i_range": values["i_range"]}
)
```

When the same dependencies are needed repeatedly, apply them to a block:

```python
with rd.deps({"i_range": 0}):
    while True:
        values = await rd.read("i")
        await asyncio.sleep(1)
```

The scope nests, and an explicit `deps=` argument overrides the scope.
Dependencies can also be established for the whole session:

```python
async with Riden.connect("bt://E1:F9:C6:24:71:C8", deps={"i_range": 0}) as rd:
    value = await rd.read("i")  # I_RANGE is taken from the session defaults
```

Measured current needs only the scale, so a known scale alone avoids the range
register:

```python
# The 12 A scale is known: read only I (11), not I_RANGE (20)
i = (await rd.read("i", deps={"i_scale": 1000}))["i"]
```

`deps` values are semantic (`i_range` is 0 or 1, not a raw register). The
caller is responsible for their correctness: a stale or wrong range produces
plausible-looking but wrong readings.

A write needs the range to encode the current, so the range is read first
and then the setpoint is written. If the caller supplies `i_range`, it is
used as-is, nothing is read, and the range register is written before the
current:

```python
# 1 read of I_RANGE, then 1 write of I_SET
await rd.write(i_set=0.5)

# No reads: I_RANGE is written first, then I_SET
await rd.write(i_set=0.5, i_range=0)
```

If the range is known but must not be written, pass it as `deps` instead:

```python
# No reads and no range write: I_RANGE is used only to encode I_SET
await rd.write(i_set=0.5, deps={"i_range": 0})
```

When all encoding dependencies are known, even the range register is not
needed:

```python
# No reads: scale, limit and tolerance come from deps
await rd.write(i_set=0.5, deps={"i_scale": 10000, "i_max": 6, "i_tolerance": 0.1})
```

Values passed as fields are authoritative: if a field is both written and
named in `deps`, the written value is used.

Every preset M0..M9 has its own range register, so a preset takes five
registers instead of four (V, I, OVP, OCP, I_RANGE):

| Preset | V   | I   | OVP | OCP | I_RANGE |
|--------|-----|-----|-----|-----|---------|
| M0     | 80  | 81  | 82  | 83  | 84      |
| M1     | 85  | 86  | 87  | 88  | 89      |
| ...    |     |     |     |     |         |
| M9     | 125 | 126 | 127 | 128 | 129     |

A preset's `m*_i` and `m*_ocp` are scaled by its own `m*_i_range`, so a
complete preset is still one transaction and needs no reads:

```python
# One write of five registers starting at 85
await rd.write(m1_v=5.0, m1_i=1.0, m1_ovp=60.0, m1_ocp=1.0, m1_i_range=0)
```

On models without a selectable range, `m0_i_range`..`m9_i_range` are virtual:
reading them returns `False`, and writing them is accepted but changes
nothing. `I_RANGE` is a real register on all models; models without a range
switch report `0`.

The 12 A range also has its own output-current calibration pair,
`Field.CAL_I12_ZERO` / `Field.CAL_I12_SCALE` (registers 63 and 64).

One thing is not verified on hardware: whether the device rescales currents
already stored in a preset when the front-panel range changes. The library
always writes a preset's currents together with its range register, so a
freshly written preset is consistent.

## Performance

Reads and writes are batched differently, because Modbus can read a register
range with gaps in it, but it cannot write a sparse list of registers.

**`read()` always uses one transaction.** It computes the overall address
range of the requested fields and reads all of it at once, including any
registers between them, then decodes the fields:

```python
# V (10), I (11), P (12-13): 1 transaction, registers 10-13
v, i, p = (await rd.read("v", "i", "p")).values()

# V_SET (8) and EN (18): still 1 transaction, but registers 8-18 (11 registers)
await rd.read("v_set", "en")
```

Fields far apart make that one transaction longer, so grouping nearby fields
is preferable. Dependencies passed through `deps` are not read, so a request
with every dependency supplied needs no transaction at all:

```python
# Only v: one transaction, register 10
await rd.read("v")

# v and a known i_range: still one transaction, register 10
await rd.read("v", deps={"i_range": 0})
```

Virtual metadata fields do not widen the span. The exception is the
range-dependent current metadata on RD6012P; see the RD6012P section below.

**`write()` uses one transaction per contiguous block.** It encodes and
validates all values first, then merges fields whose registers follow each
other without a gap into one block. Every gap starts a new block and a new
transaction. A value scaled by another field needs that field first: a missing
dependency is read in one transaction, while a dependency passed by the caller
is used as-is. A dependency passed through `deps` is neither read nor written.

```python
# V_SET (8) and I_SET (9) are adjacent: 1 transaction
await rd.write(v_set=5.0, i_set=0.1)

# V_SET (8), I_SET (9) and EN (18): 2 transactions,
# registers 8-9, then register 18
await rd.write(v_set=5.0, i_set=0.1, en=True)
```

Since every value is validated before the first transaction, an invalid value
never leaves the device partially updated. A link failure between the
transactions still can: if the second write fails, the first one has
already been applied.

## Development

```sh
uv sync
uv build          # sdist + wheel in dist/
just check        # ty + ruff + pytest
```

Scripts in `scripts/` are run through `uv run`:

```sh
uv run scripts/v_sweep.py
uv run scripts/link_test.py "bt://E1:F9:C6:24:71:C8"
```

`just --list` shows the remaining tasks.

## Releasing

Releases are prepared with `bump-my-version` (configured in `pyproject.toml`).
It bumps the version, runs `just check`, updates `uv.lock`, builds the
artifacts, commits and creates an annotated `v<version>` tag:

```sh
just bump patch           # bump, build, commit and tag
just bump minor           # minor (or major)
just bump minor --dry-run # verify without changing anything
just publish              # upload dist/ to PyPI
just publish --dry-run    # verify the upload without sending
git push --follow-tags    # bump-my-version does not push
```

The version part is required by `bump-my-version`: `just bump` without
`patch`/`minor`/`major` fails. `just publish` uploads the existing `dist/`
artifacts; `just bump` already builds them, or run `just build` explicitly.

Publishing tokens are read from `.env` (see `.env.example`). The working tree
must be clean: `bump-my-version` refuses to bump otherwise.

`just publish-test` uploads the current `dist/` to TestPyPI without bumping or
tagging. TestPyPI never accepts the same filename twice, even after the
release is deleted, so a repeated test needs a new version.

## License

MIT — see [LICENSE](https://github.com/acc15/riden/blob/master/LICENSE).
