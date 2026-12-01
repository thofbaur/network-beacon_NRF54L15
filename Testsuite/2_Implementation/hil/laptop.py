"""The laptop as the sender of parameter sets (Release 2.0: Q10 content, Q17
transport): a command connection from the laptop's own Bluetooth with the
station's encoder (Network_Logger+BT_PC/dsa_command.py), signed with the
test key.

Each send() uses the next version: the one DK A advertises (4th
manufacturer byte) + 1, and checks the beacon's answer. A set is complete,
so every value not in it is the firmware default on DK A afterwards;
reset() sends an empty set. Session gives the single steps ("pn", "ps",
"st", raw sets) for the rejection tests.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import time
from typing import Awaitable, Callable, Optional, TypeVar

import ble
from repo import CONFIGS, STATION_DIR, dsa_station, load_module

TEST_KEY_HEX = CONFIGS / "test_fleet_key.hex"
# A run uses a few versions per test; erase DK A's flash before the 255 are
# used up (the hil_beacon image keeps its settings across resets).
VERSION_ERASE_AT = 200

T = TypeVar("T")
SETUP_ATTEMPTS = 3  # as ble.SETUP_ATTEMPTS: Windows aborts some connection setups


class _Tracked:
    """A link that notes whether anything was written to the beacon."""

    def __init__(self, link) -> None:
        self._link = link
        self.disconnected = link.disconnected
        self.written = False

    async def start_notify(self, uuid, callback):
        await self._link.start_notify(uuid, callback)

    async def write_gatt_char(self, uuid, data, response):
        self.written = True
        await self._link.write_gatt_char(uuid, data, response=response)

    async def disconnect(self):
        await self._link.disconnect()


def command_module():
    return load_module(STATION_DIR / "dsa_command.py", "dsa_command")


class Session:
    """One connection to a beacon; the steps of a command connection."""

    def __init__(self, dc, link) -> None:
        self.dc, self.link = dc, link
        self.queue: asyncio.Queue[bytes] = asyncio.Queue()
        self.notes: list[bytes] = []

    async def subscribe(self) -> None:
        def note(_char, data):
            self.notes.append(bytes(data))
            self.queue.put_nowait(bytes(data))

        await self.link.start_notify(self.dc.NUS_TX, note)

    async def write(self, data: bytes) -> None:
        await self.link.write_gatt_char(self.dc.NUS_RX, data, response=True)

    async def challenge(self, timeout: float = 5.0):
        """'pn': the challenge (bytes) or the beacon's result (e.g. busy)."""
        await self.write(self.dc.CHALLENGE_COMMAND)
        kind, payload = await self.dc._answer(self.queue, self.link, timeout)
        return payload[: self.dc.CHALLENGE_LEN] if kind == "N" else self.dc._result(payload)

    async def set(self, raw: bytes, timeout: float = 5.0):
        """'ps' + raw set: the beacon's result."""
        await self.write(self.dc.SET_COMMAND + raw)
        while True:
            kind, payload = await self.dc._answer(self.queue, self.link, timeout)
            if kind == "R":
                return self.dc._result(payload)

    async def quiet(self, seconds: float) -> list[bytes]:
        """Notifications that arrive within seconds."""
        await asyncio.sleep(seconds)
        out = []
        while not self.queue.empty():
            out.append(self.queue.get_nowait())
        return out


class Laptop:
    def __init__(self) -> None:
        self.dc = command_module()
        self.st = dsa_station()
        self.key = self.dc.read_key(TEST_KEY_HEX)

    def close(self) -> None:
        pass

    @staticmethod
    def advertised_version(beacon_id: int, timeout: float = 20.0) -> Optional[int]:
        mfg = ble.find_beacon(beacon_id, timeout).mfg
        return mfg[3] if len(mfg) > 3 else None

    # -- sets --------------------------------------------------------------------
    def raw_set(self, challenge: bytes, version: int, triples: list[tuple[int, int]],
                beacon_type: str = "DSA", key: Optional[bytes] = None) -> bytes:
        """A set with any triples (also values the station's encoder refuses)."""
        body = bytes([self.dc.FORMAT, ord(self.dc.TYPE_LETTER[beacon_type]), version, len(triples)])
        body += b"".join(bytes([code]) + value.to_bytes(2, "big") for code, value in triples)
        mac = hmac.new(key or self.key, self.dc.MAC_LABEL + challenge + body, hashlib.sha256).digest()
        return body + mac[: self.dc.MAC_LEN]

    def encode(self, challenge: bytes, version: int, values: dict[str, int], beacon_type: str = "DSA") -> bytes:
        return self.dc.encode(self.key, beacon_type, version, values, challenge)

    # -- connections ---------------------------------------------------------------
    def _connected(self, beacon_id: int, body: Callable[["_Tracked"], Awaitable[T]]) -> T:
        """Connects, runs body; a setup Windows aborts is tried again while
        nothing has been written to the beacon (as ble._with_setup_retry)."""
        from bleak.exc import BleakError

        for attempt in range(1, SETUP_ATTEMPTS + 1):
            device = ble.find_beacon(beacon_id, 20).device
            tracked = None

            async def go():
                nonlocal tracked
                async with self.st.BleakLink(device) as link:
                    tracked = _Tracked(link)
                    return await body(tracked)

            try:
                return asyncio.run(go())
            except (OSError, BleakError, asyncio.TimeoutError, TimeoutError, AssertionError):
                if (tracked is not None and tracked.written) or attempt == SETUP_ATTEMPTS:
                    raise
                time.sleep(1.0)
        raise AssertionError("unreachable")

    def session(self, beacon_id: int, steps: Callable[[Session], Awaitable[T]], subscribe: bool = True) -> T:
        """Connects to the beacon, runs steps, disconnects."""

        async def body(link):
            s = Session(self.dc, link)
            if subscribe:
                await s.subscribe()
            try:
                return await steps(s)
            finally:
                await link.disconnect()

        return self._connected(beacon_id, body)

    def exchange(self, beacon_id: int, values: dict[str, int], version: int, beacon_type: str = "DSA"):
        """One command connection with the station's own send_set()."""
        return self._connected(beacon_id, lambda link: self.dc.send_set(link, self.key, beacon_type, version,
                                                                         values))

    def send(self, dut, beacon_id: int, values: dict[str, int], expect: Optional[str] = None,
             beacon_type: str = "DSA", timeout: float = 30.0) -> int:
        """Sends values as the next version; the beacon must answer
        `applied` and log it (and expect, if given). Returns the version."""
        current = self.advertised_version(beacon_id)
        version = (current or 0) + 1
        dut.clear()
        result = self.exchange(beacon_id, values, version, beacon_type)
        assert result.code == self.dc.APPLIED, f"set v{version}: {result.text}"
        dut.wait_for(rf"Parameter set accepted: {beacon_type} version {version}\b", timeout)
        if expect:
            dut.wait_for(expect, 5)
        return version

    def reset(self, dut, beacon_id: int) -> int:
        """Every parameter back to the firmware default."""
        return self.send(dut, beacon_id, {})


def wait_s(seconds: float) -> None:
    time.sleep(seconds)
