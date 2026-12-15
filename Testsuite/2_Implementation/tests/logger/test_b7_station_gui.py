"""B7 - laptop station, Q15: Last_Beacon_State.log, the StationController
behind the GUI (picks, priority order, both stops) and its HTTP API. No
Bluetooth adapter needed. See 1_Specification/B_logger.md.
"""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import pytest

import frames
from repo import STATION_DIR, dsa_station, load_module

WAITS_FOR_ACK = (frames.FLAG_DATA, frames.FLAG_SELF_REPORT, frames.FLAG_ECO_LOG)


@pytest.fixture(scope="module")
def st():
    return dsa_station()


@pytest.fixture(scope="module")
def gui(st):
    return load_module(STATION_DIR / "station_gui.py", "station_gui")


def mfg(beacon_id: int, radio: int, network: int) -> dict[int, bytes]:
    return {beacon_id | (radio << 8): bytes([network])}


def adv(name="DSA", beacon_id=48, radio=0x00, network=0x05, rssi=-60):
    return SimpleNamespace(local_name=name, manufacturer_data=mfg(beacon_id, radio, network), rssi=rssi)


def advert(st, beacon_id=48, radio=0x20, network=0x15, name="DSA", rssi=-60, version=None):
    return st.Advert(name, beacon_id, radio, network, rssi, beacon_id, version)


def tcv_transfer(beacon_id, batches=3, per_batch=10, uptime=86_400, voltage=2_800):
    data = [frames.data([(beacon_id, b * per_batch + i, 50) for i in range(per_batch)]) for b in range(batches)]
    return [frames.time_contacts_voltage(uptime, batches * per_batch, voltage), *data,
            frames.self_reports([7]), frames.finished()]


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


class Output:
    """LogOutput stand-in: lines per beacon, and whether the beacon's last
    write was synced (checked at every ack)."""

    path = "dsa_test.log"

    def __init__(self):
        self.lines = []
        self.synced = {}

    def write_message(self, message):
        self.lines += [(message.beacon_id, line) for line in message.output_lines]
        self.synced[message.beacon_id] = False

    def sync(self):
        self.synced = {b: True for b in self.synced}


class Link:
    """The beacon's side of a readout (as FakeLink in test_b7_station),
    answering each ack after `delay` seconds."""

    def __init__(self, lab, beacon_id, script, delay=0.002, fail_connect=False):
        self.lab, self.beacon_id, self.script, self.delay = lab, beacon_id, list(script), delay
        self.fail_connect = fail_connect
        self.disconnected = asyncio.Event()
        self.callback = None

    async def __aenter__(self):
        if self.fail_connect:
            raise OSError("Der Vorgang wurde durch den Benutzer abgebrochen")
        self.lab.open.append(self.beacon_id)
        self.lab.max_open = max(self.lab.max_open, len(self.lab.open))
        self.lab.order.append(self.beacon_id)
        return self

    async def __aexit__(self, *exc):
        self.lab.open.remove(self.beacon_id)

    async def start_notify(self, uuid, callback):
        self.callback = callback

    def _send(self):
        while self.script:
            note = self.script.pop(0)
            asyncio.get_running_loop().call_soon(self.callback, None, bytearray(note))
            if note[0] in WAITS_FOR_ACK or note[0] == frames.FLAG_CONTROL:
                return

    async def write_gatt_char(self, uuid, data, response):
        data = bytes(data)
        if data != b"st":
            self.lab.acks.append(self.lab.output.synced.get(str(self.beacon_id)))
        await asyncio.sleep(self.delay)
        self._send()

    async def disconnect(self):
        self.disconnected.set()


class Scanner:
    """Stays open; the test calls `lab.hear(...)` to deliver advertisements."""

    def __init__(self, lab, callback):
        self.lab = lab
        lab.callback = callback

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.lab.callback = None


class Lab:
    def __init__(self, st, gui, tmp_path, scripts=None, fail_connect=(), delay=0.002, **kw):
        self.output = Output()
        self.state = st.BeaconStateStore(tmp_path)
        self.open, self.order, self.acks = [], [], []
        self.max_open = 0
        self.callback = None
        self.scripts = scripts or {}
        self.fail_connect = set(fail_connect)
        self.delay = delay
        settings = gui.Settings().changed(kw)
        self.ctl = gui.StationController(self.output, self.state, settings,
                                         scanner_factory=lambda cb: Scanner(self, cb),
                                         link_factory=self.link, collect_s=0.05, tick_s=0.005, retry_s=0.05)

    def link(self, device):
        if device in self.fail_connect:
            self.fail_connect.discard(device)
            return Link(self, device, [], fail_connect=True)
        script = self.scripts.get(device) or tcv_transfer(device)
        return Link(self, device, script, delay=self.delay)

    def hear(self, *adverts):
        for a in adverts:
            self.callback(a.beacon_id if hasattr(a, "beacon_id") else mfg_id(a), a)


def mfg_id(a):
    return next(iter(a.manufacturer_data)) & 0xFF


async def until(cond, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.005)


def run(lab, scenario):
    async def main():
        task = asyncio.create_task(lab.ctl.run())
        await until(lambda: lab.callback is not None)
        try:
            await scenario()
        finally:
            await lab.ctl.close()
            await task

    asyncio.run(main())


def keep_hearing(lab, *adverts, every=0.01):
    """Advertisements keep coming, as from beacons in range."""

    async def loop():
        while True:
            if lab.callback is not None:
                lab.hear(*adverts)
            await asyncio.sleep(every)

    return asyncio.create_task(loop())


# --- Last_Beacon_State.log -------------------------------------------------

def test_b7_state_decodes_battery_and_status(st):
    assert [st.battery_text(n) for n in (0x05, 0x15, 0x25, 0x35, 0x85)] == ["ok", "low", "very low", "critical", "ok"]
    assert st.status_text(0x00) == "-"
    assert st.status_text(0x24) == "storage full,motion unavailable"
    assert st.status_text(0x7F).split(",") == ["scan error", "NUS error", "storage full", "parameter error",
                                                "storage error", "motion unavailable", "motion probe timeout"]
    assert st.status_text(0x80) == "self-report pending"
    assert st.status_text(0xFF).split(",")[-1] == "self-report pending"


def test_b7_state_readout_is_written_at_once_with_all_columns(st, tmp_path):
    clock = Clock()
    store = st.BeaconStateStore(tmp_path, clock=clock)
    result = st.ReadoutResult(48, contacts=30, self_reports=2, self_report_cancels=1, eco_sessions=1, finished=True, uptime_s=86_400,
                              voltage_mv=2_800)
    store.record_readout(advert(st, 48, radio=0x24, network=0x13, rssi=-71, version=4), result)
    lines = store.path.read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("# Last_Beacon_State.log") and lines[1].startswith("# updated ")
    assert lines[2] == ("id;type;last_readout;result;self_reports;self_report_cancels;eco_sessions;voltage_mv;battery;status_byte;"
                        "status;uptime_s;last_seen;rssi;level;param_version;deactivated;firmware;boot_count;reset_cause;"
                        "discarded;address")
    row = dict(zip(lines[2].split(";"), lines[3].split(";")))
    stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(clock.t))
    assert row == {"id": "48", "type": "DSA", "last_readout": stamp, "result": "finished", "self_reports": "2", "self_report_cancels": "1",
                   "eco_sessions": "1", "voltage_mv": "2800", "battery": "low", "status_byte": "0x24",
                   "status": "storage full,motion unavailable", "uptime_s": "86400", "last_seen": stamp,
                   "rssi": "-71", "level": "3", "param_version": "4", "deactivated": "",
                   "firmware": "", "boot_count": "", "reset_cause": "", "discarded": "", "address": ""}
    assert not list(tmp_path.glob("*.tmp")), "temporary file left behind"


def test_b7_state_keeps_the_header_v2_fields(st, tmp_path):
    """S6: firmware, boots, last reset, discarded contacts and address of the
    last readout with header v2; an older beacon leaves them as they were."""
    store = st.BeaconStateStore(tmp_path, clock=Clock())
    result = st.ReadoutResult(48, finished=True, firmware="2.0.0", boot_count=7, reset_cause="3 (watchdog)",
                              discarded=12, address="C4:12:34:56:78:9A", param_set=5)
    store.record_readout(advert(st, 48), result)
    assert store.rows[48]["param_version"] == "5", "Q8: the set version of the readout header"
    store.record_readout(advert(st, 48), st.ReadoutResult(48, finished=True))
    row = store.rows[48]
    assert (row["firmware"], row["boot_count"], row["reset_cause"], row["discarded"], row["address"]) == (
        "2.0.0", "7", "3 (watchdog)", "12", "C4:12:34:56:78:9A")


def test_b7_state_advertisements_alone_are_written_at_most_every_5_min(st, tmp_path):
    clock = Clock()
    store = st.BeaconStateStore(tmp_path, clock=clock)
    assert store.write_interval == 300
    store.record_advert(advert(st, 1))
    clock.t += 299
    store.record_advert(advert(st, 2))
    assert not store.path.exists()
    clock.t += 1
    store.record_advert(advert(st, 3))
    assert len(store.path.read_text(encoding="utf-8").splitlines()) == 3 + 3
    clock.t += 10
    store.record_advert(advert(st, 4))
    assert "\n4;" not in store.path.read_text(encoding="utf-8")
    store.flush()
    assert "\n4;" in store.path.read_text(encoding="utf-8"), "flush writes what is pending"


def test_b7_state_connection_failure_keeps_the_last_readout(st, tmp_path):
    clock = Clock()
    store = st.BeaconStateStore(tmp_path, clock=clock)
    store.record_readout(advert(st, 5), st.ReadoutResult(5, finished=True))
    first = store.last_readout(5)
    clock.t += 3600
    store.record_failure(advert(st, 5))
    assert store.last_readout(5) == first and store.rows[5]["result"] == "connection failed"
    assert store.last_readout(6) == "", "never read out: empty, sorts first"


def test_b7_state_is_read_at_start(st, tmp_path):
    """Comments and broken lines are skipped; columns are taken by their
    header name, so an older column order still loads."""
    (tmp_path / "Last_Beacon_State.log").write_text(
        "# old file\nlevel;id;type;last_readout\n2;7;DSL;2026-11-20 10:00:00\nbroken line\nx;8;DSA;\n",
        encoding="utf-8")
    store = st.BeaconStateStore(tmp_path)
    store.load()
    assert list(store.rows) == [7] and store.skipped == 2
    assert store.rows[7]["type"] == "DSL" and store.last_readout(7) == "2026-11-20 10:00:00"
    assert store.rows[7]["level"] == "2" and store.rows[7]["voltage_mv"] == ""
    store.write()
    again = st.BeaconStateStore(tmp_path)
    again.load()
    assert again.rows == store.rows


def test_b7_state_file_without_the_deactivated_column_loads_as_all_active(st, tmp_path):
    """A file of the station before the column: every beacon active; written
    back with the column."""
    (tmp_path / "Last_Beacon_State.log").write_text(
        "id;type;last_readout;result;self_reports;eco_sessions;voltage_mv;battery;status_byte;status;uptime_s;"
        "last_seen;rssi;level\n7;DSA;2026-11-20 10:00:00;finished;0;0;2900;ok;0x00;-;100;2026-11-20 10:00:00;-60;1\n",
        encoding="utf-8")
    store = st.BeaconStateStore(tmp_path)
    store.load()
    assert store.rows[7]["deactivated"] == "" and store.rows[7]["voltage_mv"] == "2900"
    store.write()
    assert store.path.read_text(encoding="utf-8").splitlines()[2].endswith(
        ";level;param_version;deactivated;firmware;boot_count;reset_cause;discarded;address")


def test_b7_state_deactivated_mark(st, tmp_path):
    """Set and cleared only by set_deactivated, written at once, kept by
    advertisements and readouts and across a restart."""
    clock = Clock()
    store = st.BeaconStateStore(tmp_path, clock=clock)
    store.record_readout(advert(st, 5), st.ReadoutResult(5, finished=True))
    with pytest.raises(KeyError):
        store.set_deactivated(6, True)
    clock.t += 60
    stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(clock.t))
    assert store.set_deactivated(5, True) is True
    assert store.set_deactivated(5, True) is False, "already deactivated: the first time stays"
    assert f";{stamp};" in store.path.read_text(encoding="utf-8"), "written at once"
    clock.t += 3600
    store.record_advert(advert(st, 5))
    store.record_readout(advert(st, 5), st.ReadoutResult(5, finished=True))
    store.record_failure(advert(st, 5))
    assert store.rows[5]["deactivated"] == stamp
    again = st.BeaconStateStore(tmp_path)
    again.load()
    assert again.rows[5]["deactivated"] == stamp
    assert again.set_deactivated(5, False) is True and again.rows[5]["deactivated"] == ""
    third = st.BeaconStateStore(tmp_path)
    third.load()
    assert third.rows[5]["deactivated"] == ""


def test_b7_state_write_failure_does_not_stop_the_readout(st, tmp_path):
    (tmp_path / "blocked").write_text("a file, not a folder", encoding="utf-8")
    store = st.BeaconStateStore(tmp_path / "blocked")
    store.record_readout(advert(st, 9), st.ReadoutResult(9, finished=True))
    assert store.error and "blocked" in store.error
    assert store.rows[9]["result"] == "finished", "kept in memory, written with the next update"


def test_b7_station_cli_loop_writes_the_state_file(st, tmp_path):
    """run_station (the CLI) records adverts and readouts too."""

    class OneScan:
        def __init__(self, callback):
            self.callback = callback

        async def __aenter__(self):
            self.callback(3, adv(beacon_id=3, network=0x25))
            self.callback(4, adv(beacon_id=4, network=0x01))  # level 1: not read, but seen
            return self

        async def __aexit__(self, *exc):
            pass

    lab = SimpleNamespace(open=[], order=[], acks=[], max_open=0, output=Output())
    store = st.BeaconStateStore(tmp_path)
    asyncio.run(st.run_station(lab.output, level=3, readouts=1, scan_timeout=0.2,
                               link_factory=lambda d: Link(lab, d, tcv_transfer(d)), scanner_factory=OneScan,
                               report=lambda _m: None, state=store))
    rows = {line.split(";")[0]: line.split(";") for line in store.path.read_text(encoding="utf-8").splitlines()[3:]}
    assert rows["3"][3] == "finished" and rows["3"][7] == "2800" and rows["3"][8] == "very low"
    store.flush()
    assert "4" in {line.split(";")[0] for line in store.path.read_text(encoding="utf-8").splitlines()[3:]}


# --- StationController -----------------------------------------------------

def test_b7_controller_reads_a_deactivated_beacon(st, gui, tmp_path):
    """The mark is for the operator and the Control part; the readout
    still reads a deactivated beacon that is heard, so no data is lost."""
    lab = Lab(st, gui, tmp_path)
    lab.state.record_readout(advert(st, 1), st.ReadoutResult(1, finished=True))

    async def scenario():
        lab.ctl.deactivate({"id": 1, "deactivated": True})
        assert "ID 1: deactivated" in lab.ctl.snapshot()["finished"][0][1]
        for bad in ({"id": "1", "deactivated": True}, {"id": 1, "deactivated": 1}, {"id": 1},
                    {"id": 1, "deactivated": True, "x": 0}):
            with pytest.raises(ValueError):
                lab.ctl.deactivate(bad)
        lab.ctl.start()
        lab.hear(adv(beacon_id=1))
        await until(lambda: lab.order == [1])
        await until(lambda: not lab.ctl.active)
        assert lab.state.rows[1]["deactivated"] and lab.state.rows[1]["result"] == "finished"

    run(lab, scenario)


def test_b7_controller_settings_are_checked(gui):
    s = gui.Settings()
    assert s.changed({"ids": [5, 3, 5], "names": ["DSL"]}) == gui.Settings(names=("DSL",), ids=(3, 5))
    for bad in ({"level": 16}, {"parallel": 0}, {"parallel": 6}, {"mode": "random"}, {"names": ["DSZ"]},
                {"ids": [256]}, {"colour": 1}, {"level": "3"}):
        with pytest.raises(ValueError):
            s.changed(bad)


def test_b7_controller_reads_nothing_until_started(st, gui, tmp_path):
    lab = Lab(st, gui, tmp_path)

    async def scenario():
        lab.hear(adv(beacon_id=1))
        await asyncio.sleep(0.1)
        assert lab.order == [] and lab.ctl.mode == "stopped"
        assert lab.ctl.snapshot()["in_range"][0]["reason"] == "to read", "shown even while stopped"
        lab.ctl.start()
        await until(lambda: lab.order == [1])

    run(lab, scenario)


def test_b7_controller_collects_before_the_first_pick(st, gui, tmp_path):
    """Right after Start the station waits collect_s, so the priority order
    sees every beacon in range, not only the first one heard."""
    lab = Lab(st, gui, tmp_path, parallel=1, mode="oldest")
    lab.state.rows[1] = {c: "" for c in st.STATE_COLUMNS} | {"id": "1", "last_readout": "2026-11-26 10:00:00"}

    async def scenario():
        lab.ctl.start()
        lab.hear(adv(beacon_id=1))
        await asyncio.sleep(0.02)
        assert lab.ctl.snapshot()["collecting"]
        lab.hear(adv(beacon_id=2))  # never read out: goes first
        await until(lambda: len(lab.order) == 1)
        assert lab.order == [2]

    run(lab, scenario)


def test_b7_controller_oldest_first_order(st, gui, tmp_path):
    lab = Lab(st, gui, tmp_path, parallel=1, mode="oldest")
    for beacon_id, last in ((10, "2026-11-26 09:00:00"), (11, "2026-11-20 09:00:00"), (12, "2026-11-25 09:00:00")):
        lab.state.rows[beacon_id] = {c: "" for c in st.STATE_COLUMNS} | {"id": str(beacon_id), "last_readout": last}

    async def scenario():
        hearing = keep_hearing(lab, *(adv(beacon_id=i) for i in (10, 11, 12, 13)))
        lab.ctl.start()
        await until(lambda: len(lab.order) == 4)
        hearing.cancel()
        assert lab.order == [13, 11, 12, 10], "never read first, then the one read out longest ago"

    run(lab, scenario)


def test_b7_controller_default_order_is_level_then_rssi(st, gui, tmp_path):
    lab = Lab(st, gui, tmp_path, parallel=1)

    async def scenario():
        lab.hear(adv(beacon_id=1, network=0x03, rssi=-50), adv(beacon_id=2, network=0x05, rssi=-80),
                 adv(beacon_id=3, network=0x05, rssi=-60))
        lab.ctl.start()
        await until(lambda: len(lab.order) == 3)
        assert lab.order == [3, 2, 1]

    run(lab, scenario)


def test_b7_controller_shows_why_a_beacon_is_not_read(st, gui, tmp_path):
    lab = Lab(st, gui, tmp_path, names=["DSA"], level=3)

    async def scenario():
        lab.hear(adv("DSL", 1), adv(beacon_id=2, network=0x02), adv(beacon_id=3))
        reasons = {r["id"]: r["reason"] for r in lab.ctl.snapshot()["in_range"]}
        assert reasons == {1: "type DSL not selected", 2: "level 2 below 3", 3: "to read"}
        lab.ctl.update({"mode": "ids", "ids": [2]})
        reasons = {r["id"]: r["reason"] for r in lab.ctl.snapshot()["in_range"]}
        assert reasons[3] == "not in the ID list"

    run(lab, scenario)


def test_b7_controller_only_listed_ids_and_an_empty_list_reads_nothing(st, gui, tmp_path):
    lab = Lab(st, gui, tmp_path, mode="ids", ids=[])

    async def scenario():
        hearing = keep_hearing(lab, *(adv(beacon_id=i) for i in (1, 2, 3)))
        lab.ctl.start()
        await asyncio.sleep(0.15)
        assert lab.order == []
        lab.ctl.update({"ids": [2, 3]})
        await until(lambda: sorted(lab.order) == [2, 3])
        await asyncio.sleep(0.05)
        hearing.cancel()
        assert 1 not in lab.order

    run(lab, scenario)


def test_b7_controller_reads_again_only_after_a_new_advertisement(st, gui, tmp_path):
    lab = Lab(st, gui, tmp_path)

    async def scenario():
        lab.hear(adv(beacon_id=1))
        lab.ctl.start()
        await until(lambda: lab.order == [1] and not lab.ctl.active)
        await asyncio.sleep(0.1)
        assert lab.order == [1]
        assert lab.ctl.snapshot()["in_range"][0]["reason"] == "read out, waiting for its next advertisement"
        lab.hear(adv(beacon_id=1))
        await until(lambda: lab.order == [1, 1])

    run(lab, scenario)


def test_b7_controller_keeps_the_parallel_limit_and_applies_changes_to_the_next_pick(st, gui, tmp_path):
    lab = Lab(st, gui, tmp_path, parallel=2, delay=0.01)

    async def scenario():
        hearing = keep_hearing(lab, *(adv(beacon_id=i) for i in range(1, 7)))
        lab.ctl.start()
        await until(lambda: len(lab.order) >= 3)
        assert lab.max_open == 2
        lab.ctl.update({"parallel": 3})
        await until(lambda: lab.max_open == 3)
        hearing.cancel()

    run(lab, scenario)


def test_b7_controller_stop_after_current_finishes_the_running_readouts(st, gui, tmp_path):
    lab = Lab(st, gui, tmp_path, parallel=2, delay=0.01)

    async def scenario():
        hearing = keep_hearing(lab, *(adv(beacon_id=i) for i in range(1, 5)))
        lab.ctl.start()
        await until(lambda: len(lab.ctl.active) == 2)
        running = set(lab.ctl.active)
        lab.ctl.stop()
        assert lab.ctl.mode == "stopping"
        await until(lambda: lab.ctl.mode == "stopped")
        await asyncio.sleep(0.05)
        hearing.cancel()
        assert set(lab.order) == running, "no readout started after the stop"
        texts = [t for _time, t in lab.ctl.finished]
        assert len(texts) == 2 and all(t.endswith("finished, OK") for t in texts)
        assert all(lab.state.rows[i]["result"] == "finished" for i in running)

    run(lab, scenario)


def test_b7_controller_stop_now_ends_the_links_without_losing_acked_batches(st, gui, tmp_path):
    lab = Lab(st, gui, tmp_path, parallel=3, delay=0.01,
              scripts={i: tcv_transfer(i, batches=500) for i in (1, 2, 3)})

    async def scenario():
        lab.hear(*(adv(beacon_id=i) for i in (1, 2, 3)))
        lab.ctl.start()
        await until(lambda: len(lab.acks) >= 9)
        lab.ctl.stop(now=True)
        await until(lambda: lab.ctl.mode == "stopped")
        assert lab.open == [], "a link stayed open"
        assert all(lab.acks), "an ack was written before its batch was synced"
        assert all(lab.state.rows[i]["result"] == "stopped" for i in (1, 2, 3))
        assert not any(line.startswith("Transfer complete") for _b, line in lab.output.lines)

    run(lab, scenario)


def test_b7_controller_retries_a_failed_connection_later(st, gui, tmp_path):
    lab = Lab(st, gui, tmp_path, fail_connect={1})

    async def scenario():
        hearing = keep_hearing(lab, adv(beacon_id=1))
        lab.ctl.start()
        await until(lambda: len(lab.ctl.finished) == 2)
        hearing.cancel()
        texts = [t for _time, t in lab.ctl.finished]  # newest first
        assert "connection failed" in texts[1] and texts[0].endswith("finished, OK") and lab.order == [1]

    run(lab, scenario)


def test_b7_controller_snapshot_shows_progress_and_load(st, gui, tmp_path):
    lab = Lab(st, gui, tmp_path, delay=0.02, scripts={1: tcv_transfer(1, batches=200)})

    async def scenario():
        lab.hear(adv(beacon_id=1), adv(beacon_id=2, network=0x01))
        lab.ctl.start()
        await until(lambda: lab.ctl.active and lab.ctl.active[1].result and lab.ctl.active[1].result.contacts >= 30)
        snap = lab.ctl.snapshot()
        json.dumps(snap)
        link = snap["active"][0]
        assert link["id"] == 1 and link["reported"] == 2000 and link["contacts"] >= 30 and link["rate"] > 0
        assert snap["load"]["in_range"] == 2 and snap["load"]["links_busy"] == 1
        assert snap["mode"] == "running" and snap["settings"]["parallel"] == 3

    run(lab, scenario)


# --- HTTP API ----------------------------------------------------------------

async def request(port, method, path, body=None, headers=None):
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    data = json.dumps(body).encode() if body is not None else b""
    head = {"Host": f"127.0.0.1:{port}", "Content-Length": str(len(data))} | (headers or {})
    writer.write(f"{method} {path} HTTP/1.1\r\n".encode() + "".join(f"{k}: {v}\r\n" for k, v in head.items()).encode()
                 + b"\r\n" + data)
    await writer.drain()
    raw = await reader.read()
    writer.close()
    status_line, _, rest = raw.partition(b"\r\n")
    _head, _, payload = rest.partition(b"\r\n\r\n")
    return int(status_line.split()[1]), payload


POST = {"X-DSA-Station": "1", "Content-Type": "application/json"}


def test_b7_http_api(st, gui, tmp_path):
    lab = Lab(st, gui, tmp_path)

    async def scenario():
        server = await gui.start_server(lab.ctl, 0)
        port = server.sockets[0].getsockname()[1]
        try:
            status, page = await request(port, "GET", "/")
            assert status == 200 and b"<title>DSA Station</title>" in page
            status, body = await request(port, "GET", "/api/status")
            assert status == 200 and json.loads(body)["mode"] == "stopped"
            status, body = await request(port, "POST", "/api/settings", {"level": 5, "ids": [4, 2]}, POST)
            assert status == 200 and json.loads(body)["settings"]["ids"] == [2, 4] and lab.ctl.settings.level == 5
            status, body = await request(port, "POST", "/api/settings", {"parallel": 9}, POST)
            assert status == 400 and "parallel" in json.loads(body)["error"]
            status, _ = await request(port, "POST", "/api/start", {}, POST)
            assert status == 200 and lab.ctl.mode == "running"
            status, _ = await request(port, "POST", "/api/stop", {"now": True}, POST)
            assert status == 200 and lab.ctl.mode == "stopped"
            lab.state.record_readout(advert(st, 7), st.ReadoutResult(7, finished=True))
            status, body = await request(port, "GET", "/api/beacons")
            data = json.loads(body)
            assert data["columns"][0] == "id" and data["rows"][0][0] == "7"
            status, body = await request(port, "POST", "/api/beacons/deactivate", {"id": 7, "deactivated": True}, POST)
            data = json.loads(body)
            col = data["columns"].index("deactivated")
            assert status == 200 and data["rows"][0][col] and lab.state.rows[7]["deactivated"]
            status, body = await request(port, "POST", "/api/beacons/deactivate", {"id": 7, "deactivated": False}, POST)
            assert status == 200 and json.loads(body)["rows"][0][col] == ""
            status, _ = await request(port, "POST", "/api/beacons/deactivate", {"id": 7, "deactivated": "yes"}, POST)
            assert status == 400
            status, _ = await request(port, "POST", "/api/beacons/deactivate", {"id": 99, "deactivated": True}, POST)
            assert status == 404
            status, _ = await request(port, "GET", "/nothing")
            assert status == 404
        finally:
            server.close()
            await server.wait_closed()

    run(lab, scenario)


@pytest.mark.parametrize("method, path, headers, expected", [
    ("POST", "/api/start", {"Content-Type": "text/plain"}, 403),  # no X-DSA-Station: a foreign page's simple POST
    ("POST", "/api/start", POST | {"Host": "evil.example:8154"}, 403),  # DNS rebinding
    ("GET", "/api/status", {"Host": "evil.example"}, 403),
    ("PUT", "/api/start", POST, 405),
    ("POST", "/api/beacons/deactivate", {"Content-Type": "text/plain"}, 403),
])
def test_b7_http_refuses_foreign_requests(st, gui, tmp_path, method, path, headers, expected):
    lab = Lab(st, gui, tmp_path)

    async def scenario():
        server = await gui.start_server(lab.ctl, 0)
        port = server.sockets[0].getsockname()[1]
        try:
            status, _ = await request(port, method, path, {}, headers)
            assert status == expected
            assert lab.ctl.mode == "stopped"
        finally:
            server.close()
            await server.wait_closed()

    run(lab, scenario)


def test_b7_http_listens_on_localhost_only(st, gui, tmp_path):
    lab = Lab(st, gui, tmp_path)

    async def scenario():
        server = await gui.start_server(lab.ctl, 0)
        try:
            assert {s.getsockname()[0] for s in server.sockets} == {"127.0.0.1"}
        finally:
            server.close()
            await server.wait_closed()

    run(lab, scenario)


def test_b7_page_uses_only_the_api_routes(gui):
    """The page talks to the station through the routes the server has."""
    page = gui.PAGE.read_text(encoding="utf-8")
    for route in ("/api/status", "/api/beacons", "/api/start", "/api/stop", "/api/settings", "/api/beacons/deactivate"):
        assert f'"{route}"' in page
    assert "X-DSA-Station" in page
    assert "http://" not in page and "https://" not in page, "the page loads nothing from outside"
