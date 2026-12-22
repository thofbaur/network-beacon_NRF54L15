"""B7 - laptop station, Control part (Release 2.0: Q10 content, Q17
transport): dsa_command.py (parameter sets, versions per type, Commands.log,
the command connection "pn" / "ps" and the rollout state per beacon) and
station_gui.py (command connections next to readouts, never both on one
beacon; the Control routes). A fake beacon answers like
Network_Beacon_nrf54/src/param_set.c; no Bluetooth adapter needed.
See 1_Specification/B_logger.md.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import time
from types import SimpleNamespace

import pytest

import frames
from repo import STATION_DIR, dsa_station, load_module

KEY = bytes(range(16))
OTHER_KEY = bytes([0xAA] * 16)


@pytest.fixture(scope="module")
def dc():
    return load_module(STATION_DIR / "dsa_command.py", "dsa_command")


@pytest.fixture(scope="module")
def st():
    return dsa_station()


@pytest.fixture(scope="module")
def gui(st):
    return load_module(STATION_DIR / "station_gui.py", "station_gui")


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class Fleet:
    """The recorded beacons as the controller sees them."""

    def __init__(self, dc):
        self.dc = dc
        self.rows = {}

    def add(self, beacon_id, beacon_type="DSA", version=None, deactivated=False):
        self.rows[beacon_id] = self.dc.BeaconView(beacon_id, beacon_type, version, deactivated)

    def __call__(self):
        return list(self.rows.values())


def make(dc, tmp_path, key=KEY, clock=None, retry_s=30.0):
    fleet = Fleet(dc)
    log = dc.CommandLog(tmp_path)
    log.load()
    ctl = dc.CommandController(log, key, fleet, clock=clock or Clock(),
                               key_error=None if key else "no fleet key", retry_s=retry_s)
    return ctl, fleet


# --- the beacon's side (param_set.c, nus.c) -----------------------------------

class FakeBeacon:
    """Answers "pn" and "ps" as the beacon does; "st" starts a readout
    (script of frames). Records what each connection carried."""

    def __init__(self, beacon_type="A", version=0, key=KEY, silent=False, busy=False):
        self.type, self.version, self.key = beacon_type, version, key
        self.silent, self.busy = silent, busy
        self.challenge = None
        self.applied = []  # (version, triples)
        self.connections = []  # list of command lists, one per connection
        self.seq = 0

    def answer(self, data: bytes) -> list[bytes]:
        cmds = self.connections[-1]
        if data == b"pn":
            cmds.append("pn")
            if self.silent:
                return []
            if self.busy or "st" in cmds:
                return [bytes([0x09, ord("R"), 9, self.version, 0])]
            self.seq += 1
            self.challenge = bytes((self.seq * 16 + i) & 0xFF for i in range(8))
            return [bytes([0x09, ord("N")]) + self.challenge]
        if data[:2] == b"ps":
            cmds.append("ps")
            return [bytes([0x09, ord("R"), *self.check(data[2:])])]
        return []

    def check(self, s: bytes) -> tuple[int, int, int]:
        challenge, self.challenge = self.challenge, None
        if challenge is None:
            return 4, self.version, 0
        if len(s) < 20 or s[0] != 0x02 or len(s) != 4 + 3 * s[3] + 16 or s[2] == 0:
            return 6, self.version, 0
        body, mac = s[:-16], s[-16:]
        if hmac.new(self.key, b"DSA-PS" + challenge + body, hashlib.sha256).digest()[:16] != mac:
            return 3, self.version, 0
        if chr(s[1]) != self.type:
            return 5, self.version, 0
        if s[2] == self.version:
            return 1, self.version, 0
        if s[2] < self.version:
            return 2, self.version, 0
        self.version = s[2]
        self.applied.append((s[2], body[4:]))
        return 0, self.version, 0


class BeaconLink:
    """A connected link to a FakeBeacon (the dsa_station.Link interface)."""

    def __init__(self, beacon: FakeBeacon, readout=None, lab=None, beacon_id=None):
        self.beacon, self.readout = beacon, list(readout or [])
        self.lab, self.beacon_id = lab, beacon_id
        self.disconnected = asyncio.Event()
        self.callback = None

    async def __aenter__(self):
        self.beacon.connections.append([])
        if self.lab is not None:
            if self.beacon_id in self.lab.open:
                raise AssertionError(f"beacon {self.beacon_id} in two connections")
            self.lab.open.append(self.beacon_id)
            self.lab.max_open = max(self.lab.max_open, len(self.lab.open))
        return self

    async def __aexit__(self, *exc):
        if self.lab is not None:
            self.lab.open.remove(self.beacon_id)

    async def start_notify(self, uuid, callback):
        self.callback = callback

    def _notify(self, note):
        asyncio.get_running_loop().call_soon(self.callback, None, bytearray(note))

    async def write_gatt_char(self, uuid, data, response):
        data = bytes(data)
        await asyncio.sleep(0.002)
        if data == b"st":
            self.beacon.connections[-1].append("st")
        if data == b"st" or data[:1] == b"\xac":
            while self.readout:  # a readout script, as in test_b7_station_gui
                note = self.readout.pop(0)
                self._notify(note)
                if note[0] in (frames.FLAG_DATA, frames.FLAG_SELF_REPORT, frames.FLAG_ECO_LOG,
                               frames.FLAG_CONTROL):
                    break
            return
        for note in self.beacon.answer(data):
            self._notify(note)

    async def disconnect(self):
        self.disconnected.set()


def connect(beacon, **kw):
    """send_set() wants a connected link."""

    async def opened():
        link = BeaconLink(beacon, **kw)
        await link.__aenter__()
        return link

    return opened()


def send(dc, beacon, values, version=1, key=KEY, beacon_type="DSA", timeout=1.0):
    async def go():
        link = await connect(beacon)
        result = await dc.send_set(link, key, beacon_type, version, values, timeout=timeout)
        return result, link

    return asyncio.run(go())


# --- sets -----------------------------------------------------------------------

def test_b7_command_normalize_drops_defaults_and_checks_values(dc):
    assert dc.normalize({"P_RSSI_NETWORK": 80, "P_RSSI_LOCATION": 90}) == {"P_RSSI_LOCATION": 90}
    assert dc.normalize({"P_ADV_INTERVAL_MS": 90}) == {"P_ADV_INTERVAL_MS": 90}, "default is 90-120: a change"
    for bad in ({"P_RSSI_NETWORK": 256}, {"P_MAIN_LED_ACTIVE": 2}, {"P_ADV_INTERVAL_MS": 19},
                {"P_SCAN_WINDOW_MS": 8000}, {"P_NOPE": 1}, {"P_RSSI_NETWORK": "70"},
                {"P_MOTION_INACTIVITY_TIMEOUT_S": 0}):
        with pytest.raises(ValueError):
            dc.normalize(bad)


def test_b7_command_encode_matches_the_beacon_vector(dc):
    """The set of C12 / D4: challenge 10..17, DSA version 5, RSSI 70."""
    s = dc.encode(KEY, "DSA", 5, {"P_RSSI_NETWORK": 70}, bytes(range(0x10, 0x18)))
    assert s.hex() == "0241050164004627b2a1085e6d3a9b23d6283ccc1e0f71"
    with pytest.raises(ValueError):
        dc.encode(KEY, "DSA", 0, {}, bytes(8))
    with pytest.raises(ValueError):
        dc.encode(KEY, "DSA", 1, {}, bytes(7))


def test_b7_command_first_send_gives_version_1_per_changed_type(dc, tmp_path):
    ctl, fleet = make(dc, tmp_path)
    fleet.add(1, "DSA")
    fleet.add(2, "DSL")
    assert ctl.send({"DSA": {"P_RSSI_NETWORK": 70}, "DSL": {}}) == {"DSA": 1}
    assert ctl.active("DSA").values == {"P_RSSI_NETWORK": 70}
    assert ctl.active("DSL") is None, "all defaults, never sent: nothing to send for DSL"
    assert ctl.sending


def test_b7_command_unchanged_set_keeps_its_version(dc, tmp_path):
    ctl, fleet = make(dc, tmp_path)
    fleet.add(1, "DSA")
    ctl.send({"DSA": {"P_RSSI_NETWORK": 70}})
    ctl.stop()
    assert not ctl.sending
    assert ctl.send({"DSA": {"P_RSSI_NETWORK": 70, "P_RSSI_LOCATION": 100}}) == {"DSA": 1}, "defaults included"
    assert len(ctl.log.versions) == 1
    assert ctl.send({"DSA": {"P_RSSI_NETWORK": 71}}) == {"DSA": 2}


def test_b7_command_version_counts_past_versions_advertised_by_beacons(dc, tmp_path):
    """Another laptop (or a lost Commands.log) used higher versions: the next
    one is above every version a beacon of the type advertises."""
    ctl, fleet = make(dc, tmp_path)
    fleet.add(1, "DSA", version=7)
    fleet.add(2, "DSL", version=40)
    assert ctl.send({"DSA": {"P_RSSI_NETWORK": 70}}) == {"DSA": 8}


def test_b7_command_every_parameter_fits_into_one_set(dc, tmp_path):
    """No advertisement limit any more: all 16 parameters in one set; the
    beacon's limit is 32 (PARAM_SET_MAX_TRIPLES)."""
    ctl, _ = make(dc, tmp_path)
    every = {"P_MAIN_LED_ACTIVE": 1, "P_MAIN_LED_INTERVAL_S": 30, "P_MAIN_FIREWORK_ACTIVE": 1,
             "P_RSSI_NETWORK": 75, "P_RSSI_LOCATION": 90, "P_TRACKING_ACTIVE": 0,
             "P_NETWORK_FLUSH_INTERVAL_S": 3600, "P_ADV_INTERVAL_MS": 200,
             "P_ADV_INTERVAL_ECO_MS": 500, "P_SCAN_INTERVAL_MS": 5000, "P_SCAN_WINDOW_MS": 100,
             "P_ECO_SCAN_WINDOW_MS": 80, "P_ECO_SCAN_PERIOD_S": 120, "P_SET_RAD_ACTIVE": 0,
             "P_MOTION_ACTIVE": 1, "P_MOTION_INACTIVITY_TIMEOUT_S": 900}
    assert set(every) == {p.key for p in dc.PARAMETERS}
    assert len(dc.normalize(every)) == len(dc.PARAMETERS)
    assert ctl.send({"DSA": every}) == {"DSA": 1}
    assert len(dc.encode(KEY, "DSA", 1, ctl.active("DSA").values, bytes(8))) == 4 + 3 * 16 + 16
    assert dc.MAX_PARAMETERS == 32
    with pytest.raises(ValueError, match="33 parameters differ"):
        dc.check_size({f"P_{i}": 1 for i in range(33)})


def test_b7_command_parameter_without_effect_on_the_type_is_refused(dc, tmp_path):
    ctl, _ = make(dc, tmp_path)
    with pytest.raises(ValueError, match="no effect on DSL"):
        ctl.send({"DSL": {"P_MOTION_ACTIVE": 1}})
    assert ctl.send({"DSL": {"P_MOTION_ACTIVE": 0, "P_RSSI_NETWORK": 75}}) == {"DSL": 1}, "default is fine"


def test_b7_command_version_255_is_the_last(dc, tmp_path):
    ctl, fleet = make(dc, tmp_path)
    fleet.add(1, "DSA", version=255)
    with pytest.raises(ValueError, match="255 versions"):
        ctl.send({"DSA": {"P_RSSI_NETWORK": 70}})


def test_b7_command_without_key_sends_nothing(dc, tmp_path):
    ctl, _ = make(dc, tmp_path, key=None)
    with pytest.raises(ValueError, match="no fleet key"):
        ctl.send({"DSA": {"P_RSSI_NETWORK": 70}})
    assert ctl.snapshot()["key"] == {"ok": False, "fingerprint": None, "error": "no fleet key"}
    assert ctl.want(1, "DSA", 0, False) is None


# --- the command connection ------------------------------------------------------

def test_b7_command_connection_applies_the_set(dc):
    beacon = FakeBeacon()
    result, link = send(dc, beacon, {"P_RSSI_NETWORK": 70}, version=3)
    assert result == dc.SetResult(dc.APPLIED, 3, 0) and result.confirmed and result.text == "applied"
    assert beacon.applied == [(3, bytes([0x64, 0, 70]))]
    assert beacon.connections == [["pn", "ps"]], "challenge, set; no readout in this connection"
    assert link.disconnected.is_set(), "the station ends the link after the result"


def test_b7_command_connection_answers(dc):
    assert send(dc, FakeBeacon(version=3), {}, version=3)[0].code == dc.ALREADY_RUNNING
    assert send(dc, FakeBeacon(version=9), {}, version=3)[0].code == dc.LOWER_VERSION
    assert send(dc, FakeBeacon(key=OTHER_KEY), {}, version=1)[0].code == dc.MAC_WRONG
    assert send(dc, FakeBeacon(beacon_type="L"), {}, version=1)[0].code == dc.OTHER_TYPE
    busy = send(dc, FakeBeacon(busy=True), {}, version=1)[0]
    assert busy.code == dc.BUSY and not busy.confirmed, "busy answers the challenge request"
    assert dc.SetResult(dc.VALUE, 0, 0xA1).text == "rejected: value out of range (Inactivity detection)"
    assert dc.SetResult(dc.STORAGE, 4).confirmed


def test_b7_command_connection_without_answer_raises(dc):
    with pytest.raises(TimeoutError):
        send(dc, FakeBeacon(silent=True), {}, timeout=0.3)

    async def dropped():
        beacon = FakeBeacon(silent=True)
        link = await connect(beacon)
        asyncio.get_running_loop().call_later(0.05, link.disconnected.set)
        await dc.send_set(link, KEY, "DSA", 1, {}, timeout=2.0)

    with pytest.raises(ConnectionError):
        asyncio.run(dropped())


def test_b7_command_connection_ignores_other_notifications(dc):
    class Noisy(FakeBeacon):
        def answer(self, data):
            return [b"\x04finished", b"\x09X"] + super().answer(data)

    assert send(dc, Noisy(), {"P_RSSI_NETWORK": 70})[0].code == dc.APPLIED


# --- rollout state per beacon ---------------------------------------------------------

def test_b7_command_want_follows_the_rollout(dc, tmp_path):
    clock = Clock()
    ctl, fleet = make(dc, tmp_path, clock=clock, retry_s=30)
    assert ctl.want(1, "DSA", 0, False) is None, "not sending"
    ctl.send({"DSA": {"P_RSSI_NETWORK": 70}})
    v1 = ctl.want(1, "DSA", 0, False)
    assert v1.version == 1
    assert ctl.want(1, "DSA", 1, False) is None, "runs it"
    assert ctl.want(1, "DSA", 0, True) is None, "deactivated"
    assert ctl.want(1, "DST", 0, False) is None, "no set for the type"
    ctl.started(1, v1)
    assert ctl.want(1, "DSA", 0, False) is None, "connection open"
    line = ctl.finished(1, v1, error=TimeoutError("no answer"))
    assert line.startswith("ID 1: set DSA v1 no answer") and line.endswith("again in 2 s")
    assert ctl.want(1, "DSA", 0, False) is None
    clock.t += dc.QUICK_RETRY_S
    assert ctl.want(1, "DSA", 0, False) is v1, "a setup Windows aborted: tried again soon"
    assert ctl.finished(1, v1, error=OSError("aborted")).endswith("again in 2 s")
    assert ctl.finished(1, v1, error=OSError("aborted")).endswith("again in 30 s"), "then RETRY_S"
    clock.t += 30
    assert ctl.want(1, "DSA", 0, False) is v1, "tried again after RETRY_S"
    ctl.finished(1, v1, result=dc.SetResult(dc.BUSY, 0))
    assert ctl.want(1, "DSA", 0, False) is None and ctl.per_beacon[1].state == "failed"
    clock.t += 30
    ctl.finished(1, v1, result=dc.SetResult(dc.MAC_WRONG, 0))
    clock.t += 3600
    assert ctl.want(1, "DSA", 0, False) is None, "rejected: not again for this version"
    ctl.send({"DSA": {"P_RSSI_NETWORK": 71}})
    assert ctl.want(1, "DSA", 0, False).version == 2, "a new version is tried"
    ctl.stop()
    assert ctl.want(1, "DSA", 0, False) is None


def test_b7_command_confirmed_beacon_counts_before_its_next_advertisement(dc, tmp_path):
    ctl, fleet = make(dc, tmp_path)
    fleet.add(1, "DSA", version=0)
    fleet.add(2, "DSA", version=0)
    fleet.add(3, "DSA", version=0, deactivated=True)
    ctl.send({"DSA": {"P_RSSI_NETWORK": 70}})
    v1 = ctl.active("DSA")
    assert ctl.behind("DSA") == [1, 2]
    ctl.finished(1, v1, result=dc.SetResult(dc.APPLIED, 1))
    ctl.finished(2, v1, result=dc.SetResult(dc.VALUE, 0, 0x64))
    assert ctl.behind("DSA") == [2] and ctl.want(1, "DSA", 0, False) is None
    snap = ctl.snapshot()["types"]["DSA"]
    assert (snap["beacons"], snap["current"], snap["rejected"]) == (2, 1, [2])
    assert ctl.beacon_state(2) == {"state": "rejected", "version": 1,
                                   "text": "rejected: value out of range (RSSI threshold)"}


# --- Commands.log ------------------------------------------------------------------

def test_b7_command_log_keeps_history_results_and_active_sets_but_not_sending(dc, tmp_path):
    ctl, fleet = make(dc, tmp_path)
    fleet.add(1, "DSA")
    ctl.send({"DSA": {"P_RSSI_NETWORK": 70}, "DSL": {"P_RSSI_LOCATION": 90}})
    ctl.finished(1, ctl.active("DSA"), result=dc.SetResult(dc.APPLIED, 1))
    ctl.finished(2, ctl.active("DSL"), error=OSError("link; lost"))
    ctl.send({"DSA": {"P_RSSI_NETWORK": 70, "P_SET_RAD_ACTIVE": 0}})
    ctl.stop()
    lines = (tmp_path / "Commands.log").read_text(encoding="utf-8").splitlines()
    assert lines[0].endswith(";set;DSA;1;P_RSSI_NETWORK=70")
    assert lines[1].endswith(";set;DSL;1;P_RSSI_LOCATION=90")
    assert lines[2].endswith(";send;DSA,DSL")
    assert lines[3].endswith(";result;1;DSA;1;0;applied")
    assert ";result;2;DSL;1;-;no answer (OSError('link, lost'))" in lines[4]
    assert lines[5].endswith(";set;DSA;2;P_RSSI_NETWORK=70,P_SET_RAD_ACTIVE=0")
    assert lines[-1].endswith(";stop")
    again, _ = make(dc, tmp_path)
    assert again.active("DSA").version == 2 and again.active("DSL").version == 1
    assert again.log.skipped == 0, "result lines are known"
    assert not again.sending, "a restart does not resume sending"
    history = again.snapshot()["history"]
    dsa2 = next(h for h in history if h["type"] == "DSA" and h["version"] == 2)
    assert dsa2["changed"] == {"P_SET_RAD_ACTIVE": [None, 0]}


# --- station_gui: command connections next to readouts -------------------------------

def mfg(beacon_id, network=0x05, version=0):
    return {beacon_id: bytes([network, version])}


def adv(beacon_id, name="DSA", network=0x05, version=0, rssi=-60):
    return SimpleNamespace(local_name=name, manufacturer_data=mfg(beacon_id, network, version), rssi=rssi)


class Output:
    path = "dsa_test.log"

    def __init__(self):
        self.lines = []

    def write_message(self, message):
        self.lines += [(message.beacon_id, line) for line in message.output_lines]

    def sync(self):
        pass


class Scanner:
    def __init__(self, lab, callback):
        self.lab = lab
        lab.callback = callback

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.lab.callback = None


class Lab:
    def __init__(self, st, gui, tmp_path, beacons, fail_connect=(), **settings):
        self.output = Output()
        self.state = st.BeaconStateStore(tmp_path)
        self.beacons = beacons  # id -> FakeBeacon
        self.open, self.max_open = [], 0
        self.callback = None
        self.fail_connect = set(fail_connect)
        self.ctl = gui.StationController(self.output, self.state, gui.Settings().changed(settings),
                                         scanner_factory=lambda cb: Scanner(self, cb), link_factory=self.link,
                                         collect_s=0.02, tick_s=0.005, retry_s=0.05)
        key_file = tmp_path / "key.hex"
        key_file.write_text(KEY.hex(), encoding="ascii")
        self.ctl.command = gui.make_command(tmp_path, key_file, self.ctl.beacon_views)
        self.ctl.command.retry_s = 0.1

    def link(self, device):
        if device in self.fail_connect:
            self.fail_connect.discard(device)

            class Failing:
                async def __aenter__(self):
                    raise OSError("connection failed")

                async def __aexit__(self, *exc):
                    pass

            return Failing()
        script = [frames.time_contacts_voltage(100, 1, 2800), frames.data([(device, 1, 50)]), frames.finished()]
        return BeaconLink(self.beacons[device], readout=script, lab=self, beacon_id=device)

    def hear_all(self, level=0x05):
        for beacon_id, b in self.beacons.items():
            name = "DSA" if b.type == "A" else "DSL"
            self.callback(beacon_id, adv(beacon_id, name, level, b.version))


async def until(cond, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.005)


def run(lab, scenario, level=0x05):
    async def main():
        task = asyncio.create_task(lab.ctl.run())
        await until(lambda: lab.callback is not None)

        async def hearing():
            while True:
                if lab.callback is not None:
                    lab.hear_all(level)
                await asyncio.sleep(0.01)

        ears = asyncio.create_task(hearing())
        try:
            await scenario()
        finally:
            ears.cancel()
            await lab.ctl.close()
            await task

    asyncio.run(main())


def test_b7_command_rollout_without_readout(st, gui, tmp_path):
    beacons = {5: FakeBeacon(), 6: FakeBeacon(), 7: FakeBeacon(beacon_type="L")}
    lab = Lab(st, gui, tmp_path, beacons)

    async def scenario():
        await until(lambda: len(lab.state.rows) == 3)
        lab.ctl.command.send({"DSA": {"P_RSSI_NETWORK": 70}})
        await until(lambda: beacons[5].version == 1 and beacons[6].version == 1)
        await until(lambda: lab.ctl.command.behind("DSA") == [])
        await asyncio.sleep(0.1)

    run(lab, scenario)
    assert lab.ctl.mode == "stopped" and lab.output.lines == [], "no readout: it was never started"
    assert all(c == ["pn", "ps"] for b in (beacons[5], beacons[6]) for c in b.connections)
    assert [len(b.connections) for b in (beacons[5], beacons[6])] == [1, 1], "once per beacon"
    assert beacons[7].connections == [], "DSL has no active set"
    text = (tmp_path / "Commands.log").read_text(encoding="utf-8")
    assert ";result;5;DSA;1;0;applied" in text and ";result;6;DSA;1;0;applied" in text
    assert any("ID 5: set DSA v1 applied" in note for _t, note in lab.ctl.finished)


def test_b7_command_and_readout_use_separate_connections(st, gui, tmp_path):
    beacons = {5: FakeBeacon(), 6: FakeBeacon()}
    lab = Lab(st, gui, tmp_path, beacons, level=3, parallel=1)

    async def scenario():
        await until(lambda: len(lab.state.rows) == 2)
        lab.ctl.command.send({"DSA": {"P_RSSI_NETWORK": 70}})
        lab.ctl.start()
        await until(lambda: all(b.version == 1 for b in beacons.values()))
        await until(lambda: all(any("st" in c for c in b.connections) for b in beacons.values()))

    run(lab, scenario)
    for b in beacons.values():
        for c in b.connections:
            assert c in (["pn", "ps"], ["st"]), f"a connection is a readout or a command connection: {c}"
        first = b.connections[0]
        assert first == ["pn", "ps"], "command connections take a free link first"
    assert lab.max_open == 1, "both kinds count against the link limit"


def test_b7_command_failed_connection_is_tried_again(st, gui, tmp_path):
    beacons = {5: FakeBeacon()}
    lab = Lab(st, gui, tmp_path, beacons, fail_connect={5})

    async def scenario():
        await until(lambda: len(lab.state.rows) == 1)
        lab.ctl.command.send({"DSA": {"P_RSSI_NETWORK": 70}})
        await until(lambda: (lab.ctl.command.beacon_state(5) or {}).get("state") == "confirmed")

    run(lab, scenario)
    assert beacons[5].version == 1
    text = (tmp_path / "Commands.log").read_text(encoding="utf-8")
    assert ";result;5;DSA;1;-;no answer (OSError('connection failed'))" in text
    assert text.rstrip().endswith(";result;5;DSA;1;0;applied")


def test_b7_command_rejected_set_is_not_sent_again(st, gui, tmp_path):
    beacons = {5: FakeBeacon(key=OTHER_KEY)}
    lab = Lab(st, gui, tmp_path, beacons)

    async def scenario():
        await until(lambda: len(lab.state.rows) == 1)
        lab.ctl.command.send({"DSA": {"P_RSSI_NETWORK": 70}})
        await until(lambda: lab.ctl.command.beacon_state(5) is not None
                    and lab.ctl.command.beacon_state(5)["state"] == "rejected")
        await asyncio.sleep(0.3)

    run(lab, scenario)
    assert len(beacons[5].connections) == 1
    assert lab.ctl.command.snapshot()["types"]["DSA"]["rejected"] == [5]


def test_b7_command_deactivated_beacon_gets_no_set(st, gui, tmp_path):
    beacons = {5: FakeBeacon(), 6: FakeBeacon()}
    lab = Lab(st, gui, tmp_path, beacons)

    async def scenario():
        await until(lambda: len(lab.state.rows) == 2)
        lab.state.set_deactivated(6, True)
        lab.ctl.command.send({"DSA": {"P_RSSI_NETWORK": 70}})
        await until(lambda: beacons[5].version == 1)
        await asyncio.sleep(0.2)

    run(lab, scenario)
    assert beacons[6].connections == []


# --- station_gui: routes and beacons ------------------------------------------------

def advert(st, beacon_id, name="DSA", version=None):
    return st.Advert(name, beacon_id, 0, 0x05, -60, beacon_id, version)


def test_b7_command_beacon_views_come_from_the_state_file(st, gui, tmp_path):
    lab = Lab(st, gui, tmp_path, {})
    lab.state.record_readout(advert(st, 5, version=3), st.ReadoutResult(5, finished=True))
    lab.state.record_advert(advert(st, 6, "DSL"))
    lab.state.set_deactivated(6, True)
    views = {v.beacon_id: v for v in lab.ctl.beacon_views()}
    assert (views[5].beacon_type, views[5].param_version, views[5].deactivated) == ("DSA", 3, False)
    assert (views[6].beacon_type, views[6].param_version, views[6].deactivated) == ("DSL", None, True)


def test_b7_command_make_command_without_key_file(gui, tmp_path):
    ctl = gui.make_command(tmp_path, tmp_path / "missing.hex", lambda: [])
    assert ctl.key is None and "no fleet key" in ctl.key_error


async def request(port, method, path, body=None, headers=None):
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    data = json.dumps(body).encode() if body is not None else b""
    head = [f"{method} {path} HTTP/1.1", f"Host: 127.0.0.1:{port}", f"Content-Length: {len(data)}"]
    head += [f"{k}: {v}" for k, v in (headers or {}).items()]
    writer.write(("\r\n".join(head) + "\r\n\r\n").encode() + data)
    await writer.drain()
    raw = await reader.read()
    writer.close()
    status_line, _, rest = raw.partition(b"\r\n")
    return int(status_line.split()[1]), rest.split(b"\r\n\r\n", 1)[1]


POST = {"X-DSA-Station": "1", "Content-Type": "application/json"}


def test_b7_command_http_routes(st, gui, dc, tmp_path):
    lab = Lab(st, gui, tmp_path, {})
    lab.state.record_advert(advert(st, 5, version=0))

    async def scenario():
        server = await gui.start_server(lab.ctl, 0)
        port = server.sockets[0].getsockname()[1]
        try:
            status, body = await request(port, "GET", "/api/control")
            data = json.loads(body)
            assert status == 200 and data["key"]["fingerprint"] == "be45cb26" and not data["sending"]
            assert data["beacons"][0]["id"] == 5 and data["beacons"][0]["version"] == 0
            assert data["beacons"][0]["command"] is None
            assert len(data["parameters"]) == len(dc.PARAMETERS) and data["max_parameters"] == 32
            assert "share_across_devices" not in data and "on_air" not in data
            status, _ = await request(port, "POST", "/api/control/send", {"sets": {"DSA": {"P_RSSI_NETWORK": 70}}},
                                      {"Content-Type": "text/plain"})
            assert status == 403 and not lab.ctl.command.sending
            status, body = await request(port, "POST", "/api/control/send", {"sets": "DSA"}, POST)
            assert status == 400
            status, body = await request(port, "POST", "/api/control/send",
                                         {"sets": {"DSA": {"P_RSSI_NETWORK": 256}}}, POST)
            assert status == 400 and "outside" in json.loads(body)["error"]
            status, body = await request(port, "POST", "/api/control/send",
                                         {"sets": {"DSA": {"P_RSSI_NETWORK": 70}}}, POST)
            data = json.loads(body)
            assert status == 200 and data["sending"] and data["types"]["DSA"]["active"]["version"] == 1
            assert data["types"]["DSA"]["behind"] == [5] and data["types"]["DSA"]["rejected"] == []
            status, body = await request(port, "POST", "/api/control/stop", {}, POST)
            assert status == 200 and not json.loads(body)["sending"]
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())


def test_b7_command_page_uses_the_control_routes(gui):
    page = gui.PAGE.read_text(encoding="utf-8")
    for route in ("/api/control", "/api/control/send", "/api/control/stop"):
        assert f'"{route}"' in page
    assert "share_across_devices" not in page and "on_air" not in page
