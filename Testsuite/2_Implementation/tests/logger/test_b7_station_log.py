"""B7 - laptop station, Q6 and S14: the station's own lines in the log
(start, settings, stop, deactivation) and the laptop clock check against an
NTP server. No Bluetooth adapter and no network needed (a local fake NTP
server). See 1_Specification/B_logger.md.
"""

from __future__ import annotations

import asyncio
import re
import socket
import threading
from types import SimpleNamespace

import pytest

from repo import STATION_DIR, dsa_station, load_module

STATION_LINE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}[+-]\d{2}:\d{2},ID: Station,Station: (.+)$")
NTP_EPOCH = 2208988800


@pytest.fixture(scope="module")
def st():
    return dsa_station()


@pytest.fixture(scope="module")
def gui(st):
    return load_module(STATION_DIR / "station_gui.py", "station_gui")


class Output:
    path = "dsa_test.log"

    def __init__(self):
        self.lines = []
        self.syncs = 0

    def write_message(self, message):
        self.lines += [(message.beacon_id, line) for line in message.output_lines]

    def sync(self):
        self.syncs += 1

    def station(self):
        return [line for beacon, line in self.lines if beacon == "Station"]


# --- the line ----------------------------------------------------------------

def test_b7_station_line_format(st, tmp_path):
    """Q6: a station line has the beacons' line format with ID `Station`."""
    import dsa_logger

    out = dsa_logger.LogOutput(tmp_path)
    out.open()
    try:
        st.log_station(out, "start, level 3")
    finally:
        out.close()
    (line,) = out.path.read_text(encoding="utf-8").splitlines()
    m = STATION_LINE_RE.match(line)
    assert m and m.group(1) == "start, level 3", line


def test_b7_station_version_is_a_commit_or_unknown(st):
    version = st.station_version()
    assert version == "unknown" or re.fullmatch(r"[0-9a-f]{7,}(-dirty)?", version), version


# --- command line: start and stop -----------------------------------------------

def run_main(st, monkeypatch, tmp_path, argv, outcome):
    """main() with run_station replaced by `outcome` and a clock check that
    answers at once."""
    async def fake_run_station(*args, **kwargs):
        await asyncio.sleep(0.2)  # the clock check at start runs meanwhile
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    monkeypatch.setattr(st, "run_station", fake_run_station)
    base = st.ClockCheck

    class QuickCheck(base):
        def __init__(self, output, server, **_kw):
            super().__init__(output, server, query=lambda _s: (0.0, 0.01), report=lambda _m: None)

    monkeypatch.setattr(st, "ClockCheck", QuickCheck)
    code = st.main(["--output-dir", str(tmp_path), *argv])
    (log,) = tmp_path.glob("dsa_*.log")
    lines = [STATION_LINE_RE.match(line) for line in log.read_text(encoding="utf-8").splitlines()]
    return code, [m.group(1) for m in lines if m]


def test_b7_cli_logs_start_and_readout_limit(st, monkeypatch, tmp_path):
    """Q6: start with every setting and the station's version; stop with
    its reason."""
    done = [SimpleNamespace(finished=True), SimpleNamespace(finished=True)]
    code, lines = run_main(st, monkeypatch, tmp_path, ["--level", "2", "--target", "44", "--readouts", "2",
                                                       "--parallel", "1"], done)
    assert code == 0
    assert re.fullmatch(r"file, log format 2, station \S+, host \S+, time zone .+ UTC[+-]\d\d:\d\d, level 2, "
                        r"target 44, types DSA,DSL, parallel 1, readouts 2", lines[0]), lines[0]
    assert re.fullmatch(r"start, version \S+, level 2, target 44, types DSA,DSL, parallel 1, readouts 2", lines[1])
    assert any(line.startswith("clock ") for line in lines), "S14: a clock check at start"
    assert lines[-1] == "stop (readout limit reached)"


def test_b7_cli_logs_no_beacon_ctrl_c_and_error(st, monkeypatch, tmp_path):
    _code, lines = run_main(st, monkeypatch, tmp_path / "a", [], [])
    assert lines[0].startswith("file, ") and lines[1].endswith("target any, types DSA,DSL, parallel 3, readouts unlimited")
    assert lines[-1] == "stop (no beacon to read out)"
    _code, lines = run_main(st, monkeypatch, tmp_path / "b", [], KeyboardInterrupt())
    assert lines[-1] == "stop (Ctrl+C)"
    code, lines = run_main(st, monkeypatch, tmp_path / "c", [], RuntimeError("no adapter"))
    assert code == 1 and lines[-1] == "stop (error: no adapter)"


# --- GUI: start, settings, stop, deactivation ---------------------------------

def test_b7_gui_logs_start_settings_stop_and_deactivation(st, gui, tmp_path):
    """Q6: one line per start, per real settings change, per stop and per
    (de)activation; nothing for a change to the same values."""
    out = Output()
    state = st.BeaconStateStore(tmp_path)
    state.record_advert(st.Advert("DSA", 5, 0, 0x01, -60, 5, 0))
    ctl = gui.StationController(out, state, gui.Settings())
    ctl.start()
    ctl.start()  # already running: no second line
    ctl.update({"level": 1})
    ctl.update({"level": 1})  # same values
    ctl.update({"mode": "ids", "ids": [7, 3]})
    ctl.deactivate({"id": 5, "deactivated": True})
    ctl.deactivate({"id": 5, "deactivated": False})
    ctl.stop()  # no readout running: stopped at once
    ctl.stop(now=True)  # already stopped: no line
    assert out.station() == [
        "Station: start, level 3, types DSA,DSL, beacons all, parallel 3",
        "Station: settings, level 1, types DSA,DSL, beacons all, parallel 3",
        "Station: settings, level 1, types DSA,DSL, beacons IDs 3,7, parallel 3",
        "Station: ID 5 deactivated",
        "Station: ID 5 activated",
        "Station: stop (after the current readouts)",
    ]
    assert ctl.mode == "stopped"


def test_b7_gui_snapshot_shows_the_clock(st, gui, tmp_path):
    out = Output()
    ctl = gui.StationController(out, st.BeaconStateStore(tmp_path), gui.Settings())
    assert ctl.snapshot()["clock"] is None
    ctl.clock_check = st.ClockCheck(out, "ntp.test", query=lambda _s: (-1.5, 0.02), report=lambda _m: None)
    asyncio.run(ctl.clock_check.check())
    clock = ctl.snapshot()["clock"]
    assert clock["laptop_ahead_s"] == pytest.approx(1.5) and "ntp.test" in clock["warning"]


# --- S14: the clock check -------------------------------------------------------

class FakeNtpServer:
    """Answers one SNTP request on 127.0.0.1 with fixed server times."""

    def __init__(self, receive, transmit, originate=None, mode=4, stratum=2):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.receive, self.transmit, self.originate = receive, transmit, originate
        self.mode, self.stratum = mode, stratum
        self.thread = threading.Thread(target=self.answer, daemon=True)
        self.thread.start()

    @staticmethod
    def ntp(t):
        t += NTP_EPOCH
        return int(t).to_bytes(4, "big") + int((t % 1) * 2**32).to_bytes(4, "big")

    def answer(self):
        self.sock.settimeout(5)
        request, client = self.sock.recvfrom(512)
        reply = bytearray(48)
        reply[0] = 0x20 | self.mode
        reply[1] = self.stratum
        reply[24:32] = self.originate if self.originate is not None else request[40:48]
        reply[32:40] = self.ntp(self.receive)
        reply[40:48] = self.ntp(self.transmit)
        self.sock.sendto(bytes(reply), client)
        self.sock.close()


def test_b7_ntp_offset_and_round_trip(st):
    """S14: offset ((t1 - t0) + (t2 - t3)) / 2 and round trip
    (t3 - t0) - (t2 - t1), RFC 4330."""
    t0, t3 = 1_800_000_000.0, 1_800_000_000.2
    t1, t2 = t0 + 2.55, t0 + 2.56  # server 2.5 s ahead, 50 ms each way, 10 ms inside
    server = FakeNtpServer(t1, t2)
    times = iter([t0, t3])
    offset, round_trip = st.ntp_query("127.0.0.1", server.port, timeout=2, clock=lambda: next(times))
    assert offset == pytest.approx(((t1 - t0) + (t2 - t3)) / 2, abs=1e-6)
    assert round_trip == pytest.approx(0.19, abs=1e-6)


@pytest.mark.parametrize("bad", [{"originate": bytes(8)}, {"mode": 3}, {"stratum": 0}])
def test_b7_ntp_rejects_an_unusable_answer(st, bad):
    """S14: an answer to another request, not from a server, or a
    kiss-of-death (stratum 0) is no time."""
    server = FakeNtpServer(1_800_000_000.0, 1_800_000_000.0, **bad)
    with pytest.raises(ValueError):
        st.ntp_query("127.0.0.1", server.port, timeout=2)


def test_b7_ntp_no_answer_is_an_oserror(st):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))  # never answers
    try:
        with pytest.raises(OSError):
            st.ntp_query("127.0.0.1", sock.getsockname()[1], timeout=0.2)
    finally:
        sock.close()


def test_b7_clock_check_lines_and_warning(st):
    """S14: `clock <laptop - server> s against <server> (round trip ...)`;
    a warning above 1 s and when no time came; a failed check is logged."""
    out, reports = Output(), []
    answers = iter([(0.5, 0.03), (-1.5, 0.02), socket.timeout(), OSError("unreachable")])

    def query(_server):
        a = next(answers)
        if isinstance(a, BaseException):
            raise a
        return a

    check = st.ClockCheck(out, "ntp.test", query=query, report=reports.append)
    for _ in range(4):
        asyncio.run(check.check())
    assert out.station() == [
        "Station: clock -0.500 s against ntp.test (round trip 0.030 s)",
        "Station: clock +1.500 s against ntp.test (round trip 0.020 s)",
        "Station: clock not checked (no answer from ntp.test)",
        "Station: clock not checked (unreachable from ntp.test)",
    ]
    assert reports == ["Warning: laptop clock +1.500 s against ntp.test",
                       "Warning: laptop clock not checked (no answer from ntp.test)",
                       "Warning: laptop clock not checked (unreachable from ntp.test)"]
    assert check.laptop_ahead_s is None and check.checked_at is not None


def test_b7_clock_check_repeats_every_interval(st):
    """S14: at start and then every interval until cancelled."""
    out = Output()
    calls = []
    check = st.ClockCheck(out, "ntp.test", interval_s=0.05, query=lambda s: calls.append(s) or (0.0, 0.01),
                          report=lambda _m: None)

    async def scenario():
        task = asyncio.create_task(check.run())
        await asyncio.sleep(0.18)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())
    assert 3 <= len(calls) <= 5, calls
    assert st.CLOCK_CHECK_INTERVAL_S == 3600 and st.CLOCK_WARN_S == 1.0


def test_b7_cli_logs_heartbeat_and_console_time(st, monkeypatch, tmp_path, capsys):
    """S8: the command-line station writes a heartbeat at start; Q2: every
    console line starts with the time."""
    _code, lines = run_main(st, monkeypatch, tmp_path, [], [])
    assert any(re.fullmatch(r"alive, running, readouts 0, contacts 0, connection failures 0", line)
               for line in lines), lines
    printed = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    timed = [line for line in printed if re.match(r"^\d{2}:\d{2}:\d{2} ", line)]
    assert timed, printed
    st.console("Reading ID 7")
    assert re.fullmatch(r"\d{2}:\d{2}:\d{2} Reading ID 7", capsys.readouterr().out.strip())


# --- Q2: verdict of a readout ----------------------------------------------------

def clean(st, **kw):
    fields = dict(contacts=10, reported_contacts=10, finished=True, firmware="2.0.0", param_set=1,
                  boot_count=4, reset_cause="1 (power-on)", discarded=0, address="C4:12:34:56:78:9A")
    fields.update(kw)
    return st.ReadoutResult(48, **fields)


def test_b7_verdict_ok_for_a_clean_readout(st):
    r = clean(st)
    assert r.problems() == [] and r.verdict() == "OK" and r.summary().endswith(", OK")
    assert clean(st, contacts=12).verdict() == "OK", "more than reported: recorded during the readout"
    assert st.ReadoutResult(5, finished=True).verdict() == "OK", "firmware 1.x: no header v2"


@pytest.mark.parametrize("kw, reason", [
    ({"finished": False, "idle_timeout": True}, "not finished (idle timeout)"),
    ({"finished": False, "disconnected_by_beacon": True}, "not finished (link lost)"),
    ({"finished": False}, "not finished (stopped)"),
    ({"contacts": 7}, "3 contacts fewer than reported"),
    ({"rejected": 2}, "2 invalid notifications"),
    ({"unacked": 1}, "1 batches without ack"),
    ({"discarded": 500}, "500 contacts discarded"),
    ({"reset_cause": "3 (watchdog)"}, "reset watchdog"),
    ({"reset_cause": "4 (software)"}, "reset software"),
    ({"reset_cause": "6 (brownout)"}, "reset brownout"),
])
def test_b7_verdict_reasons(st, kw, reason):
    r = clean(st, **kw)
    assert r.problems() == [reason]
    assert r.summary().endswith(f", CHECK: {reason}")


def test_b7_verdict_not_finished_skips_the_contact_comparison(st):
    assert clean(st, finished=False, contacts=3).problems() == ["not finished (stopped)"]


def test_b7_verdict_joins_several_reasons(st):
    r = clean(st, rejected=1, discarded=5)
    assert r.verdict() == "CHECK: 1 invalid notifications; 5 contacts discarded"


def test_b7_verdict_reset_only_on_a_new_boot(st):
    r = clean(st, reset_cause="3 (watchdog)", boot_count=4)
    assert r.problems(previous_boot=3) == ["reset watchdog"]
    assert r.problems(previous_boot=None) == ["reset watchdog"], "unknown beacon: report it"
    assert r.problems(previous_boot=4) == [], "the same boot as the last readout"
    assert clean(st, reset_cause="2 (pin)").problems(previous_boot=1) == []


def test_b7_previous_boot_from_the_state_file(st, tmp_path):
    store = st.BeaconStateStore(tmp_path)
    assert st.previous_boot(None, 48) is None and st.previous_boot(store, 48) is None
    store.record_readout(st.Advert("DSA", 48, 0, 0x01, -60, None), clean(st, boot_count=9))
    assert st.previous_boot(store, 48) == 9


def test_b7_cli_loop_reports_reset_once_per_boot(st, tmp_path):
    """Q2 in run_station: the watchdog reset is a CHECK at the first readout
    of the boot only (boot count from Last_Beacon_State.log)."""
    store = st.BeaconStateStore(tmp_path)
    store.record_readout(st.Advert("DSA", 48, 0, 0x01, -60, None), clean(st, boot_count=3))
    r = clean(st, reset_cause="3 (watchdog)")
    first = r.summary(st.previous_boot(store, 48))
    store.record_readout(st.Advert("DSA", 48, 0, 0x01, -60, None), r)
    second = r.summary(st.previous_boot(store, 48))
    assert first.endswith("CHECK: reset watchdog") and second.endswith(", OK")


def test_b7_gui_marks_readouts_to_check(st, gui, tmp_path):
    """Q2: the snapshot counts the readouts with CHECK of the last 10 min."""
    out = Output()
    ctl = gui.StationController(out, st.BeaconStateStore(tmp_path), gui.Settings())
    ctl._ended(st.Advert("DSA", 1, 0, 0x01, -60, None), clean(st))
    ctl._ended(st.Advert("DSA", 2, 0, 0x01, -60, None), clean(st, contacts=4))
    finished = [text for _t, text in ctl.finished]
    assert finished[0].endswith("CHECK: 6 contacts fewer than reported") and finished[1].endswith(", OK")
    assert ctl.snapshot()["load"]["to_check_last_10_min"] == 1
    page = (STATION_DIR / "station_gui.html").read_text(encoding="utf-8")
    assert ", CHECK: " in page and "to_check_last_10_min" in page


# --- S8: heartbeat -------------------------------------------------------------

class WallClock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def test_b7_heartbeat_line_and_counts(st):
    """S8: `alive, <state>, readouts N, contacts N, connection failures N`,
    counts since the previous line."""
    out, wall = Output(), WallClock()
    hb = st.Heartbeat(out, lambda: "running, links 1/3", wall=wall)
    hb.beat()
    hb.record(SimpleNamespace(contacts=100))
    hb.record(SimpleNamespace(contacts=23))
    hb.failure()
    wall.t += 60
    hb.beat()
    wall.t += 60
    hb.beat()
    assert out.station() == [
        "Station: alive, running, links 1/3, readouts 0, contacts 0, connection failures 0",
        "Station: alive, running, links 1/3, readouts 2, contacts 123, connection failures 1",
        "Station: alive, running, links 1/3, readouts 0, contacts 0, connection failures 0",
    ]
    assert out.syncs == 3, "each line is on the disk at once"
    assert st.HEARTBEAT_INTERVAL_S == 60


def test_b7_heartbeat_resumed_after_a_gap(st):
    """S8: more than two intervals of wall-clock time without a line (laptop
    asleep) first gives `resumed, no heartbeat for N s`."""
    out, wall = Output(), WallClock()
    hb = st.Heartbeat(out, wall=wall)
    hb.beat()
    wall.t += 120  # two intervals: late, but no gap yet
    hb.beat()
    wall.t += 3412
    hb.beat()
    assert out.station() == [
        "Station: alive, running, readouts 0, contacts 0, connection failures 0",
        "Station: alive, running, readouts 0, contacts 0, connection failures 0",
        "Station: resumed, no heartbeat for 3412 s",
        "Station: alive, running, readouts 0, contacts 0, connection failures 0",
    ]


def test_b7_heartbeat_repeats_until_cancelled(st):
    out = Output()
    hb = st.Heartbeat(out, interval_s=0.05)

    async def scenario():
        task = asyncio.create_task(hb.run())
        await asyncio.sleep(0.18)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return len(out.station())

    count = asyncio.run(scenario())
    assert 3 <= count <= 5 and len(out.station()) == count, "no line after cancel"


def test_b7_heartbeat_write_failure_is_reported_and_retried(st):
    class Broken(Output):
        fail = True

        def write_message(self, message):
            if Broken.fail:
                Broken.fail = False
                raise OSError("disk full")
            super().write_message(message)

    out, reports = Broken(), []
    hb = st.Heartbeat(out, interval_s=0.03, report=reports.append)

    async def scenario():
        task = asyncio.create_task(hb.run())
        await asyncio.sleep(0.08)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())
    assert reports == ["Error writing the heartbeat: disk full"] and out.station()


def test_b7_heartbeat_counts_in_the_cli_loop(st, monkeypatch):
    """S8: run_station counts its readouts and failed connections into the
    heartbeat and shows its links."""
    out = Output()
    hb = st.Heartbeat(out)
    results = [clean(st, contacts=5)]

    class Link:
        def __init__(self, device):
            self.device = device

        async def __aenter__(self):
            if self.device == "bad":
                raise OSError("connect failed")
            return self

        async def __aexit__(self, *exc):
            pass

    adverts = [st.Advert("DSA", 1, 0, 0x05, -60, "bad"), st.Advert("DSA", 2, 0, 0x05, -60, "good")]

    async def fake_scan(*_a, **_kw):
        return adverts.pop(0) if adverts else None

    async def fake_read(link, advert, output, **_kw):
        return results.pop(0)

    monkeypatch.setattr(st, "scan_for_beacon", fake_scan)
    monkeypatch.setattr(st, "read_beacon", fake_read)
    monkeypatch.setattr(st, "RETRY_DELAY_S", 0.0)
    asyncio.run(st.run_station(out, link_factory=Link, report=lambda _m: None, parallel=2, heartbeat=hb))
    assert hb.state() == "running, links 0/2"
    hb.beat()
    assert out.station()[-1] == "Station: alive, running, links 0/2, readouts 1, contacts 5, connection failures 1"


def test_b7_gui_heartbeat_state(st, gui, tmp_path):
    """S8: the GUI's heartbeat names its mode (also while stopped), the
    links, the beacons in range and a scanner error."""
    ctl = gui.StationController(Output(), st.BeaconStateStore(tmp_path), gui.Settings())
    assert ctl.heartbeat_state() == "stopped, links 0/3, in range 0"
    ctl.start()
    ctl.scanner_error = "OSError('Bluetooth off')"
    assert ctl.heartbeat_state() == "running, links 0/3, in range 0, scanner error: OSError('Bluetooth off')"



# --- Q3: file header and daily files ---------------------------------------------

def test_b7_file_header(st, monkeypatch):
    monkeypatch.setattr(st.socket, "gethostname", lambda: "STATION-LAPTOP")
    text = st.file_header("abc1234", "level 3, types DSA,DSL")
    assert re.fullmatch(r"file, log format 2, station abc1234, host STATION-LAPTOP, time zone .+ UTC[+-]\d\d:\d\d, "
                        r"level 3, types DSA,DSL", text), text
    assert st.file_header("abc1234", "x", st.Path("dsa_20261215_0713.log")).endswith(
        ", continued from dsa_20261215_0713.log")
    from datetime import datetime, timedelta, timezone as tz
    assert st.time_zone_text(datetime(2026, 12, 15, 12, tzinfo=tz(timedelta(hours=1)))).endswith("UTC+01:00")


def test_b7_daily_log_switches_with_header_and_continued_lines(st, tmp_path):
    """Q3: the station's log starts every file with `Station: file, ...`
    (settings of that moment) and ends a day with `continued in <file>`."""
    from datetime import datetime

    t = [datetime(2026, 12, 15, 23, 59, 0).timestamp()]
    settings = ["level 3"]
    out = st.daily_log(tmp_path, lambda: settings[0], "abc1234", clock=lambda: t[0])
    out.open()
    first = out.path
    st.log_station(out, "alive, running")
    settings[0] = "level 5"
    t[0] = datetime(2026, 12, 16, 0, 0, 30).timestamp()
    st.log_station(out, "alive, running")
    out.close()

    def texts(path):
        return [STATION_LINE_RE.match(line).group(1) for line in path.read_text(encoding="utf-8").splitlines()]

    old, new = texts(first), texts(out.path)
    assert old[0].startswith("file, log format 2, station abc1234,") and old[0].endswith("level 3")
    assert old[1:] == ["alive, running", f"continued in {out.path.name}"]
    assert new[0].endswith(f"level 5, continued from {first.name}") and new[1:] == ["alive, running"]


def test_b7_gui_log_file_follows_the_switch(st, gui, tmp_path):
    from datetime import datetime

    t = [datetime(2026, 12, 15, 23, 59, 0).timestamp()]
    out = st.daily_log(tmp_path, lambda: "level 3", "abc1234", clock=lambda: t[0])
    ctl = gui.StationController(out, st.BeaconStateStore(tmp_path), gui.Settings())
    out.open()
    before = ctl.snapshot()["log_file"]
    t[0] = datetime(2026, 12, 16, 0, 0, 30).timestamp()
    ctl.log("start, level 3")
    out.close()
    assert before.endswith("dsa_20261215_2359.log") and ctl.snapshot()["log_file"].endswith("dsa_20261216_0000.log")
