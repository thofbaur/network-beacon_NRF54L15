"""Parameter sets for the beacons, sent from the laptop (Release 2.0, Q10).

A parameter set is the complete configuration of one beacon type: every
parameter not listed has its firmware default. Each set gets a version per
type (1-255); a beacon accepts only a higher version, resets to its defaults
and applies the set, and advertises the version it runs (4th manufacturer
byte). The laptop sends a type's set while a beacon of that type is not on
it (deactivated beacons do not count), rotating between the types that
still need it.

Format (shared/common_include.h, PARAM_SET_*): one legacy advertisement
without a name, manufacturer data
    FF FF | C1 | version | type | (parameter, value_hi, value_lo) x 0-6 | MAC
with MAC = the first 6 bytes of HMAC-SHA256(fleet key, everything before it).

Nothing is sent by itself: only send() starts sending, and a restart of the
program does not resume it (the active sets and versions stay, from
Commands.log).
"""

from __future__ import annotations

import hashlib
import hmac
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Protocol

COMPANY_ID = 0xFFFF
MARKER = 0xC1
MAX_PARAMETERS = 6
MAC_LEN = 6
KEY_LEN = 16
MAX_VERSION = 255
COMMANDS_FILE = "Commands.log"
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
ROTATE_S = 1.0  # one type's set per second while several types need theirs

# Beacon types: the advertised name; the set carries its last letter.
TYPES = ("DSA", "DSL")
TYPE_LETTER = {"DSA": "A", "DSL": "L", "DST": "T"}

GROUPS = ("Main", "Network", "Radio", "Motion")


@dataclass(frozen=True)
class Parameter:
    """One runtime parameter as the beacon validates it (led.c, network.c,
    radio.c, motion.c; codes from shared/common_include.h). Defaults are the
    firmware defaults of the release build (Kconfig, dsa.conf,
    dsa_runtime.conf); D4 checks both against the sources."""

    key: str  # name in common_include.h
    code: int
    group: str
    label: str
    unit: str
    default: int
    minimum: int
    maximum: int
    boolean: bool = False
    types: tuple[str, ...] = TYPES  # types on which it has an effect
    default_text: str = ""  # when the default is not one value

    def check(self, value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{self.label}: a whole number is needed")
        if not self.minimum <= value <= self.maximum:
            raise ValueError(f"{self.label}: {value} is outside {self.minimum}-{self.maximum}{' ' + self.unit if self.unit else ''}")
        return value


PARAMETERS: tuple[Parameter, ...] = (
    Parameter("P_MAIN_LED_ACTIVE", 0x21, "Main", "Status LED", "", 0, 0, 1, boolean=True),
    Parameter("P_MAIN_LED_INTERVAL_S", 0x22, "Main", "Status LED interval", "s", 20, 1, 65535),
    Parameter("P_MAIN_FIREWORK_ACTIVE", 0x23, "Main", "Firework effect", "", 0, 0, 1, boolean=True),
    Parameter("P_RSSI_NETWORK", 0x64, "Network", "RSSI threshold", "-dBm", 80, 0, 255),
    Parameter("P_RSSI_LOCATION", 0x65, "Network", "RSSI threshold for DSL contacts", "-dBm", 100, 0, 255),
    Parameter("P_TRACKING_ACTIVE", 0x6D, "Network", "Contact tracking", "", 1, 0, 1, boolean=True),
    # The beacon sets min = max = the value; the default is a range.
    Parameter("P_ADV_INTERVAL_MS", 0x81, "Radio", "Advertising interval", "ms", 90, 20, 10240,
              default_text="90-120"),
    Parameter("P_ADV_INTERVAL_ECO_MS", 0x82, "Radio", "Advertising interval in eco mode", "ms", 90, 20, 10240,
              default_text="90-120"),
    Parameter("P_SCAN_INTERVAL_MS", 0x83, "Radio", "Scan interval", "ms", 7000, 3, 10240),
    Parameter("P_SCAN_WINDOW_MS", 0x85, "Radio", "Scan window", "ms", 120, 3, 10240),
    Parameter("P_ECO_SCAN_WINDOW_MS", 0x86, "Radio", "Scan burst in eco mode", "ms", 100, 3, 10240),
    Parameter("P_ECO_SCAN_PERIOD_S", 0x87, "Radio", "Scan burst period in eco mode", "s", 300, 1, 65535),
    Parameter("P_SET_RAD_ACTIVE", 0x8D, "Radio", "High activity (0 = eco mode)", "", 1, 0, 1, boolean=True),
    Parameter("P_MOTION_ACTIVE", 0xA1, "Motion", "Inactivity detection", "", 0, 0, 1, boolean=True,
              types=("DSA",)),
    Parameter("P_MOTION_INACTIVITY_TIMEOUT_S", 0xA2, "Motion", "Inactivity timeout", "s", 1800, 1, 65535,
              types=("DSA",)),
)
BY_KEY = {p.key: p for p in PARAMETERS}
BY_CODE = {p.code: p for p in PARAMETERS}


def is_default(p: Parameter, value: int) -> bool:
    # Advertising intervals: the default is a range (90-120 ms), no single
    # value equals it; a value is always a change.
    return not p.default_text and value == p.default


def normalize(values: dict[str, Any]) -> dict[str, int]:
    """Checks a set (parameter key -> value) and drops the values equal to
    the firmware default. Raises ValueError with a readable reason."""
    out: dict[str, int] = {}
    for key, value in values.items():
        p = BY_KEY.get(key)
        if p is None:
            raise ValueError(f"unknown parameter {key}")
        value = p.check(value)
        if not is_default(p, value):
            out[key] = value
    window = out.get("P_SCAN_WINDOW_MS", BY_KEY["P_SCAN_WINDOW_MS"].default)
    interval = out.get("P_SCAN_INTERVAL_MS", BY_KEY["P_SCAN_INTERVAL_MS"].default)
    if window > interval:
        raise ValueError(f"Scan window {window} ms is longer than the scan interval {interval} ms")
    return dict(sorted(out.items(), key=lambda kv: BY_KEY[kv[0]].code))


def check_size(values: dict[str, int]) -> None:
    if len(values) > MAX_PARAMETERS:
        raise ValueError(f"{len(values)} parameters differ from the defaults; at most {MAX_PARAMETERS} fit "
                         "into one advertisement")


# --- key and packet ------------------------------------------------------------

def read_key(path: Path) -> bytes:
    text = Path(path).read_text(encoding="ascii").strip()
    key = bytes.fromhex(text)
    if len(key) != KEY_LEN:
        raise ValueError(f"{path}: the fleet key must be {KEY_LEN * 2} hex digits")
    return key


def fingerprint(key: bytes) -> str:
    """As the beacon prints it at boot: first 4 bytes of SHA-256(key)."""
    return hashlib.sha256(key).hexdigest()[:8]


def encode(key: bytes, beacon_type: str, version: int, values: dict[str, int]) -> bytes:
    """Manufacturer data of a set, company ID first (as the beacon sees it)."""
    if not 1 <= version <= MAX_VERSION:
        raise ValueError(f"version {version} outside 1-{MAX_VERSION}")
    check_size(values)
    body = bytearray(COMPANY_ID.to_bytes(2, "little"))
    body += bytes([MARKER, version, ord(TYPE_LETTER[beacon_type])])
    for key_name, value in sorted(values.items(), key=lambda kv: BY_KEY[kv[0]].code):
        body += bytes([BY_KEY[key_name].code]) + value.to_bytes(2, "big")
    mac = hmac.new(key, bytes(body), hashlib.sha256).digest()[:MAC_LEN]
    return bytes(body) + mac


# --- Commands.log --------------------------------------------------------------

@dataclass
class Version:
    time: str
    beacon_type: str
    version: int
    values: dict[str, int]


def format_values(values: dict[str, int]) -> str:
    return ",".join(f"{k}={v}" for k, v in values.items()) or "-"


def parse_values(text: str) -> dict[str, int]:
    if text in ("", "-"):
        return {}
    out = {}
    for item in text.split(","):
        k, v = item.split("=", 1)
        out[k] = int(v)
    return out


class CommandLog:
    """Commands.log next to the readout log: one line per version and per
    start or stop of sending, `;`-separated, appended and synced:
        <time>;set;<type>;<version>;<P_X=v,...|->
        <time>;send;<types>
        <time>;stop
    Read at start: the history and the active set per type."""

    def __init__(self, folder: Path, clock: Callable[[], float] = time.time) -> None:
        self.path = Path(folder) / COMMANDS_FILE
        self.clock = clock
        self.versions: list[Version] = []
        self.skipped = 0

    def now(self) -> str:
        return time.strftime(TIME_FORMAT, time.localtime(self.clock()))

    def load(self) -> None:
        if not self.path.exists():
            return
        for line in self.path.read_text(encoding="utf-8").splitlines():
            cells = line.split(";")
            if len(cells) == 5 and cells[1] == "set" and cells[2] in TYPE_LETTER and cells[3].isdigit():
                try:
                    self.versions.append(Version(cells[0], cells[2], int(cells[3]), parse_values(cells[4])))
                except ValueError:
                    self.skipped += 1
            elif len(cells) >= 2 and cells[1] in ("send", "stop"):
                continue
            elif line.strip():
                self.skipped += 1

    def _append(self, line: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8", newline="\n") as f:
            f.write(line + "\n")
            f.flush()
            os.fsync(f.fileno())

    def add(self, beacon_type: str, version: int, values: dict[str, int]) -> Version:
        v = Version(self.now(), beacon_type, version, dict(values))
        self._append(f"{v.time};set;{beacon_type};{version};{format_values(values)}")
        self.versions.append(v)
        return v

    def sending(self, types: Iterable[str]) -> None:
        self._append(f"{self.now()};send;{','.join(types)}")

    def stopped(self) -> None:
        self._append(f"{self.now()};stop")

    def active(self, beacon_type: str) -> Optional[Version]:
        mine = [v for v in self.versions if v.beacon_type == beacon_type]
        return max(mine, key=lambda v: v.version) if mine else None


# --- publisher -------------------------------------------------------------------

class Publisher(Protocol):
    def show(self, payload: Optional[bytes]) -> None: ...
    def close(self) -> None: ...


class WinRtPublisher:
    """Windows BluetoothLEAdvertisementPublisher (step 0, 2026-11-27): legacy
    advertisement without flags, 100 ms interval, rotating address. One
    payload at a time; show() replaces it, None stops advertising. Needs
    "Share across devices" off, otherwise Windows' own beacon takes most of
    the advertising time."""

    def __init__(self) -> None:
        from winrt.windows.devices.bluetooth.advertisement import (  # noqa: F401 - Windows only
            BluetoothLEAdvertisementPublisher, BluetoothLEManufacturerData)
        from winrt.windows.storage.streams import DataWriter  # noqa: F401
        self._classes = (BluetoothLEAdvertisementPublisher, BluetoothLEManufacturerData, DataWriter)
        self._pub = None
        self._payload: Optional[bytes] = None
        self.error: Optional[str] = None

    def show(self, payload: Optional[bytes]) -> None:
        if payload == self._payload:
            return
        self._stop()
        self._payload = payload
        if payload is None:
            return
        pub_cls, md_cls, writer_cls = self._classes
        pub = pub_cls()
        md = md_cls()
        md.company_id = int.from_bytes(payload[:2], "little")
        w = writer_cls()
        w.write_bytes(payload[2:])
        md.data = w.detach_buffer()
        pub.advertisement.manufacturer_data.append(md)
        try:
            pub.start()
            self.error = None
        except OSError as exc:
            self.error = f"Bluetooth advertising failed: {exc}"
        self._pub = pub

    def _stop(self) -> None:
        if self._pub is not None:
            try:
                self._pub.stop()
            except OSError:
                pass
            self._pub = None

    def close(self) -> None:
        self._stop()
        self._payload = None


class NullPublisher:
    """No Bluetooth advertising (non-Windows, or the WinRT package missing)."""

    def __init__(self, reason: str) -> None:
        self.error = reason

    def show(self, payload: Optional[bytes]) -> None:
        pass

    def close(self) -> None:
        pass


def default_publisher() -> Any:
    try:
        return WinRtPublisher()
    except ImportError as exc:
        return NullPublisher(f"sending not available: {exc}")


def share_across_devices() -> Optional[bool]:
    """Windows "Share across devices" (Connected Devices Platform): while on,
    Windows' own beacon takes most of the single advertising slot (step 0,
    2026-11-27). None where it cannot be read (not Windows)."""
    try:
        import winreg
    except ImportError:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\CDP") as k:
            value, _ = winreg.QueryValueEx(k, "RomeSdkChannelUserAuthzPolicy")
    except OSError:
        return None
    return value != 0


def default_key_file() -> Path:
    return Path(os.environ.get("APPDATA", Path.home())) / "DSA" / "fleet_key.hex"


# --- controller ------------------------------------------------------------------

@dataclass
class BeaconView:
    """What the controller needs to know about a recorded beacon."""

    beacon_id: int
    beacon_type: str
    param_version: Optional[int]
    deactivated: bool


class CommandController:
    """The Control page: active sets, Send / Stop, which types still need
    their set, and the payload on the air."""

    def __init__(self, log: CommandLog, key: Optional[bytes], publisher: Any,
                 beacons: Callable[[], list[BeaconView]], clock: Callable[[], float] = time.monotonic,
                 key_error: Optional[str] = None,
                 share_check: Callable[[], Optional[bool]] = share_across_devices) -> None:
        self.share_check = share_check
        self.log = log
        self.key = key
        self.key_error = key_error
        self.publisher = publisher
        self.beacons = beacons
        self.clock = clock
        self.sending = False
        self.on_air: Optional[str] = None  # type whose set is on the air
        self._rotation = 0
        self._switched = 0.0

    # -- state ------------------------------------------------------------------
    def active(self, beacon_type: str) -> Optional[Version]:
        return self.log.active(beacon_type)

    def highest_version(self, beacon_type: str) -> int:
        logged = [v.version for v in self.log.versions if v.beacon_type == beacon_type]
        heard = [b.param_version for b in self.beacons()
                 if b.beacon_type == beacon_type and b.param_version is not None]
        return max(logged + heard + [0])

    def behind(self, beacon_type: str) -> list[int]:
        """IDs of the active beacons of the type not on its active version."""
        active = self.active(beacon_type)
        if active is None:
            return []
        return sorted(b.beacon_id for b in self.beacons()
                      if b.beacon_type == beacon_type and not b.deactivated and b.param_version != active.version)

    def needed(self) -> list[str]:
        return [t for t in TYPES if self.behind(t)]

    # -- actions ----------------------------------------------------------------
    def send(self, sets: dict[str, dict[str, Any]]) -> dict[str, int]:
        """sets: type -> complete set (parameter key -> value; defaults may
        be included). A type whose set differs from its active one gets the
        next version; an unchanged one keeps its version. Starts sending.
        Returns type -> version."""
        if self.key is None:
            raise ValueError(self.key_error or "no fleet key: sending is not possible")
        prepared: dict[str, dict[str, int]] = {}
        for beacon_type, values in sets.items():
            if beacon_type not in TYPES:
                raise ValueError(f"unknown beacon type {beacon_type}")
            for key in values:
                p = BY_KEY.get(key)
                if p is not None and beacon_type not in p.types and not is_default(p, values[key]):
                    raise ValueError(f"{p.label} has no effect on {beacon_type} beacons")
            normalized = normalize(values)
            try:
                check_size(normalized)
            except ValueError as exc:
                raise ValueError(f"{beacon_type}: {exc}") from None
            prepared[beacon_type] = normalized
        versions: dict[str, int] = {}
        for beacon_type, values in prepared.items():
            active = self.active(beacon_type)
            if active is not None and active.values == values:
                versions[beacon_type] = active.version
                continue
            if active is None and not values:
                continue  # all defaults and never sent: nothing to send
            version = self.highest_version(beacon_type) + 1
            if version > MAX_VERSION:
                raise ValueError(f"{beacon_type}: all {MAX_VERSION} versions are used; "
                                 "a reflash or a new key starts again at 0")
            self.log.add(beacon_type, version, values)
            versions[beacon_type] = version
        self.sending = True
        self.log.sending([t for t in TYPES if self.active(t)])
        self.tick(force=True)
        return versions

    def stop(self) -> None:
        if self.sending:
            self.log.stopped()
        self.sending = False
        self.tick(force=True)

    def payload(self, beacon_type: str) -> bytes:
        active = self.active(beacon_type)
        assert active is not None and self.key is not None
        return encode(self.key, beacon_type, active.version, active.values)

    def tick(self, force: bool = False) -> None:
        """Called about once a second: picks the type whose set is on the
        air (rotating every ROTATE_S between the types that need theirs)."""
        needed = self.needed() if self.sending and self.key is not None else []
        now = self.clock()
        if not needed:
            choice = None
        elif self.on_air in needed and len(needed) == 1:
            choice = self.on_air
        elif force or self.on_air not in needed or now - self._switched >= ROTATE_S:
            self._rotation = (self._rotation + 1) % len(needed)
            choice = needed[self._rotation]
        else:
            choice = self.on_air
        if choice != self.on_air or force:
            self.publisher.show(self.payload(choice) if choice else None)
            self._switched = now
        self.on_air = choice

    def close(self) -> None:
        self.publisher.close()

    # -- page -------------------------------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        beacons = self.beacons()
        types = {}
        for t in TYPES:
            active = self.active(t)
            mine = [b for b in beacons if b.beacon_type == t and not b.deactivated]
            types[t] = {
                "active": None if active is None else {"version": active.version, "time": active.time,
                                                      "values": active.values},
                "beacons": len(mine),
                "current": sum(1 for b in mine if active is not None and b.param_version == active.version),
                "behind": self.behind(t),
                "on_air": self.on_air == t,
                "next": self.highest_version(t) + 1,  # version a changed set would get
            }
        return {
            "key": {"ok": self.key is not None, "fingerprint": fingerprint(self.key) if self.key else None,
                    "error": self.key_error},
            "sending": self.sending,
            "on_air": self.on_air,
            "publisher_error": getattr(self.publisher, "error", None),
            "share_across_devices": self.share_check(),
            "max_parameters": MAX_PARAMETERS,
            "types": types,
            "parameters": [{"key": p.key, "group": p.group, "label": p.label, "unit": p.unit,
                            "default": p.default, "default_text": p.default_text or str(p.default),
                            "min": p.minimum, "max": p.maximum, "boolean": p.boolean, "types": list(p.types)}
                           for p in PARAMETERS],
            "history": [{"time": v.time, "type": v.beacon_type, "version": v.version, "values": v.values,
                         "changed": changes(self.log.versions, v)}
                        for v in sorted(self.log.versions, key=lambda v: (v.time, v.version), reverse=True)],
        }


def changes(versions: list[Version], v: Version) -> dict[str, list[Optional[int]]]:
    """Parameters of v that differ from the previous version of its type:
    key -> [before, after] (None = firmware default)."""
    earlier = [x for x in versions if x.beacon_type == v.beacon_type and x.version < v.version]
    before = max(earlier, key=lambda x: x.version).values if earlier else {}
    keys = sorted(set(before) | set(v.values), key=lambda k: BY_KEY[k].code if k in BY_KEY else 999)
    return {k: [before.get(k), v.values.get(k)] for k in keys if before.get(k) != v.values.get(k)}
