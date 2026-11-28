"""B7 - laptop station, Control part (Release 2.0, Q10): dsa_command.py
(parameter sets, versions per type, Commands.log, which types are sent and
the rotation between them) and the Control routes of station_gui.py. A fake
publisher records what would be on the air; no Bluetooth adapter needed.
See 1_Specification/B_logger.md.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from repo import STATION_DIR, dsa_station, load_module

KEY = bytes(range(16))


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


class FakePublisher:
    def __init__(self):
        self.shown = []
        self.closed = False
        self.error = None

    def show(self, payload):
        self.shown.append(payload)

    @property
    def on_air(self):
        return self.shown[-1] if self.shown else None

    def close(self):
        self.closed = True
        self.shown.append(None)


class Fleet:
    """The recorded beacons as the controller sees them."""

    def __init__(self, dc):
        self.dc = dc
        self.rows = {}

    def add(self, beacon_id, beacon_type="DSA", version=None, deactivated=False):
        self.rows[beacon_id] = self.dc.BeaconView(beacon_id, beacon_type, version, deactivated)

    def __call__(self):
        return list(self.rows.values())


def make(dc, tmp_path, key=KEY, clock=None):
    fleet = Fleet(dc)
    log = dc.CommandLog(tmp_path)
    log.load()
    pub = FakePublisher()
    ctl = dc.CommandController(log, key, pub, fleet, clock=clock or Clock(),
                               key_error=None if key else "no fleet key")
    return ctl, fleet, pub


def on_air_type(pub):
    payload = pub.on_air
    return None if payload is None else chr(payload[4])


# --- sets -----------------------------------------------------------------------

def test_b7_command_normalize_drops_defaults_and_checks_values(dc):
    assert dc.normalize({"P_RSSI_NETWORK": 80, "P_RSSI_LOCATION": 90}) == {"P_RSSI_LOCATION": 90}
    assert dc.normalize({"P_ADV_INTERVAL_MS": 90}) == {"P_ADV_INTERVAL_MS": 90}, "default is 90-120: a change"
    for bad in ({"P_RSSI_NETWORK": 256}, {"P_MAIN_LED_ACTIVE": 2}, {"P_ADV_INTERVAL_MS": 19},
                {"P_SCAN_WINDOW_MS": 8000}, {"P_NOPE": 1}, {"P_RSSI_NETWORK": "70"},
                {"P_MOTION_INACTIVITY_TIMEOUT_S": 0}):
        with pytest.raises(ValueError):
            dc.normalize(bad)


def test_b7_command_first_send_gives_version_1_per_changed_type(dc, tmp_path):
    ctl, fleet, pub = make(dc, tmp_path)
    fleet.add(1, "DSA")
    fleet.add(2, "DSL")
    assert ctl.send({"DSA": {"P_RSSI_NETWORK": 70}, "DSL": {}}) == {"DSA": 1}
    assert ctl.active("DSA").values == {"P_RSSI_NETWORK": 70}
    assert ctl.active("DSL") is None, "all defaults, never sent: nothing to send for DSL"
    assert ctl.sending and on_air_type(pub) == "A"
    assert pub.on_air == dc.encode(KEY, "DSA", 1, {"P_RSSI_NETWORK": 70})


def test_b7_command_unchanged_set_keeps_its_version(dc, tmp_path):
    ctl, fleet, pub = make(dc, tmp_path)
    fleet.add(1, "DSA")
    ctl.send({"DSA": {"P_RSSI_NETWORK": 70}})
    ctl.stop()
    assert pub.on_air is None and not ctl.sending
    assert ctl.send({"DSA": {"P_RSSI_NETWORK": 70, "P_RSSI_LOCATION": 100}}) == {"DSA": 1}, "defaults included"
    assert len(ctl.log.versions) == 1
    assert ctl.send({"DSA": {"P_RSSI_NETWORK": 71}}) == {"DSA": 2}


def test_b7_command_version_counts_past_versions_advertised_by_beacons(dc, tmp_path):
    """Another laptop (or a lost Commands.log) used higher versions: the next
    one is above every version a beacon of the type advertises."""
    ctl, fleet, _ = make(dc, tmp_path)
    fleet.add(1, "DSA", version=7)
    fleet.add(2, "DSL", version=40)
    assert ctl.send({"DSA": {"P_RSSI_NETWORK": 70}}) == {"DSA": 8}


def test_b7_command_limit_of_six_parameters_per_type(dc, tmp_path):
    ctl, fleet, _ = make(dc, tmp_path)
    seven = {"P_RSSI_NETWORK": 70, "P_RSSI_LOCATION": 90, "P_TRACKING_ACTIVE": 0, "P_MAIN_LED_ACTIVE": 1,
             "P_SET_RAD_ACTIVE": 0, "P_MOTION_ACTIVE": 1, "P_MAIN_FIREWORK_ACTIVE": 1}
    with pytest.raises(ValueError, match="7 parameters differ"):
        ctl.send({"DSA": seven})
    assert ctl.log.versions == [] and not ctl.sending
    six = dict(list(seven.items())[:6])
    assert ctl.send({"DSA": six}) == {"DSA": 1}


def test_b7_command_parameter_without_effect_on_the_type_is_refused(dc, tmp_path):
    ctl, _, _ = make(dc, tmp_path)
    with pytest.raises(ValueError, match="no effect on DSL"):
        ctl.send({"DSL": {"P_MOTION_ACTIVE": 1}})
    assert ctl.send({"DSL": {"P_MOTION_ACTIVE": 0, "P_RSSI_NETWORK": 75}}) == {"DSL": 1}, "default is fine"


def test_b7_command_version_255_is_the_last(dc, tmp_path):
    ctl, fleet, _ = make(dc, tmp_path)
    fleet.add(1, "DSA", version=255)
    with pytest.raises(ValueError, match="255 versions"):
        ctl.send({"DSA": {"P_RSSI_NETWORK": 70}})


def test_b7_command_without_key_sends_nothing(dc, tmp_path):
    ctl, _, pub = make(dc, tmp_path, key=None)
    with pytest.raises(ValueError, match="no fleet key"):
        ctl.send({"DSA": {"P_RSSI_NETWORK": 70}})
    assert pub.shown == [] and ctl.snapshot()["key"] == {"ok": False, "fingerprint": None, "error": "no fleet key"}


# --- Commands.log ------------------------------------------------------------------

def test_b7_command_log_keeps_history_and_active_sets_but_not_sending(dc, tmp_path):
    ctl, fleet, _ = make(dc, tmp_path)
    fleet.add(1, "DSA")
    ctl.send({"DSA": {"P_RSSI_NETWORK": 70}, "DSL": {"P_RSSI_LOCATION": 90}})
    ctl.send({"DSA": {"P_RSSI_NETWORK": 70, "P_SET_RAD_ACTIVE": 0}})
    ctl.stop()
    lines = (tmp_path / "Commands.log").read_text(encoding="utf-8").splitlines()
    assert lines[0].endswith(";set;DSA;1;P_RSSI_NETWORK=70")
    assert lines[1].endswith(";set;DSL;1;P_RSSI_LOCATION=90")
    assert lines[2].endswith(";send;DSA,DSL")
    assert lines[3].endswith(";set;DSA;2;P_RSSI_NETWORK=70,P_SET_RAD_ACTIVE=0")
    assert lines[-1].endswith(";stop")
    again, _, pub = make(dc, tmp_path)
    assert again.active("DSA").version == 2 and again.active("DSL").version == 1
    assert not again.sending and pub.shown == [], "a restart does not resume sending"
    history = again.snapshot()["history"]
    assert [(h["type"], h["version"]) for h in history][0] in {("DSA", 2), ("DSL", 1)}
    dsa2 = next(h for h in history if h["type"] == "DSA" and h["version"] == 2)
    assert dsa2["changed"] == {"P_SET_RAD_ACTIVE": [None, 0]}


# --- what is on the air --------------------------------------------------------------

def test_b7_command_sends_only_while_a_beacon_is_behind(dc, tmp_path):
    ctl, fleet, pub = make(dc, tmp_path)
    fleet.add(1, "DSA", version=0)
    fleet.add(2, "DSA", version=None)  # never heard with a version
    ctl.send({"DSA": {"P_RSSI_NETWORK": 70}})
    assert ctl.behind("DSA") == [1, 2] and on_air_type(pub) == "A"
    fleet.add(1, "DSA", version=1)
    fleet.add(2, "DSA", version=1)
    ctl.tick()
    assert pub.on_air is None and ctl.sending, "every beacon current: idle, still sending"
    fleet.add(3, "DSA", version=0)  # a beacon heard again on an older version
    ctl.tick()
    assert on_air_type(pub) == "A"


def test_b7_command_deactivated_beacon_does_not_count(dc, tmp_path):
    ctl, fleet, pub = make(dc, tmp_path)
    fleet.add(1, "DSA", version=0)
    fleet.add(2, "DSA", version=0, deactivated=True)
    ctl.send({"DSA": {"P_RSSI_NETWORK": 70}})
    assert ctl.behind("DSA") == [1]
    fleet.add(1, "DSA", version=1)
    ctl.tick()
    assert ctl.behind("DSA") == [] and pub.on_air is None, "beacon 2 is deactivated"
    snap = ctl.snapshot()["types"]["DSA"]
    assert (snap["beacons"], snap["current"]) == (1, 1)


def test_b7_command_rotates_only_between_types_that_need_their_set(dc, tmp_path):
    clock = Clock()
    ctl, fleet, pub = make(dc, tmp_path, clock=clock)
    fleet.add(1, "DSA", version=0)
    fleet.add(2, "DSL", version=0)
    ctl.send({"DSA": {"P_RSSI_NETWORK": 70}, "DSL": {"P_RSSI_NETWORK": 75}})
    seen = []
    for _ in range(6):
        clock.t += dc.ROTATE_S
        ctl.tick()
        seen.append(on_air_type(pub))
    assert set(seen) == {"A", "L"} and all(a != b for a, b in zip(seen, seen[1:])), seen
    clock.t += 0.3
    before = len(pub.shown)
    ctl.tick()
    assert len(pub.shown) == before, "no switch before ROTATE_S"
    fleet.add(2, "DSL", version=1)  # DSL done: DSA alone, no rotation
    for _ in range(3):
        clock.t += dc.ROTATE_S
        ctl.tick()
        assert on_air_type(pub) == "A"


def test_b7_command_stop_ends_advertising(dc, tmp_path):
    ctl, fleet, pub = make(dc, tmp_path)
    fleet.add(1, "DSA", version=0)
    ctl.send({"DSA": {"P_RSSI_NETWORK": 70}})
    ctl.stop()
    ctl.tick()
    assert pub.on_air is None and not ctl.sending


# --- station_gui: routes and beacons ------------------------------------------------

class Lab:
    def __init__(self, st, gui, dc, tmp_path):
        self.output = type("Out", (), {"path": "x.log", "write_message": lambda *a: None, "sync": lambda *a: None})()
        self.state = st.BeaconStateStore(tmp_path)
        self.ctl = gui.StationController(self.output, self.state, gui.Settings(), scanner_factory=None)
        self.pub = FakePublisher()
        key_file = tmp_path / "key.hex"
        key_file.write_text(KEY.hex(), encoding="ascii")
        self.ctl.command = gui.make_command(tmp_path, key_file, self.ctl.beacon_views, publisher=self.pub)


def advert(st, beacon_id, name="DSA", version=None):
    return st.Advert(name, beacon_id, 0, 0x05, -60, beacon_id, version)


def test_b7_command_beacon_views_come_from_the_state_file(st, gui, dc, tmp_path):
    lab = Lab(st, gui, dc, tmp_path)
    lab.state.record_readout(advert(st, 5, version=3), st.ReadoutResult(5, finished=True))
    lab.state.record_advert(advert(st, 6, "DSL"))
    lab.state.set_deactivated(6, True)
    views = {v.beacon_id: v for v in lab.ctl.beacon_views()}
    assert (views[5].beacon_type, views[5].param_version, views[5].deactivated) == ("DSA", 3, False)
    assert (views[6].beacon_type, views[6].param_version, views[6].deactivated) == ("DSL", None, True)


def test_b7_command_make_command_without_key_file(st, gui, dc, tmp_path):
    ctl = gui.make_command(tmp_path, tmp_path / "missing.hex", lambda: [], publisher=FakePublisher())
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
    lab = Lab(st, gui, dc, tmp_path)
    lab.state.record_advert(advert(st, 5, version=0))

    async def scenario():
        server = await gui.start_server(lab.ctl, 0)
        port = server.sockets[0].getsockname()[1]
        try:
            status, body = await request(port, "GET", "/api/control")
            data = json.loads(body)
            assert status == 200 and data["key"]["fingerprint"] == "be45cb26" and not data["sending"]
            assert data["beacons"][0]["id"] == 5 and data["beacons"][0]["version"] == 0
            assert len(data["parameters"]) == len(dc.PARAMETERS) and data["max_parameters"] == 6
            status, _ = await request(port, "POST", "/api/control/send", {"sets": {"DSA": {"P_RSSI_NETWORK": 70}}},
                                      {"Content-Type": "text/plain"})
            assert status == 403 and lab.pub.shown == []
            status, body = await request(port, "POST", "/api/control/send",
                                         {"sets": {"DSA": {f"P_{k}": v for k, v in {}.items()} | {
                                             "P_RSSI_NETWORK": 70, "P_RSSI_LOCATION": 90, "P_TRACKING_ACTIVE": 0,
                                             "P_MAIN_LED_ACTIVE": 1, "P_SET_RAD_ACTIVE": 0, "P_MOTION_ACTIVE": 1,
                                             "P_MAIN_FIREWORK_ACTIVE": 1}}}, POST)
            assert status == 400 and "at most 6" in json.loads(body)["error"]
            status, body = await request(port, "POST", "/api/control/send", {"sets": "DSA"}, POST)
            assert status == 400
            status, body = await request(port, "POST", "/api/control/send",
                                         {"sets": {"DSA": {"P_RSSI_NETWORK": 70}}}, POST)
            data = json.loads(body)
            assert status == 200 and data["sending"] and data["types"]["DSA"]["active"]["version"] == 1
            assert data["types"]["DSA"]["behind"] == [5] and lab.pub.on_air is not None
            status, body = await request(port, "POST", "/api/control/stop", {}, POST)
            assert status == 200 and not json.loads(body)["sending"] and lab.pub.on_air is None
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())


def test_b7_command_page_uses_the_control_routes(gui):
    page = gui.PAGE.read_text(encoding="utf-8")
    for route in ("/api/control", "/api/control/send", "/api/control/stop"):
        assert f'"{route}"' in page
