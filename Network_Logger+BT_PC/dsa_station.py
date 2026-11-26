#!/usr/bin/env python3
"""Base and logger in one program on the logger laptop (Release 2.0: Q10, B8).

The laptop's Bluetooth adapter takes the place of the Base development kit:
it scans for beacons, reads them out over the Nordic UART Service and writes
the same log lines as dsa_logger.py. There is no serial line, so nothing can
be lost or mis-framed between the Base and the logger (B8, BI 3.2.2-3.2.4):
each NUS notification is one complete message, and a batch is acknowledged
to the beacon only after its lines are on the disk (fsync). A batch that was
not acknowledged stays on the beacon and is sent again at the next readout.

Readout, as the Base does it (Network_Base_nrf54/src/radio.c, nus.c):
  1. scan for advertisements named DSA / DSL with the 3-byte manufacturer
     data [id, radio status, network status]; read a beacon whose data level
     (network status & 0x0F) is at least --level (and whose ID is --target,
     if given)
  2. connect, log `Status: <radio status>`, subscribe to NUS TX, write "st"
  3. for each DATA / SELF_REPORT / ECO_LOG batch: write its lines, fsync,
     then write the ack {0xAC, flag, count}
  4. after CONTROL "finished": log `Transfer complete. Disconnecting` and
     disconnect after 50 ms; with no notification for 10 s disconnect too.

Unlike the Base, the station reads several beacons at the same time
(--parallel, S23): with many beacons in range one link cannot keep up.
They share the one log file; see run_station.

The beacon chooses the PHY (1M, Release 2.0) and the laptop chooses the
connection interval; nothing here depends on either.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

# The decoder and the log writer are those of the UART logger, so both
# paths write the same log format (one implementation, no copy to drift).
LOGGER_DIR = Path(__file__).resolve().parent.parent / "Network_Logger"
if str(LOGGER_DIR) not in sys.path:
    sys.path.insert(0, str(LOGGER_DIR))

from dsa_logger import (  # noqa: E402 - path set above
    DSA_NUS_FLAG_CONNECT_STATUS,
    DSA_NUS_FLAG_CONTROL,
    DSA_NUS_FLAG_DATA,
    DSA_NUS_FLAG_ECO_LOG,
    DSA_NUS_FLAG_SELF_REPORT,
    DSA_NUS_FLAG_TIME_CONTACTS_VOLTAGE,
    DSA_NUS_FLAGS,
    LogOutput,
    ParsedMessage,
    parse_payload,
    validate_payload,
)

NUS_RX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"  # laptop -> beacon (write)
NUS_TX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"  # beacon -> laptop (notify)
START_COMMAND = b"st"
ACK_MAGIC = 0xAC  # DSA_NUS_ACK_MAGIC, shared/common_include.h
ACKABLE_FLAGS = (DSA_NUS_FLAG_DATA, DSA_NUS_FLAG_SELF_REPORT, DSA_NUS_FLAG_ECO_LOG)
DEFAULT_NAMES = ("DSA", "DSL")  # dsa_allowed_adv_names, Base radio.c
DEFAULT_LEVEL = 3  # Base button 0
DEFAULT_PARALLEL = 3  # readouts at the same time (S23; bench 2026-11-26: 3 links on one adapter)
MAX_PARALLEL = 5
DATA_LEVEL_MASK = 0x0F
MANUFACTURER_PAYLOAD_LEN = 3
IDLE_TIMEOUT_S = 10.0  # NUS_RX_IDLE_TIMEOUT, Base nus.c
FINISH_DISCONNECT_DELAY_S = 0.05  # DSA_FINISH_DISCONNECT_DELAY, Base radio.c
CONNECT_TIMEOUT_S = 10.0
RETRY_DELAY_S = 1.0
POLL_S = 0.2


@dataclass(frozen=True)
class Advert:
    name: str
    beacon_id: int
    radio_status: int
    network_status: int
    rssi: int
    device: Any

    @property
    def level(self) -> int:
        return self.network_status & DATA_LEVEL_MASK


def manufacturer_bytes(manufacturer_data: dict[int, bytes]) -> Optional[bytes]:
    """The beacon puts [id, radio, network] directly into the manufacturer
    data field; bleak splits the first two bytes off as the company ID."""
    for company_id, payload in manufacturer_data.items():
        return company_id.to_bytes(2, "little") + bytes(payload)
    return None


def parse_advert(name: Optional[str], manufacturer_data: dict[int, bytes], rssi: int, device: Any,
                 names: Iterable[str] = DEFAULT_NAMES) -> Optional[Advert]:
    if name not in tuple(names):
        return None
    mfg = manufacturer_bytes(manufacturer_data)
    if mfg is None or len(mfg) != MANUFACTURER_PAYLOAD_LEN:
        return None
    return Advert(name, mfg[0], mfg[1], mfg[2], rssi, device)


def should_read(advert: Advert, level: int, target: Optional[int] = None) -> bool:
    return advert.level >= level and (target is None or advert.beacon_id == target)


def ack(flag: int, count: int) -> bytes:
    return bytes([ACK_MAGIC, flag, count])


@dataclass
class ReadoutResult:
    beacon_id: int
    contacts: int = 0
    self_reports: int = 0
    eco_sessions: int = 0
    batches: int = 0
    rejected: int = 0  # notifications that failed validation: not logged, not acked
    unacked: int = 0  # logged, but the link ended before the ack: comes again (duplicate)
    finished: bool = False
    idle_timeout: bool = False
    disconnected_by_beacon: bool = False
    reported_contacts: Optional[int] = None  # Contact Count of TIME_CONTACTS_VOLTAGE
    duration_s: float = 0.0

    def summary(self) -> str:
        if self.finished:
            end = "finished"
        elif self.idle_timeout:
            end = "idle timeout"
        elif self.disconnected_by_beacon:
            end = "link lost"
        else:
            end = "stopped"
        parts = [f"ID {self.beacon_id}: {self.contacts} contacts"]
        if self.reported_contacts is not None:
            parts.append(f"of {self.reported_contacts} reported")
        parts.append(f"{self.self_reports} self-reports, {self.eco_sessions} eco sessions, "
                     f"{self.duration_s:.1f} s, {end}")
        if self.rejected:
            parts.append(f"{self.rejected} invalid notifications rejected")
        if self.unacked:
            parts.append(f"{self.unacked} batch logged without ack (sent again next time)")
        return ", ".join(parts)


class Link:
    """What read_beacon needs from a connection (bleak's BleakClient, or a
    fake in the tests). `disconnected` is set when the link ends."""

    disconnected: asyncio.Event

    async def start_notify(self, uuid: str, callback: Callable[[Any, bytearray], None]) -> None: ...
    async def write_gatt_char(self, uuid: str, data: bytes, response: bool) -> None: ...
    async def disconnect(self) -> None: ...


class BleakLink:
    """Async context manager: a connected bleak client as a Link."""

    def __init__(self, device: Any, timeout: float = CONNECT_TIMEOUT_S) -> None:
        from bleak import BleakClient

        self.disconnected = asyncio.Event()
        self._client = BleakClient(device, disconnected_callback=lambda _c: self.disconnected.set(),
                                   timeout=timeout)

    async def __aenter__(self) -> "BleakLink":
        await self._client.connect()
        return self

    async def __aexit__(self, *exc) -> None:
        try:
            await self._client.disconnect()
        except Exception:  # noqa: BLE001 - the link may already be gone
            pass

    async def start_notify(self, uuid, callback) -> None:
        await self._client.start_notify(uuid, callback)

    async def write_gatt_char(self, uuid, data, response) -> None:
        await self._client.write_gatt_char(uuid, data, response=response)

    async def disconnect(self) -> None:
        await self._client.disconnect()


async def read_beacon(link: Link, advert: Advert, output: LogOutput, idle_timeout: float = IDLE_TIMEOUT_S,
                      clock: Callable[[], float] = time.monotonic) -> ReadoutResult:
    """One readout over a connected link. Every batch is on the disk before
    its ack is written; the beacon deletes only acknowledged batches."""
    result = ReadoutResult(advert.beacon_id)
    beacon = str(advert.beacon_id)
    t0 = clock()
    queue: asyncio.Queue[bytes] = asyncio.Queue()

    def write(flag: int, payload: bytes, lines: tuple[str, ...]) -> None:
        output.write_message(ParsedMessage(beacon, flag, DSA_NUS_FLAGS[flag], payload, lines))
        output.sync()

    status = bytes([advert.radio_status])
    write(DSA_NUS_FLAG_CONNECT_STATUS, status, parse_payload(DSA_NUS_FLAG_CONNECT_STATUS, status, b""))

    await link.start_notify(NUS_TX, lambda _char, data: queue.put_nowait(bytes(data)))
    await link.write_gatt_char(NUS_RX, START_COMMAND, response=True)
    last = clock()
    while True:
        try:
            data = await asyncio.wait_for(queue.get(), POLL_S)
        except asyncio.TimeoutError:
            if link.disconnected.is_set():
                result.disconnected_by_beacon = True
                break
            if clock() - last >= idle_timeout:
                result.idle_timeout = True
                break
            continue
        last = clock()
        if not data:
            continue
        flag, payload = data[0], data[1:]
        if flag not in DSA_NUS_FLAGS or not validate_payload(flag, payload):
            result.rejected += 1  # no ack: the beacon keeps the batch
            continue
        lines = parse_payload(flag, payload, bytes([flag]) + payload)
        if lines:
            write(flag, payload, lines)
        if flag == DSA_NUS_FLAG_TIME_CONTACTS_VOLTAGE:
            result.reported_contacts = int(lines[1].split(": ")[1])
        if flag in ACKABLE_FLAGS:
            result.batches += 1
            count = payload[0]
            if flag == DSA_NUS_FLAG_DATA:
                result.contacts += count
            elif flag == DSA_NUS_FLAG_SELF_REPORT:
                result.self_reports += count
            else:
                result.eco_sessions += count
            try:
                await link.write_gatt_char(NUS_RX, ack(flag, count), response=True)
            except Exception:  # noqa: BLE001 - link lost: the beacon resends this batch next time
                result.unacked += 1
                result.disconnected_by_beacon = True
                break
        if flag == DSA_NUS_FLAG_CONTROL and lines:
            result.finished = True
            break

    if not link.disconnected.is_set():
        if result.finished:
            await asyncio.sleep(FINISH_DISCONNECT_DELAY_S)
        try:
            await link.disconnect()
        except Exception:  # noqa: BLE001 - the beacon may have ended the link meanwhile
            pass
    result.duration_s = clock() - t0
    return result


async def scan_for_beacon(level: int, target: Optional[int], names: Iterable[str] = DEFAULT_NAMES,
                          timeout: Optional[float] = None, scanner_factory: Optional[Callable] = None,
                          accept: Optional[Callable[[Advert], bool]] = None) -> Optional[Advert]:
    """The first beacon to read out, seen after the scan started (a fresh
    scan for every readout, so an advertisement from before the last
    readout is never used again). `accept` is asked when the advertisement
    arrives (the station: not being read right now). None after `timeout`
    seconds."""
    if scanner_factory is None:
        from bleak import BleakScanner

        scanner_factory = BleakScanner
    names = tuple(names)
    found: asyncio.Queue[Advert] = asyncio.Queue()

    def callback(device, adv) -> None:
        advert = parse_advert(adv.local_name, adv.manufacturer_data, adv.rssi, device, names)
        if advert is not None and should_read(advert, level, target) and (accept is None or accept(advert)):
            found.put_nowait(advert)

    async with scanner_factory(callback):
        try:
            return await asyncio.wait_for(found.get(), timeout)
        except asyncio.TimeoutError:
            return None


async def run_station(output: LogOutput, level: int = DEFAULT_LEVEL, target: Optional[int] = None,
                      names: Iterable[str] = DEFAULT_NAMES, readouts: Optional[int] = None,
                      scan_timeout: Optional[float] = None, link_factory: Callable = BleakLink,
                      scanner_factory: Optional[Callable] = None,
                      report: Callable[[str], None] = print, parallel: int = 1) -> list[ReadoutResult]:
    """Read out beacons, up to `parallel` at the same time (S23), until
    `readouts` readouts have finished (None: until stopped), or no beacon to
    read was seen for `scan_timeout` seconds while none was being read.

    The scan runs only while a link is free and picks one beacon at a time.
    A beacon is never read on two links at once, and only an advertisement
    received after its last readout ended starts the next one (its data
    level is then current). All links write into the one log: each batch is
    written and synced in one step of the event loop, so lines of different
    beacons interleave only between batches, every line carries its ID, and
    every ack follows the sync of its own batch."""
    if parallel < 1:
        raise ValueError("parallel must be at least 1")
    results: list[ReadoutResult] = []
    active: dict[int, asyncio.Task] = {}
    ended = 0  # readouts that ended, in any way

    def finished() -> int:
        return sum(r.finished for r in results)

    async def readout(advert: Advert) -> None:
        nonlocal ended
        try:
            async with link_factory(advert.device) as link:
                result = await read_beacon(link, advert, output)
        except Exception as exc:  # noqa: BLE001 - bleak/OS errors; the beacon keeps its data
            report(f"ID {advert.beacon_id}: connection failed ({exc!r:.120})")
            await asyncio.sleep(RETRY_DELAY_S)  # holds the link: no instant retry
            return
        finally:
            active.pop(advert.beacon_id, None)
            ended += 1
        results.append(result)
        report(result.summary())

    try:
        while readouts is None or finished() + len(active) < readouts:
            if len(active) >= parallel:
                await asyncio.wait(set(active.values()), return_when=asyncio.FIRST_COMPLETED)
                continue
            busy_before, ended_before = bool(active), ended
            advert = await scan_for_beacon(level, target, names, scan_timeout, scanner_factory,
                                           accept=lambda a: a.beacon_id not in active)
            if advert is None:
                if active or busy_before or ended != ended_before:
                    continue  # a beacon was being read during the scan: not idle yet
                report("No beacon to read out.")
                break
            busy = f", {len(active) + 1} of {parallel} links" if parallel > 1 else ""
            report(f"Reading ID {advert.beacon_id} (level {advert.level}, RSSI {advert.rssi} dBm{busy})")
            active[advert.beacon_id] = asyncio.create_task(readout(advert))
        if active:
            await asyncio.gather(*active.values())
    finally:
        # Stopped (Ctrl+C, an error): end the readouts still running. A
        # batch is acked only after its sync, so the beacons keep the rest.
        for task in list(active.values()):
            task.cancel()
        if active:
            await asyncio.gather(*active.values(), return_exceptions=True)
    return results


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Read out DSA beacons over the laptop's Bluetooth adapter "
                                                 "and log them (Base and logger in one).")
    parser.add_argument("--level", type=int, default=DEFAULT_LEVEL, choices=range(0, 16), metavar="0-15",
                        help=f"Minimum advertised data level to read a beacon. Default: {DEFAULT_LEVEL}")
    parser.add_argument("--target", type=int, default=None, metavar="ID",
                        help="Read only the beacon with this ID. Default: any")
    parser.add_argument("--name", action="append", default=None,
                        help=f"Accepted advertising name; can be repeated. Default: {', '.join(DEFAULT_NAMES)}")
    parser.add_argument("--parallel", type=int, default=DEFAULT_PARALLEL, choices=range(1, MAX_PARALLEL + 1),
                        metavar=f"1-{MAX_PARALLEL}",
                        help=f"Beacons read out at the same time. Default: {DEFAULT_PARALLEL}")
    parser.add_argument("--readouts", type=int, default=None,
                        help="Stop after this many finished readouts. Default: run until Ctrl+C")
    parser.add_argument("--output-dir", type=Path, default=Path.cwd(),
                        help="Folder for the log file. Default: current folder")
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    output = LogOutput(args.output_dir)
    output.open()
    print(f"Logging to {output.path}")
    try:
        asyncio.run(run_station(output, args.level, args.target, args.name or DEFAULT_NAMES, args.readouts,
                                parallel=args.parallel))
    except KeyboardInterrupt:
        # Every acknowledged batch is already on the disk; the rest stays on
        # the beacon and comes with its next readout.
        print("\nStopped.")
    except Exception as exc:  # noqa: BLE001 - e.g. no Bluetooth adapter
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        output.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
