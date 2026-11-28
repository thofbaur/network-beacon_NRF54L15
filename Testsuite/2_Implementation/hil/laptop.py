"""The laptop as the sender of parameter sets (Release 2.0, Q10): the
station's own encoder and WinRT publisher (Network_Logger+BT_PC/
dsa_command.py), signed with the test key. Replaces the Control DK's UART
commander of the hardware tests.

Each send() uses the next version: the one DK A advertises (4th
manufacturer byte) + 1. A set is complete, so every value not in it is the
firmware default on DK A afterwards; reset() sends an empty set.
"""

from __future__ import annotations

import re
import time
from typing import Optional

import ble
from repo import CONFIGS, STATION_DIR, load_module

TEST_KEY_HEX = CONFIGS / "test_fleet_key.hex"
# A run uses a few versions per test; erase DK A's flash before the 255 are
# used up (the hil_beacon image keeps its settings across resets).
VERSION_ERASE_AT = 200


def command_module():
    return load_module(STATION_DIR / "dsa_command.py", "dsa_command")


class Laptop:
    def __init__(self) -> None:
        self.dc = command_module()
        self.key = self.dc.read_key(TEST_KEY_HEX)
        self.publisher = self.dc.WinRtPublisher()

    def close(self) -> None:
        self.publisher.close()

    @staticmethod
    def advertised_version(beacon_id: int, timeout: float = 20.0) -> Optional[int]:
        mfg = ble.find_beacon(beacon_id, timeout).mfg
        return mfg[3] if len(mfg) > 3 else None

    def payload(self, values: dict[str, int], beacon_type: str = "DSA", version: int = 1) -> bytes:
        return self.dc.encode(self.key, beacon_type, version, values)

    def show(self, payload: Optional[bytes]) -> None:
        self.publisher.show(payload)

    def send_raw(self, dut, payload: bytes, expect: str, timeout: float = 60.0) -> re.Match:
        """Advertises payload until DK A logs a line matching expect."""
        dut.clear()
        self.show(payload)
        try:
            return dut.wait_for(expect, timeout)
        finally:
            self.show(None)

    def send(self, dut, beacon_id: int, values: dict[str, int], expect: Optional[str] = None,
             beacon_type: str = "DSA", timeout: float = 60.0) -> int:
        """Sends values as the next version and waits until DK A accepted it
        (and logged expect, if given). Returns the version."""
        current = self.advertised_version(beacon_id)
        version = (current or 0) + 1
        self.send_raw(dut, self.payload(values, beacon_type, version),
                      rf"Parameter set accepted: {beacon_type} version {version}\b", timeout)
        if expect:
            dut.wait_for(expect, 5)
        return version

    def reset(self, dut, beacon_id: int) -> int:
        """Every parameter back to the firmware default."""
        return self.send(dut, beacon_id, {})

    def quiet_for(self, dut, payload: bytes, seconds: float, needle: str = "Parameter set") -> list[str]:
        """Advertises payload for seconds; returns the RTT lines containing needle."""
        dut.clear()
        self.show(payload)
        try:
            lines = dut.collect(seconds)
        finally:
            self.show(None)
        return [line for line in lines if needle in line]


def wait_s(seconds: float) -> None:
    time.sleep(seconds)
