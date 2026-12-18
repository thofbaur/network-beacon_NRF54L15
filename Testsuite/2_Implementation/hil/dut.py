"""Debugger access to a development kit over its on-board J-Link: reset,
halt, and the RTT console (printk output of hil.conf builds)."""

from __future__ import annotations

import contextlib
import re
import threading
import time
from dataclasses import dataclass, field

DEVICE = "nRF54L15_M33"
RAM = (0x20000000, 0x40000)  # nRF54L15: 256 KiB
RTT_ID = b"SEGGER RTT"


@dataclass
class Dut:
    jlink_serial: int
    _jlink: object = None
    _text: str = ""
    _rtt_block: int | None = None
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
        """Hardware reset; the firmware runs again from boot.

        RAM survives the reset, and with it the RTT control block of the run
        before. A J-Link that searches for the block right after the reset
        can attach to that stale one while the firmware is about to clear and
        rebuild it, and then shows old lines and nothing more (G16 2026-12-16,
        G28 2026-12-18: a readout's acks, no boot lines for 30 s). So the
        chip is reset halted, the stale block's ID is wiped, and the search
        starts once the firmware runs: it can only find the new block, whose
        ID the firmware writes last."""
        if clear_log:
            self.clear()
        with self._lock:
            self._jlink.rtt_stop()
            self._jlink.reset(halt=True)
            self._wipe_rtt_id()
            self._jlink.restart()
            self._jlink.rtt_start()

    def _wipe_rtt_id(self) -> None:
        """Zeroes the RTT control block ID in RAM (chip halted). The address
        is searched once per connection and checked at every reset."""
        if self._rtt_block is None or bytes(self._jlink.memory_read8(self._rtt_block, len(RTT_ID))) != RTT_ID:
            ram = bytes(self._jlink.memory_read8(RAM[0], RAM[1]))
            at = ram.find(RTT_ID)
            self._rtt_block = RAM[0] + at if at >= 0 else None
        if self._rtt_block is not None:
            self._jlink.memory_write8(self._rtt_block, [0] * len(RTT_ID))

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
