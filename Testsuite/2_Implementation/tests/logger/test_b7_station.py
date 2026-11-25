"""B7 - dsa_station (Base and logger on the laptop, Release 2.0 Q10/B8):
advertisement filter, readout over a fake BLE link, ack only after the
batch is on the disk, the log format of dsa_logger. No Bluetooth adapter
needed. See 1_Specification/B_logger.md.
"""

from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace

import pytest

import frames
from repo import dsa_station

LINE_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},ID: (\d{1,3}),(.+)$")


@pytest.fixture(scope="module")
def st():
    return dsa_station()


def mfg(beacon_id: int, radio: int, network: int) -> dict[int, bytes]:
    """bleak's view of the 3-byte manufacturer data: two bytes as company ID."""
    return {beacon_id | (radio << 8): bytes([network])}


def advert(st, beacon_id=48, radio=0x20, network=0x05):
    return st.Advert("DSA", beacon_id, radio, network, -60, object())


class Events:
    def __init__(self):
        self.log = []


class FakeOutput:
    """LogOutput stand-in that records writes and syncs in order."""

    def __init__(self, events):
        self.events = events
        self.lines = []

    def write_message(self, message):
        for line in message.output_lines:
            self.lines.append((message.beacon_id, line))
        self.events.log.append(("write", message.flag_value))

    def sync(self):
        self.events.log.append(("sync",))


WAITS_FOR_ACK = (frames.FLAG_DATA, frames.FLAG_SELF_REPORT, frames.FLAG_ECO_LOG)


class FakeLink:
    """A beacon on the other side of a link. On "st" it sends `script` in
    order, as the beacon does (nus.c): after a batch it waits for the ack,
    any other notification (TIME_CONTACTS_VOLTAGE) is followed at once by
    the next one; "finished" comes after the last ack."""

    def __init__(self, events, script, drop_after=None, fail_ack=False, silent=False):
        self.events = events
        self.script = list(script)
        self.drop_after = drop_after  # the beacon drops the link after this many notifications
        self.fail_ack = fail_ack
        self.silent = silent
        self.disconnected = asyncio.Event()
        self.sent = 0
        self.callback = None
        self.disconnect_calls = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        pass

    async def start_notify(self, uuid, callback):
        self.callback = callback

    def _send(self):
        while self.script:
            if self.drop_after is not None and self.sent >= self.drop_after:
                self.disconnected.set()
                return
            note = self.script.pop(0)
            self.sent += 1
            self.events.log.append(("notify", note[0]))
            asyncio.get_running_loop().call_soon(self.callback, None, bytearray(note))
            if note[0] in WAITS_FOR_ACK or note[0] == frames.FLAG_CONTROL:
                return

    async def write_gatt_char(self, uuid, data, response):
        data = bytes(data)
        if data == b"st":
            self.events.log.append(("start",))
            if not self.silent:
                self._send()
            return
        if self.fail_ack or self.disconnected.is_set():
            raise OSError("not connected")
        self.events.log.append(("ack", data))
        self._send()

    async def disconnect(self):
        self.disconnect_calls += 1
        self.disconnected.set()


def transfer(contacts=3):
    """A readout as the beacon sends it: TCV, batches, "finished"."""
    data = [(i, 100 + i, 50) for i in range(contacts)]
    return [frames.time_contacts_voltage(1234, contacts, 3000), frames.data(data),
            frames.self_reports([7, 8]), frames.eco_log([(1, 2)]), frames.finished()]


def run_readout(st, link, adv=None, idle_timeout=1.0):
    out = FakeOutput(link.events)
    result = asyncio.run(st.read_beacon(link, adv or advert(st), out, idle_timeout=idle_timeout))
    return result, out


# --- advertisement filter -------------------------------------------------

def test_b7_parse_advert_reads_id_and_status(st):
    a = st.parse_advert("DSA", mfg(48, 0x20, 0x15), -70, "dev")
    assert (a.beacon_id, a.radio_status, a.network_status, a.level, a.rssi) == (48, 0x20, 0x15, 5, -70)


@pytest.mark.parametrize("name, data", [
    ("DSZ", mfg(48, 0, 5)),  # Control advertisement
    (None, mfg(48, 0, 5)),
    ("DSA", {}),
    ("DSA", {48: b""}),  # 2 bytes
    ("DSA", {48: b"\x05\x00"}),  # 4 bytes
])
def test_b7_parse_advert_rejects_others(st, name, data):
    assert st.parse_advert(name, data, -70, "dev") is None


def test_b7_dsl_is_accepted(st):
    assert st.parse_advert("DSL", mfg(200, 0, 3), -70, "dev").beacon_id == 200


@pytest.mark.parametrize("network, level, target, expected", [
    (0x03, 3, None, True),
    (0x02, 3, None, False),
    (0x87, 3, None, True),  # eco bit and battery do not count as level
    (0x70, 1, None, False),
    (0x05, 1, 48, True),
    (0x05, 1, 49, False),
])
def test_b7_should_read(st, network, level, target, expected):
    assert st.should_read(advert(st, 48, 0, network), level, target) is expected


# --- readout ---------------------------------------------------------------

def test_b7_full_readout_log_lines(st):
    link = FakeLink(Events(), transfer(3))
    result, out = run_readout(st, link)
    assert result.finished and result.contacts == 3 and result.self_reports == 2 and result.eco_sessions == 1
    assert result.reported_contacts == 3 and result.rejected == 0 and result.unacked == 0
    lines = [line for _id, line in out.lines]
    assert lines == ["Status: 32", "Current Timer: 1234", "Contact Count: 3", "Voltage: 3000",
                     "ID2: 0, Timer: 100, RSSI: -50", "ID2: 1, Timer: 101, RSSI: -50",
                     "ID2: 2, Timer: 102, RSSI: -50", "Self-report time: 7", "Self-report time: 8",
                     "Eco Session Enter: 1, Leave: 2", "Transfer complete. Disconnecting"]
    assert {beacon for beacon, _line in out.lines} == {"48"}, "ID1 comes from the advertisement"
    assert link.disconnect_calls == 1, "the station ends the link after finished"


def test_b7_acks_match_batches(st):
    link = FakeLink(Events(), transfer(3))
    run_readout(st, link)
    acks = [e[1] for e in link.events.log if e[0] == "ack"]
    assert acks == [bytes([0xAC, frames.FLAG_DATA, 3]), bytes([0xAC, frames.FLAG_SELF_REPORT, 2]),
                    bytes([0xAC, frames.FLAG_ECO_LOG, 1])]


def test_b7_batch_is_on_disk_before_its_ack(st):
    link = FakeLink(Events(), transfer(3))
    run_readout(st, link)
    log = link.events.log
    for i, event in enumerate(log):
        if event[0] == "ack":
            flag = event[1][1]
            write = max(j for j, e in enumerate(log[:i]) if e == ("write", flag))
            assert ("sync",) in log[write:i], f"ack of flag {flag} before the sync of its lines: {log}"


def test_b7_status_line_comes_before_start(st):
    link = FakeLink(Events(), transfer(1))
    run_readout(st, link)
    log = link.events.log
    assert log.index(("write", frames.FLAG_CONNECT_STATUS)) < log.index(("start",))


def test_b7_empty_data_batch_is_acked_without_lines(st):
    link = FakeLink(Events(), [frames.data([]), frames.finished()])
    result, out = run_readout(st, link)
    assert result.finished and result.contacts == 0
    assert ("ack", bytes([0xAC, frames.FLAG_DATA, 0])) in link.events.log
    assert [line for _i, line in out.lines] == ["Status: 32", "Transfer complete. Disconnecting"]


@pytest.mark.parametrize("bad", [
    bytes([frames.FLAG_DATA, 2]) + bytes(5),  # count 2, one record (truncated)
    bytes([frames.FLAG_DATA]),  # no count
    bytes([0x42, 1, 2, 3]),  # unknown flag
])
def test_b7_invalid_notification_is_neither_logged_nor_acked(st, bad):
    link = FakeLink(Events(), [bad])
    result, out = run_readout(st, link, idle_timeout=0.5)
    assert result.rejected == 1 and not result.finished
    assert not [e for e in link.events.log if e[0] == "ack"]
    assert [line for _i, line in out.lines] == ["Status: 32"]


def test_b7_link_lost_mid_transfer(st):
    """The beacon drops the link after the data batch: what arrived is
    logged; the rest stays on the beacon."""
    link = FakeLink(Events(), transfer(3), drop_after=2)
    result, out = run_readout(st, link)
    assert result.disconnected_by_beacon and not result.finished
    assert result.contacts == 3
    assert not any("Self-report" in line for _i, line in out.lines)


def test_b7_ack_failure_is_counted_as_unacked(st):
    link = FakeLink(Events(), transfer(3), fail_ack=True)
    result, out = run_readout(st, link)
    assert result.unacked == 1 and result.disconnected_by_beacon and not result.finished
    assert sum("ID2:" in line for _i, line in out.lines) == 3, "logged before the ack was tried"


def test_b7_idle_timeout_ends_the_link(st):
    link = FakeLink(Events(), transfer(1), silent=True)
    result, _out = run_readout(st, link, idle_timeout=0.5)
    assert result.idle_timeout and not result.finished
    assert link.disconnect_calls == 1


def test_b7_summary_line(st):
    link = FakeLink(Events(), transfer(3))
    result, _out = run_readout(st, link)
    text = result.summary()
    assert text.startswith("ID 48: 3 contacts, of 3 reported, 2 self-reports, 1 eco sessions")
    assert text.endswith("finished")


# --- scan and station loop -------------------------------------------------

class FakeScanner:
    """BleakScanner stand-in: replays advertisements to the callback."""

    rounds: list = []

    def __init__(self, callback):
        self.callback = callback

    async def __aenter__(self):
        adverts = FakeScanner.rounds.pop(0) if FakeScanner.rounds else []
        for name, data in adverts:
            self.callback("dev", SimpleNamespace(local_name=name, manufacturer_data=data, rssi=-60))
        return self

    async def __aexit__(self, *exc):
        pass


def test_b7_scan_returns_first_matching_beacon(st):
    FakeScanner.rounds = [[("DSA", mfg(10, 0, 1)), ("DSZ", mfg(11, 0, 9)), ("DSA", mfg(12, 0, 4))]]
    a = asyncio.run(st.scan_for_beacon(3, None, timeout=0.5, scanner_factory=FakeScanner))
    assert a.beacon_id == 12


def test_b7_scan_times_out(st):
    FakeScanner.rounds = [[("DSA", mfg(10, 0, 1))]]
    assert asyncio.run(st.scan_for_beacon(3, None, timeout=0.2, scanner_factory=FakeScanner)) is None


def test_b7_station_reads_beacons_in_turn_and_retries_failed_connects(st, monkeypatch):
    monkeypatch.setattr(st, "RETRY_DELAY_S", 0.0)
    FakeScanner.rounds = [[("DSA", mfg(1, 0, 5))], [("DSA", mfg(1, 0, 5))], [("DSA", mfg(2, 0, 5))]]
    events = Events()
    attempts = []

    def factory(device):
        attempts.append(device)
        if len(attempts) == 1:
            raise OSError("Der Vorgang wurde durch den Benutzer abgebrochen")
        return FakeLink(events, transfer(2))

    out = FakeOutput(events)
    messages = []
    results = asyncio.run(st.run_station(out, level=3, readouts=2, scan_timeout=0.5, link_factory=factory,
                                         scanner_factory=FakeScanner, report=messages.append))
    assert [r.beacon_id for r in results] == [1, 2] and all(r.finished for r in results)
    assert any("connection failed" in m for m in messages)
    assert sum(line == "Transfer complete. Disconnecting" for _i, line in out.lines) == 2


def test_b7_log_file_format_and_sync(st, tmp_path):
    """With the real LogOutput: the line format of B4, and sync() works."""
    import dsa_logger

    out = dsa_logger.LogOutput(tmp_path)
    out.open()
    try:
        asyncio.run(st.read_beacon(FakeLink(Events(), transfer(2)), advert(st, 7), out, idle_timeout=1.0))
    finally:
        out.close()
    lines = out.path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 10
    assert all(LINE_RE.match(line) and LINE_RE.match(line).group(1) == "7" for line in lines)
    assert lines[0].endswith(",Status: 32") and lines[-1].endswith(",Transfer complete. Disconnecting")
