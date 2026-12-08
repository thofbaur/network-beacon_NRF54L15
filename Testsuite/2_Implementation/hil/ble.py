"""BLE central on the computer's Bluetooth adapter (bleak; Windows, macOS,
Linux) that plays the Base's role in a readout - with deliberate faults.

Readout protocol (Network_Beacon_nrf54/src/nus.c):
  1. connect, enable notifications on the NUS TX characteristic
  2. write "st" to the NUS RX characteristic
  3. beacon notifies: TIME_CONTACTS_VOLTAGE, then DATA / SELF_REPORT / ECO_LOG
     batches - each batch waits for an ack {0xAC, flag, count} written to RX
     (2 s timeout) - then CONTROL "finished"
  4. this central disconnects 50 ms after "finished" (as the Base does with
     parsed output; with the production raw output the Base does not), else
     the beacon disconnects after about 1 s (B17).
Notifications are decoded with dsa_logger.parse_payload, so the tests use the
same decoder as production.

macOS hides device addresses from applications, so beacons are identified
by the ID byte of their manufacturer data (ADV_POS_ID), never by address.

Adapter: the system default, or the one named in boards.toml [ble] adapter
(use_adapter). Choosing an adapter is a BlueZ feature (Linux, e.g. "hci1");
on Windows and macOS the setting must stay empty.
"""

from __future__ import annotations

import asyncio
import sys
import time
from dataclasses import dataclass, field
from typing import Callable

import frames
from repo import dsa_logger

NUS_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
NUS_RX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"  # central -> beacon (write)
NUS_TX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"  # beacon -> central (notify)

_adapter: str | None = None


def use_adapter(name: str | None) -> None:
    """Select the Bluetooth adapter for all scans and connections (None = default)."""
    global _adapter, _adapter_problem
    if name != _adapter:
        _adapter = name or None
        _adapter_problem = False  # probe again


def _bluez() -> dict:
    """Backend arguments that select the configured adapter."""
    return {"bluez": {"adapter": _adapter}} if _adapter else {}


@dataclass
class Advert:
    name: str | None
    mfg: bytes  # [id, radio status, network status]
    rssi: int
    device: object
    seen_at: float

    @property
    def beacon_id(self) -> int:
        return self.mfg[0]

    @property
    def radio_status(self) -> int:
        return self.mfg[1]

    @property
    def network_status(self) -> int:
        return self.mfg[2]


def manufacturer_bytes(adv) -> bytes | None:
    """The beacon puts [id, radio, network] directly into the manufacturer
    data field; bleak splits the first two bytes off as 'company id'."""
    for company_id, payload in adv.manufacturer_data.items():
        return company_id.to_bytes(2, "little") + bytes(payload)
    return None


async def _scan_for(beacon_id: int, timeout: float, names=("DSA", "DST", "DSL")) -> Advert:
    from bleak import BleakScanner

    found: list[Advert] = []
    event = asyncio.Event()

    def callback(device, adv):
        mfg = manufacturer_bytes(adv)
        if mfg and len(mfg) >= 3 and mfg[0] == beacon_id and adv.local_name in names:
            found.append(Advert(adv.local_name, mfg, adv.rssi, device, time.monotonic()))
            event.set()

    async with BleakScanner(callback, **_bluez()):
        try:
            await asyncio.wait_for(event.wait(), timeout)
        except asyncio.TimeoutError:
            raise TimeoutError(f"beacon {beacon_id} not seen within {timeout}s") from None
    return found[-1]


_adapter_problem: str | None | bool = False  # False = not probed yet


def adapter_problem() -> str | None:
    """None if the computer has a usable Bluetooth adapter, else the reason.
    Probed once per session with a short scan."""
    global _adapter_problem
    if _adapter_problem is False:
        from bleak import BleakScanner
        from bleak.exc import BleakError  # incl. BleakBluetoothNotAvailableError

        async def probe():
            async with BleakScanner(**_bluez()):
                await asyncio.sleep(0.2)

        if _adapter and not sys.platform.startswith("linux"):
            _adapter_problem = (f"boards.toml [ble] adapter = {_adapter!r}: choosing an adapter needs "
                                f"Linux (BlueZ); leave it empty on {sys.platform}")
            return _adapter_problem
        try:
            asyncio.run(probe())
            _adapter_problem = None
        except BleakError as exc:
            where = f"adapter {_adapter!r}" if _adapter else "on this computer"
            _adapter_problem = f"no usable Bluetooth adapter {where} ({exc.args[0] if exc.args else exc})"
    return _adapter_problem


def find_beacon(beacon_id: int, timeout: float = 20.0) -> Advert:
    return asyncio.run(_scan_for(beacon_id, timeout))


async def _collect_adverts(beacon_id: int, seconds: float) -> list[Advert]:
    from bleak import BleakScanner

    adverts: list[Advert] = []

    def callback(device, adv):
        mfg = manufacturer_bytes(adv)
        if mfg and len(mfg) >= 3 and mfg[0] == beacon_id:
            adverts.append(Advert(adv.local_name, mfg, adv.rssi, device, time.monotonic()))

    async with BleakScanner(callback, **_bluez()):
        await asyncio.sleep(seconds)
    return adverts


def collect_adverts(beacon_id: int, seconds: float) -> list[Advert]:
    return asyncio.run(_collect_adverts(beacon_id, seconds))


async def _nearby_beacon_ids(seconds: float, names) -> set[int]:
    from bleak import BleakScanner

    ids: set[int] = set()

    def callback(device, adv):
        mfg = manufacturer_bytes(adv)
        if mfg and len(mfg) >= 3 and adv.local_name in names:
            ids.add(mfg[0])

    async with BleakScanner(callback, **_bluez()):
        await asyncio.sleep(seconds)
    return ids


def nearby_beacon_ids(seconds: float = 6.0, names=("DSA", "DST", "DSL")) -> set[int]:
    """IDs of all beacons / tags advertising in range during `seconds`."""
    return asyncio.run(_nearby_beacon_ids(seconds, names))


# Ack policy: called per batch (flag, count, index of this flag's batch);
# returns the ack bytes to send, or None to withhold the ack.
AckPolicy = Callable[[int, int, int], bytes | None]


def ack_all(flag: int, count: int, index: int) -> bytes | None:
    return frames.ack(flag, count)


@dataclass
class Readout:
    tcv: tuple[int, int, int] | None = None  # (uptime, contact count, voltage)
    # Header v2 (S6): {"Boot Count": "7", "Reset Cause": "2 (pin)", ...}; None before 2.0
    header: dict[str, str] | None = None
    contacts: list[tuple[int, int, int]] = field(default_factory=list)  # (id2, timer, rssi)
    self_reports: list[int] = field(default_factory=list)
    # Q13: times of the cancelled reports (flag 0x0B, kind cancel)
    self_report_cancels: list[int] = field(default_factory=list)
    eco_sessions: list[tuple[int, int]] = field(default_factory=list)
    finished: bool = False
    disconnected_by_peer: bool = False  # the beacon ended the link, not the computer
    peer_disconnect_after_finished_s: float | None = None  # with close_after_finished=None
    notifications: list[bytes] = field(default_factory=list)
    mtu: int = 0
    duration_s: float = 0.0
    undecodable: list[bytes] = field(default_factory=list)


def _decode_into(result: Readout, data: bytes) -> None:
    log = dsa_logger()
    lines = log.parse_payload(data[0], data[1:], b"ID\x00" + data)
    if not lines:
        if data[:1] != bytes([frames.FLAG_CONTROL]):
            result.undecodable.append(data)
        return
    flag = data[0]
    if flag == frames.FLAG_TIME_CONTACTS_VOLTAGE:
        values = [int(line.split(": ")[1]) for line in lines]
        result.tcv = (values[0], values[1], values[2])
    elif flag == frames.FLAG_DATA:
        for line in lines:  # "ID2: a, Timer: t, RSSI: -r" (the sign is in the text)
            parts = [p.split(": ")[1] for p in line.split(", ")]
            result.contacts.append((int(parts[0]), int(parts[1]), int(parts[2])))
    elif flag == frames.FLAG_SELF_REPORT:
        result.self_reports += [int(line.split(": ")[1]) for line in lines]
    elif flag == frames.FLAG_SELF_REPORT_V2:
        for line in lines:
            text, value = line.rsplit(": ", 1)
            if text == "Self-report cancelled":
                result.self_report_cancels.append(int(value))
            elif text == "Self-report time":
                result.self_reports.append(int(value))
            else:
                result.undecodable.append(data)
    elif flag == frames.FLAG_ECO_LOG:
        for line in lines:
            enter, leave = (int(p.split(": ")[1]) for p in line.split(", "))
            result.eco_sessions.append((enter, leave))
    elif flag == frames.FLAG_HEADER_V2:
        result.header = dict(line.split(": ", 1) for line in lines)
    elif flag == frames.FLAG_CONTROL:
        result.finished = True


def _mtu(client) -> int:
    """Negotiated ATT MTU, 0 once the connection is gone. Windows reports 23
    until the MTU exchange has completed, so it is re-read during the transfer."""
    try:
        return client.mtu_size
    except Exception:  # noqa: BLE001 - WinRT asserts when the session is closed
        return 0


# Connection setup that Windows aborts right after the previous connection
# ended ("Der Vorgang wurde durch den Benutzer abgebrochen"), or whose service
# discovery bleak's WinRT backend ends with a bare AssertionError (no result;
# seen in G13 since the computer ends the link itself, B17). Retried only
# while nothing has been written to the beacon yet, so a retry never changes
# what the beacon sees.
SETUP_ATTEMPTS = 3


def _with_setup_retry(run):
    """run(state) -> result; state["sent"] is set before the first write."""
    from bleak.exc import BleakError

    for attempt in range(1, SETUP_ATTEMPTS + 1):
        state = {"sent": False}
        try:
            return run(state)
        except (OSError, BleakError, asyncio.TimeoutError, AssertionError):
            if state["sent"] or attempt == SETUP_ATTEMPTS:
                raise
            time.sleep(1.0)


async def _readout(
    state: dict,
    advert: Advert,
    ack_policy: AckPolicy,
    disconnect_after_batches: int | None,
    send_start: bool,
    enable_notify_first: bool,
    timeout: float,
    extra_writes: list[bytes],
    close_after_finished: float | None,
) -> Readout:
    from bleak import BleakClient
    from bleak.exc import BleakError

    result = Readout()
    disconnected = asyncio.Event()
    queue: asyncio.Queue[bytes] = asyncio.Queue()
    batch_index: dict[int, int] = {}
    start = time.monotonic()
    closing = False
    finished_at: float | None = None

    def on_disconnect(_client):
        if not closing:
            result.disconnected_by_peer = True
            if finished_at is not None:
                result.peer_disconnect_after_finished_s = time.monotonic() - finished_at
        disconnected.set()

    async with BleakClient(advert.device, disconnected_callback=on_disconnect, **_bluez()) as client:
        try:

            def on_notify(_char, data: bytearray):
                queue.put_nowait(bytes(data))

            if not enable_notify_first:
                state["sent"] = True
                await client.write_gatt_char(NUS_RX, b"st", response=True)
            await client.start_notify(NUS_TX, on_notify)
            state["sent"] = True
            for payload in extra_writes:
                await client.write_gatt_char(NUS_RX, payload, response=True)
            if send_start:
                await client.write_gatt_char(NUS_RX, b"st", response=True)

            batches = 0
            deadline = time.monotonic() + timeout
            while not result.finished and time.monotonic() < deadline and not disconnected.is_set():
                try:
                    data = await asyncio.wait_for(queue.get(), 0.5)
                except asyncio.TimeoutError:
                    continue
                result.notifications.append(data)
                result.mtu = _mtu(client) or result.mtu
                _decode_into(result, data)
                if result.finished and finished_at is None:
                    finished_at = time.monotonic()
                flag = data[0]
                if flag in (frames.FLAG_DATA, frames.FLAG_SELF_REPORT, frames.FLAG_SELF_REPORT_V2,
                            frames.FLAG_ECO_LOG) and len(data) >= 2:
                    index = batch_index.get(flag, 0)
                    batch_index[flag] = index + 1
                    ack = ack_policy(flag, data[1], index)
                    if ack is not None:
                        await client.write_gatt_char(NUS_RX, ack, response=True)
                    batches += 1
                    if disconnect_after_batches is not None and batches >= disconnect_after_batches:
                        break
            result.mtu = _mtu(client) or result.mtu
            if result.finished:
                if close_after_finished is not None:
                    # Like the Base: disconnect shortly after "finished".
                    await asyncio.sleep(close_after_finished)
                    closing = not disconnected.is_set()
                else:
                    try:
                        await asyncio.wait_for(disconnected.wait(), 5.0)
                    except asyncio.TimeoutError:
                        pass
        except (OSError, BleakError) as exc:
            # Windows aborts a pending GATT operation when the beacon drops the
            # link (e.g. after an ack timeout). A drop the beacon caused ends
            # the readout normally - the test judges what arrived. Anything
            # else, or a failure before the first write (retried), is raised.
            if not state["sent"]:
                raise
            try:
                await asyncio.wait_for(disconnected.wait(), 2.0)
            except asyncio.TimeoutError:
                raise exc from None  # the link is still up: a real failure
            result.mtu = _mtu(client) or result.mtu
        finally:
            # A beacon disconnect (fault paths, firmware before B17), or an
            # ack write Windows aborts because of it, can end the loop while
            # notifications (often "finished") still wait in the queue; read
            # them on every path.
            if disconnect_after_batches is None:
                while not queue.empty():
                    data = queue.get_nowait()
                    result.notifications.append(data)
                    _decode_into(result, data)
    result.duration_s = time.monotonic() - start
    return result


def readout(
    advert: Advert,
    ack_policy: AckPolicy = ack_all,
    disconnect_after_batches: int | None = None,
    send_start: bool = True,
    enable_notify_first: bool = True,
    timeout: float = 120.0,
    extra_writes: list[bytes] | None = None,
    close_after_finished: float | None = 0.05,
) -> Readout:
    """close_after_finished: seconds after "finished" until the computer
    disconnects (0.05 like the Base); None keeps the link open and records
    when the beacon ends it (peer_disconnect_after_finished_s)."""
    return _with_setup_retry(lambda state: asyncio.run(
        _readout(state, advert, ack_policy, disconnect_after_batches, send_start, enable_notify_first,
                 timeout, extra_writes or [], close_after_finished)
    ))


async def _idle_connection(state: dict, advert: Advert, seconds: float) -> float | None:
    """Connect, enable notifications, send nothing. Returns seconds until the
    beacon disconnected, or None if it did not within `seconds`."""
    from bleak import BleakClient

    disconnected = asyncio.Event()
    start = time.monotonic()
    async with BleakClient(advert.device, disconnected_callback=lambda c: disconnected.set(),
                            **_bluez()) as client:
        await client.start_notify(NUS_TX, lambda c, d: None)
        state["sent"] = True  # the idle time is running: never retry from here
        try:
            await asyncio.wait_for(disconnected.wait(), seconds)
            return time.monotonic() - start
        except asyncio.TimeoutError:
            return None


def idle_connection(advert: Advert, seconds: float) -> float | None:
    return _with_setup_retry(lambda state: asyncio.run(_idle_connection(state, advert, seconds)))
