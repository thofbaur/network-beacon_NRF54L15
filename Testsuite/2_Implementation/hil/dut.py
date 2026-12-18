"""Debugger access to a development kit over its on-board J-Link: reset,
halt, and the RTT console (printk output of hil.conf builds)."""

from __future__ import annotations

import contextlib
import re
import threading
import time
from dataclasses import dataclass, field

DEVICE = "nRF54L15_M33"


@dataclass
class Dut:
    jlink_serial: int
    _jlink: object = None
    _text: str = ""
    lines: list[str] = field(default_factory=list)
    # J-Link access from polled()'s background thread and the test thread.
    _lock: threading.RLock = field(default_factory=threading.RLock)

    def connect(self) -> "Dut":
        import pylink

        jlink = pylink.JLink()
        jlink.open(serial_no=self.jlink_serial)
        jlink.set_tif(pylink.enums.JLinkInterfaces.SWD)
        jlink.connect(DEVICE, speed=4000)
        jlink.rtt_start()
        self._jlink = jlink
        return self

    def close(self) -> None:
        if self._jlink is not None:
            try:
                self._jlink.rtt_stop()
            finally:
                self._jlink.close()
                self._jlink = None

    def reset(self, clear_log: bool = True) -> None:
        """Hardware reset; the firmware runs again from boot."""
        if clear_log:
            self.clear()
        with self._lock:
            self._jlink.reset(halt=False)
            self._jlink.rtt_start()

    def poll(self) -> int:
        """Reads up to 4096 bytes of the RTT log; returns the byte count."""
        with self._lock:
            data = self._jlink.rtt_read(0, 4096)
        if data:
            self._text += bytes(data).decode("utf-8", errors="replace")
            *complete, self._text = self._text.split("\n")
            self.lines += [line.rstrip("\r") for line in complete]
        return len(data or ())

    def clear(self, max_s: float = 2.0) -> None:
        """Drops everything logged so far. The J-Link buffers the RTT log on
        the host; one poll reads only 4096 bytes of it, so a backlog (the log
        was not read for a while, e.g. while DK B was reprogrammed) has to be
        drained, or its old lines turn up after the clear (H12, readout 0)."""
        with self._lock:
            deadline = time.monotonic() + max_s
            while self.poll() and time.monotonic() < deadline:
                pass
            self.lines.clear()
            self._text = ""

    def wait_for(self, pattern: str, timeout: float = 10.0) -> re.Match:
        regex = re.compile(pattern)
        deadline = time.monotonic() + timeout
        checked = 0
        while time.monotonic() < deadline:
            self.poll()
            for line in self.lines[checked:]:
                m = regex.search(line)
                if m:
                    return m
            checked = len(self.lines)
            time.sleep(0.05)
        raise TimeoutError(f"no RTT line matching {pattern!r} within {timeout}s; last lines: {self.lines[-10:]}")

    def collect(self, seconds: float) -> list[str]:
        start = len(self.lines)
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.poll()
            time.sleep(0.05)
        return self.lines[start:]

    def read_memory(self, address: int, size: int) -> bytes:
        """Bytes of the flash (RRAM) or RAM, read while the firmware runs."""
        with self._lock:
            return bytes(self._jlink.memory_read8(address, size))

    @contextlib.contextmanager
    def polled(self, interval: float = 0.05):
        """Read the RTT log in the background meanwhile: readouts take
        seconds to minutes, and the RTT buffer overflows if nobody reads."""
        stop = threading.Event()

        def run():
            while not stop.is_set():
                try:
                    self.poll()
                except Exception:  # noqa: BLE001 - J-Link busy during a reset
                    pass
                time.sleep(interval)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        try:
            yield self
        finally:
            stop.set()
            thread.join()
