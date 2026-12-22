#!/usr/bin/env python3
"""Log line-oriented data from UART or SEGGER RTT."""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Optional


DEFAULT_UART_PORT = "COM11"
DEFAULT_UART_BAUD = 115200
DEFAULT_RTT_DEVICE = "nRF54L15_M33"
DEFAULT_RTT_CHANNEL = 0
DEFAULT_RTT_INTERFACE = "SWD"
DEFAULT_RTT_SPEED = 4000
READ_CHUNK_SIZE = 1024
# Receive buffer requested from the serial driver (Windows; S4). With
# pyserial's default (4 KB) the buffers up to pyserial bridge about 0.65 s of
# logger stall at 115200 baud: a readout of 5 000 contacts (about 26 KB) loses
# contacts from a 1 s stall on (Testsuite H14). 1 MB bridges more than a
# minute of Base output.
UART_RX_BUFFER_SIZE = 1 << 20
IDLE_SLEEP_SECONDS = 0.01
DSA_DATA_SET_LEN = 5
DSA_ECO_LOG_ENTRY_LEN = 6
DSA_SELF_REPORT_ENTRY_LEN = 3
# Q13: [kind][24-bit time], SELF_REPORT_V2_* in shared/common_include.h
DSA_SELF_REPORT_V2_ENTRY_LEN = 4
SELF_REPORT_KIND_REPORT = 0x00
SELF_REPORT_KIND_CANCEL = 0x01
# Upper bound on a single raw NUS frame's flag+payload region, mirroring
# Network_Base_nrf54's CONFIG_BT_L2CAP_TX_MTU (the base truncates/forwards
# each NUS notification verbatim at this size). Used to reject an implausible
# eco-log entry count immediately instead of stalling until enough bytes
# accumulate to test a frame size that can never be valid - e.g. if the
# beacon is still running firmware from before the count byte was added.
MAX_NUS_RAW_PAYLOAD_LEN = 247
NETWORK_BASE_SUBSTRING = "network_base:"
DEFAULT_OMIT_NETWORK_BASE_LINES = True
DEFAULT_OMIT_TIMESTAMPED_LINES = True
TIMESTAMPED_LINE_PATTERN = re.compile(r"\[\d{2}:\d{2}:\d{2}\.\d{3},\d{3}\]")
MESSAGE_PREFIX = b"ID"
MESSAGE_TERMINATOR = b"\r\n"
DSA_NUS_FLAGS = {
    0x01: "DSA_NUS_FLAG_TIME",
    0x02: "DSA_NUS_FLAG_DATA",
    0x03: "DSA_NUS_FLAG_VOLTAGE",
    0x04: "DSA_NUS_FLAG_CONTROL",
    0x05: "DSA_NUS_FLAG_TIME_CONTACTS_VOLTAGE",
    0x06: "DSA_NUS_FLAG_SELF_REPORT",
    0x07: "DSA_NUS_FLAG_ECO_LOG",
    0x08: "DSA_NUS_FLAG_CONNECT_STATUS",
    0x0A: "DSA_NUS_FLAG_HEADER_V2",
    0x0B: "DSA_NUS_FLAG_SELF_REPORT_V2",
}
DSA_NUS_FLAG_TIME = 0x01
DSA_NUS_FLAG_DATA = 0x02
DSA_NUS_FLAG_VOLTAGE = 0x03
DSA_NUS_FLAG_CONTROL = 0x04
DSA_NUS_FLAG_TIME_CONTACTS_VOLTAGE = 0x05
DSA_NUS_FLAG_SELF_REPORT = 0x06
DSA_NUS_FLAG_ECO_LOG = 0x07
# Synthesized by Network_Base_nrf54 on connect from the advertised
# fault/error status byte (ADV_POS_RADIO_STATUS), not sent by the beacon as
# a real NUS notification. Framed the same way so it decodes through the
# same raw-message path.
DSA_NUS_FLAG_CONNECT_STATUS = 0x08
# Readout header v2 (Release 2.0 S6, S13, Q5; shared/common_include.h),
# sent right after 0x05: the same timer, contact count and voltage, then
# boot count, reset cause, contacts discarded, firmware version and the
# identity address. Decoded into the new fields only (0x05 already gave the
# first three lines).
DSA_NUS_FLAG_HEADER_V2 = 0x0A
# Self-reports with cancel records (Release 2.0 Q13); the laptop station only.
DSA_NUS_FLAG_SELF_REPORT_V2 = 0x0B
HEADER_V2_LEN = 25
RESET_CAUSES = {0: "unknown", 1: "power-on", 2: "pin", 3: "watchdog", 4: "software",
                5: "lockup", 6: "brownout", 7: "debugger", 8: "wake"}
DSA_NUS_PAYLOAD_LENGTHS = {
    DSA_NUS_FLAG_TIME: 4,
    DSA_NUS_FLAG_VOLTAGE: 2,
    DSA_NUS_FLAG_CONTROL: 8,
    DSA_NUS_FLAG_TIME_CONTACTS_VOLTAGE: 9,
    DSA_NUS_FLAG_CONNECT_STATUS: 1,
    DSA_NUS_FLAG_HEADER_V2: HEADER_V2_LEN,
}
# Sent by the beacon as the last CONTROL package of a transfer, right before
# Network_Base_nrf54 disconnects it (see radio.c DSA_FINISH_DISCONNECT_DELAY).
# The only signal a "successful transfer" leaves in the byte stream.
DSA_CONTROL_FINISHED_PAYLOAD = b"finished"


class InputSource(ABC):
    """Byte-oriented data source."""

    @abstractmethod
    def open(self) -> None:
        """Open the input source."""

    @abstractmethod
    def read(self) -> bytes:
        """Read available data. Returns an empty byte string when idle."""

    @abstractmethod
    def close(self) -> None:
        """Close the input source."""


class UartInput(InputSource):
    def __init__(self, port: str, baud: int) -> None:
        self.port = port
        self.baud = baud
        self._serial = None

    def open(self) -> None:
        try:
            import serial
        except ImportError as exc:
            raise RuntimeError("pyserial is required for UART input. Install requirements.txt.") from exc

        self._serial = serial.Serial(self.port, self.baud, timeout=0.1)
        if hasattr(self._serial, "set_buffer_size"):  # Windows only; POSIX keeps the kernel buffer
            self._serial.set_buffer_size(rx_size=UART_RX_BUFFER_SIZE)

    def read(self) -> bytes:
        if self._serial is None:
            raise RuntimeError("UART input is not open.")

        waiting = self._serial.in_waiting
        size = waiting if waiting > 0 else 1
        return self._serial.read(size)

    def close(self) -> None:
        if self._serial is not None:
            self._serial.close()
            self._serial = None


class RttInput(InputSource):
    def __init__(self, device: str, channel: int, interface: str, speed: int) -> None:
        self.device = device
        self.channel = channel
        self.interface = interface
        self.speed = speed
        self._jlink = None

    def open(self) -> None:
        try:
            import pylink
        except ImportError as exc:
            raise RuntimeError("pylink-square is required for RTT input. Install requirements.txt.") from exc

        interface_name = self.interface.upper()
        try:
            interface = getattr(pylink.enums.JLinkInterfaces, interface_name)
        except AttributeError as exc:
            valid = ", ".join(name for name in dir(pylink.enums.JLinkInterfaces) if name.isupper())
            raise RuntimeError(f"Unknown J-Link interface '{self.interface}'. Valid values include: {valid}") from exc

        self._jlink = pylink.JLink()
        try:
            self._jlink.open()
            self._jlink.set_tif(interface)
            self._jlink.connect(self.device, speed=self.speed)
            self._jlink.rtt_start()
        except pylink.errors.JLinkException as exc:
            self.close()
            hint = ""
            if "Unsupported device selected" in str(exc):
                hint = " Try --rtt-device nRF54L15_M33 for the Cortex-M33 application core."
            raise RuntimeError(
                "Could not open RTT connection. "
                f"Device={self.device}, interface={interface_name}, speed={self.speed}, channel={self.channel}. "
                f"J-Link error: {exc}.{hint}"
            ) from exc

    def read(self) -> bytes:
        if self._jlink is None:
            raise RuntimeError("RTT input is not open.")

        data = self._jlink.rtt_read(self.channel, READ_CHUNK_SIZE)
        if isinstance(data, bytes):
            return data
        return bytes(data)

    def close(self) -> None:
        if self._jlink is not None:
            try:
                self._jlink.rtt_stop()
            finally:
                self._jlink.close()
                self._jlink = None


@dataclass(frozen=True)
class ParsedMessage:
    beacon_id: str
    flag_value: int
    flag_name: str
    payload: bytes
    output_lines: tuple[str, ...]
    # Arrival time (time.time()) of the message's last byte (S5): set by
    # MessageParser.feed(received_at=...) and by the laptop station, so a slow
    # writer cannot shift the time stamp. None: the time of writing.
    received_at: Optional[float] = None


def format_timestamp(epoch_s: float) -> str:
    """Log time stamp of format v2 (S5): local time with milliseconds and
    its UTC offset, e.g. 2026-11-17T14:03:25.123+01:00. The offset is that of
    the instant itself, so the repeated hour at the end of summer time stays
    unambiguous."""
    return datetime.fromtimestamp(epoch_s, tz=timezone.utc).astimezone().isoformat(timespec="milliseconds")


class MessageParser:
    """Converts raw bytes into structured DSA messages."""

    def __init__(
        self,
        encoding: str = "utf-8",
        exclude_substrings: Iterable[str] = (),
        omit_network_base_lines: bool = DEFAULT_OMIT_NETWORK_BASE_LINES,
        omit_timestamped_lines: bool = DEFAULT_OMIT_TIMESTAMPED_LINES,
    ) -> None:
        self.encoding = encoding
        self.exclude_substrings = tuple(exclude_substrings)
        self.omit_network_base_lines = omit_network_base_lines
        self.omit_timestamped_lines = omit_timestamped_lines
        self._buffer = bytearray()

    def feed(self, data: bytes, received_at: Optional[float] = None) -> Iterable[ParsedMessage]:
        """received_at: when data was read (time.time()); every message
        completed by data gets it (S5)."""
        self._buffer.extend(data)

        while True:
            prefix_index = self._buffer.find(MESSAGE_PREFIX)
            if prefix_index < 0:
                self._keep_possible_split_prefix()
                break

            if prefix_index > 0:
                discarded = bytes(self._buffer[:prefix_index])
                del self._buffer[:prefix_index]
                if not self._can_discard(discarded):
                    continue

            parse_result = self._parse_next_message()
            if parse_result is None:
                break
            parsed_message, should_emit = parse_result
            if should_emit:
                if received_at is not None:
                    parsed_message = replace(parsed_message, received_at=received_at)
                yield parsed_message

    def flush(self) -> Optional[ParsedMessage]:
        self._buffer.clear()
        return None

    def _should_emit(self, line: str) -> bool:
        if self.omit_network_base_lines and NETWORK_BASE_SUBSTRING in line:
            return False
        if any(excluded in line for excluded in self.exclude_substrings):
            return False
        if self.omit_timestamped_lines and TIMESTAMPED_LINE_PATTERN.search(line):
            return False
        return True

    def _parse_next_message(self) -> Optional[tuple[ParsedMessage, bool]]:
        frame_header_size = len(MESSAGE_PREFIX) + 2
        if len(self._buffer) < frame_header_size:
            return None

        beacon_id = format_beacon_id(self._buffer[2])
        flag_value = self._buffer[3]
        if flag_value == DSA_NUS_FLAG_DATA:
            return self._parse_data_message(beacon_id, frame_header_size)
        if flag_value == DSA_NUS_FLAG_ECO_LOG:
            return self._parse_eco_log_message(beacon_id, frame_header_size)
        if flag_value == DSA_NUS_FLAG_SELF_REPORT:
            return self._parse_self_report_message(beacon_id, frame_header_size)

        payload_len = DSA_NUS_PAYLOAD_LENGTHS.get(flag_value)
        if payload_len is None:
            del self._buffer[:frame_header_size]
            return ParsedMessage(beacon_id, flag_value, f"UNKNOWN_FLAG_0x{flag_value:02X}", b"", ()), False

        frame_size = frame_header_size + payload_len
        total_size = frame_size + len(MESSAGE_TERMINATOR)
        if len(self._buffer) < total_size:
            return None
        if self._buffer[frame_size:total_size] != MESSAGE_TERMINATOR:
            self._discard_invalid_frame()
            return ParsedMessage(beacon_id, flag_value, DSA_NUS_FLAGS[flag_value], b"", ()), False

        raw_message = bytes(self._buffer[:frame_size])
        payload = bytes(self._buffer[frame_header_size:frame_size])
        del self._buffer[:total_size]

        output_lines = parse_payload(flag_value, payload, raw_message)
        return ParsedMessage(beacon_id, flag_value, DSA_NUS_FLAGS[flag_value], payload, output_lines), bool(output_lines)

    def _parse_data_message(self, beacon_id: str, frame_header_size: int) -> Optional[tuple[ParsedMessage, bool]]:
        contact_count_size = 1
        if len(self._buffer) < frame_header_size + contact_count_size:
            return None

        contact_count = self._buffer[frame_header_size]
        payload_len = contact_count_size + (contact_count * DSA_DATA_SET_LEN)
        flag_size = 1
        if flag_size + payload_len > MAX_NUS_RAW_PAYLOAD_LEN:
            # Implausible contact count for a single NUS notification - most
            # likely a UART framing desync (this byte isn't really a count).
            # Resync now instead of waiting for a frame size that can never
            # complete and later mis-slicing subsequent real messages into
            # fake contact records.
            self._discard_invalid_frame()
            return ParsedMessage(beacon_id, DSA_NUS_FLAG_DATA, DSA_NUS_FLAGS[DSA_NUS_FLAG_DATA], b"", ()), False

        frame_size = frame_header_size + payload_len
        total_size = frame_size + len(MESSAGE_TERMINATOR)
        if len(self._buffer) < total_size:
            return None
        if self._buffer[frame_size:total_size] != MESSAGE_TERMINATOR:
            self._discard_invalid_frame()
            return ParsedMessage(beacon_id, DSA_NUS_FLAG_DATA, DSA_NUS_FLAGS[DSA_NUS_FLAG_DATA], b"", ()), False

        raw_message = bytes(self._buffer[:frame_size])
        payload = bytes(self._buffer[frame_header_size:frame_size])
        del self._buffer[:total_size]

        output_lines = parse_payload(DSA_NUS_FLAG_DATA, payload, raw_message)
        return (
            ParsedMessage(beacon_id, DSA_NUS_FLAG_DATA, DSA_NUS_FLAGS[DSA_NUS_FLAG_DATA], payload, output_lines),
            bool(output_lines),
        )

    def _parse_eco_log_message(self, beacon_id: str, frame_header_size: int) -> Optional[tuple[ParsedMessage, bool]]:
        entry_count_size = 1
        if len(self._buffer) < frame_header_size + entry_count_size:
            return None

        entry_count = self._buffer[frame_header_size]
        payload_len = entry_count_size + (entry_count * DSA_ECO_LOG_ENTRY_LEN)
        flag_size = 1
        if flag_size + payload_len > MAX_NUS_RAW_PAYLOAD_LEN:
            # Implausible entry count for a single NUS notification - most
            # likely a stale beacon still sending the pre-count-byte format,
            # where this byte is actually the first entry's timer high byte.
            # Resync now instead of waiting for a frame size that can never
            # complete.
            self._discard_invalid_frame()
            return ParsedMessage(beacon_id, DSA_NUS_FLAG_ECO_LOG, DSA_NUS_FLAGS[DSA_NUS_FLAG_ECO_LOG], b"", ()), False

        frame_size = frame_header_size + payload_len
        total_size = frame_size + len(MESSAGE_TERMINATOR)
        if len(self._buffer) < total_size:
            return None
        if self._buffer[frame_size:total_size] != MESSAGE_TERMINATOR:
            self._discard_invalid_frame()
            return ParsedMessage(beacon_id, DSA_NUS_FLAG_ECO_LOG, DSA_NUS_FLAGS[DSA_NUS_FLAG_ECO_LOG], b"", ()), False

        raw_message = bytes(self._buffer[:frame_size])
        payload = bytes(self._buffer[frame_header_size:frame_size])
        del self._buffer[:total_size]

        output_lines = parse_payload(DSA_NUS_FLAG_ECO_LOG, payload, raw_message)
        return (
            ParsedMessage(beacon_id, DSA_NUS_FLAG_ECO_LOG, DSA_NUS_FLAGS[DSA_NUS_FLAG_ECO_LOG], payload, output_lines),
            bool(output_lines),
        )

    def _parse_self_report_message(self, beacon_id: str, frame_header_size: int) -> Optional[tuple[ParsedMessage, bool]]:
        report_count_size = 1
        if len(self._buffer) < frame_header_size + report_count_size:
            return None

        report_count = self._buffer[frame_header_size]
        payload_len = report_count_size + (report_count * DSA_SELF_REPORT_ENTRY_LEN)
        flag_size = 1
        if flag_size + payload_len > MAX_NUS_RAW_PAYLOAD_LEN:
            # Implausible report count for a single NUS notification - most
            # likely a stale beacon still sending the pre-count-byte format,
            # where this byte is actually the first report's timer high byte.
            # Resync now instead of waiting for a frame size that can never
            # complete.
            self._discard_invalid_frame()
            return ParsedMessage(beacon_id, DSA_NUS_FLAG_SELF_REPORT, DSA_NUS_FLAGS[DSA_NUS_FLAG_SELF_REPORT], b"", ()), False

        frame_size = frame_header_size + payload_len
        total_size = frame_size + len(MESSAGE_TERMINATOR)
        if len(self._buffer) < total_size:
            return None
        if self._buffer[frame_size:total_size] != MESSAGE_TERMINATOR:
            self._discard_invalid_frame()
            return ParsedMessage(beacon_id, DSA_NUS_FLAG_SELF_REPORT, DSA_NUS_FLAGS[DSA_NUS_FLAG_SELF_REPORT], b"", ()), False

        raw_message = bytes(self._buffer[:frame_size])
        payload = bytes(self._buffer[frame_header_size:frame_size])
        del self._buffer[:total_size]

        output_lines = parse_payload(DSA_NUS_FLAG_SELF_REPORT, payload, raw_message)
        return (
            ParsedMessage(beacon_id, DSA_NUS_FLAG_SELF_REPORT, DSA_NUS_FLAGS[DSA_NUS_FLAG_SELF_REPORT], payload, output_lines),
            bool(output_lines),
        )

    def _discard_invalid_frame(self) -> None:
        next_prefix_index = self._buffer.find(MESSAGE_PREFIX, 1)
        if next_prefix_index < 0:
            self._keep_possible_split_prefix()
        else:
            del self._buffer[:next_prefix_index]

    def _keep_possible_split_prefix(self) -> None:
        keep_bytes = len(MESSAGE_PREFIX) - 1
        if keep_bytes <= 0:
            self._buffer.clear()
        elif len(self._buffer) > keep_bytes:
            del self._buffer[:-keep_bytes]

    def _can_discard(self, discarded: bytes) -> bool:
        text = discarded.decode(self.encoding, errors="replace")
        return self._should_emit(text) or not text.strip()


LOG_FORMAT_VERSION = 2  # S5: time stamps with ms and UTC offset; named in the station's file header (Q3)


class LogOutput:
    """Timestamped parsed-message output, log format v2 (S5):
    `<local time with ms and UTC offset>,ID: <id>,<decoded line>`."""

    def __init__(self, directory: Path, clock: Callable[[], float] = time.time, daily: bool = False) -> None:
        self.directory = directory
        self.clock = clock  # for messages without an arrival time, the file name and the date
        self.daily = daily
        self.path = self._name()
        self._file = None
        self._date = None  # local date of the open file (daily)
        self._switching = False
        # Daily files (Release 2.0, Q3; the station): `opened(previous)` runs
        # after a file is opened (previous: the file it continues, or None),
        # `closing(next)` before a file is closed for the next day. Both may
        # write messages; they go into the file just opened / still open.
        self.opened: Optional[Callable[[Optional[Path]], None]] = None
        self.closing: Optional[Callable[[Path], None]] = None

    def _name(self) -> Path:
        return self.directory / f"dsa_{datetime.fromtimestamp(self.clock()).strftime('%Y%m%d_%H%M')}.log"

    def _today(self):
        return datetime.fromtimestamp(self.clock()).date()

    def open(self) -> None:
        # A new output folder (e.g. --output-dir for a new day in the field)
        # is created rather than ending the logger before it logged anything.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._file = self.path.open("a", encoding="utf-8", newline="\n")
        self._date = self._today()
        self._run_hook(self.opened, None)

    def _run_hook(self, hook, argument) -> None:
        if hook is None:
            return
        self._switching = True
        try:
            hook(argument)
        finally:
            self._switching = False

    def _switch_if_new_day(self) -> None:
        """Daily files (Q3): a new file once the local date changed. Called
        before a message is written, so a switch always falls between two
        messages and the caller's sync after the write covers the new file."""
        if not self.daily or self._switching or self._today() == self._date:
            return
        previous, following = self.path, self._name()
        if following == previous:
            return
        self._run_hook(self.closing, following)
        self.sync()
        self._file.close()
        self.path = following
        self._file = self.path.open("a", encoding="utf-8", newline="\n")
        self._date = self._today()
        self._run_hook(self.opened, previous)

    def write_message(self, message: ParsedMessage) -> None:
        if self._file is None:
            raise RuntimeError("Log output is not open.")
        self._switch_if_new_day()

        timestamp = format_timestamp(message.received_at if message.received_at is not None else self.clock())
        for line in message.output_lines:
            self._file.write(f"{timestamp},ID: {message.beacon_id},{line}\n")
        self._file.flush()

    def sync(self) -> None:
        """Force the written lines onto the disk (dsa_station acks a batch
        only after this returns)."""
        if self._file is None:
            raise RuntimeError("Log output is not open.")
        self._file.flush()
        os.fsync(self._file.fileno())

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None


def format_beacon_id(beacon_id_byte: int) -> str:
    return str(beacon_id_byte)


def parse_payload(flag_value: int, payload: bytes, raw_message: bytes) -> tuple[str, ...]:
    if not validate_payload(flag_value, payload):
        return ()
    if flag_value == DSA_NUS_FLAG_TIME:
        return (f"Current Time: {uint32_be_decode(payload)}",)
    if flag_value == DSA_NUS_FLAG_DATA:
        return parse_data_payload(payload)
    if flag_value == DSA_NUS_FLAG_VOLTAGE:
        return (f"Voltage: {uint16_be_decode(payload)}",)
    if flag_value == DSA_NUS_FLAG_TIME_CONTACTS_VOLTAGE:
        return (
            f"Current Timer: {uint32_be_decode(payload[0:4])}",
            f"Contact Count: {uint24_be_decode(payload[4:7])}",
            f"Voltage: {uint16_be_decode(payload[7:9])}",
        )
    if flag_value == DSA_NUS_FLAG_HEADER_V2:
        return parse_header_v2_payload(payload)
    if flag_value == DSA_NUS_FLAG_ECO_LOG:
        return parse_eco_log_payload(payload)
    if flag_value == DSA_NUS_FLAG_SELF_REPORT:
        return parse_self_report_payload(payload)
    if flag_value == DSA_NUS_FLAG_SELF_REPORT_V2:
        return parse_self_report_v2_payload(payload)
    if flag_value == DSA_NUS_FLAG_CONNECT_STATUS:
        return (f"Status: {payload[0]}",)
    if flag_value == DSA_NUS_FLAG_CONTROL:
        if payload == DSA_CONTROL_FINISHED_PAYLOAD:
            return ("Transfer complete. Disconnecting",)
        return ()
    return ()


def validate_payload(flag_value: int, payload: bytes) -> bool:
    if flag_value == DSA_NUS_FLAG_DATA:
        if len(payload) < 1:
            return False
        contact_count = payload[0]
        return len(payload[1:]) == contact_count * DSA_DATA_SET_LEN

    if flag_value == DSA_NUS_FLAG_ECO_LOG:
        if len(payload) < 1:
            return False
        entry_count = payload[0]
        return len(payload[1:]) == entry_count * DSA_ECO_LOG_ENTRY_LEN

    if flag_value == DSA_NUS_FLAG_SELF_REPORT:
        if len(payload) < 1:
            return False
        report_count = payload[0]
        return len(payload[1:]) == report_count * DSA_SELF_REPORT_ENTRY_LEN
    if flag_value == DSA_NUS_FLAG_SELF_REPORT_V2:
        if len(payload) < 1:
            return False
        return len(payload[1:]) == payload[0] * DSA_SELF_REPORT_V2_ENTRY_LEN

    expected_len = DSA_NUS_PAYLOAD_LENGTHS.get(flag_value)
    return expected_len is not None and len(payload) == expected_len


def parse_header_v2_payload(payload: bytes) -> tuple[str, ...]:
    """The fields header v2 adds to 0x05 (offsets as in common_include.h)."""
    cause = payload[11]
    return (
        f"Boot Count: {uint16_be_decode(payload[9:11])}",
        f"Reset Cause: {cause} ({RESET_CAUSES.get(cause, 'unknown')})",
        f"Contacts Discarded: {uint24_be_decode(payload[12:15])}",
        f"Firmware: {payload[15]}.{payload[16]}.{payload[17]}",
        "Address: " + ":".join(f"{b:02X}" for b in payload[18:24]),
        f"Parameter Set: {payload[24]}",
    )


def parse_data_payload(payload: bytes) -> tuple[str, ...]:
    contact_count = payload[0]
    contact_payload = payload[1:]
    lines = []
    for contact_index in range(contact_count):
        offset = contact_index * DSA_DATA_SET_LEN
        data_set = contact_payload[offset : offset + DSA_DATA_SET_LEN]
        id2 = data_set[0]
        timer = uint24_be_decode(data_set[1:4])
        rssi = data_set[4]
        lines.append(f"ID2: {id2}, Timer: {timer}, RSSI: -{rssi}")
    return tuple(lines)


def parse_eco_log_payload(payload: bytes) -> tuple[str, ...]:
    entry_count = payload[0]
    entry_payload = payload[1:]
    lines = []
    for entry_index in range(entry_count):
        offset = entry_index * DSA_ECO_LOG_ENTRY_LEN
        entry = entry_payload[offset : offset + DSA_ECO_LOG_ENTRY_LEN]
        enter_time = uint24_be_decode(entry[0:3])
        leave_time = uint24_be_decode(entry[3:6])
        lines.append(f"Eco Session Enter: {enter_time}, Leave: {leave_time}")
    return tuple(lines)


def parse_self_report_payload(payload: bytes) -> tuple[str, ...]:
    report_count = payload[0]
    report_payload = payload[1:]
    lines = []
    for report_index in range(report_count):
        offset = report_index * DSA_SELF_REPORT_ENTRY_LEN
        entry = report_payload[offset : offset + DSA_SELF_REPORT_ENTRY_LEN]
        timer = uint24_be_decode(entry)
        lines.append(f"Self-report time: {timer}")
    return tuple(lines)


def parse_self_report_v2_payload(payload: bytes) -> tuple[str, ...]:
    """Q13: a report gives `Self-report time: T`, a cancel `Self-report
    cancelled: T` with the time of the report it cancels."""
    lines = []
    for index in range(payload[0]):
        entry = payload[1 + index * DSA_SELF_REPORT_V2_ENTRY_LEN:1 + (index + 1) * DSA_SELF_REPORT_V2_ENTRY_LEN]
        kind, timer = entry[0], uint24_be_decode(entry[1:4])
        if kind == SELF_REPORT_KIND_REPORT:
            lines.append(f"Self-report time: {timer}")
        elif kind == SELF_REPORT_KIND_CANCEL:
            lines.append(f"Self-report cancelled: {timer}")
        else:
            lines.append(f"Self-report record kind 0x{kind:02X}: {timer}")
    return tuple(lines)


def uint24_be_decode(data: bytes) -> int:
    return (data[0] << 16) | (data[1] << 8) | data[2]


def uint32_be_decode(data: bytes) -> int:
    return (data[0] << 24) | (data[1] << 16) | (data[2] << 8) | data[3]


def uint16_be_decode(data: bytes) -> int:
    return (data[0] << 8) | data[1]


def build_input_source(args: argparse.Namespace) -> InputSource:
    if args.transport == "uart":
        return UartInput(args.port, args.baud)

    return RttInput(args.rtt_device, args.rtt_channel, args.rtt_interface, args.rtt_speed)


def run_logger(
    input_source: InputSource,
    parser: MessageParser,
    output: LogOutput,
    clock: Callable[[], float] = time.time,
) -> None:
    input_source.open()
    output.open()

    try:
        print(f"Logging to {output.path}")
        while True:
            data = input_source.read()
            received_at = clock()  # on arrival, before parsing and writing (S5)
            if not data:
                time.sleep(IDLE_SLEEP_SECONDS)
                continue

            for message in parser.feed(data, received_at):
                output.write_message(message)
    except KeyboardInterrupt:
        trailing_message = parser.flush()
        if trailing_message is not None:
            output.write_message(trailing_message)
        print("\nStopped.")
    finally:
        output.close()
        input_source.close()


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Log NRF54L15dk data from UART or SEGGER RTT.")
    parser.add_argument("--transport", choices=("uart", "rtt"), default="uart")
    parser.add_argument("--port", default=DEFAULT_UART_PORT, help=f"UART port. Default: {DEFAULT_UART_PORT}")
    parser.add_argument("--baud", type=int, default=DEFAULT_UART_BAUD, help=f"UART baud rate. Default: {DEFAULT_UART_BAUD}")
    parser.add_argument("--rtt-device", default=DEFAULT_RTT_DEVICE, help=f"RTT target device. Default: {DEFAULT_RTT_DEVICE}")
    parser.add_argument("--rtt-channel", type=int, default=DEFAULT_RTT_CHANNEL, help=f"RTT up channel. Default: {DEFAULT_RTT_CHANNEL}")
    parser.add_argument("--rtt-interface", default=DEFAULT_RTT_INTERFACE, help=f"J-Link interface. Default: {DEFAULT_RTT_INTERFACE}")
    parser.add_argument("--rtt-speed", type=int, default=DEFAULT_RTT_SPEED, help=f"J-Link speed value. Default: {DEFAULT_RTT_SPEED}")
    parser.add_argument("--encoding", default="utf-8", help="Input text encoding. Default: utf-8")
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="Additional substring to omit from the log. Can be passed multiple times.",
    )
    parser.add_argument(
        "--omit-network-base",
        action=argparse.BooleanOptionalAction,
        default=DEFAULT_OMIT_NETWORK_BASE_LINES,
        help="Omit lines containing network_base:. Default: enabled",
    )
    parser.add_argument(
        "--omit-timestamped-lines",
        action=argparse.BooleanOptionalAction,
        default=DEFAULT_OMIT_TIMESTAMPED_LINES,
        help="Omit lines containing timestamps like [00:03:24.911,418]. Default: enabled",
    )
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    input_source = build_input_source(args)
    message_parser = MessageParser(
        args.encoding,
        args.exclude,
        args.omit_network_base,
        args.omit_timestamped_lines,
    )
    output = LogOutput(Path.cwd())

    try:
        run_logger(input_source, message_parser, output)
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
