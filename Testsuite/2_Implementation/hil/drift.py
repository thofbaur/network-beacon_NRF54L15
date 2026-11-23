"""Beacon clock against the computer clock at millisecond resolution (F3, B5).

The beacon (configs/hil_uptime.conf) prints "Uptime <ms> ms" every second
over RTT. A checkpoint connects to the J-Link for a few seconds, stamps every
such line with the computer clock when it is read, and keeps the smallest
offset (computer time - uptime): reading only adds delay, so the smallest
offset is the one closest to the moment of printing. Between checkpoints the
debugger is disconnected, so the chip sleeps as in the field.

Drift in ppm = how much faster the beacon uptime runs than the computer
clock (positive = beacon fast), from a least-squares line through the
checkpoint offsets.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

from dut import Dut

UPTIME_RE = re.compile(r"Uptime (\d+) ms")


@dataclass
class Checkpoint:
    pc_time: float  # computer clock (time.time) of the best sample
    offset_s: float  # pc_time - uptime, smallest of the window
    samples: int


@dataclass
class DriftResult:
    checkpoints: list[Checkpoint] = field(default_factory=list)

    @property
    def drift_ppm(self) -> float:
        xs = [c.pc_time for c in self.checkpoints]
        ys = [c.offset_s for c in self.checkpoints]
        n = len(xs)
        mx, my = sum(xs) / n, sum(ys) / n
        slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sum((x - mx) ** 2 for x in xs)
        return -slope * 1e6

    @property
    def span_s(self) -> float:
        return self.checkpoints[-1].pc_time - self.checkpoints[0].pc_time

    @property
    def residual_ms(self) -> float:
        """Largest deviation of a checkpoint from the fitted line."""
        xs = [c.pc_time for c in self.checkpoints]
        ys = [c.offset_s for c in self.checkpoints]
        n = len(xs)
        mx, my = sum(xs) / n, sum(ys) / n
        slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sum((x - mx) ** 2 for x in xs)
        return max(abs(y - (my + slope * (x - mx))) for x, y in zip(xs, ys)) * 1000


def checkpoint(jlink_serial: int, window_s: float = 10.0, dut: Dut | None = None) -> Checkpoint:
    """One offset reading. Connects and disconnects unless `dut` is given."""
    own = dut is None
    if own:
        dut = Dut(jlink_serial).connect()
    best: tuple[float, float] | None = None
    samples = 0
    try:
        dut.poll()  # drain lines printed while disconnected (stale)
        dut.lines.clear()
        end = time.monotonic() + window_s
        while time.monotonic() < end:
            before = len(dut.lines)
            dut.poll()
            now = time.time()
            for line in dut.lines[before:]:
                m = UPTIME_RE.search(line)
                if m:
                    samples += 1
                    offset = now - int(m.group(1)) / 1000.0
                    if best is None or offset < best[1]:
                        best = (now, offset)
            time.sleep(0.002)
    finally:
        if own:
            dut.close()
    if best is None:
        raise RuntimeError(f"no 'Uptime' line from J-Link {jlink_serial} within {window_s} s")
    return Checkpoint(best[0], best[1], samples)
