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

LINE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}[+-]\d{2}:\d{2},ID: (\d{1,3}),(.+)$")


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
    assert a.param_version is None, "3 bytes: firmware 1.x, no parameter-set version"


def test_b7_parse_advert_reads_the_parameter_set_version(st):
    """Release 2.0 (Q10): a 4th byte, the version of the parameter set."""
    a = st.parse_advert("DSA", {48 | (0x20 << 8): bytes([0x15, 7])}, -70, "dev")
    assert (a.beacon_id, a.level, a.param_version) == (48, 5, 7)


@pytest.mark.parametrize("name, data", [
    ("DSZ", mfg(48, 0, 5)),  # Control advertisement
    (None, mfg(48, 0, 5)),
    ("DSA", {}),
    ("DSA", {48: b""}),  # 2 bytes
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


@pytest.mark.parametrize("radio, network, level, target, expected", [
    (0x80, 0x00, 3, None, True),   # level 0 with a pending self-report (S12)
    (0xA4, 0x31, 7, None, True),   # other status bits do not hide it
    (0x7F, 0x00, 3, None, False),  # bits 0-6 are not the pending bit
    (0x80, 0x00, 3, 49, False),    # the target still applies
    (0x80, 0x00, 3, 48, True),
])
def test_b7_should_read_pending_self_report(st, radio, network, level, target, expected):
    assert st.should_read(advert(st, 48, radio, network), level, target) is expected


def test_b7_parse_advert_pending_self_report(st):
    assert st.parse_advert("DSA", mfg(48, 0x80, 0x00), -60, "dev").self_report_pending is True
    assert st.parse_advert("DSA", mfg(48, 0x7F, 0x07), -60, "dev").self_report_pending is False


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
                     "Eco Session Enter: 1, Leave: 2",
                     "Transfer complete. Disconnecting. Received contacts: 3, self-reports: 2, self-report cancels: 0, eco sessions: 1"]
    assert {beacon for beacon, _line in out.lines} == {"48"}, "ID1 comes from the advertisement"
    assert link.disconnect_calls == 1, "the station ends the link after finished"


def test_b7_transfer_complete_counts_only_this_readout(st):
    """Q1: the counts in `Transfer complete` are those received since this
    readout's `Status` line, not a running total of the session."""
    out = FakeOutput(Events())
    for contacts in (5, 2):
        asyncio.run(st.read_beacon(FakeLink(out.events, transfer(contacts)), advert(st), out, idle_timeout=1.0))
    ends = [line for _i, line in out.lines if line.startswith("Transfer complete")]
    assert ends == ["Transfer complete. Disconnecting. Received contacts: 5, self-reports: 2, self-report cancels: 0, eco sessions: 1",
                    "Transfer complete. Disconnecting. Received contacts: 2, self-reports: 2, self-report cancels: 0, eco sessions: 1"]


def test_b7_transfer_complete_prefix_is_the_decoders_line(st):
    """Q1: the line starts with the decoder's `Transfer complete` line, so a
    reader that looks for that prefix finds old and new readouts alike."""
    import dsa_logger

    decoded = dsa_logger.parse_payload(frames.FLAG_CONTROL, frames.finished()[1:], frames.finished())
    assert st.transfer_complete_line(st.ReadoutResult(1)).startswith(decoded[0] + ". ")


def test_b7_self_report_v2_counts_reports_and_cancels(st):
    """Q13: flag 0x0B is logged, acked with its own flag and counted as
    self-reports and cancels in `Transfer complete`."""
    link = FakeLink(Events(), [frames.time_contacts_voltage(1234, 0, 3000),
                               frames.self_reports_v2([(frames.KIND_REPORT, 7), (frames.KIND_CANCEL, 7),
                                                       (frames.KIND_REPORT, 9)]),
                               frames.finished()])
    result, out = run_readout(st, link)
    assert result.finished and result.self_reports == 2 and result.self_report_cancels == 1
    lines = [line for _id, line in out.lines]
    assert lines[-4:] == ["Self-report time: 7", "Self-report cancelled: 7", "Self-report time: 9",
                          "Transfer complete. Disconnecting. Received contacts: 0, self-reports: 2, "
                          "self-report cancels: 1, eco sessions: 0"]
    acks = [e[1] for e in link.events.log if e[0] == "ack"]
    assert acks == [bytes([0xAC, frames.FLAG_SELF_REPORT_V2, 3])]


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
    assert [line for _i, line in out.lines] == [
        "Status: 32", "Transfer complete. Disconnecting. Received contacts: 0, self-reports: 0, self-report cancels: 0, eco sessions: 0"]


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


def test_b7_readout_with_header_v2(st):
    """S6: a beacon from 2.0 sends 0x05 and then header v2; the station logs
    the new fields once and keeps them in the result."""
    data = [(i, 100 + i, 50) for i in range(2)]
    notes = [frames.time_contacts_voltage(1234, 2, 3000),
             frames.header_v2(1234, 2, 3000, boot_count=7, reset_cause=3, discarded=12, version=(2, 0, 1),
                              address=bytes.fromhex("C4123456789A"), param_set=4),
             frames.data(data), frames.finished()]
    link = FakeLink(Events(), notes)
    result, out = run_readout(st, link)
    lines = [line for _id, line in out.lines]
    assert lines[:10] == ["Status: 32", "Current Timer: 1234", "Contact Count: 2", "Voltage: 3000",
                         "Boot Count: 7", "Reset Cause: 3 (watchdog)", "Contacts Discarded: 12",
                         "Firmware: 2.0.1", "Address: C4:12:34:56:78:9A",
                          "Parameter Set: 4"]
    assert result.finished and result.contacts == 2 and result.uptime_s == 1234
    assert (result.boot_count, result.reset_cause, result.discarded, result.firmware, result.address,
            result.param_set) == (7, "3 (watchdog)", 12, "2.0.1", "C4:12:34:56:78:9A", 4)
    text = result.summary()
    assert "firmware 2.0.1, parameter set 4, boot 7, reset 3 (watchdog)" in text and "12 contacts discarded" in text


def test_b7_summary_line(st):
    link = FakeLink(Events(), transfer(3))
    result, _out = run_readout(st, link)
    text = result.summary()
    assert text.startswith("ID 48: 3 contacts, of 3 reported, 2 self-reports, 0 cancelled, 1 eco sessions")
    assert text.endswith("finished, OK")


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
    assert sum(line.startswith("Transfer complete. Disconnecting") for _i, line in out.lines) == 2



def test_b7_readout_limit_survives_a_failed_connect(st, monkeypatch):
    """G25 (2026-12-03): with readouts=1, a connection Windows aborts held
    its link during RETRY_DELAY_S and counted as the outstanding readout, so
    the run ended without a result. The station must try again."""
    monkeypatch.setattr(st, "RETRY_DELAY_S", 0.05)
    FakeScanner.rounds = [[("DSA", mfg(1, 0, 5))], [("DSA", mfg(1, 0, 5))]]
    events = Events()
    attempts = []

    def factory(device):
        attempts.append(device)
        if len(attempts) == 1:
            raise OSError("Der Vorgang wurde durch den Benutzer abgebrochen")
        return FakeLink(events, transfer(2))

    results = asyncio.run(st.run_station(FakeOutput(events), level=3, target=1, readouts=1, scan_timeout=0.5,
                                         link_factory=factory, scanner_factory=FakeScanner,
                                         report=lambda _m: None))
    assert len(attempts) == 2
    assert [r.beacon_id for r in results] == [1] and results[0].finished

# --- parallel readouts (S23) -----------------------------------------------

class SlowLink(FakeLink):
    """A FakeLink that answers each ack only after `delay` seconds (the
    connection interval), so several links overlap. It records into a
    shared `lab` which links are open at the same time and which ack
    followed which sync."""

    def __init__(self, lab, beacon_id, script, delay=0.002, **kw):
        super().__init__(lab.events, script, **kw)
        self.lab = lab
        self.beacon_id = beacon_id
        self.delay = delay

    async def __aenter__(self):
        self.lab.open.append(self.beacon_id)
        self.lab.max_open = max(self.lab.max_open, len(self.lab.open))
        self.lab.max_same = max(self.lab.max_same, self.lab.open.count(self.beacon_id))
        return self

    async def __aexit__(self, *exc):
        self.lab.open.remove(self.beacon_id)

    async def write_gatt_char(self, uuid, data, response):
        if bytes(data) != b"st":
            synced = getattr(self.lab.output, "synced", lambda _b: None)
            self.lab.acks.append((str(self.beacon_id), bytes(data)[1], synced(str(self.beacon_id))))
        await asyncio.sleep(self.delay)
        await super().write_gatt_char(uuid, data, response)


class SyncedOutput(FakeOutput):
    """FakeOutput that knows, per beacon, whether its last write is synced."""

    def __init__(self, events):
        super().__init__(events)
        self.last_write: dict[str, tuple[int, bool]] = {}

    def write_message(self, message):
        super().write_message(message)
        self.last_write[message.beacon_id] = (message.flag_value, False)

    def sync(self):
        super().sync()
        self.last_write = {b: (f, True) for b, (f, _s) in self.last_write.items()}

    def synced(self, beacon):
        return self.last_write.get(beacon)


class ParallelLab:
    def __init__(self):
        self.events = Events()
        self.output = SyncedOutput(self.events)
        self.open: list[int] = []
        self.max_open = 0
        self.max_same = 0
        self.acks: list = []
        self.links: dict[int, list] = {}


class ManyScanner:
    """Every scan sees all `ids` at once (level 5), in this order."""

    ids: list[int] = []

    def __init__(self, callback):
        self.callback = callback

    async def __aenter__(self):
        for beacon_id in ManyScanner.ids:
            self.callback(beacon_id, SimpleNamespace(local_name="DSA", manufacturer_data=mfg(beacon_id, 0, 5),
                                                     rssi=-60))
        return self

    async def __aexit__(self, *exc):
        pass


def big_transfer(beacon_id, batches=20, per_batch=48):
    data = [frames.data([(beacon_id, b * per_batch + i, 50) for i in range(per_batch)]) for b in range(batches)]
    return [frames.time_contacts_voltage(1234, batches * per_batch, 3000), *data, frames.finished()]


def run_parallel(st, lab, ids, parallel, readouts, **kw):
    ManyScanner.ids = list(ids)

    def factory(device):
        link = SlowLink(lab, device, big_transfer(device), **kw)
        lab.links.setdefault(device, []).append(link)
        return link

    return asyncio.run(st.run_station(lab.output, level=3, readouts=readouts, scan_timeout=0.3,
                                      link_factory=factory, scanner_factory=ManyScanner,
                                      report=lambda _m: None, parallel=parallel))


def test_b7_parallel_readouts_overlap_and_lose_nothing(st):
    """Three beacons on three links at the same time: every contact of each
    is in the log, in its order, under its own ID."""
    lab = ParallelLab()
    results = run_parallel(st, lab, [1, 2, 3], parallel=3, readouts=3)
    assert sorted(r.beacon_id for r in results) == [1, 2, 3] and all(r.finished for r in results)
    assert lab.max_open == 3, f"the links did not overlap (at most {lab.max_open} open)"
    for beacon_id in (1, 2, 3):
        timers = [int(line.split("Timer: ")[1].split(",")[0]) for b, line in lab.output.lines
                  if b == str(beacon_id) and line.startswith("ID2:")]
        assert timers == list(range(20 * 48)), f"beacon {beacon_id}: contacts lost, doubled or reordered"
    ids = {b for b, _line in lab.output.lines}
    assert ids == {"1", "2", "3"}


def test_b7_parallel_every_ack_follows_the_sync_of_its_own_batch(st):
    lab = ParallelLab()
    run_parallel(st, lab, [1, 2, 3], parallel=3, readouts=3)
    assert len(lab.acks) == 3 * 20
    for beacon, flag, last in lab.acks:
        assert last == (flag, True), f"beacon {beacon}: ack of flag {flag} while its last write was {last}"


def test_b7_parallel_never_reads_a_beacon_twice_at_once(st):
    """The scan keeps seeing beacon 1 while it is read; with four links free
    it must still be on one link only."""
    lab = ParallelLab()
    results = run_parallel(st, lab, [1], parallel=4, readouts=3)
    assert lab.max_same == 1 and lab.max_open == 1
    assert [r.beacon_id for r in results] == [1, 1, 1], "read again only after the previous readout ended"


def test_b7_parallel_limit_is_kept(st):
    lab = ParallelLab()
    run_parallel(st, lab, [1, 2, 3, 4, 5], parallel=2, readouts=5)
    assert lab.max_open == 2


def test_b7_parallel_does_not_start_more_than_the_readouts_asked_for(st):
    lab = ParallelLab()
    results = run_parallel(st, lab, [1, 2, 3, 4], parallel=4, readouts=2)
    assert len(results) == 2 and sum(len(v) for v in lab.links.values()) == 2


def test_b7_parallel_stop_keeps_unacked_batches_on_the_beacons(st):
    """Stopped in the middle (Ctrl+C cancels the station): the links end,
    and no batch was acked before it was synced."""
    lab = ParallelLab()
    ManyScanner.ids = [1, 2, 3]

    def factory(device):
        return SlowLink(lab, device, big_transfer(device, batches=200), delay=0.01)

    async def stop_after(t):
        task = asyncio.create_task(st.run_station(lab.output, level=3, scan_timeout=0.3, link_factory=factory,
                                                  scanner_factory=ManyScanner, report=lambda _m: None,
                                                  parallel=3))
        await asyncio.sleep(t)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(stop_after(0.3))
    assert lab.open == [], "a link stayed open after the stop"
    assert lab.acks and all(last == (flag, True) for _b, flag, last in lab.acks)
    assert not any(line.startswith("Transfer complete") for _b, line in lab.output.lines)


def test_b7_parallel_shared_log_file_has_every_line(st, tmp_path):
    """With the real LogOutput: three readouts at once, every line in the
    file in the B4 format, the count per ID as sent."""
    import dsa_logger

    lab = ParallelLab()
    out = dsa_logger.LogOutput(tmp_path)
    out.open()
    lab.output = out
    ManyScanner.ids = [7, 8, 9]

    def factory(device):
        return SlowLink(lab, device, big_transfer(device, batches=10))

    try:
        asyncio.run(st.run_station(out, level=3, readouts=3, scan_timeout=0.3, link_factory=factory,
                                   scanner_factory=ManyScanner, report=lambda _m: None, parallel=3))
    finally:
        out.close()
    lines = out.path.read_text(encoding="utf-8").splitlines()
    assert all(LINE_RE.match(line) for line in lines)
    for beacon_id in ("7", "8", "9"):
        own = [LINE_RE.match(line).group(2) for line in lines if LINE_RE.match(line).group(1) == beacon_id]
        assert sum(x.startswith("ID2:") for x in own) == 10 * 48
        assert own[0] == "Status: 0"
        assert own[-1] == "Transfer complete. Disconnecting. Received contacts: 480, self-reports: 0, self-report cancels: 0, eco sessions: 0"
    assert lab.max_open == 3


def test_b7_parallel_must_be_positive(st):
    with pytest.raises(ValueError):
        asyncio.run(st.run_station(FakeOutput(Events()), parallel=0))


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
    assert lines[0].endswith(",Status: 32") and lines[-1].endswith(",Transfer complete. Disconnecting. Received contacts: 2, self-reports: 2, self-report cancels: 0, eco sessions: 1")


def test_b7_messages_carry_their_arrival_time(st, tmp_path, monkeypatch):
    """S5: the station stamps every notification in the BLE callback, before
    the queue, the parsing and the write; the Status line at the connect.
    With a clock that advances on every reading, each message carries the
    reading taken at its arrival, not one taken when it was written."""
    ticks = iter(range(1_000_000, 2_000_000))
    monkeypatch.setattr(st.time, "time", lambda: float(next(ticks)))

    class StampOutput(FakeOutput):
        def __init__(self, events):
            super().__init__(events)
            self.stamps = []

        def write_message(self, message):
            super().write_message(message)
            self.stamps.append(message.received_at)

    out = StampOutput(Events())
    asyncio.run(st.read_beacon(FakeLink(Events(), transfer(2)), advert(st, 7), out, idle_timeout=1.0))
    assert out.stamps and all(s is not None for s in out.stamps)
    assert out.stamps == sorted(set(out.stamps)), "one reading per message, in arrival order"
