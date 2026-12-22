"""Parameter sets for the beacons, sent from the laptop (Release 2.0: Q10
content, Q17 transport).

A parameter set is the complete configuration of one beacon type: every
parameter not listed has its firmware default. Each set gets a version per
type (1-255); a beacon accepts only a higher version, checks every value,
resets to its defaults, applies the set and advertises the version it runs
(4th manufacturer byte).

Transport (shared/common_include.h, PARAM_SET_*, PARAM_RESULT_*): one short
command connection per beacon, never a readout in the same connection:
    station -> beacon  "pn"                      challenge request
    beacon -> station  09 'N' challenge(8)       valid once, this connection
    station -> beacon  "ps" set                  set = 02 | type | version |
                                                 count | triples | MAC(16)
    beacon -> station  09 'R' result version detail
MAC = the first 16 bytes of HMAC-SHA256(fleet key, "DSA-PS" + challenge +
the set from its format byte to the last triple). The station reads the
result: applied, already running, or rejected with the reason.

Nothing is sent by itself: only send() starts the rollout, and a restart of
the program does not resume it (the active sets and versions stay, from
Commands.log). The station (station_gui.py) opens the command connections:
the beacons in range whose advertised version is not the active one.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

FORMAT = 0x02
MAX_PARAMETERS = 32  # PARAM_SET_MAX_TRIPLES; the table has 15
MAC_LEN = 16
CHALLENGE_LEN = 8
MAC_LABEL = b"DSA-PS"
KEY_LEN = 16
MAX_VERSION = 255
COMMANDS_FILE = "Commands.log"
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
FLAG_PARAM = 0x09  # DSA_NUS_FLAG_PARAM
NUS_RX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"  # station -> beacon (write)
NUS_TX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"  # beacon -> station (notify)
CHALLENGE_COMMAND = b"pn"
SET_COMMAND = b"ps"
ANSWER_TIMEOUT_S = 5.0
RETRY_S = 30.0  # "busy", or a connection failed again: the beacon waits this long
# Windows often aborts a connection set up right after the previous one
# ("Der Vorgang wurde durch den Benutzer abgebrochen", bench 2026-11-30):
# the first failures are tried again soon (nothing reached the beacon).
QUICK_RETRY_S = 2.0
QUICK_RETRIES = 2

# PARAM_RESULT_* of the beacon.
APPLIED, ALREADY_RUNNING, LOWER_VERSION, MAC_WRONG, NO_CHALLENGE, OTHER_TYPE, MALFORMED, \
    UNKNOWN_PARAMETER, VALUE, BUSY, STORAGE = range(11)
RESULTS = {
    APPLIED: "applied",
    ALREADY_RUNNING: "already running",
    LOWER_VERSION: "rejected: the beacon runs a higher version",
    MAC_WRONG: "rejected: MAC (other fleet key?)",
    NO_CHALLENGE: "rejected: no challenge",
    OTHER_TYPE: "rejected: other beacon type",
    MALFORMED: "rejected: malformed",
    UNKNOWN_PARAMETER: "rejected: unknown parameter",
    VALUE: "rejected: value out of range",
    BUSY: "busy",
    STORAGE: "applied, but the version was not saved",
}
CONFIRMED = (APPLIED, ALREADY_RUNNING, STORAGE)  # the beacon runs the set
RETRIED = (BUSY, NO_CHALLENGE)  # tried again after RETRY_S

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
    Parameter("P_NETWORK_FLUSH_INTERVAL_S", 0x66, "Network", "Partial-block flush interval", "s", 43200, 1, 65535),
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
                         "into one set")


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


def encode(key: bytes, beacon_type: str, version: int, values: dict[str, int], challenge: bytes) -> bytes:
    """The set as written after "ps": format, type, version, count,
    triples, MAC over the beacon's challenge."""
    if not 1 <= version <= MAX_VERSION:
        raise ValueError(f"version {version} outside 1-{MAX_VERSION}")
    if len(challenge) != CHALLENGE_LEN:
        raise ValueError(f"challenge must be {CHALLENGE_LEN} bytes")
    check_size(values)
    body = bytearray([FORMAT, ord(TYPE_LETTER[beacon_type]), version, len(values)])
    for key_name, value in sorted(values.items(), key=lambda kv: BY_KEY[kv[0]].code):
        body += bytes([BY_KEY[key_name].code]) + value.to_bytes(2, "big")
    mac = hmac.new(key, MAC_LABEL + bytes(challenge) + bytes(body), hashlib.sha256).digest()[:MAC_LEN]
    return bytes(body) + mac


@dataclass(frozen=True)
class SetResult:
    """The beacon's answer to a set."""

    code: int
    running: int  # version the beacon runs now
    detail: int = 0  # the parameter of a value / unknown / duplicate error

    @property
    def text(self) -> str:
        text = RESULTS.get(self.code, f"result {self.code}")
        if self.detail:
            p = BY_CODE.get(self.detail)
            text += f" ({p.label if p else f'parameter 0x{self.detail:02x}'})"
        return text

    @property
    def confirmed(self) -> bool:
        return self.code in CONFIRMED


async def _answer(queue: "asyncio.Queue[bytes]", link: Any, timeout: float) -> tuple[str, bytes]:
    """The next answer of the beacon: ('N', challenge) or ('R', result)."""
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while True:
        left = end - loop.time()
        if left <= 0:
            raise TimeoutError("no answer from the beacon")
        try:
            data = await asyncio.wait_for(queue.get(), min(left, 0.2))
        except asyncio.TimeoutError:
            if link.disconnected.is_set():
                raise ConnectionError("the beacon ended the link") from None
            continue
        if len(data) >= 2 and data[0] == FLAG_PARAM and chr(data[1]) in "NR":
            return chr(data[1]), data[2:]


def _result(payload: bytes) -> SetResult:
    if len(payload) < 3:
        raise ValueError(f"short result {payload.hex()}")
    return SetResult(payload[0], payload[1], payload[2])


async def send_set(link: Any, key: bytes, beacon_type: str, version: int, values: dict[str, int],
                   timeout: float = ANSWER_TIMEOUT_S) -> SetResult:
    """One command connection (connected link, see dsa_station.Link):
    subscribe, challenge, set, result. Raises TimeoutError / ConnectionError
    when the beacon does not answer; the link is disconnected in any case."""
    queue: asyncio.Queue[bytes] = asyncio.Queue()
    try:
        await link.start_notify(NUS_TX, lambda _char, data: queue.put_nowait(bytes(data)))
        await link.write_gatt_char(NUS_RX, CHALLENGE_COMMAND, response=True)
        kind, payload = await _answer(queue, link, timeout)
        if kind == "R":  # e.g. busy
            return _result(payload)
        if len(payload) < CHALLENGE_LEN:
            raise ValueError(f"short challenge {payload.hex()}")
        challenge = payload[:CHALLENGE_LEN]
        await link.write_gatt_char(NUS_RX, SET_COMMAND + encode(key, beacon_type, version, values, challenge),
                                   response=True)
        while True:
            kind, payload = await _answer(queue, link, timeout)
            if kind == "R":
                return _result(payload)
    finally:
        if not link.disconnected.is_set():
            try:
                await link.disconnect()
            except Exception:  # noqa: BLE001 - the beacon may have ended the link meanwhile
                pass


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
    """Commands.log next to the readout log: one line per version, per
    start or stop of sending and per command connection, `;`-separated,
    appended and synced:
        <time>;set;<type>;<version>;<P_X=v,...|->
        <time>;send;<types>
        <time>;stop
        <time>;result;<id>;<type>;<version>;<code|->;<text>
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
            elif len(cells) >= 2 and cells[1] in ("send", "stop", "result"):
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

    def result(self, beacon_id: int, beacon_type: str, version: int, code: Optional[int], text: str) -> None:
        text = text.replace(";", ",").replace("\n", " ")
        self._append(f"{self.now()};result;{beacon_id};{beacon_type};{version};"
                     f"{'-' if code is None else code};{text}")

    def active(self, beacon_type: str) -> Optional[Version]:
        mine = [v for v in self.versions if v.beacon_type == beacon_type]
        return max(mine, key=lambda v: v.version) if mine else None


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


@dataclass
class BeaconCommand:
    """The rollout state of one beacon."""

    state: str  # sending | confirmed | rejected | failed
    version: int  # version sent
    text: str = ""
    at: float = 0.0  # clock() of the last result
    retry_at: float = 0.0
    failures: int = 0  # connections in a row without an answer


class CommandController:
    """The Control page: active sets, Send / Stop, and per beacon the
    rollout (which beacon needs its set, the answer of each command
    connection). The station opens the connections (station_gui.py):
    want() says which version a beacon in range gets now."""

    def __init__(self, log: CommandLog, key: Optional[bytes], beacons: Callable[[], list[BeaconView]],
                 clock: Callable[[], float] = time.monotonic, key_error: Optional[str] = None,
                 retry_s: float = RETRY_S) -> None:
        self.log = log
        self.key = key
        self.key_error = key_error
        self.beacons = beacons
        self.clock = clock
        self.retry_s = retry_s
        self.sending = False
        self.per_beacon: dict[int, BeaconCommand] = {}

    # -- state ------------------------------------------------------------------
    def active(self, beacon_type: str) -> Optional[Version]:
        return self.log.active(beacon_type)

    def highest_version(self, beacon_type: str) -> int:
        logged = [v.version for v in self.log.versions if v.beacon_type == beacon_type]
        heard = [b.param_version for b in self.beacons()
                 if b.beacon_type == beacon_type and b.param_version is not None]
        return max(logged + heard + [0])

    def _runs(self, b: BeaconView, version: int) -> bool:
        if b.param_version == version:
            return True
        c = self.per_beacon.get(b.beacon_id)
        return c is not None and c.state == "confirmed" and c.version == version

    def behind(self, beacon_type: str) -> list[int]:
        """IDs of the active beacons of the type not on its active version."""
        active = self.active(beacon_type)
        if active is None:
            return []
        return sorted(b.beacon_id for b in self.beacons()
                      if b.beacon_type == beacon_type and not b.deactivated and not self._runs(b, active.version))

    def needed(self) -> list[str]:
        return [t for t in TYPES if self.behind(t)]

    def want(self, beacon_id: int, beacon_type: str, param_version: Optional[int], deactivated: bool,
             now: Optional[float] = None) -> Optional[Version]:
        """The set a beacon in range gets now, or None: not sending, no
        key, no active set of its type, it runs it, deactivated, rejected
        for this version, or waiting for a retry."""
        if not self.sending or self.key is None or deactivated or beacon_type not in TYPES:
            return None
        active = self.active(beacon_type)
        if active is None or param_version == active.version:
            return None
        now = self.clock() if now is None else now
        c = self.per_beacon.get(beacon_id)
        if c is not None and c.version == active.version:
            if c.state in ("confirmed", "rejected", "sending"):
                return None
            if c.retry_at > now:
                return None
        return active

    # -- actions ----------------------------------------------------------------
    def send(self, sets: dict[str, dict[str, Any]]) -> dict[str, int]:
        """sets: type -> complete set (parameter key -> value; defaults may
        be included). A type whose set differs from its active one gets the
        next version; an unchanged one keeps its version. Starts the
        rollout. Returns type -> version."""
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
        return versions

    def stop(self) -> None:
        """Pauses the rollout; connections already open finish."""
        if self.sending:
            self.log.stopped()
        self.sending = False

    def started(self, beacon_id: int, version: Version) -> None:
        """The station opened a command connection."""
        self.per_beacon[beacon_id] = BeaconCommand("sending", version.version, "connecting", self.clock())

    def finished(self, beacon_id: int, version: Version, result: Optional[SetResult] = None,
                 error: Optional[BaseException] = None) -> str:
        """The answer of a command connection, or why there was none.
        Returns the line for the station's activity list."""
        now = self.clock()
        before = self.per_beacon.get(beacon_id)
        failures = before.failures if before is not None and before.version == version.version else 0
        retry_s = self.retry_s
        if result is not None:
            if result.confirmed:
                state = "confirmed"
            elif result.code in RETRIED:
                state = "failed"
            else:
                state = "rejected"
            text = result.text
            self.log.result(beacon_id, version.beacon_type, version.version, result.code, text)
        else:
            state, text = "failed", f"no answer ({error!r:.100})"
            self.log.result(beacon_id, version.beacon_type, version.version, None, text)
            failures += 1
            if failures <= QUICK_RETRIES:
                retry_s = min(QUICK_RETRY_S, self.retry_s)
        self.per_beacon[beacon_id] = BeaconCommand(state, version.version, text, now,
                                                   now + retry_s if state == "failed" else 0.0, failures)
        line = f"ID {beacon_id}: set {version.beacon_type} v{version.version} {text}"
        if state == "failed":
            line += f", again in {retry_s:g} s"
        return line

    def close(self) -> None:
        pass

    # -- page -------------------------------------------------------------------
    def beacon_state(self, beacon_id: int) -> Optional[dict[str, Any]]:
        c = self.per_beacon.get(beacon_id)
        if c is None:
            return None
        return {"state": c.state, "version": c.version, "text": c.text}

    def snapshot(self) -> dict[str, Any]:
        beacons = self.beacons()
        types = {}
        for t in TYPES:
            active = self.active(t)
            mine = [b for b in beacons if b.beacon_type == t and not b.deactivated]
            rejected = sorted(b.beacon_id for b in mine if active is not None
                              and (c := self.per_beacon.get(b.beacon_id)) is not None
                              and c.state == "rejected" and c.version == active.version)
            types[t] = {
                "active": None if active is None else {"version": active.version, "time": active.time,
                                                      "values": active.values},
                "beacons": len(mine),
                "current": sum(1 for b in mine if active is not None and self._runs(b, active.version)),
                "behind": self.behind(t),
                "rejected": rejected,
                "next": self.highest_version(t) + 1,  # version a changed set would get
            }
        return {
            "key": {"ok": self.key is not None, "fingerprint": fingerprint(self.key) if self.key else None,
                    "error": self.key_error},
            "sending": self.sending,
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
