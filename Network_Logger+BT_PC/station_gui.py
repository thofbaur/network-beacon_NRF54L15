#!/usr/bin/env python3
"""The laptop station with a GUI in the browser (Release 2.0: Q15).

`python station_gui.py` starts the station and opens one page on
http://127.0.0.1:8154. It does what dsa_station.py does (same readout, same
log, Last_Beacon_State.log), controlled from the page:

  - start; stop after the current readouts or stop now (safe at any time:
    every acknowledged batch is on the disk, the rest stays on the beacon)
  - minimum data level, beacon types DSA / DSL, parallel readouts
  - which beacons: every one, only listed IDs, or the one read out longest
    ago first (priority order, reading until stopped)

Settings apply from the next pick; a readout in progress finishes with the
settings it started with. The page polls the station once per second.

The scan runs for the whole session (passive: the beacon puts its name and
status into the advertisement itself), so the page shows every beacon in
range and why it is or is not read. After Start the station collects
advertisements for COLLECT_S before the first pick, so the priority order
sees every beacon in range. A beacon is never on two links at once and is
read again only from an advertisement received after its last readout
ended (as dsa_station.run_station).

Parameter sets (page Control, Q10 content, Q17 transport) go over command
connections of their own, never inside a readout: while a rollout runs,
every beacon in range whose advertised set version is not the active one
gets a short connection (dsa_command.send_set). Command connections take
free links first, readouts the rest; a beacon is never in a readout and a
command connection at the same time, and after either it waits for its next
advertisement. Rollouts run whether or not the readout is started.

The HTTP server is part of the standard library's asyncio (no extra
package) and listens on 127.0.0.1 only. Requests that change something must
be POSTs with the header X-DSA-Station (a web page from elsewhere cannot
send it without a CORS preflight, which is never answered), and the Host
header must be the local address (no DNS rebinding).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import webbrowser
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dsa_command as dc  # noqa: E402 - path set above
import dsa_station as ds  # noqa: E402

DEFAULT_PORT = 8154
COLLECT_S = 1.0  # advertisements collected after Start before the first pick
IN_RANGE_S = 30.0  # a beacon not heard for this long is no longer in range
TICK_S = 0.2
SCANNER_RETRY_S = 5.0
FINISHED_KEPT = 200
MODES = ("all", "ids", "oldest")
PAGE = Path(__file__).resolve().parent / "station_gui.html"


@dataclass(frozen=True)
class Settings:
    level: int = ds.DEFAULT_LEVEL
    names: tuple[str, ...] = ds.DEFAULT_NAMES
    mode: str = "all"  # all | ids | oldest
    ids: tuple[int, ...] = ()
    parallel: int = ds.DEFAULT_PARALLEL

    def text(self) -> str:
        """The settings as in the station's log lines (Q6)."""
        which = {"all": "all", "oldest": "oldest first"}.get(self.mode) or (
            "IDs " + (",".join(map(str, self.ids)) or "none"))
        return (f"level {self.level}, types {','.join(self.names) or 'none'}, beacons {which}, "
                f"parallel {self.parallel}")

    def changed(self, data: dict[str, Any]) -> "Settings":
        """A copy with the fields in `data`; ValueError for a bad value."""
        values = asdict(self)
        for key, value in data.items():
            if key not in values:
                raise ValueError(f"unknown setting {key!r}")
            values[key] = value
        level, parallel = values["level"], values["parallel"]
        if not isinstance(level, int) or not 0 <= level <= 15:
            raise ValueError("level must be 0-15")
        if not isinstance(parallel, int) or not 1 <= parallel <= ds.MAX_PARALLEL:
            raise ValueError(f"parallel must be 1-{ds.MAX_PARALLEL}")
        if values["mode"] not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}")
        names = tuple(values["names"])
        if not set(names) <= set(ds.DEFAULT_NAMES):
            raise ValueError(f"names must be from {', '.join(ds.DEFAULT_NAMES)}")
        ids = values["ids"]
        if not all(isinstance(i, int) and 0 <= i <= 255 for i in ids):
            raise ValueError("ids must be 0-255")
        return Settings(level, tuple(n for n in ds.DEFAULT_NAMES if n in names), values["mode"],
                        tuple(sorted(set(ids))), parallel)


@dataclass
class Seen:
    advert: ds.Advert
    at: float  # clock() of the latest advertisement


@dataclass
class Active:
    advert: ds.Advert
    started: float
    settings: Settings
    result: Optional[ds.ReadoutResult] = None
    task: Optional[asyncio.Task] = field(default=None, repr=False)


@dataclass
class CommandActive:
    """A command connection: one parameter set to one beacon (Q17)."""

    advert: ds.Advert
    version: dc.Version
    started: float
    task: Optional[asyncio.Task] = field(default=None, repr=False)


class StationController:
    """Settings, start / stop and the readouts (Q15). `run()` keeps the scan
    open and starts readouts while the station is running; the HTTP side
    calls start(), stop(), update() and snapshot()."""

    def __init__(self, output: ds.LogOutput, state: ds.BeaconStateStore, settings: Settings = Settings(),
                 scanner_factory: Optional[Callable] = None, link_factory: Callable = ds.BleakLink,
                 clock: Callable[[], float] = time.monotonic, collect_s: float = COLLECT_S,
                 in_range_s: float = IN_RANGE_S, tick_s: float = TICK_S, retry_s: float = ds.RETRY_DELAY_S,
                 wall: Callable[[], float] = time.time) -> None:
        self.output = output
        self.state = state
        self.settings = settings
        self.scanner_factory = scanner_factory
        self.link_factory = link_factory
        self.clock = clock
        self.wall = wall
        self.collect_s = collect_s
        self.in_range_s = in_range_s
        self.tick_s = tick_s
        self.retry_s = retry_s
        self.mode = "stopped"  # stopped | running | stopping
        self.seen: dict[int, Seen] = {}
        self.active: dict[int, Active] = {}
        self.ended_at: dict[int, float] = {}  # clock() when the last readout (or attempt) ended
        self.commanding: dict[int, CommandActive] = {}  # command connections (Q17)
        self.command_ended_at: dict[int, float] = {}
        self.retry_at: dict[int, float] = {}
        self.finished: deque[tuple[str, str]] = deque(maxlen=FINISHED_KEPT)
        # (clock, contacts, clean) of ended readouts: the rate and the readouts to check (Q2)
        self.done: list[tuple[float, int, bool]] = []
        self.scanner_error: Optional[str] = None
        self.started_at: Optional[float] = None
        self._closed = asyncio.Event()
        # Parameter sets (Q10, page Control); shares the scan and the beacon
        # states. Set by main(); None in tests of the readout alone.
        self.command: Optional[dc.CommandController] = None
        # Laptop clock check (S14); set by main() / run_gui(), None in tests.
        self.clock_check: Optional[ds.ClockCheck] = None
        # Heartbeat (S8); set by main(), None in tests of the readout alone.
        self.heartbeat: Optional[ds.Heartbeat] = None

    def log(self, text: str) -> None:
        """A `Station: ...` line in the log (Q6)."""
        ds.log_station(self.output, text)

    def heartbeat_state(self) -> str:
        """The state in the heartbeat line (S8): mode, links, beacons in
        range and a scanner error; written while stopped too."""
        text = (f"{self.mode}, links {self.links_busy()}/{self.settings.parallel}, "
                f"in range {len(self.in_range())}")
        return text + (f", scanner error: {self.scanner_error}" if self.scanner_error else "")

    def _ended(self, advert: ds.Advert, result: ds.ReadoutResult) -> None:
        """A readout that delivered: state file, summary with verdict (Q2),
        heartbeat counts (S8), rate."""
        boot = ds.previous_boot(self.state, advert.beacon_id)
        self.state.record_readout(advert, result)
        self._note(result.summary(boot))
        if self.heartbeat is not None:
            self.heartbeat.record(result)
        self.done.append((self.clock(), result.contacts, not result.problems(boot)))

    # ---- control --------------------------------------------------------
    def start(self) -> None:
        if self.mode == "stopped":
            self.started_at = self.clock()
        if self.mode != "running":
            self.log(f"start, {self.settings.text()}")
        self.mode = "running"

    def stop(self, now: bool = False) -> None:
        if self.mode == "running" or (now and self.mode == "stopping"):
            self.log(f"stop ({'now' if now else 'after the current readouts'})")
        if self.mode == "running":
            self.mode = "stopping"
        if now:
            for a in list(self.active.values()):
                if a.task is not None:
                    a.task.cancel()
        if not self.active:
            self.mode = "stopped"

    def update(self, data: dict[str, Any]) -> Settings:
        new = self.settings.changed(data)
        if new != self.settings:
            self.log(f"settings, {new.text()}")
        self.settings = new
        return self.settings

    async def close(self) -> None:
        self._closed.set()
        self.stop(now=True)
        for c in self.commanding.values():
            if c.task is not None:
                c.task.cancel()
        tasks = [a.task for a in self.active.values() if a.task is not None]
        tasks += [c.task for c in self.commanding.values() if c.task is not None]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if self.command is not None:
            self.command.close()
        self.state.flush()

    # ---- decisions ------------------------------------------------------
    def reason(self, s: Seen, now: Optional[float] = None) -> str:
        """Why a beacon in range is or is not read; 'to read' if it is next."""
        now = self.clock() if now is None else now
        a, cfg = s.advert, self.settings
        if a.beacon_id in self.active:
            return "reading"
        if a.beacon_id in self.commanding:
            return "receiving its parameter set"
        if s.at <= self.command_ended_at.get(a.beacon_id, float("-inf")):
            return "parameter set sent, waiting for its next advertisement"
        if a.name not in cfg.names:
            return f"type {a.name} not selected"
        if cfg.mode == "ids" and a.beacon_id not in cfg.ids:
            return "not in the ID list"
        if a.level < cfg.level:
            return f"level {a.level} below {cfg.level}"
        if s.at <= self.ended_at.get(a.beacon_id, float("-inf")):
            return "read out, waiting for its next advertisement"
        if self.retry_at.get(a.beacon_id, float("-inf")) > now:
            return "connection failed, retrying"
        return "to read"

    def in_range(self, now: Optional[float] = None) -> list[Seen]:
        now = self.clock() if now is None else now
        return [s for s in self.seen.values() if now - s.at <= self.in_range_s]

    def priority(self, s: Seen) -> tuple:
        a = s.advert
        if self.settings.mode == "oldest":
            return (self.state.last_readout(a.beacon_id), -a.level, -a.rssi)  # never read: '' first
        return (-a.level, -a.rssi)

    def candidates(self, now: Optional[float] = None) -> list[Seen]:
        now = self.clock() if now is None else now
        return sorted((s for s in self.in_range(now) if self.reason(s, now) == "to read"), key=self.priority)

    def dispatch(self) -> None:
        """Start readouts while running, links free and beacons to read."""
        if self.mode != "running":
            return
        now = self.clock()
        if self.started_at is not None and now - self.started_at < self.collect_s:
            return
        for s in self.candidates(now):
            if self.links_busy() >= self.settings.parallel:
                break
            self._start(s.advert, now)

    def links_busy(self) -> int:
        return len(self.active) + len(self.commanding)

    def command_candidates(self, now: Optional[float] = None) -> list[tuple[Seen, dc.Version]]:
        """Beacons in range that get their parameter set now (Q17),
        strongest first."""
        if self.command is None:
            return []
        now = self.clock() if now is None else now
        out = []
        for s in sorted(self.in_range(now), key=lambda s: -s.advert.rssi):
            a = s.advert
            if a.beacon_id in self.active or a.beacon_id in self.commanding:
                continue
            if s.at <= max(self.command_ended_at.get(a.beacon_id, float("-inf")),
                           self.ended_at.get(a.beacon_id, float("-inf"))):
                continue  # wait for its next advertisement
            row = self.state.rows.get(a.beacon_id, {})
            version = self.command.want(a.beacon_id, a.name, a.param_version, bool(row.get("deactivated")), now)
            if version is not None:
                out.append((s, version))
        return out

    def dispatch_commands(self) -> None:
        """Command connections take free links first (they are short)."""
        now = self.clock()
        for s, version in self.command_candidates(now):
            if self.links_busy() >= self.settings.parallel:
                break
            c = CommandActive(s.advert, version, now)
            self.commanding[s.advert.beacon_id] = c
            self.command.started(s.advert.beacon_id, version)
            c.task = asyncio.create_task(self._command(c))

    async def _command(self, c: CommandActive) -> None:
        advert = c.advert
        try:
            async with self.link_factory(advert.device) as link:
                result = await dc.send_set(link, self.command.key, c.version.beacon_type, c.version.version,
                                           c.version.values)
        except asyncio.CancelledError:
            self.command.finished(advert.beacon_id, c.version, error=RuntimeError("station closed"))
            raise
        except Exception as exc:  # noqa: BLE001 - bleak/OS errors, no answer: tried again later
            self._note(self.command.finished(advert.beacon_id, c.version, error=exc))
        else:
            self._note(self.command.finished(advert.beacon_id, c.version, result=result))
        finally:
            self.commanding.pop(advert.beacon_id, None)
            self.command_ended_at[advert.beacon_id] = self.clock()

    # ---- scan and readouts ----------------------------------------------
    def on_advert(self, device, adv) -> None:
        advert = ds.parse_advert(adv.local_name, adv.manufacturer_data, adv.rssi, device)
        if advert is None:
            return
        self.seen[advert.beacon_id] = Seen(advert, self.clock())
        self.state.record_advert(advert)

    def _start(self, advert: ds.Advert, now: float) -> None:
        a = Active(advert, now, self.settings)
        self.active[advert.beacon_id] = a
        a.task = asyncio.create_task(self._readout(a))

    def _note(self, text: str) -> None:
        self.finished.appendleft((time.strftime("%H:%M:%S", time.localtime(self.wall())), text))

    async def _readout(self, a: Active) -> None:
        advert = a.advert

        def progress(result: ds.ReadoutResult) -> None:
            a.result = result

        try:
            async with self.link_factory(advert.device) as link:
                result = await ds.read_beacon(link, advert, self.output, progress=progress)
        except asyncio.CancelledError:
            if a.result is not None:  # stopped now: what is acked is on the disk
                self._ended(advert, a.result)
            else:
                self._note(f"ID {advert.beacon_id}: stopped before the transfer started")
            raise
        except Exception as exc:  # noqa: BLE001 - bleak/OS errors; the beacon keeps its data
            self.state.record_failure(advert)
            if self.heartbeat is not None:
                self.heartbeat.failure()
            self.retry_at[advert.beacon_id] = self.clock() + self.retry_s
            self._note(f"ID {advert.beacon_id}: connection failed ({exc!r:.120}), retrying in {self.retry_s:g} s")
        else:
            self._ended(advert, result)
        finally:
            self.active.pop(advert.beacon_id, None)
            self.ended_at[advert.beacon_id] = self.clock()
            if self.mode == "stopping" and not self.active:
                self.mode = "stopped"

    async def run(self) -> None:
        """Until close(): the scan stays open, readouts start each tick."""
        factory = self.scanner_factory or _passive_scanner
        while not self._closed.is_set():
            try:
                async with factory(self.on_advert):
                    self.scanner_error = None
                    while not self._closed.is_set():
                        self.dispatch_commands()
                        self.dispatch()
                        try:
                            await asyncio.wait_for(self._closed.wait(), self.tick_s)
                        except asyncio.TimeoutError:
                            pass
            except Exception as exc:  # noqa: BLE001 - e.g. Bluetooth switched off; try again
                self.scanner_error = f"{exc!r:.200}"
                try:
                    await asyncio.wait_for(self._closed.wait(), SCANNER_RETRY_S)
                except asyncio.TimeoutError:
                    pass

    # ---- what the page shows --------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        now = self.clock()
        active = []
        for a in sorted(self.active.values(), key=lambda x: x.started):
            r = a.result
            elapsed = now - a.started
            contacts = r.contacts if r else 0
            active.append({"id": a.advert.beacon_id, "type": a.advert.name, "rssi": a.advert.rssi,
                           "elapsed_s": round(elapsed, 1), "contacts": contacts,
                           "reported": r.reported_contacts if r else None,
                           "rejected": r.rejected if r else 0,
                           "rate": round(contacts / elapsed) if elapsed > 0 else 0})
        seen = self.in_range(now)
        rows = [{"id": s.advert.beacon_id, "type": s.advert.name, "level": s.advert.level, "rssi": s.advert.rssi,
                 "last_readout": self.state.last_readout(s.advert.beacon_id), "reason": self.reason(s, now),
                 "heard_s": round(now - s.at, 1)}
                for s in sorted(seen, key=lambda s: s.advert.beacon_id)]
        order = {s.advert.beacon_id: i + 1 for i, s in enumerate(self.candidates(now))}
        for row in rows:
            row["order"] = order.get(row["id"])
        self.done = [d for d in self.done if now - d[0] <= 600]
        link_rate = sum(x["rate"] for x in active)
        commands = [{"id": c.advert.beacon_id, "type": c.advert.name, "version": c.version.version,
                     "elapsed_s": round(now - c.started, 1)}
                    for c in sorted(self.commanding.values(), key=lambda x: x.started)]
        return {
            "mode": self.mode,
            "settings": asdict(self.settings),
            "log_file": str(getattr(self.output, "path", "") or ""),
            "state_file": str(self.state.path),
            "state_error": self.state.error,
            "scanner_error": self.scanner_error,
            "clock": None if self.clock_check is None else {
                "laptop_ahead_s": self.clock_check.laptop_ahead_s, "server": self.clock_check.server,
                "warning": self.clock_check.warning},
            "collecting": self.mode == "running" and self.started_at is not None
            and now - self.started_at < self.collect_s,
            "active": active,
            "commands": commands,
            "in_range": rows,
            "finished": list(self.finished)[:50],
            "load": {"in_range": len(rows), "to_read": len(order), "links_busy": self.links_busy(),
                     "links": self.settings.parallel, "contacts_per_s_now": link_rate,
                     "contacts_last_10_min": sum(d[1] for d in self.done),
                     "to_check_last_10_min": sum(not d[2] for d in self.done)},
        }

    def beacon_views(self) -> list[dc.BeaconView]:
        """Every recorded beacon, for the Control part (Q10)."""
        views = []
        for beacon_id, row in self.state.rows.items():
            version = row.get("param_version", "")
            views.append(dc.BeaconView(beacon_id, row.get("type", ""), int(version) if version.isdigit() else None,
                                       bool(row.get("deactivated"))))
        return views

    def control(self) -> dict[str, Any]:
        """The Control page: the command state and every recorded beacon with
        the version it advertises and its RSSI now (empty if not in range)."""
        if self.command is None:
            raise HttpError(404, "no Control part in this station")
        now = self.clock()
        in_range = {s.advert.beacon_id: s for s in self.in_range(now)}
        data = self.command.snapshot()
        rows = []
        for beacon_id, row in sorted(self.state.rows.items()):
            s = in_range.get(beacon_id)
            version = row.get("param_version", "")
            rows.append({"id": beacon_id, "type": row.get("type", ""),
                         "version": int(version) if version.isdigit() else None,
                         "rssi": s.advert.rssi if s else None, "last_seen": row.get("last_seen", ""),
                         "deactivated": row.get("deactivated", ""),
                         "command": self.command.beacon_state(beacon_id)})
        data["beacons"] = rows
        return data

    def deactivate(self, data: dict[str, Any]) -> None:
        """Operator mark on the Beacon states page. The readout ignores it:
        a deactivated beacon that is heard is still read out."""
        beacon_id, on = data.get("id"), data.get("deactivated")
        if type(beacon_id) is not int or type(on) is not bool or set(data) != {"id", "deactivated"}:
            raise ValueError('body must be {"id": <int>, "deactivated": <bool>}')
        if self.state.set_deactivated(beacon_id, on):
            self.log(f"ID {beacon_id} {'deactivated' if on else 'activated'}")
            self._note(f"ID {beacon_id}: {'deactivated' if on else 'activated'} on the Beacon states page")

    def beacons(self) -> dict[str, Any]:
        return {"columns": list(ds.STATE_COLUMNS),
                "rows": [[row.get(c, "") for c in ds.STATE_COLUMNS] for _i, row in sorted(self.state.rows.items())]}


def _passive_scanner(callback):
    from bleak import BleakScanner

    return BleakScanner(callback, scanning_mode="passive")


# ---- HTTP -----------------------------------------------------------------

LOCAL_HOSTS = ("127.0.0.1", "localhost")
MAX_BODY = 64 * 1024


class HttpError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def _response(status: int, body: bytes, content_type: str) -> bytes:
    reason = {200: "OK", 400: "Bad Request", 403: "Forbidden", 404: "Not Found", 405: "Method Not Allowed",
              413: "Payload Too Large"}.get(status, "Error")
    head = (f"HTTP/1.1 {status} {reason}\r\nContent-Type: {content_type}\r\nContent-Length: {len(body)}\r\n"
            "Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nX-Frame-Options: DENY\r\n"
            "Connection: close\r\n\r\n")
    return head.encode("ascii") + body


def _json(status: int, data: Any) -> bytes:
    return _response(status, json.dumps(data).encode("utf-8"), "application/json; charset=utf-8")


def handle(controller: StationController, method: str, path: str, headers: dict[str, str], body: bytes) -> bytes:
    """One request; the routes of the page."""
    host = headers.get("host", "").rsplit(":", 1)[0].strip("[]")
    if host not in LOCAL_HOSTS:
        raise HttpError(403, "only local requests")
    path = path.split("?", 1)[0]
    if method == "GET":
        if path == "/":
            return _response(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        if path == "/api/status":
            return _json(200, controller.snapshot())
        if path == "/api/beacons":
            return _json(200, controller.beacons())
        if path == "/api/control":
            return _json(200, controller.control())
        raise HttpError(404, "not found")
    if method != "POST":
        raise HttpError(405, "GET or POST")
    if "x-dsa-station" not in headers:
        raise HttpError(403, "missing X-DSA-Station header")
    try:
        data = json.loads(body or b"{}")
    except ValueError:
        raise HttpError(400, "body is not JSON") from None
    if not isinstance(data, dict):
        raise HttpError(400, "body must be a JSON object")
    if path == "/api/start":
        controller.start()
    elif path == "/api/stop":
        controller.stop(now=bool(data.get("now", False)))
    elif path == "/api/settings":
        try:
            controller.update(data)
        except (ValueError, TypeError) as exc:
            raise HttpError(400, str(exc)) from None
    elif path == "/api/beacons/deactivate":
        try:
            controller.deactivate(data)
        except ValueError as exc:
            raise HttpError(400, str(exc)) from None
        except KeyError:
            raise HttpError(404, f"beacon {data['id']} was never recorded") from None
        return _json(200, controller.beacons())
    elif path in ("/api/control/send", "/api/control/stop"):
        command = controller.command
        if command is None:
            raise HttpError(404, "no Control part in this station")
        if path == "/api/control/stop":
            command.stop()
        else:
            sets = data.get("sets")
            if not isinstance(sets, dict) or not all(isinstance(v, dict) for v in sets.values()):
                raise HttpError(400, 'body must be {"sets": {"<type>": {"<parameter>": <value>, ...}}}')
            try:
                command.send(sets)
            except ValueError as exc:
                raise HttpError(400, str(exc)) from None
        return _json(200, controller.control())
    else:
        raise HttpError(404, "not found")
    return _json(200, controller.snapshot())


async def serve_connection(controller: StationController, reader: asyncio.StreamReader,
                           writer: asyncio.StreamWriter) -> None:
    try:
        request = await asyncio.wait_for(reader.readline(), 10)
        parts = request.decode("latin-1").split()
        if len(parts) != 3:
            return
        method, path, _version = parts
        headers: dict[str, str] = {}
        while True:
            line = await asyncio.wait_for(reader.readline(), 10)
            if line in (b"\r\n", b"\n", b""):
                break
            name, _, value = line.decode("latin-1").partition(":")
            headers[name.strip().lower()] = value.strip()
        length = int(headers.get("content-length", "0") or 0)
        try:
            if length > MAX_BODY:
                raise HttpError(413, "body too large")
            body = await asyncio.wait_for(reader.readexactly(length), 10) if length else b""
            reply = handle(controller, method, path, headers, body)
        except HttpError as exc:
            reply = _json(exc.status, {"error": str(exc)})
        writer.write(reply)
        await writer.drain()
    except (asyncio.TimeoutError, asyncio.IncompleteReadError, ConnectionError, ValueError):
        pass
    finally:
        writer.close()


async def start_server(controller: StationController, port: int) -> asyncio.base_events.Server:
    return await asyncio.start_server(lambda r, w: serve_connection(controller, r, w), "127.0.0.1", port)


async def run_gui(controller: StationController, port: int, open_browser: bool = True) -> None:
    server = await start_server(controller, port)
    url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/"
    print(f"Station GUI on {url} (Ctrl+C ends the station)")
    if open_browser:
        webbrowser.open(url)
    background = [asyncio.create_task(job.run()) for job in (controller.clock_check, controller.heartbeat) if job]
    try:
        async with server:
            await controller.run()
    finally:
        for task in background:
            task.cancel()
        await asyncio.gather(*background, return_exceptions=True)
        await controller.close()


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Laptop station with a GUI in the browser.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Default: {DEFAULT_PORT}")
    parser.add_argument("--output-dir", type=Path, default=Path.cwd(),
                        help="Folder for the log and Last_Beacon_State.log. Default: current folder")
    parser.add_argument("--level", type=int, default=ds.DEFAULT_LEVEL, choices=range(0, 16), metavar="0-15")
    parser.add_argument("--parallel", type=int, default=ds.DEFAULT_PARALLEL,
                        choices=range(1, ds.MAX_PARALLEL + 1), metavar=f"1-{ds.MAX_PARALLEL}")
    parser.add_argument("--no-browser", action="store_true", help="Do not open the page in the browser")
    parser.add_argument("--ntp-server", default=ds.NTP_SERVER,
                        help=f"Time server for the hourly clock check (S14). Default: {ds.NTP_SERVER}")
    parser.add_argument("--key-file", type=Path, default=dc.default_key_file(),
                        help="Fleet key for parameter sets, 32 hex digits (page Control). "
                             f"Default: {dc.default_key_file()}")
    return parser.parse_args(argv)


def make_command(output_dir: Path, key_file: Path,
                 beacons: Callable[[], list[dc.BeaconView]]) -> dc.CommandController:
    log = dc.CommandLog(output_dir)
    log.load()
    key, key_error = None, None
    try:
        key = dc.read_key(key_file)
    except FileNotFoundError:
        key_error = f"no fleet key at {key_file}: sending is not possible"
    except (OSError, ValueError) as exc:
        key_error = f"fleet key not readable: {exc}"
    return dc.CommandController(log, key, beacons, key_error=key_error)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    settings = Settings(level=args.level, parallel=args.parallel)
    holder: list[StationController] = []
    version = ds.station_version()
    # Q3: a new file every day; its header has the settings at that moment.
    output = ds.daily_log(args.output_dir, lambda: (holder[0].settings if holder else settings).text(), version)
    state = ds.BeaconStateStore(args.output_dir)
    state.load()
    controller = StationController(output, state, settings)
    holder.append(controller)
    output.open()
    print(f"Logging to {output.path} (a new file every day), beacon states in {state.path} "
          f"({len(state.rows)} known)")
    controller.log(f"open, version {version}, {controller.settings.text()} (stopped)")
    controller.clock_check = ds.ClockCheck(output, args.ntp_server)
    controller.heartbeat = ds.Heartbeat(output, controller.heartbeat_state)
    controller.command = make_command(args.output_dir, args.key_file, controller.beacon_views)
    key = controller.command.snapshot()["key"]
    print(f"Parameter sets: {controller.command.log.path}, fleet key "
          f"{key['fingerprint'] or 'missing'}{' (' + key['error'] + ')' if key['error'] else ''}")
    try:
        asyncio.run(run_gui(controller, args.port, not args.no_browser))
    except KeyboardInterrupt:
        print("\nStopped.")
    except OSError as exc:  # e.g. the port is in use
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        try:
            controller.log("end")
        except (OSError, RuntimeError):
            pass
        output.close()
        state.flush()
        if state.error:
            print(f"Error writing the beacon states: {state.error}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
