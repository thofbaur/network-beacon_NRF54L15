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
  3. for each DATA / SELF_REPORT(_V2) / ECO_LOG batch: write its lines, fsync,
     then write the ack {0xAC, flag, count}
  4. after CONTROL "finished": log `Transfer complete. Disconnecting. Received
     contacts: N, self-reports: N, self-report cancels: N, eco sessions: N`
     (Q1, Q13; the counts of this readout) and disconnect after 50 ms; with no notification for 10 s
     disconnect too.

Unlike the Base, the station reads several beacons at the same time
(--parallel, S23): with many beacons in range one link cannot keep up.
They share the one log file; see run_station.

The beacon chooses the PHY (1M, Release 2.0) and the laptop chooses the
connection interval; nothing here depends on either.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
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
    DSA_NUS_FLAG_HEADER_V2,
    DSA_NUS_FLAG_SELF_REPORT,
    DSA_NUS_FLAG_SELF_REPORT_V2,
    DSA_NUS_FLAG_TIME_CONTACTS_VOLTAGE,
    DSA_NUS_FLAGS,
    LOG_FORMAT_VERSION,
    LogOutput,
    ParsedMessage,
    parse_payload,
    validate_payload,
)

NUS_RX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"  # laptop -> beacon (write)
NUS_TX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"  # beacon -> laptop (notify)
START_COMMAND = b"st"
ACK_MAGIC = 0xAC  # DSA_NUS_ACK_MAGIC, shared/common_include.h
ACKABLE_FLAGS = (DSA_NUS_FLAG_DATA, DSA_NUS_FLAG_SELF_REPORT, DSA_NUS_FLAG_SELF_REPORT_V2, DSA_NUS_FLAG_ECO_LOG)
SELF_REPORT_CANCEL_LINE = "Self-report cancelled: "  # dsa_logger, flag 0x0B (Q13)
DEFAULT_NAMES = ("DSA", "DSL")  # dsa_allowed_adv_names, Base radio.c
DEFAULT_LEVEL = 3  # Base button 0
DEFAULT_PARALLEL = 3  # readouts at the same time (S23; bench 2026-11-26: 3 links on one adapter)
MAX_PARALLEL = 5
DATA_LEVEL_MASK = 0x0F
SELF_REPORT_PENDING = 0x80  # RADIO_STATUS_SELF_REPORT_PENDING, shared/common_include.h (S12)
MANUFACTURER_PAYLOAD_LEN = 3  # at least; a 4th byte is the parameter-set version (Q10)
IDLE_TIMEOUT_S = 10.0  # NUS_RX_IDLE_TIMEOUT, Base nus.c
FINISH_DISCONNECT_DELAY_S = 0.05  # DSA_FINISH_DISCONNECT_DELAY, Base radio.c
CONNECT_TIMEOUT_S = 10.0
RETRY_DELAY_S = 1.0
POLL_S = 0.2
TRANSFER_COMPLETE = "Transfer complete. Disconnecting"  # dsa_logger, CONTROL finished
STATION_ID = "Station"  # the ID field of the station's own log lines (Q6, S14)
NTP_SERVER = "pool.ntp.org"
NTP_PORT = 123
NTP_TIMEOUT_S = 5.0
NTP_EPOCH_OFFSET_S = 2208988800  # 1900-01-01 to 1970-01-01
CLOCK_CHECK_INTERVAL_S = 3600.0
CLOCK_WARN_S = 1.0
HEARTBEAT_INTERVAL_S = 60.0  # S8: a `Station: alive` line every minute, always
PLAIN_RESETS = ("power-on", "pin")  # resets that need no check (Q2; the GUI's rule)


@dataclass(frozen=True)
class Advert:
    name: str
    beacon_id: int
    radio_status: int
    network_status: int
    rssi: int
    device: Any
    # Version of the parameter set the beacon runs (4th byte, Release 2.0
    # Q10); None for a beacon that advertises 3 bytes (firmware 1.x).
    param_version: Optional[int] = None

    @property
    def level(self) -> int:
        return self.network_status & DATA_LEVEL_MASK

    @property
    def self_report_pending(self) -> bool:
        return bool(self.radio_status & SELF_REPORT_PENDING)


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
    if mfg is None or len(mfg) < MANUFACTURER_PAYLOAD_LEN:
        return None
    version = mfg[MANUFACTURER_PAYLOAD_LEN] if len(mfg) > MANUFACTURER_PAYLOAD_LEN else None
    return Advert(name, mfg[0], mfg[1], mfg[2], rssi, device, version)


def should_read(advert: Advert, level: int, target: Optional[int] = None) -> bool:
    """A beacon is read when its data level reaches `level`, or regardless
    of the level while it holds unread self-reports (S12)."""
    return ((advert.level >= level or advert.self_report_pending)
            and (target is None or advert.beacon_id == target))


def log_station(output: LogOutput, text: str) -> None:
    """A line of the station itself (Q6, S14) in the log, in the line format
    of the beacons with `Station` as the ID:
    `<time>,ID: Station,Station: <text>`."""
    output.write_message(ParsedMessage(STATION_ID, 0, "STATION", b"", (f"Station: {text}",), time.time()))
    output.sync()


def station_version() -> str:
    """Git commit of the station code (short hash, `-dirty` with local
    changes); `unknown` outside a git checkout."""
    folder = Path(__file__).resolve().parent
    try:
        out = subprocess.run(["git", "describe", "--always", "--dirty", "--abbrev=7", "--exclude", "*"],
                             cwd=folder, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return out.stdout.strip() if out.returncode == 0 and out.stdout.strip() else "unknown"


def time_zone_text(now: Optional[datetime] = None) -> str:
    """`<zone name> UTC+01:00` of the laptop at this moment (Q3)."""
    now = (now or datetime.now()).astimezone()
    offset = now.strftime("%z")
    return f"{now.tzname()} UTC{offset[:3]}:{offset[3:]}"


def file_header(version: str, settings: str, previous: Optional[Path] = None) -> str:
    """The first station line of every log file (Q3): log format, station
    version, host, time zone, settings, and the file it continues."""
    text = (f"file, log format {LOG_FORMAT_VERSION}, station {version}, host {socket.gethostname()}, "
            f"time zone {time_zone_text()}, {settings}")
    return text + (f", continued from {previous.name}" if previous is not None else "")


def daily_log(folder: Path, settings: Callable[[], str], version: Optional[str] = None,
              clock: Callable[[], float] = time.time) -> LogOutput:
    """The station's log (Q3): a new file at local midnight, each starting
    with `Station: file, ...`; the old one ends with `Station: continued
    in <file>`. `settings` gives the current settings for the header.
    Call open() as usual."""
    output = LogOutput(folder, clock=clock, daily=True)
    version = station_version() if version is None else version
    output.opened = lambda previous: log_station(output, file_header(version, settings(), previous))
    output.closing = lambda following: log_station(output, f"continued in {following.name}")
    return output


def ntp_query(server: str = NTP_SERVER, port: int = NTP_PORT, timeout: float = NTP_TIMEOUT_S,
              clock: Callable[[], float] = time.time) -> tuple[float, float]:
    """One SNTP request (RFC 4330, client mode). Returns (offset, round
    trip) in seconds; offset = server time - laptop time. OSError when no
    valid answer arrives, ValueError for an answer that is not usable."""
    def to_ntp(t: float) -> bytes:
        t += NTP_EPOCH_OFFSET_S
        return int(t).to_bytes(4, "big") + int((t % 1) * 2**32).to_bytes(4, "big")

    def from_ntp(b: bytes) -> float:
        return int.from_bytes(b[:4], "big") + int.from_bytes(b[4:8], "big") / 2**32 - NTP_EPOCH_OFFSET_S

    family, kind, proto, _name, address = socket.getaddrinfo(server, port, type=socket.SOCK_DGRAM)[0]
    request = bytearray(48)
    request[0] = 0x23  # leap 0, version 4, mode 3 (client)
    with socket.socket(family, kind, proto) as sock:
        sock.settimeout(timeout)
        t0 = clock()
        request[40:48] = to_ntp(t0)
        sock.sendto(bytes(request), address)
        answer, _ = sock.recvfrom(512)
        t3 = clock()
    if len(answer) < 48 or answer[0] & 0x07 != 4 or answer[1] == 0 or answer[24:32] != bytes(request[40:48]):
        raise ValueError("not a valid answer")
    t1, t2 = from_ntp(answer[32:40]), from_ntp(answer[40:48])
    return ((t1 - t0) + (t2 - t3)) / 2, (t3 - t0) - (t2 - t1)


class ClockCheck:
    """S14: the laptop clock against an NTP server at start and every hour,
    as a log line. Every time stamp in the log (S5) and every (uptime, time)
    pair of a readout rests on this clock. A failed check is logged too, so
    an unchecked period is visible."""

    def __init__(self, output: LogOutput, server: str = NTP_SERVER, interval_s: float = CLOCK_CHECK_INTERVAL_S,
                 query: Callable[[str], tuple[float, float]] = ntp_query,
                 report: Callable[[str], None] = print, wall: Callable[[], float] = time.time) -> None:
        self.output = output
        self.server = server
        self.interval_s = interval_s
        self.query = query
        self.report = report
        self.wall = wall
        self.laptop_ahead_s: Optional[float] = None  # laptop - server; None: last check failed or none yet
        self.error: Optional[str] = None
        self.checked_at: Optional[float] = None  # wall time of the last check

    @property
    def warning(self) -> Optional[str]:
        if self.error is not None:
            return f"laptop clock not checked ({self.error})"
        if self.laptop_ahead_s is not None and abs(self.laptop_ahead_s) > CLOCK_WARN_S:
            return f"laptop clock {self.laptop_ahead_s:+.3f} s against {self.server}"
        return None

    async def check(self) -> None:
        """One check; the query runs in a thread, the log line is written
        here (on the event loop, like every other line)."""
        try:
            offset, round_trip = await asyncio.to_thread(self.query, self.server)
        except (OSError, ValueError) as exc:
            reason = "no answer" if isinstance(exc, (socket.timeout, TimeoutError)) else f"{exc!s:.80}"
            self.laptop_ahead_s, self.error = None, f"{reason} from {self.server}"
            log_station(self.output, f"clock not checked ({self.error})")
        else:
            self.laptop_ahead_s, self.error = -offset, None
            log_station(self.output, f"clock {self.laptop_ahead_s:+.3f} s against {self.server} "
                                     f"(round trip {round_trip:.3f} s)")
        self.checked_at = self.wall()
        if self.warning:
            self.report(f"Warning: {self.warning}")

    async def run(self) -> None:
        """Check now and then every interval, until cancelled."""
        while True:
            await self.check()
            await asyncio.sleep(self.interval_s)


class Heartbeat:
    """S8: a `Station: alive, <state>, readouts N, contacts N, connection
    failures N` line every `interval_s`, always (counts since the previous
    line). A gap without these lines is a station outage, not "no beacon
    read out". `state` gives the state text of the entry point (command
    line: `running, links 1/3`; GUI: mode, links, beacons in range). More
    than two intervals of wall-clock time since the last line (laptop
    asleep, process hung) first gives `Station: resumed, no heartbeat for
    N s`; wall clock, because whether the monotonic clock counts a sleeping
    laptop depends on the platform."""

    def __init__(self, output: LogOutput, state: Callable[[], str] = lambda: "running",
                 interval_s: float = HEARTBEAT_INTERVAL_S, wall: Callable[[], float] = time.time,
                 report: Callable[[str], None] = print) -> None:
        self.output = output
        self.state = state
        self.interval_s = interval_s
        self.wall = wall
        self.report = report
        self.readouts = 0
        self.contacts = 0
        self.failures = 0
        self.last: Optional[float] = None  # wall time of the last line

    def record(self, result: "ReadoutResult") -> None:
        self.readouts += 1
        self.contacts += result.contacts

    def failure(self) -> None:
        self.failures += 1

    def beat(self) -> None:
        now = self.wall()
        if self.last is not None and now - self.last > 2 * self.interval_s:
            log_station(self.output, f"resumed, no heartbeat for {now - self.last:.0f} s")
        log_station(self.output, f"alive, {self.state()}, readouts {self.readouts}, contacts {self.contacts}, "
                                 f"connection failures {self.failures}")
        self.readouts = self.contacts = self.failures = 0
        self.last = now

    async def run(self) -> None:
        """A line now and then every interval, until cancelled. A failed
        write (e.g. disk) is reported and tried again at the next beat."""
        while True:
            try:
                self.beat()
            except (OSError, RuntimeError) as exc:
                self.report(f"Error writing the heartbeat: {exc}")
            await asyncio.sleep(self.interval_s)


def ack(flag: int, count: int) -> bytes:
    return bytes([ACK_MAGIC, flag, count])


@dataclass
class ReadoutResult:
    beacon_id: int
    contacts: int = 0
    self_reports: int = 0
    self_report_cancels: int = 0  # cancel records (Q13), not in self_reports
    eco_sessions: int = 0
    batches: int = 0
    rejected: int = 0  # notifications that failed validation: not logged, not acked
    unacked: int = 0  # logged, but the link ended before the ack: comes again (duplicate)
    finished: bool = False
    idle_timeout: bool = False
    disconnected_by_beacon: bool = False
    reported_contacts: Optional[int] = None  # Contact Count of TIME_CONTACTS_VOLTAGE
    uptime_s: Optional[int] = None  # Current Timer of TIME_CONTACTS_VOLTAGE
    voltage_mv: Optional[int] = None  # Voltage of TIME_CONTACTS_VOLTAGE
    # Header v2 (S6; beacons from 2.0): None from older firmware
    boot_count: Optional[int] = None
    reset_cause: Optional[str] = None  # e.g. "3 (watchdog)"
    discarded: Optional[int] = None  # contacts lost since the last complete readout
    firmware: Optional[str] = None
    address: Optional[str] = None
    param_set: Optional[int] = None  # running parameter-set version (Q8)
    duration_s: float = 0.0

    @property
    def end(self) -> str:
        if self.finished:
            return "finished"
        if self.idle_timeout:
            return "idle timeout"
        if self.disconnected_by_beacon:
            return "link lost"
        return "stopped"

    def problems(self, previous_boot: Optional[int] = None) -> list[str]:
        """What the operator should check after this readout (Q2); empty
        when it is clean. `previous_boot`: the beacon's boot count from its
        last readout (Last_Beacon_State.log); a reset other than power-on
        or pin is reported only on the first readout of a new boot."""
        out = []
        if not self.finished:
            out.append(f"not finished ({self.end})")
        elif self.reported_contacts is not None and self.contacts < self.reported_contacts:
            # More than reported is normal: contacts recorded during the readout are sent too.
            out.append(f"{self.reported_contacts - self.contacts} contacts fewer than reported")
        if self.rejected:
            out.append(f"{self.rejected} invalid notifications")
        if self.unacked:
            out.append(f"{self.unacked} batches without ack")
        if self.discarded:
            out.append(f"{self.discarded} contacts discarded")
        cause = reset_name(self.reset_cause)
        if cause and cause not in PLAIN_RESETS and self.boot_count != previous_boot:
            out.append(f"reset {cause}")
        return out

    def verdict(self, previous_boot: Optional[int] = None) -> str:
        """`OK` or `CHECK: <reasons>` (Q2)."""
        found = self.problems(previous_boot)
        return f"CHECK: {'; '.join(found)}" if found else "OK"

    def summary(self, previous_boot: Optional[int] = None) -> str:
        end = self.end
        parts = [f"ID {self.beacon_id}: {self.contacts} contacts"]
        if self.reported_contacts is not None:
            parts.append(f"of {self.reported_contacts} reported")
        parts.append(f"{self.self_reports} self-reports, {self.self_report_cancels} cancelled, "
                     f"{self.eco_sessions} eco sessions, "
                     f"{self.duration_s:.1f} s, {end}")
        if self.firmware is not None:
            parts.append(f"firmware {self.firmware}, parameter set {self.param_set}, boot {self.boot_count}, "
                         f"reset {self.reset_cause}")
        if self.discarded:
            parts.append(f"{self.discarded} contacts discarded (storage full)")
        if self.rejected:
            parts.append(f"{self.rejected} invalid notifications rejected")
        if self.unacked:
            parts.append(f"{self.unacked} batch logged without ack (sent again next time)")
        parts.append(self.verdict(previous_boot))
        return ", ".join(parts)


def reset_name(reset_cause: Optional[str]) -> str:
    """`3 (watchdog)` -> `watchdog`; '' without header v2."""
    if not reset_cause:
        return ""
    if "(" in reset_cause and reset_cause.endswith(")"):
        return reset_cause[reset_cause.index("(") + 1:-1]
    return reset_cause


def previous_boot(state: Optional["BeaconStateStore"], beacon_id: int) -> Optional[int]:
    """The boot count of the beacon's last readout in the state file; None
    if unknown. Read before record_readout overwrites it (Q2)."""
    if state is None:
        return None
    value = state.rows.get(beacon_id, {}).get("boot_count", "")
    return int(value) if value.isdigit() else None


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


def transfer_complete_line(result: ReadoutResult) -> str:
    """The decoder's `Transfer complete` line with what this readout
    received since its `Status` line (Q1): each readout documents its own
    completeness. The contact count can be compared with the `Contact Count`
    of the readout (it may be a little higher: contacts recorded during the
    readout are sent too)."""
    return (f"{TRANSFER_COMPLETE}. Received contacts: {result.contacts}, "
            f"self-reports: {result.self_reports}, self-report cancels: {result.self_report_cancels}, "
            f"eco sessions: {result.eco_sessions}")


async def read_beacon(link: Link, advert: Advert, output: LogOutput, idle_timeout: float = IDLE_TIMEOUT_S,
                      clock: Callable[[], float] = time.monotonic,
                      progress: Optional[Callable[[ReadoutResult], None]] = None) -> ReadoutResult:
    """One readout over a connected link. Every batch is on the disk before
    its ack is written; the beacon deletes only acknowledged batches.
    `progress` is called with the result so far after every logged
    notification (the GUI shows it)."""
    result = ReadoutResult(advert.beacon_id)
    beacon = str(advert.beacon_id)
    t0 = clock()
    # (arrival time, notification): stamped in the callback, before the
    # queue, the parsing and the write (S5).
    queue: asyncio.Queue[tuple[float, bytes]] = asyncio.Queue()

    def write(flag: int, payload: bytes, lines: tuple[str, ...], received_at: float) -> None:
        output.write_message(ParsedMessage(beacon, flag, DSA_NUS_FLAGS[flag], payload, lines, received_at))
        output.sync()

    status = bytes([advert.radio_status])
    write(DSA_NUS_FLAG_CONNECT_STATUS, status, parse_payload(DSA_NUS_FLAG_CONNECT_STATUS, status, b""),
          time.time())

    await link.start_notify(NUS_TX, lambda _char, data: queue.put_nowait((time.time(), bytes(data))))
    await link.write_gatt_char(NUS_RX, START_COMMAND, response=True)
    last = clock()
    while True:
        try:
            received_at, data = await asyncio.wait_for(queue.get(), POLL_S)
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
        if flag == DSA_NUS_FLAG_CONTROL and lines:
            lines = (transfer_complete_line(result),)
        if lines:
            write(flag, payload, lines, received_at)
        if flag == DSA_NUS_FLAG_TIME_CONTACTS_VOLTAGE:
            result.uptime_s = int(lines[0].split(": ")[1])
            result.reported_contacts = int(lines[1].split(": ")[1])
            result.voltage_mv = int(lines[2].split(": ")[1])
        if flag == DSA_NUS_FLAG_HEADER_V2:
            fields = dict(line.split(": ", 1) for line in lines)
            result.boot_count = int(fields["Boot Count"])
            result.reset_cause = fields["Reset Cause"]
            result.discarded = int(fields["Contacts Discarded"])
            result.firmware = fields["Firmware"]
            result.address = fields["Address"]
            result.param_set = int(fields["Parameter Set"])
        if flag in ACKABLE_FLAGS:
            result.batches += 1
            count = payload[0]
            if flag == DSA_NUS_FLAG_DATA:
                result.contacts += count
            elif flag == DSA_NUS_FLAG_SELF_REPORT:
                result.self_reports += count
            elif flag == DSA_NUS_FLAG_SELF_REPORT_V2:
                cancels = sum(line.startswith(SELF_REPORT_CANCEL_LINE) for line in lines)
                result.self_report_cancels += cancels
                result.self_reports += count - cancels
            else:
                result.eco_sessions += count
            try:
                await link.write_gatt_char(NUS_RX, ack(flag, count), response=True)
            except Exception:  # noqa: BLE001 - link lost: the beacon resends this batch next time
                result.unacked += 1
                result.disconnected_by_beacon = True
                break
        if progress is not None:
            progress(result)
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


STATE_FILE = "Last_Beacon_State.log"
STATE_COLUMNS = ("id", "type", "last_readout", "result", "self_reports", "self_report_cancels", "eco_sessions", "voltage_mv", "battery",
                 "status_byte", "status", "uptime_s", "last_seen", "rssi", "level", "param_version", "deactivated",
                 "firmware", "boot_count", "reset_cause", "discarded", "address")
# Bits of the advertised radio status byte (shared/common_include.h RADIO_STATUS_*, device.h STORAGE_STATUS_*)
STATUS_BITS = ((0, "scan error"), (1, "NUS error"), (2, "storage full"), (3, "parameter error"),
               (4, "storage error"), (5, "motion unavailable"), (6, "motion probe timeout"),
               (7, "self-report pending"))
BATTERY_MASK = 0x70  # BATTERY_LEVEL_MASK, P_SHIFT_STATUS_BATTERY 4
BATTERY_NAMES = ("ok", "low", "very low", "critical")  # < 2900, < 2750, < 2550 mV
ADVERT_WRITE_INTERVAL_S = 300.0  # advertisement values reach the file at most every 5 min
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def status_text(radio_status: int) -> str:
    return ",".join(name for bit, name in STATUS_BITS if radio_status & (1 << bit)) or "-"


def battery_text(network_status: int) -> str:
    level = (network_status & BATTERY_MASK) >> 4
    return BATTERY_NAMES[level] if level < len(BATTERY_NAMES) else str(level)


class BeaconStateStore:
    """`Last_Beacon_State.log`: one line per beacon, the last readout and
    the last advertisement (Q15). Read at start, rewritten after every
    readout; advertisement values alone at most every `write_interval`
    seconds. Written to a temporary file, synced, then renamed over the
    old one, so a crash leaves the old or the new file, never half of one.
    A failed write never stops a readout: it is reported in `error` and
    tried again with the next update."""

    def __init__(self, folder: Path, clock: Callable[[], float] = time.time,
                 write_interval: float = ADVERT_WRITE_INTERVAL_S) -> None:
        self.path = Path(folder) / STATE_FILE
        self.clock = clock
        self.write_interval = write_interval
        self.rows: dict[int, dict[str, str]] = {}
        self.skipped = 0  # unreadable lines at load
        self.error: Optional[str] = None
        self._dirty = False
        self._written = clock()

    def _now(self) -> str:
        return time.strftime(TIME_FORMAT, time.localtime(self.clock()))

    def load(self) -> None:
        if not self.path.exists():
            return
        header: Optional[list[str]] = None
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.startswith("#"):
                continue
            cells = line.split(";")
            if header is None:
                header = cells
                continue
            if len(cells) != len(header) or not cells[0].isdigit():
                self.skipped += 1
                continue
            row = dict(zip(header, cells))
            self.rows[int(row["id"])] = {c: row.get(c, "") for c in STATE_COLUMNS}

    def _row(self, beacon_id: int) -> dict[str, str]:
        return self.rows.setdefault(beacon_id, {c: "" for c in STATE_COLUMNS} | {"id": str(beacon_id)})

    def _advert(self, advert: Advert) -> dict[str, str]:
        row = self._row(advert.beacon_id)
        row.update(type=advert.name, battery=battery_text(advert.network_status),
                   status_byte=f"0x{advert.radio_status:02X}", status=status_text(advert.radio_status),
                   last_seen=self._now(), rssi=str(advert.rssi), level=str(advert.level),
                   param_version="" if advert.param_version is None else str(advert.param_version))
        return row

    def record_advert(self, advert: Advert) -> None:
        self._advert(advert)
        self._dirty = True
        if self.clock() - self._written >= self.write_interval:
            self.write()

    def record_readout(self, advert: Advert, result: ReadoutResult) -> None:
        row = self._advert(advert)
        row.update(last_readout=self._now(), result=result.end, self_reports=str(result.self_reports),
                   self_report_cancels=str(result.self_report_cancels), eco_sessions=str(result.eco_sessions))
        if result.voltage_mv is not None:
            row["voltage_mv"] = str(result.voltage_mv)
        if result.uptime_s is not None:
            row["uptime_s"] = str(result.uptime_s)
        if result.firmware is not None:
            row.update(firmware=result.firmware, boot_count=str(result.boot_count),
                       reset_cause=result.reset_cause, discarded=str(result.discarded),
                       address=result.address, param_version=str(result.param_set))
        self.write()

    def record_failure(self, advert: Advert) -> None:
        """Connection failed: no readout, the last one stays the last."""
        self._advert(advert)["result"] = "connection failed"
        self.write()

    def set_deactivated(self, beacon_id: int, on: bool) -> bool:
        """Mark a beacon deactivated (time of the mark) or active again
        (empty). Only the operator sets it; readouts and advertisements
        leave it alone. Written at once; returns whether it changed.
        KeyError for a beacon that was never recorded."""
        row = self.rows[beacon_id]
        if bool(row.get("deactivated")) == on:
            return False
        row["deactivated"] = self._now() if on else ""
        self.write()
        return True

    def last_readout(self, beacon_id: int) -> str:
        """Time of the last readout as text ('' if never: sorts first)."""
        return self.rows.get(beacon_id, {}).get("last_readout", "")

    def flush(self) -> None:
        if self._dirty:
            self.write()

    def write(self) -> None:
        lines = [f"# {STATE_FILE} - dsa_station.py, one line per beacon, rewritten after every readout",
                 f"# updated {self._now()}", ";".join(STATE_COLUMNS)]
        lines += [";".join(self.rows[i].get(c, "") for c in STATE_COLUMNS) for i in sorted(self.rows)]
        tmp = self.path.with_name(self.path.name + ".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                f.write("\n".join(lines) + "\n")
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
        except OSError as exc:
            self.error = f"{self.path}: {exc}"
            return
        self.error = None
        self._dirty = False
        self._written = self.clock()


async def scan_for_beacon(level: int, target: Optional[int], names: Iterable[str] = DEFAULT_NAMES,
                          timeout: Optional[float] = None, scanner_factory: Optional[Callable] = None,
                          accept: Optional[Callable[[Advert], bool]] = None,
                          seen: Optional[Callable[[Advert], None]] = None) -> Optional[Advert]:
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
        if advert is not None and seen is not None:
            seen(advert)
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
                      report: Callable[[str], None] = print, parallel: int = 1,
                      state: Optional[BeaconStateStore] = None,
                      heartbeat: Optional[Heartbeat] = None) -> list[ReadoutResult]:
    """Read out beacons, up to `parallel` at the same time (S23), until
    `readouts` readouts have finished (None: until stopped), or no beacon to
    read was seen for `scan_timeout` seconds while none was being read.

    The scan runs only while a link is free and picks one beacon at a time.
    A beacon is never read on two links at once, and only an advertisement
    received after its last readout ended starts the next one (its data
    level is then current). All links write into the one log: each batch is
    written and synced in one step of the event loop, so lines of different
    beacons interleave only between batches, every line carries its ID, and
    every ack follows the sync of its own batch. With `state`, every
    advertisement and every readout goes into Last_Beacon_State.log. With
    `heartbeat` (S8), readouts and failed connections are counted into it
    and it shows the links in use."""
    if parallel < 1:
        raise ValueError("parallel must be at least 1")
    results: list[ReadoutResult] = []
    active: dict[int, asyncio.Task] = {}
    ended = 0  # readouts that ended, in any way
    if heartbeat is not None:
        heartbeat.state = lambda: f"running, links {len(active)}/{parallel}"

    def finished() -> int:
        return sum(r.finished for r in results)

    async def readout(advert: Advert) -> None:
        nonlocal ended
        try:
            async with link_factory(advert.device) as link:
                result = await read_beacon(link, advert, output)
        except Exception as exc:  # noqa: BLE001 - bleak/OS errors; the beacon keeps its data
            report(f"ID {advert.beacon_id}: connection failed ({exc!r:.120})")
            if state is not None:
                state.record_failure(advert)
            if heartbeat is not None:
                heartbeat.failure()
            await asyncio.sleep(RETRY_DELAY_S)  # holds the link: no instant retry
            return
        finally:
            active.pop(advert.beacon_id, None)
            ended += 1
        results.append(result)
        if heartbeat is not None:
            heartbeat.record(result)
        boot = previous_boot(state, advert.beacon_id)
        if state is not None:
            state.record_readout(advert, result)
        report(result.summary(boot))

    try:
        while readouts is None or finished() < readouts:
            # Wait while all links are busy, or while the running readouts
            # would reach the limit. A failed connection holds its link for
            # RETRY_DELAY_S and does not count: once it ends, the loop
            # scans again (G25, 2026-12-03: it ended the run before).
            if len(active) >= parallel or (readouts is not None and finished() + len(active) >= readouts):
                await asyncio.wait(set(active.values()), return_when=asyncio.FIRST_COMPLETED)
                continue
            busy_before, ended_before = bool(active), ended
            advert = await scan_for_beacon(level, target, names, scan_timeout, scanner_factory,
                                           accept=lambda a: a.beacon_id not in active,
                                           seen=state.record_advert if state is not None else None)
            if advert is None:
                if active or busy_before or ended != ended_before:
                    continue  # a beacon was being read during the scan: not idle yet
                report("No beacon to read out.")
                break
            busy = f", {len(active) + 1} of {parallel} links" if parallel > 1 else ""
            pending = ", self-report pending" if advert.self_report_pending else ""
            report(f"Reading ID {advert.beacon_id} (level {advert.level}{pending}, RSSI {advert.rssi} dBm{busy})")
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
    parser.add_argument("--ntp-server", default=NTP_SERVER,
                        help=f"Time server for the hourly clock check (S14). Default: {NTP_SERVER}")
    return parser.parse_args(argv)


def console(text: str) -> None:
    """A console line of the command-line station, with the time (Q2)."""
    print(f"{time.strftime('%H:%M:%S')} {text}")


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    names = args.name or DEFAULT_NAMES
    version = station_version()
    settings = (f"level {args.level}, target {'any' if args.target is None else args.target}, "
                f"types {','.join(names)}, parallel {args.parallel}, "
                f"readouts {'unlimited' if args.readouts is None else args.readouts}")
    output = daily_log(args.output_dir, lambda: settings, version)
    output.open()
    state = BeaconStateStore(args.output_dir)
    state.load()
    console(f"Logging to {output.path} (a new file every day), beacon states in {state.path} "
            f"({len(state.rows)} known)")
    log_station(output, f"start, version {version}, {settings}")
    clock = ClockCheck(output, args.ntp_server, report=console)
    heartbeat = Heartbeat(output, report=console)
    reason = "error"

    async def session() -> list[ReadoutResult]:
        background = [asyncio.create_task(clock.run()), asyncio.create_task(heartbeat.run())]
        try:
            return await run_station(output, args.level, args.target, names, args.readouts,
                                     report=console, parallel=args.parallel, state=state, heartbeat=heartbeat)
        finally:
            for task in background:
                task.cancel()
            await asyncio.gather(*background, return_exceptions=True)

    try:
        results = asyncio.run(session())
        reason = ("readout limit reached" if args.readouts is not None
                  and sum(r.finished for r in results) >= args.readouts else "no beacon to read out")
    except KeyboardInterrupt:
        # Every acknowledged batch is already on the disk; the rest stays on
        # the beacon and comes with its next readout.
        reason = "Ctrl+C"
        print("\nStopped.")
    except Exception as exc:  # noqa: BLE001 - e.g. no Bluetooth adapter
        reason = f"error: {exc!s:.120}"
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        try:
            log_station(output, f"stop ({reason})")
        except (OSError, RuntimeError):
            pass
        output.close()
        state.flush()
        if state.error:
            print(f"Error writing the beacon states: {state.error}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
