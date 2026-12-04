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
    assert re.fullmatch(r"start, version \S+, level 2, target 44, types DSA,DSL, parallel 1, readouts 2", lines[0])
    assert any(line.startswith("clock ") for line in lines), "S14: a clock check at start"
    assert lines[-1] == "stop (readout limit reached)"


def test_b7_cli_logs_no_beacon_ctrl_c_and_error(st, monkeypatch, tmp_path):
    _code, lines = run_main(st, monkeypatch, tmp_path / "a", [], [])
    assert lines[0].endswith("target any, types DSA,DSL, parallel 3, readouts unlimited")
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
