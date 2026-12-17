#!/usr/bin/env python3
"""Minimal Tk UI for a Riden power supply.

Run with a named connection profile, serial URL or Bluetooth URL::

    uv run scripts/tk_ui.py
    uv run scripts/tk_ui.py rd6012pw
    uv run scripts/tk_ui.py bt://E1:F9:C6:24:71:C8
"""

import asyncio
import logging
import math
import sys
import threading
import tkinter as tk
import tkinter.font as tkfont
from typing import Any

import config

from riden import Field, Mode, Riden

log = logging.getLogger(__name__)

FIELDS = (
    Field.V_SET,
    Field.I_SET,
    Field.V,
    Field.I,
    Field.P,
    Field.EN,
    Field.MODE,
    Field.V_SCALE,
    Field.I_SCALE,
    Field.P_SCALE,
    Field.V_MAX,
    Field.V_TOLERANCE,
    Field.I_MAX,
    Field.I_TOLERANCE,
    Field.I_RANGE,
    Field.I_RANGE_SWITCHABLE,
)
POLL_MS = 500

GAP = 24

# DSEG7's "!" glyph is blank but exactly as wide as a digit, which keeps the
# decimal points aligned. Fall back to monospace with plain spaces otherwise.
DSEG = "DSEG7 Classic"

# Global UI scale. Tk's `tk scaling` has no effect on Xft fonts here, so the
# default fonts used by labels, buttons and entries are scaled explicitly,
# together with the DSEG digits.
SCALE = 2

BG = "black"
FG = "white"

# Output button colours.
EN_ON = "#1e7d1e"
EN_ON_ACTIVE = "#2a9c2a"
EN_OFF_ACTIVE = "#333333"

# Background tint of the I reading while the output is in CC.
MODE_CC = "#3d2b00"

# Entry background: it holds the device value / it does not.
MATCH = "#0e2e0e"
INVALID = "#b02020"


def _decimals(scale: int) -> int:
    """Fraction digits implied by a raw-units-per-unit scale."""
    return min(4, len(str(int(scale))) - 1)


def _fixed(value: float, scale: int) -> str:
    """Format ``value`` with exactly the precision of ``scale``."""
    return f"{float(value):.{_decimals(scale)}f}"


def _quantize(value: float, scale: int, maximum: float, tolerance: float) -> float:
    """Clamp to ``0..maximum + tolerance`` and round to the device scale."""
    raw = round(value * scale)
    limit = round((maximum + tolerance) * scale)
    return min(max(raw, 0), limit) / scale


class App:
    def __init__(self, root: tk.Tk, url: str) -> None:
        self.root = root
        self.url = url
        self.dseg = DSEG in tkfont.families(root)
        self.digits = tkfont.Font(family=DSEG if self.dseg else "monospace", size=round(20 * SCALE))
        self.requests: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        self.loop = asyncio.new_event_loop()
        self.error: Exception | None = None
        self.closing = False
        self.dirty: set[str] = set()  # setpoints edited but not written yet
        self.awaiting: set[str] = set()  # setpoints written, no reply yet
        self.limits: dict[str, tuple[int, float, float]] = {}  # scale, max, tolerance
        self.i_range_switchable = False

        root.configure(background=BG)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        body = tk.Frame(root, padx=GAP, pady=GAP, background=BG)
        body.grid(row=0, column=0, sticky="nsew")
        body.columnconfigure(2, weight=1)

        self._vars: list[tk.StringVar] = []  # Tk variables die with their Python object
        self.i_control = tk.Frame(body, background=BG)
        self.i_control.columnconfigure(0, weight=1)
        self.entries = {
            "v_set": self._entry(body, "v_set"),
            "i_set": self._entry(self.i_control, "i_set"),
        }
        self.i_range_var = tk.BooleanVar(value=False)
        self.i_range_check = tk.Checkbutton(
            self.i_control,
            text="12 A",
            variable=self.i_range_var,
            command=self.toggle_range,
            background=BG,
            foreground=FG,
            activebackground=BG,
            activeforeground=FG,
            selectcolor=EN_OFF_ACTIVE,
        )
        self.entries["i_set"].grid(row=0, column=0, sticky="we")
        self.i_range_check.grid(row=0, column=1, sticky="w", padx=(10, 0))
        self.i_range_check.grid_remove()
        self.en_button = tk.Button(
            body,
            text="?",
            command=self.toggle_en,
            state="disabled",
            background=BG,
            foreground=FG,
            activebackground=EN_OFF_ACTIVE,
            activeforeground=FG,
        )

        self.readings: dict[str, tk.Label] = {}
        controls = (self.entries["v_set"], self.i_control, self.en_button)
        for row, (key, control) in enumerate(zip(("v", "i", "p"), controls)):
            pady = (0, GAP) if row < 2 else 0
            tk.Label(body, text=key.upper(), background=BG, foreground=FG).grid(
                row=row, column=0, sticky="w", padx=(0, 10), pady=pady
            )
            reading = tk.Label(
                body,
                text=self._number(0, 10000),
                background=BG,
                foreground="red",
                font=self.digits,
            )
            reading.grid(row=row, column=1, sticky="w", pady=pady)
            self.readings[key] = reading
            control.grid(row=row, column=2, sticky="we", padx=(GAP, 0), pady=pady)

        root.protocol("WM_DELETE_WINDOW", self.close)
        self.thread = threading.Thread(target=self._run_worker, daemon=True)
        root.after(0, self.thread.start)

    def _entry(self, parent: tk.Widget, key: str) -> tk.Entry:
        var = tk.StringVar()
        self._vars.append(var)
        entry = tk.Entry(
            parent,
            textvariable=var,
            background=BG,
            foreground=FG,
            insertbackground=FG,
            highlightthickness=0,
        )
        var.trace_add("write", lambda *_: self._changed(key))
        for event in ("<FocusOut>", "<Return>"):
            entry.bind(event, lambda _: self._write_entry(key))
        # X11: Tk pastes the PRIMARY selection on a bare Insert. Keep it off,
        # but leave Shift+Insert (the real clipboard paste) working.
        entry.bind("<Insert>", lambda e: None if int(e.state) & 0x1 else "break")
        return entry

    # --- worker thread ---------------------------------------------------

    def _run_worker(self) -> None:
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self._worker())
        finally:
            self.loop.close()

    async def _worker(self) -> None:
        try:
            async with Riden.connect(self.url) as rd:
                self._emit(self._show, await rd.read(*FIELDS))
                while True:
                    op, payload = await self.requests.get()
                    if op == "stop":
                        await rd.write(en=False)
                        return
                    if op == "read":
                        self._emit(self._show, await rd.read(*payload))
                        continue
                    try:
                        await rd.write(payload)
                    except ValueError as exc:
                        log.warning("write rejected: %s", exc)
                        self._emit(self._written, payload, INVALID)
                    else:
                        self._emit(self._written, payload, MATCH)
        except Exception as exc:  # noqa: BLE001 - re-raised in the main thread
            if not self.closing:
                self._emit(self._fatal, exc)

    def _emit(self, callback: Any, *args: Any) -> None:
        """Run ``callback(*args)`` in the Tk thread."""
        if self.closing:
            return
        try:
            self.root.after(0, callback, *args)
        except (RuntimeError, tk.TclError) as exc:
            log.warning("after failed: %s", exc)

    def _send(self, op: str, payload: Any = None) -> None:
        """Queue a request for the worker."""
        if self.closing and op != "stop":
            return
        try:
            self.loop.call_soon_threadsafe(self.requests.put_nowait, (op, payload))
        except RuntimeError:  # the loop is already closed
            pass

    # --- Tk thread -------------------------------------------------------

    def _fatal(self, exc: Exception) -> None:
        self.error = exc
        self.root.destroy()

    def _show(self, values: dict[str, Any]) -> None:
        self.limits["v_set"] = (values["v_scale"], values["v_max"], values["v_tolerance"])
        self.limits["i_set"] = (values["i_scale"], values["i_max"], values["i_tolerance"])
        for key, reading in self.readings.items():
            scale = values[f"{key}_scale"]
            reading.configure(text=self._number(values[key], scale))

        en = bool(values["en"])
        text = "ON" if en else "OFF"
        if self.en_button.cget("text") != text:
            self.en_button.configure(
                text=text,
                background=EN_ON if en else BG,
                activebackground=EN_ON_ACTIVE if en else EN_OFF_ACTIVE,
                state="normal",
            )
        mode = Mode(values["mode"])
        self.readings["i"].configure(background=MODE_CC if en and mode is Mode.CC else BG)

        switchable = bool(values["i_range_switchable"])
        if switchable != self.i_range_switchable:
            self.i_range_switchable = switchable
            if switchable:
                self.i_range_check.grid()
            else:
                self.i_range_check.grid_remove()
        if "i_range" not in self.awaiting:
            self.i_range_var.set(bool(values["i_range"]))

        for key, entry in self.entries.items():
            self._sync_entry(key, entry, float(values[key]), self.limits[key][0])

        if self.root.state() == "withdrawn":
            self.root.deiconify()
        self.root.after(POLL_MS, self._send, "read", FIELDS)

    def _written(self, payload: dict[str, Any], color: str) -> None:
        for key, entry in self.entries.items():
            if key in payload:
                self.awaiting.discard(key)
                if key not in self.dirty:
                    entry.configure(background=color)
        if "i_range" in payload:
            self.awaiting.discard("i_range")

    def _number(self, value: Any, scale: int) -> str:
        """Lay a reading out in a fixed 4+4 cell field around the dot."""
        whole, _, frac = _fixed(value, scale).partition(".")
        pad = "!" if self.dseg else " "
        return f"{whole.rjust(4, pad)}.{frac.ljust(4, pad)}"

    def _changed(self, key: str) -> None:
        self.dirty.add(key)
        self.entries[key].configure(background=BG)

    def _sync_entry(self, key: str, entry: tk.Entry, value: float, scale: int) -> None:
        if key in self.awaiting or key in self.dirty:
            return
        text = _fixed(value, scale)
        if not entry.get():
            entry.insert(0, text)
            self.dirty.discard(key)  # undo _changed(): this is not a user edit
            match = True
        else:
            try:
                match = _fixed(float(entry.get()), scale) == text
            except ValueError:
                match = False
        entry.configure(background=MATCH if match else INVALID)

    def _write_entry(self, key: str) -> None:
        entry = self.entries[key]
        try:
            value = float(entry.get())
        except ValueError:
            entry.configure(background=INVALID)
            return
        if not math.isfinite(value):
            entry.configure(background=INVALID)
            return
        if key in self.limits:
            scale, maximum, tolerance = self.limits[key]
            value = _quantize(value, scale, maximum, tolerance)
            text = _fixed(value, scale)
            if entry.get() != text:
                entry.delete(0, tk.END)
                entry.insert(0, text)
        self.dirty.discard(key)
        self.awaiting.add(key)
        self._send("write", {key: value})

    def toggle_range(self) -> None:
        if not self.i_range_switchable:
            return
        self.awaiting.add("i_range")
        self._send("write", {"i_range": bool(self.i_range_var.get())})

    def toggle_en(self) -> None:
        self._send("write", {"en": self.en_button.cget("text") != "ON"})

    def close(self) -> None:
        if self.closing:
            return
        self.closing = True
        self._send("stop")
        self.root.destroy()


def main() -> None:
    url = sys.argv[1] if len(sys.argv) > 1 else config.DEFAULT_URL
    root = tk.Tk()
    for name in ("TkDefaultFont", "TkTextFont"):
        font = tkfont.nametofont(name)
        font.configure(size=round(float(font.cget("size")) * SCALE))
    root.title(f"Riden — {url}")
    root.withdraw()
    app = App(root, url)
    try:
        root.mainloop()
    except KeyboardInterrupt:
        app.close()
    finally:
        while app.thread.is_alive():
            try:
                app.thread.join()
            except KeyboardInterrupt:
                pass
    if app.error is not None:
        raise app.error


if __name__ == "__main__":
    main()
