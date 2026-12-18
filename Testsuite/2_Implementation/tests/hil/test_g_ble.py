"""G1-G28 - hardware tests with DK A and the computer's Bluetooth adapter.

DK A runs the hil beacon build (Network_Beacon_nrf54 + dsa_dev.conf +
2_Implementation/configs/hil.conf): after every reset it holds 500 synthetic contacts
(id = timer & 0xFF, timer 1..500) and 10 self-reports in RAM. The computer
reads it out over NUS like the Base. See 1_Specification/G_hil_ble.md.
"""

from __future__ import annotations

import asyncio
import random
import re
import statistics
import time
from collections import Counter

import pytest

import ble
import firmware
import frames
import synthetic
from repo import BEACON, git, latest_release_tag, REPO

pytestmark = [pytest.mark.hil, pytest.mark.ble]

N = synthetic.HIL_CONTACTS


@pytest.fixture(scope="module", autouse=True)
def _quiet_dk_b(quiet_dk_b):
    """DK A alone: see conftest.quiet_dk_b."""


def full_readout(lab, **kwargs) -> ble.Readout:
    result = ble.readout(lab.advert_a(), **kwargs)
    assert result.tcv is not None, "no TIME_CONTACTS_VOLTAGE packet received"
    return result


class NearbyBeacons:
    """Beacons other than DK A in radio range: DK B, tags lying on the bench.
    DK A records them as real contacts next to its synthetic ones, and the
    exact counts of G2-G5 and G12 would fail (seen with tag 153 switched on,
    2026-11-22 and 2026-11-23). A record counts as such a real contact only if
    it is not synthetic and its ID was seen advertising; an unknown ID
    triggers one rescan, so a tag switched on during the run is recognised
    as well. Everything else still counts as corruption, and the synthetic
    contacts must still arrive complete."""

    MAX_REAL = 10  # more real contacts in one readout point to corruption
    REAL_PER_MIN = 2  # long tests: a tag next to DK A adds about 1.2 per minute (G11, 2026-11-24)

    def __init__(self, lab):
        self.lab = lab
        self.ids: set[int] = set()
        if lab.boards.dk_b is not None:
            self.ids.add(lab.boards.dk_b.beacon_id)

    def is_real(self, contact: tuple[int, int, int]) -> bool:
        return not synthetic.contact_is_synthetic(contact) and contact[0] in self.ids

    def split(self, contacts: list[tuple[int, int, int]], minutes: float = 0.0) -> tuple[list, list]:
        """(own, real): DK A's own records and the real nearby contacts.
        `minutes`: how long DK A has been recording; a long test allows
        REAL_PER_MIN more real contacts per minute."""
        unknown = {c[0] for c in contacts
                   if not synthetic.contact_is_synthetic(c) and c[0] not in self.ids}
        if unknown:
            self.ids |= ble.nearby_beacon_ids() - {self.lab.boards.dk_a.beacon_id}
        real = [c for c in contacts if self.is_real(c)]
        own = [c for c in contacts if not self.is_real(c)]
        limit = self.MAX_REAL + int(self.REAL_PER_MIN * minutes)
        assert len(real) <= limit, f"{len(real)} records from nearby beacons (limit {limit}), e.g. {real[:3]}"
        if real:
            print(f"left out {len(real)} real contact(s) from nearby beacons "
                  f"{sorted({c[0] for c in real})}: {real[:3]}")
        return own, real

    def own(self, contacts: list[tuple[int, int, int]], minutes: float = 0.0) -> list[tuple[int, int, int]]:
        return self.split(contacts, minutes)[0]

    def present(self) -> set[int]:
        """IDs other than DK A advertising right now (one 6 s scan)."""
        seen = ble.nearby_beacon_ids() - {self.lab.boards.dk_a.beacon_id}
        self.ids |= seen
        return seen


@pytest.fixture(scope="module")
def nearby(lab) -> NearbyBeacons:
    return NearbyBeacons(lab)


def start_with_empty_storage(lab, image) -> None:
    """Program `image` with erase, then drain everything. `west flash`
    starts the beacon, and its fill can write a first block before the test
    resets it; the drain removes it."""
    lab.ensure_a(image, erase=True)
    lab.reset_a(timeout=90)
    lab.dut_a.collect(10)
    full_readout(lab, timeout=600)


def test_g1_advertisement_content(hil_beacon):
    advert = hil_beacon.advert_a()
    assert advert.name == "DSA"
    assert advert.beacon_id == hil_beacon.boards.dk_a.beacon_id
    assert advert.network_status & 0x0F == synthetic.data_level(N), "data level after synthetic fill"
    battery = (advert.network_status & 0x70) >> 4
    assert battery in (0, 1, 2, 3)
    assert not advert.network_status & 0x80, "eco bit must be 0 (no inactivity eco on the DK)"
    assert advert.radio_status & 0x20, "motion-unavailable bit must be set (DK has no ADXL367)"
    assert not advert.radio_status & 0x1F, f"fault bits set: 0x{advert.radio_status:02x}"


def test_g2_full_readout_of_synthetic_data(hil_beacon, nearby):
    result = full_readout(hil_beacon)
    assert result.finished, "no 'finished' control packet"
    own, real = nearby.split(result.contacts)
    # A real contact recorded during the readout is delivered but not counted.
    assert N <= result.tcv[1] <= N + len(real), "contact count in TIME_CONTACTS_VOLTAGE"
    problems = synthetic.check_complete(own, N)
    assert not problems, "; ".join(problems)
    assert len(result.self_reports) == synthetic.HIL_SELF_REPORTS
    assert all(0 <= t <= 0xFFFFFF for t in result.self_reports)
    assert result.eco_sessions == []
    assert not result.undecodable, f"undecodable notifications: {result.undecodable[:3]}"


def test_g3_readout_drains_the_store(hil_beacon, nearby):
    first = full_readout(hil_beacon)
    assert len(nearby.own(first.contacts)) == N
    time.sleep(2)
    second = full_readout(hil_beacon)
    own, real = nearby.split(second.contacts)
    assert second.tcv[1] <= len(real)
    assert own == [] and second.self_reports == []
    time.sleep(1)
    level = hil_beacon.advert_a().network_status & 0x0F
    if level and nearby.present():
        # A beacon in range was recorded again right after the drain.
        assert level <= synthetic.data_level(NearbyBeacons.MAX_REAL), f"data level {level} after drain"
    else:
        assert level == 0, "data level not back to 0 after drain"


def batch_contacts(mtu: int) -> int:
    """Contacts in a full DATA batch: ATT header 3, flag + count 2, 5 bytes
    per contact (48 at MTU 247, 98 at MTU 498)."""
    return ((mtu or 247) - 3 - 2) // 5


def test_g4_unacknowledged_batch_is_resent(hil_beacon, nearby):
    def withhold_first_data_ack(flag, count, index):
        if flag == frames.FLAG_DATA and index == 0:
            return None
        return frames.ack(flag, count)

    first = full_readout(hil_beacon, ack_policy=withhold_first_data_ack)
    assert len(first.contacts) <= batch_contacts(first.mtu), "beacon must stop contact export after a missing ack"
    second = full_readout(hil_beacon)
    problems = synthetic.check_complete(nearby.own(second.contacts), N)
    assert not problems, "after a missing ack: " + "; ".join(problems)


def test_g4_disconnect_mid_transfer_loses_nothing(hil_beacon, nearby):
    first = full_readout(hil_beacon, disconnect_after_batches=3)
    time.sleep(6)  # NUS idle timeout
    second = full_readout(hil_beacon)
    first_own, second_own = nearby.own(first.contacts), nearby.own(second.contacts)
    timers = {t for _, t, _ in first_own} | {t for _, t, _ in second_own}
    assert timers == set(range(1, N + 1)), "contacts lost after an interrupted transfer"
    resent = {t for _, t, _ in first_own} & {t for _, t, _ in second_own}
    assert len(resent) <= batch_contacts(first.mtu), "only the unacknowledged batch may be sent twice"


def test_g5_start_before_notifications_is_ignored(hil_beacon, nearby):
    result = ble.readout(hil_beacon.advert_a(), enable_notify_first=False, send_start=False, timeout=8)
    assert result.notifications == [], "transfer started before notifications were enabled"
    second = full_readout(hil_beacon)
    assert len(nearby.own(second.contacts)) == N


def test_g5_second_start_command_is_ignored(hil_beacon, nearby):
    result = full_readout(hil_beacon, extra_writes=[b"st"])
    tcv_packets = [n for n in result.notifications if n[0] == frames.FLAG_TIME_CONTACTS_VOLTAGE]
    assert len(tcv_packets) == 1, "two transfers started"
    assert not synthetic.check_complete(nearby.own(result.contacts), N)


@pytest.mark.parametrize(
    "bad_ack",
    [
        lambda f, c: bytes([0xAB, f, c]),
        lambda f, c: bytes([0xAC, frames.FLAG_ECO_LOG, c]),
        lambda f, c: bytes([0xAC, f, (c + 1) & 0xFF]),
        lambda f, c: bytes([0xAC, f]),
    ],
    ids=["wrong-magic", "wrong-domain", "wrong-count", "too-short"],
)
def test_g5_wrong_ack_does_not_commit(hil_beacon, nearby, bad_ack):
    def policy(flag, count, index):
        if flag == frames.FLAG_DATA and index == 0:
            return bad_ack(flag, count)
        return frames.ack(flag, count)

    full_readout(hil_beacon, ack_policy=policy)
    second = full_readout(hil_beacon)
    assert not synthetic.check_complete(nearby.own(second.contacts), N), "a wrong ack committed the batch"


def test_g6_idle_connection_times_out(hil_beacon):
    seconds = ble.idle_connection(hil_beacon.advert_a(), 15)
    assert seconds is not None, "beacon kept an idle connection open for 15 s"
    assert 3.5 <= seconds <= 8.0, f"idle disconnect after {seconds:.1f} s (expected ~5 s)"


@pytest.mark.slow
def test_g7_reset_during_flash_write(lab, nearby):
    """Reset DK A at random moments while synthetic contacts are flushed,
    then read out: every record intact, counts consistent."""
    image = firmware.beacon_hil((firmware.CONFIGS / "hil_flash.conf",), suffix="_flash")
    lab.ensure_a(image, erase=True)
    rng = random.Random(7)
    for cycle in range(20):
        lab.dut_a.reset()
        time.sleep(rng.uniform(0.5, 6.0))  # boot fill + flush in progress
    lab.reset_a(timeout=90)
    time.sleep(10)  # let the flush of this boot finish
    result = full_readout(lab, timeout=600)
    own_records = nearby.own(result.contacts)
    bad = [c for c in own_records if not synthetic.contact_is_synthetic(c)]
    assert not bad, f"{len(bad)} corrupted records after resets, e.g. {bad[:3]}"
    # A real contact recorded during the readout is delivered but was not in
    # the count of the TIME_CONTACTS_VOLTAGE packet.
    own = len(own_records)
    assert own <= result.tcv[1] <= len(result.contacts), (
        f"advertised count {result.tcv[1]} != delivered contacts {len(result.contacts)}")
    timers = [t for _, t, _ in result.contacts]
    assert set(range(1, synthetic.FLASH_CONTACTS + 1)) <= set(timers), "current boot's contacts incomplete"


# RTT lines that explain a short readout (finding 13).
G8_EVENTS = re.compile(r"not acked|RAM full|changed during|Failed|failed|Discarded|Timed out")


@pytest.mark.slow
def test_g8_flushed_contacts_survive_reset(lab, nearby):
    image = firmware.beacon_hil((firmware.CONFIGS / "hil_flash.conf",), suffix="_flash")
    start_with_empty_storage(lab, image)
    lab.reset_a(timeout=90)
    lab.dut_a.collect(10)  # let the flushes finish, keep the RTT log
    flushed = synthetic.flushed_from_log(lab.dut_a.lines)
    assert flushed == synthetic.flushed_contacts(synthetic.FLASH_CONTACTS), (
        f"first boot flushed {flushed} contacts, the paced fill should flush "
        f"{synthetic.flushed_contacts(synthetic.FLASH_CONTACTS)}")
    lab.reset_a(timeout=90)  # RAM contacts are lost by design, flash ones must stay
    lab.dut_a.collect(10)
    with lab.dut_a.polled():
        result = full_readout(lab, timeout=600)
    # Boot 1 flushed `flushed` entries, its oldest ones. Real contacts of a
    # beacon in range recorded before or during its fill are among them and
    # take the place of synthetic ones (finding 13: a tag contact at uptime 0
    # in the first block, so boot 1 flushed timers 1..6431 only). So timers
    # 1..k come twice, k between `flushed` minus the real contacts left out
    # and `flushed`, and every timer of this boot once.
    own = nearby.own(result.contacts)
    real = [c for c in result.contacts if nearby.is_real(c)]
    synth = [c for c in own if synthetic.contact_is_synthetic(c)]
    corrupted = [c for c in own if not synthetic.contact_is_synthetic(c)]
    counts = Counter(c[1] for c in synth)
    twice = sorted(t for t, n in counts.items() if n >= 2)
    k = len(twice) if twice == list(range(1, len(twice) + 1)) else None
    missing = [t for t in range(1, synthetic.FLASH_CONTACTS + 1) if t not in counts]
    # A real contact can look synthetic (ID = timer & 0xFF): a third copy is
    # allowed only for such timers.
    triple = [t for t, n in counts.items() if n > 2 and (t & 0xFF) not in nearby.ids]
    ok = (not missing and not corrupted and not triple and k is not None
          and flushed - len(real) <= k <= flushed)
    events = [line for line in lab.dut_a.lines if G8_EVENTS.search(line)]
    if ok:
        print(f"G8 ok: {len(own)} contacts, timers 1..{k} twice ({flushed} flushed, "
              f"{len(real)} real contacts left out), events {events[:5]}")
        return
    # Say what is wrong, what the beacon logged, and whether a second readout
    # delivers the missing contacts (kept but not transferred) or not.
    second = full_readout(lab, timeout=600)
    again = Counter(c[1] for c in nearby.own(second.contacts))
    later = {t: again[t] for t in missing if again.get(t)}
    pytest.fail(
        f"{len(own)} contacts after reset ({flushed} flushed before the reset + "
        f"{synthetic.FLASH_CONTACTS} of this boot): timers twice 1..{k} (prefix: {k is not None}), "
        f"missing {missing[:10]}, more than twice {triple[:10]}, corrupted {corrupted[:5]}; "
        f"left out as nearby {real[:10]}; {len(result.undecodable)} undecodable; finished {result.finished}. "
        f"Second readout: {len(second.contacts)} records, of the missing timers delivered {later}. "
        f"RTT events: {events[:10]}")


@pytest.mark.ble
def test_g9_readout_duration_and_packet_size(hil_beacon, nearby):
    result = full_readout(hil_beacon)
    # Complete: all data and "finished"; the computer then disconnects like
    # the Base (B17: the beacon no longer drops the link right after it).
    assert len(nearby.own(result.contacts)) == N and result.finished
    payload_limit = (result.mtu or 247) - 3
    oversized = [len(n) for n in result.notifications if len(n) > payload_limit]
    assert not oversized, f"notifications larger than MTU-3 ({payload_limit}): {oversized[:3]}"
    assert result.duration_s < 30, f"readout of {N} contacts took {result.duration_s:.1f} s"
    print(f"MTU {result.mtu}, {len(result.notifications)} notifications, {result.duration_s:.1f} s")


CONTACT_FORMAT = re.compile(r"#define NETWORK_STORAGE_VERSION (\d+)U")


def contact_format(beacon_dir) -> int:
    """Contact flash format version of a beacon source tree."""
    return int(CONTACT_FORMAT.search((beacon_dir / "src" / "network_storage.c").read_text()).group(1))


@pytest.mark.slow
def test_g10_firmware_update_keeps_data(lab, tmp_path):
    tag = latest_release_tag()
    if tag is None:
        pytest.skip("no release tag to update from")
    worktree = tmp_path / tag
    git("worktree", "add", "--detach", str(worktree), tag)
    try:
        old = firmware.Image(f"beacon_{tag}_flash", worktree / "Network_Beacon_nrf54", firmware.DK,
                             (worktree / "Network_Beacon_nrf54" / "dsa_dev.conf",
                              firmware.CONFIGS / "hil.conf", firmware.CONFIGS / "hil_flash.conf"),
                             # Built on the pinned SDK like everything else. Releases
                             # before the move to NCS v3.4 have no sysbuild.conf, and
                             # v3.4 no longer enables the Partition Manager by default.
                             defines=("SB_CONFIG_PARTITION_MANAGER=y",))
        lab.ensure_a(old, erase=True)
        lab.reset_a(timeout=90)
        lab.dut_a.collect(10)  # let the flushes finish, keep the RTT log
        # From the log: a release without the paced fill (1.0.0) flushes
        # only once, after the whole fill (804 contacts).
        flushed = synthetic.flushed_from_log(lab.dut_a.lines)
        assert flushed > 0, f"{tag} wrote nothing to flash before the update"
        new = firmware.beacon_hil(suffix="_after_update")
        lab.ensure_a(new)  # no erase: storage partitions keep their content
        lab.reset_a()
        advert = lab.advert_a()
        assert not advert.radio_status & 0x1C, f"storage fault after update: 0x{advert.radio_status:02x}"
        result = full_readout(lab, timeout=600)
        if contact_format(worktree / "Network_Beacon_nrf54") != contact_format(BEACON):
            # Format change (S22, 1.x -> 2.0): the beacons are read out
            # before the update; the old blocks are ignored and overwritten,
            # the store works and reports no fault.
            timers = [t for c in result.contacts if synthetic.contact_is_synthetic(c) for _, t, _ in [c]]
            assert set(range(1, synthetic.HIL_CONTACTS + 1)) <= set(timers), "new contacts incomplete"
            old = [t for t in timers if t > synthetic.HIL_CONTACTS]
            assert not old, f"{len(old)} contacts of {tag} read back across the format change"
            return
        assert len(result.contacts) >= flushed + synthetic.HIL_CONTACTS, (
            f"contacts stored by {tag} were lost by the update ({len(result.contacts)} read)"
        )
    finally:
        git("worktree", "remove", "--force", str(worktree))


@pytest.mark.slow
def test_g11_storage_full(lab, nearby):
    image = firmware.beacon_hil((firmware.CONFIGS / "hil_full.conf",), suffix="_full")
    lab.ensure_a(image, erase=True)
    started = time.monotonic()  # DK A records tags in range from here on
    # Per boot the paced fill of 65535 writes a block every 804 contacts
    # (S20), 81 blocks, RAM is lost at the reset: the flash (242 blocks) is
    # full in boot 3; from boot 4 on RAM fills up to the threshold and each
    # further block replaces the oldest one, so contacts are discarded.
    for _ in range(5):
        lab.reset_a(timeout=180)
        time.sleep(60)
    advert = lab.advert_a()
    assert advert.radio_status & 0x04, "storage-full bit (2) not set although contacts were discarded"
    assert advert.network_status & 0x0F == 7, "data level 7 expected above 210000 contacts"
    result = full_readout(lab, timeout=1800)
    minutes = (time.monotonic() - started) / 60
    bad = [c for c in nearby.own(result.contacts, minutes) if not synthetic.contact_is_synthetic(c)]
    assert not bad


def test_g12_unknown_central_can_read_out(hil_beacon, nearby):
    """DOCUMENTED RISK: any device can connect and drain a tag. This test
    records today's behaviour; invert it when the readout-security decision
    adds a protection."""
    result = full_readout(hil_beacon)
    assert len(nearby.own(result.contacts)) == N  # "finished" may be lost (finding 10, G13)


G13_READOUTS = 100


@pytest.mark.slow
def test_g13_finished_delivered_in_every_readout(hil_beacon):
    """Finding 10 (B17): the beacon disconnected right after "finished" was
    sent, and the Windows central sometimes never got it (1-3 in 40
    readouts). Now the central ends the link. 100 readouts, each after a
    reset (500 contacts), must all end with it."""
    missing = []
    for i in range(G13_READOUTS):
        if i:
            hil_beacon.reset_a()
        result = full_readout(hil_beacon)
        if not result.finished:
            missing.append((i, len(result.contacts)))
    assert not missing, (f"'finished' missing in {len(missing)} of {G13_READOUTS} readouts "
                         f"(index, contacts received): {missing[:10]}")


G14_TIMEOUT_S = 1.0  # CONFIG_DSA_NUS_FINISH_DISCONNECT_TIMEOUT_MS


@pytest.mark.ble
def test_g14_beacon_disconnects_when_central_stays(hil_beacon, nearby):
    """B17: after "finished" the beacon waits for the central to disconnect;
    a central that stays connected is dropped after the timeout."""
    result = full_readout(hil_beacon, close_after_finished=None)
    assert result.finished and len(nearby.own(result.contacts)) == N
    assert result.disconnected_by_peer, "beacon did not end the link after finished"
    t = result.peer_disconnect_after_finished_s
    assert t is not None and 0.7 * G14_TIMEOUT_S <= t <= G14_TIMEOUT_S + 1.0, (
        f"beacon disconnected {t} s after finished, expected about {G14_TIMEOUT_S} s")


G15_CONTACTS = 2000  # two full blocks (1 608) and 392 in RAM


def test_g15_reset_keeps_every_full_block(lab, nearby):
    """S20: a block goes to flash as soon as RAM holds one, so a reset
    loses at most one block minus one contact. Boot 1 fills 2 000 contacts
    and writes 1 608 (two blocks); after a reset the readout has timers
    1..1 608 twice (boot 1 from flash, boot 2) and 1 609..2 000 once (boot
    1's RAM part is lost). Real contacts of a tag in range can take the
    place of synthetic ones in the first block (finding 13), as in G8."""
    image = firmware.beacon_hil(defines=(f"CONFIG_DSA_DEV_SYNTHETIC_CONTACT_COUNT={G15_CONTACTS}",),
                                suffix=f"_{G15_CONTACTS}")
    start_with_empty_storage(lab, image)
    lab.reset_a(timeout=90)
    lab.dut_a.collect(5)
    flushed = synthetic.flushed_from_log(lab.dut_a.lines)
    expected = synthetic.flushed_contacts(G15_CONTACTS)
    assert flushed == expected == 2 * synthetic.BLOCK_CONTACTS, (
        f"boot 1 flushed {flushed} contacts, expected {expected}")
    lab.reset_a(timeout=90)
    lab.dut_a.collect(5)
    result = full_readout(lab, timeout=600)
    own = nearby.own(result.contacts)
    real = [c for c in result.contacts if nearby.is_real(c)]
    synth = [c for c in own if synthetic.contact_is_synthetic(c)]
    corrupted = [c for c in own if not synthetic.contact_is_synthetic(c)]
    counts = Counter(c[1] for c in synth)
    twice = sorted(t for t, n in counts.items() if n >= 2)
    k = len(twice) if twice == list(range(1, len(twice) + 1)) else None
    missing = [t for t in range(1, G15_CONTACTS + 1) if t not in counts]
    assert not corrupted, f"{len(corrupted)} corrupted records, e.g. {corrupted[:3]}"
    assert not missing, f"timers of boot 2 missing: {missing[:10]}"
    assert k is not None and flushed - len(real) <= k <= flushed, (
        f"timers twice 1..{k} (prefix: {k is not None}), expected about 1..{flushed}: boot 1's "
        f"flushed blocks lost or its RAM part kept; real contacts left out {real[:10]}")
    assert result.finished


STATION_LINE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}[+-]\d{2}:\d{2},ID: (\d+),(.*)$")  # format v2 (S5)
STATION_CONTACT = re.compile(r"^ID2: (\d+), Timer: (\d+), RSSI: (-\d+)$")


@pytest.mark.ble
def test_g16_laptop_station_reads_out_and_drains(hil_beacon, nearby, tmp_path):
    """Q10/B8: dsa_station (Base and logger on the laptop) reads DK A like
    the Base: Status line, all contacts and self-reports in the log format
    of dsa_logger, `Transfer complete`; the store is empty afterwards."""
    import asyncio

    from repo import dsa_station

    station = dsa_station()
    log = station.LogOutput(tmp_path)
    log.open()
    a = hil_beacon.boards.dk_a.beacon_id
    try:
        results = asyncio.run(station.run_station(log, level=1, target=a, readouts=1, scan_timeout=60))
    finally:
        log.close()
    assert len(results) == 1 and results[0].finished, f"readout did not finish: {results}"
    lines = log.path.read_text(encoding="utf-8").splitlines()
    parsed = [STATION_LINE.match(line) for line in lines]
    assert all(parsed), f"lines not in the log format: {[l for l, m in zip(lines, parsed) if not m][:3]}"
    assert {m.group(1) for m in parsed} == {str(a)}
    text = [m.group(2) for m in parsed]
    assert text[0].startswith("Status: ")
    contacts = [tuple(int(x) for x in c.groups()) for c in map(STATION_CONTACT.match, text) if c]
    # Q1: the counts in `Transfer complete` are what this readout logged
    self_reports = sum(t.startswith("Self-report time: ") for t in text)
    cancels = sum(t.startswith("Self-report cancelled: ") for t in text)
    eco = sum(t.startswith("Eco Session ") for t in text)
    assert text[-1] == (f"Transfer complete. Disconnecting. Received contacts: {len(contacts)}, "
                        f"self-reports: {self_reports}, self-report cancels: {cancels}, eco sessions: {eco}")
    own = nearby.own(contacts)
    problems = synthetic.check_complete(own, N)
    assert not problems, "; ".join(problems)
    assert sum(t.startswith("Self-report time: ") for t in text) == synthetic.HIL_SELF_REPORTS
    assert results[0].rejected == 0 and results[0].unacked == 0
    time.sleep(2)
    second = full_readout(hil_beacon)
    assert nearby.own(second.contacts) == [] and second.self_reports == [], "store not drained"


@pytest.mark.ble
def test_g17_readout_runs_on_1m_phy(hil_beacon, nearby):
    """Q10: the beacon requests 1M PHY (range); the laptop central accepts it."""
    hil_beacon.dut_a.clear()
    result = full_readout(hil_beacon)
    assert result.finished and len(nearby.own(result.contacts)) == N
    m = hil_beacon.dut_a.wait_for(r"PHY updated: TX=(\d+) RX=(\d+)", timeout=5)
    assert (m.group(1), m.group(2)) == ("1", "1"), f"PHY TX={m.group(1)} RX={m.group(2)}, expected 1M (1)"


G18_MTU = 498  # CONFIG_BT_L2CAP_TX_MTU of the beacon
G18_BATCH = batch_contacts(G18_MTU)  # 98


@pytest.mark.ble
def test_g18_readout_uses_mtu_498(hil_beacon, nearby):
    """Option A (2026-11-26): the beacon offers ATT MTU 498, the laptop
    central accepts it, a contact batch carries 98 contacts instead of 48
    (about twice the throughput of the stop-and-wait readout)."""
    hil_beacon.dut_a.clear()
    result = full_readout(hil_beacon)
    assert result.finished and len(nearby.own(result.contacts)) == N
    m = hil_beacon.dut_a.wait_for(r"negotiated MTU (\d+)", timeout=5)
    assert int(m.group(1)) == G18_MTU, f"negotiated MTU {m.group(1)}, expected {G18_MTU}"
    batches = [n[1] for n in result.notifications if n and n[0] == 0x02]
    assert batches and max(batches) == G18_BATCH, f"largest contact batch {max(batches, default=0)}, expected {G18_BATCH}"


# --- parameter sets from the laptop (Release 2.0: Q10 content, Q17 transport) -------

@pytest.mark.ble
def test_g19_parameter_set_confirmed_kept_and_advertised(hil_beacon, laptop):
    """A set over a command connection from the laptop's own Bluetooth:
    answered `applied` after it is saved, the value applied, the same
    version again answered `already running` without applying it, the
    version kept across a reset, advertised as the 4th manufacturer
    byte and reported in the readout header (Q8)."""
    dc = laptop.dc
    dut, a = hil_beacon.dut_a, hil_beacon.boards.dk_a.beacon_id
    assert dut.wait_for(r"Fleet key fingerprint (\w+)", timeout=5).group(1) == "be45cb26"
    version = laptop.send(dut, a, {"P_RSSI_NETWORK": 70}, expect=r"Network RSSI threshold set to -70 dBm")
    dut.clear()
    again = laptop.exchange(a, {"P_RSSI_NETWORK": 70}, version)
    assert (again.code, again.running) == (dc.ALREADY_RUNNING, version)
    dut.wait_for(rf"Parameter set: version {version} already running", 5)
    assert not any("RSSI threshold set" in line for line in dut.lines), "not applied again"
    hil_beacon.reset_a(wait_for=rf"Parameter set: DSA version {version}\b")
    assert not any("No stored network parameters" in line for line in dut.lines)
    assert laptop.advertised_version(a) == version
    readout = full_readout(hil_beacon)
    assert readout.header is not None and readout.header["Parameter Set"] == str(version), readout.header


@pytest.mark.ble
def test_g20_parameter_set_rejections(hil_beacon, laptop):
    """Every rejection is answered and changes nothing: wrong MAC, a DSL
    set, an older version, one invalid value among valid ones, a challenge
    used twice, a set without challenge; a newer set with another
    parameter resets the earlier one to its default first (complete
    sets)."""
    dc = laptop.dc
    dut, a = hil_beacon.dut_a, hil_beacon.boards.dk_a.beacon_id
    first = laptop.send(dut, a, {"P_RSSI_NETWORK": 70})

    async def steps(s):
        results = {}
        ch = await s.challenge()
        bad = bytearray(laptop.encode(ch, first + 1, {"P_RSSI_NETWORK": 60}))
        bad[-1] ^= 1
        results["mac"] = await s.set(bytes(bad))
        ch = await s.challenge()
        results["dsl"] = await s.set(laptop.encode(ch, first + 1, {"P_RSSI_NETWORK": 60}, "DSL"))
        ch = await s.challenge()
        results["lower"] = await s.set(laptop.encode(ch, first - 1 or 1, {"P_RSSI_NETWORK": 60}))
        ch = await s.challenge()
        results["value"] = await s.set(laptop.raw_set(ch, first + 1, [(0x64, 60), (0xA1, 2)]))
        results["no_challenge"] = await s.set(laptop.encode(ch, first + 1, {"P_RSSI_NETWORK": 60}))
        return results

    dut.clear()
    r = laptop.session(a, steps)
    assert (r["mac"].code, r["mac"].running) == (dc.MAC_WRONG, first)
    assert r["dsl"].code == dc.OTHER_TYPE
    assert r["lower"].code in (dc.LOWER_VERSION, dc.ALREADY_RUNNING)
    assert (r["value"].code, r["value"].detail) == (dc.VALUE, 0xA1)
    assert r["no_challenge"].code == dc.NO_CHALLENGE
    dut.wait_for(rf"Parameter set rejected: MAC \(version {first + 1}\)", 5)
    dut.wait_for(r"parameter 0xa1 value invalid", 5)
    dut.collect(1.0)
    assert not any("RSSI threshold set to -60" in line for line in dut.lines), "a rejected set changes nothing"
    assert laptop.advertised_version(a) == first

    async def replay(s):
        ch = await s.challenge()
        raw = laptop.encode(ch, first + 1, {"P_RSSI_NETWORK": 60})
        return await s.set(raw), await s.set(raw)

    applied, replayed = laptop.session(a, replay)
    assert applied.code == dc.APPLIED and replayed.code == dc.NO_CHALLENGE, "a challenge is valid once"
    second = laptop.send(dut, a, {"P_MOTION_INACTIVITY_TIMEOUT_S": 600})
    assert second == first + 2
    assert any("Network parameters reset" in line for line in dut.lines), "complete set: defaults first"
    laptop.reset(dut, a)


@pytest.mark.ble
def test_g20_readout_and_command_connections_stay_apart(hil_beacon, laptop):
    """`pn` in a readout connection is answered `busy`; `st` in a command
    connection is ignored. The readout itself is not disturbed."""
    dc = laptop.dc
    dut, a = hil_beacon.dut_a, hil_beacon.boards.dk_a.beacon_id

    async def readout_then_command(s):
        await s.write(b"st")
        await asyncio.sleep(0.3)
        busy = await s.challenge()
        return busy

    dut.clear()
    busy = laptop.session(a, readout_then_command)
    assert isinstance(busy, dc.SetResult) and busy.code == dc.BUSY
    dut.wait_for(r"Parameter command in a readout connection: busy", 5)

    async def command_then_readout(s):
        ch = await s.challenge()
        await s.write(b"st")
        notes = await s.quiet(2.0)
        return ch, notes

    dut.clear()
    ch, notes = laptop.session(a, command_then_readout)
    assert isinstance(ch, bytes) and len(ch) == dc.CHALLENGE_LEN
    assert notes == [], f"no readout in a command connection: {[n.hex() for n in notes]}"
    dut.wait_for(r"Readout start ignored in a command connection", 5)
    time.sleep(2)
    result = full_readout(hil_beacon)
    assert result.finished, "a readout connection afterwards works as before"


G21_RUNS = 20


@pytest.mark.ble
def test_g21_command_connection_duration(hil_beacon, laptop):
    """Duration of one command connection with the station's own code
    (connect, subscribe, challenge, set, result, disconnect), the set the
    beacon already runs (no flash write). Reference for the rollout time
    (Q17: about 1.8 s per beacon on the bench, 2026-11-30)."""
    dc = laptop.dc
    dut, a = hil_beacon.dut_a, hil_beacon.boards.dk_a.beacon_id
    version = laptop.send(dut, a, {"P_RSSI_NETWORK": 70})
    device = ble.find_beacon(a, 20).device
    st = laptop.st
    from bleak.exc import BleakError

    async def runs():
        times, aborts = [], 0
        while len(times) < G21_RUNS:
            t0 = time.perf_counter()
            try:
                async with st.BleakLink(device) as link:
                    r = await dc.send_set(link, laptop.key, "DSA", version, {"P_RSSI_NETWORK": 70})
            except (OSError, AssertionError, BleakError):  # setup aborted (see ble.SETUP_ATTEMPTS);
                # the station tries again after QUICK_RETRY_S
                aborts += 1
                assert aborts <= G21_RUNS, "most connection setups aborted"
                await asyncio.sleep(1.0)
                continue
            times.append(time.perf_counter() - t0)
            assert r.code == dc.ALREADY_RUNNING, r.text
            await asyncio.sleep(0.5)
        return times, aborts

    times, aborts = asyncio.run(runs())
    median = statistics.median(times)
    print(f"G21 command connection: median {median:.2f} s, min {min(times):.2f} s, max {max(times):.2f} s "
          f"over {G21_RUNS}; {aborts} setups aborted by Windows")
    assert median < 5.0, f"median {median:.2f} s"
    laptop.reset(dut, a)


def test_g22_readout_header_v2(lab, hil_beacon, nearby):
    """S6, S13, Q5: a readout carries header v2 after 0x05: firmware
    version, boot count (one more after a reset), reset cause, no discarded
    contacts on a fresh store, and the identity address."""
    first = full_readout(hil_beacon)
    assert first.finished and first.header is not None, "no header v2 in the readout"
    h = first.header
    assert h["Firmware"] == "2.0.0"
    assert re.fullmatch(r"([0-9A-F]{2}:){5}[0-9A-F]{2}", h["Address"]), h["Address"]
    assert h["Contacts Discarded"] == "0"
    assert re.fullmatch(r"\d+", h["Parameter Set"]), h  # Q8; the value itself in G19
    boots = int(h["Boot Count"])
    assert boots >= 1
    lab.reset_a()
    second = full_readout(hil_beacon)
    assert int(second.header["Boot Count"]) == boots + 1, "boot count after a reset"
    assert second.header["Reset Cause"] in ("2 (pin)", "7 (debugger)", "4 (software)"), second.header
    assert second.header["Address"] == h["Address"]
    assert not second.undecodable



@pytest.mark.ble
def test_g23_station_reads_forced_id_48(lab, nearby, require_force_id, tmp_path):
    """Q12, regression for 2e1f52d: ID 48 is the ASCII digit '0'. DK A with
    the forced ID 48 advertises 48 and arrives in the station's log as
    `ID: 48`, never as `ID: 0`. The station takes the ID from the
    advertisement; the next test with hil_beacon reflashes DK A (erase)."""
    import asyncio

    from repo import dsa_station

    image = firmware.beacon_hil(defines=("CONFIG_DSA_DEV_FORCE_ID=48",), suffix="_id48")
    lab.ensure_a(image, erase=True)
    lab.reset_a(wait_for=r"Forced device ID 48")
    lab.dut_a.wait_for(r"Filled network contact buffer", 30)
    time.sleep(1.0)
    advert = ble.find_beacon(48)
    assert advert.name == "DSA"
    station = dsa_station()
    log = station.LogOutput(tmp_path)
    log.open()
    try:
        results = asyncio.run(station.run_station(log, level=1, target=48, readouts=1, scan_timeout=60))
    finally:
        log.close()
    assert len(results) == 1 and results[0].finished, f"readout did not finish: {results}"
    lines = log.path.read_text(encoding="utf-8").splitlines()
    parsed = [STATION_LINE.match(line) for line in lines]
    assert all(parsed), f"lines not in the log format: {[l for l, m in zip(lines, parsed) if not m][:3]}"
    assert {m.group(1) for m in parsed} == {"48"}
    text = [m.group(2) for m in parsed]
    contacts = [tuple(int(x) for x in c.groups()) for c in map(STATION_CONTACT.match, text) if c]
    problems = synthetic.check_complete(nearby.own(contacts), N)
    assert not problems, "; ".join(problems)
    assert text[-1].startswith("Transfer complete. Disconnecting. Received contacts: ")


class _ReadoutRecorder:
    """Duck-typed `state` for dsa_station.run_station: collects every
    readout result (run_station returns them only at its end) and sets
    `done` once each of `wanted` has finished a readout."""

    def __init__(self, wanted: set[int]):
        self.wanted = set(wanted)
        self.results: list = []
        self.failures: list[int] = []
        self.done = asyncio.Event()

    def record_advert(self, advert) -> None:
        pass

    def record_failure(self, advert) -> None:
        self.failures.append(advert.beacon_id)

    def record_readout(self, advert, result) -> None:
        self.results.append(result)
        if self.wanted <= {r.beacon_id for r in self.results if r.finished}:
            self.done.set()


G24_TIMEOUT_S = 600  # as H9: a tag holds a contact of DK A about every 1-2 min


@pytest.mark.tags
def test_g24_station_reads_several_beacons(lab, hil_beacon, nearby, tmp_path):
    """Station form of H9 (6.6, the Base is retired): the station, with no
    target and its default parallel links, reads DK A and every tag of
    boards.toml [tags] until each finished a readout. Every log line is in
    the station format; DK A's synthetic contacts arrive complete."""
    from repo import dsa_station

    if not lab.boards.tag_ids:
        pytest.skip("no tags listed in boards.toml [tags]")
    a = lab.boards.dk_a.beacon_id
    wanted = {a, *lab.boards.tag_ids}
    station = dsa_station()
    log = station.LogOutput(tmp_path)

    async def run() -> _ReadoutRecorder:
        recorder = _ReadoutRecorder(wanted)
        task = asyncio.create_task(station.run_station(log, level=1, state=recorder,
                                                       parallel=station.DEFAULT_PARALLEL))
        try:
            await asyncio.wait_for(recorder.done.wait(), G24_TIMEOUT_S)
        except asyncio.TimeoutError:
            pass
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        return recorder

    log.open()
    try:
        recorder = asyncio.run(run())
    finally:
        log.close()
    finished = {r.beacon_id for r in recorder.results if r.finished}
    for r in recorder.results:
        print(r.summary())
    assert wanted <= finished, f"no finished readout of {sorted(wanted - finished)} within {G24_TIMEOUT_S} s"
    assert all(r.rejected == 0 for r in recorder.results), "notifications rejected"
    lines = log.path.read_text(encoding="utf-8").splitlines()
    parsed = [STATION_LINE.match(line) for line in lines]
    assert all(parsed), f"lines not in the log format: {[l for l, m in zip(lines, parsed) if not m][:3]}"
    own = [STATION_CONTACT.match(m.group(2)) for m in parsed if m.group(1) == str(a)]
    contacts = [tuple(int(x) for x in c.groups()) for c in own if c]
    problems = synthetic.check_complete([c for c in contacts if synthetic.contact_is_synthetic(c)], N)
    assert not problems, "; ".join(problems)
    for tag in lab.boards.tag_ids:
        assert any(r.beacon_id == tag and r.finished and r.contacts > 0 for r in recorder.results), \
            f"tag {tag}: no finished readout with contacts"


G25_READOUTS = 100
G25_BEACON_TIMEOUT_LINE = "Central still connected after finished"  # nus.c, B17 timeout path
G25_FILL_LINE = "Filled network contact buffer"


@pytest.mark.slow
def test_g25_finished_in_every_station_readout(hil_beacon, nearby, tmp_path):
    """Station form of H12 (6.6, the Base is retired): 100 readouts of DK A
    by the station, each after a reset (500 contacts). Every readout ends
    with 'finished' and `Transfer complete`, has all synthetic contacts, and
    no boot of DK A was caused by its watchdog (S2; 2026-12-03: 9 of 100).
    Whether the station or the beacon's 1 s timeout ended the link is only
    counted: Windows keeps the link after the station's disconnect. DK A's
    RTT log of every readout is kept in <tmp_path>/<nnn>/rtt.txt."""
    from repo import dsa_station

    station = dsa_station()
    a = hil_beacon.boards.dk_a.beacon_id
    dut = hil_beacon.dut_a
    missing, incomplete, watchdog, beacon_ended = [], [], [], []
    with dut.polled():
        for i in range(G25_READOUTS):
            folder = tmp_path / f"{i:03d}"
            if i:
                hil_beacon.reset_a(wait_for=None)  # the background poll reads the log
                deadline = time.monotonic() + 30
                while not any(G25_FILL_LINE in line for line in dut.lines):
                    if time.monotonic() > deadline:
                        break  # reported as a missing readout below; the log is kept
                    time.sleep(0.1)
                time.sleep(1.0)
            log = station.LogOutput(folder)
            log.open()
            try:
                results = asyncio.run(station.run_station(log, level=1, target=a, readouts=1, scan_timeout=60))
            finally:
                log.close()
            text = [m.group(2) for m in map(STATION_LINE.match, log.path.read_text(encoding="utf-8").splitlines())
                    if m]
            result = results[-1] if results else None
            if not (result and result.finished and text and text[-1] == station.transfer_complete_line(result)):
                missing.append((i, result.contacts if result else None))
            contacts = [tuple(int(x) for x in c.groups()) for c in map(STATION_CONTACT.match, text) if c]
            if synthetic.check_complete(nearby.own(contacts), N):
                incomplete.append(i)
            if result and result.reset_cause and "watchdog" in result.reset_cause:
                watchdog.append((i, result.boot_count))
            time.sleep(1.5)  # past the beacon's 1 s timeout, before the next reset clears the log
            if any(G25_BEACON_TIMEOUT_LINE in line for line in dut.lines):
                beacon_ended.append(i)
            (folder / "rtt.txt").write_text("\n".join(dut.lines), encoding="utf-8")
    print(f"G25: not finished in {len(missing)}, incomplete in {len(incomplete)}, watchdog boots "
          f"{len(watchdog)} {watchdog[:10]}, beacon timeout ended the link in {len(beacon_ended)} "
          f"of {G25_READOUTS} readouts; RTT logs in {tmp_path}")
    assert not missing, f"readouts without 'finished' / 'Transfer complete' (index, contacts): {missing[:10]}"
    assert not incomplete, f"readouts with synthetic contacts missing: {incomplete[:10]}"
    assert not watchdog, f"DK A booted after a watchdog reset (readout index, boot count): {watchdog[:10]}"


SELF_REPORT_PENDING = 0x80  # RADIO_STATUS_SELF_REPORT_PENDING (S12)
G26_LEVEL = 3  # the station's default; DK A's 500 contacts are level 2


@pytest.mark.ble
def test_g26_station_reads_pending_self_reports_below_the_level(hil_beacon, nearby, tmp_path):
    """S12: DK A holds 10 synthetic self-reports and 500 contacts (level 2).
    It advertises the self-report-pending bit, the station at level 3 reads
    it anyway; after the readout the bit is clear and the station at level 3
    no longer reads DK A."""
    from repo import dsa_station

    a = hil_beacon.boards.dk_a.beacon_id
    before = ble.find_beacon(a)
    assert before.radio_status & SELF_REPORT_PENDING, f"radio status 0x{before.radio_status:02X} without bit 7"
    assert before.network_status & 0x0F < G26_LEVEL, f"level {before.network_status & 0x0F}, expected below 3"
    station = dsa_station()
    log = station.LogOutput(tmp_path / "first")
    log.open()
    try:
        results = asyncio.run(station.run_station(log, level=G26_LEVEL, target=a, readouts=1, scan_timeout=60))
    finally:
        log.close()
    assert len(results) == 1 and results[0].finished, f"readout did not finish: {results}"
    text = [m.group(2) for m in map(STATION_LINE.match, log.path.read_text(encoding="utf-8").splitlines()) if m]
    assert sum(t.startswith("Self-report time: ") for t in text) == synthetic.HIL_SELF_REPORTS
    time.sleep(2)
    after = ble.collect_adverts(a, 5)
    assert after, "DK A not seen after the readout"
    assert not after[-1].radio_status & SELF_REPORT_PENDING, (
        f"radio status 0x{after[-1].radio_status:02X} still has bit 7 after the readout")
    log = station.LogOutput(tmp_path / "second")
    log.open()
    try:
        again = asyncio.run(station.run_station(log, level=G26_LEVEL, target=a, readouts=1, scan_timeout=15))
    finally:
        log.close()
    assert again == [], f"DK A read again without pending self-reports: {again}"


G27_SCRIPT_S = 30  # the script needs about 10 s after boot


@pytest.mark.ble
def test_g27_self_report_cancel_from_the_button_script(lab, nearby):
    """Q13: the test-only button script plays a report, a long press in the
    cancel window, three pushes (cancel), three pushes after the window
    closed and a second report. The readout carries the 10 synthetic reports
    and both script reports, and one cancel with the first report's time."""
    image = firmware.beacon_hil(defines=("CONFIG_DSA_DEV_SELF_REPORT_SCRIPT=y",), suffix="_srscript")
    lab.ensure_a(image, erase=True)
    lab.reset_a(wait_for=r"Self-report script starts")
    lab.dut_a.wait_for(r"Self-report script done", G27_SCRIPT_S)
    lines = list(lab.dut_a.lines)
    cancelled = [int(m.group(1)) for m in map(re.compile(r"Cancelled self report of uptime (\d+) s").search, lines) if m]
    ignored = [line for line in lines if "Self report ignored: cancel window open" in line]
    assert len(cancelled) == 1, f"RTT cancel lines: {cancelled}"
    assert len(ignored) == 1, f"RTT ignored lines: {ignored}"
    result = full_readout(lab)
    assert result.finished and not result.undecodable, f"undecodable: {result.undecodable[:3]}"
    assert result.self_report_cancels == cancelled, f"cancels {result.self_report_cancels}, RTT {cancelled}"
    assert len(result.self_reports) == synthetic.HIL_SELF_REPORTS + 2, f"self-reports {result.self_reports}"
    # The script's second report: the one "Stored" line between the cancel and the end of the script.
    at = next(i for i, line in enumerate(lines) if "Cancelled self report of uptime" in line)
    stored = re.compile(r"Stored self report at uptime (\d+) s")
    second = [int(m.group(1)) for m in map(stored.search, lines[at + 1:]) if m]
    assert len(second) == 1, f"reports after the cancel: {second}"
    for t in (cancelled[0], second[0]):
        assert t in result.self_reports, f"script report {t} not read out"


G28_CONTACT_STORAGE = (0x6E000, 0xF1000)  # Network_Beacon_nrf54/pm_static.yml


@pytest.mark.parametrize("variant", ["hil", "hil_flash"])
def test_g28_beacon_flashed_over_another_app_keeps_its_contacts(lab, nearby, variant):
    """B15 (fixed by S22): the Nordic LBS sample runs first and leaves its
    data in the beacon's contact partition; the beacon is then flashed
    WITHOUT erase. Until S22 it reported 0 contacts (2026-11-20). The hil
    build keeps its 500 contacts in RAM, hil_flash writes 37 blocks over the
    foreign data. A drain after the first boot removes the blocks that
    `west flash` and the first reset wrote, so the readout of the next boot
    holds exactly this boot's contacts."""
    lab.ensure_a(firmware.nordic_lbs(), erase=True)
    time.sleep(5.0)
    address, size = G28_CONTACT_STORAGE
    foreign = sum(1 for b in lab.dut_a.read_memory(address, size) if b != 0xFF)
    assert foreign > 0, "LBS left nothing in the contact partition: the test proves nothing"
    if variant == "hil":
        image, n, fill_s = firmware.beacon_hil(), N, 30.0
    else:
        image, n, fill_s = (firmware.beacon_hil((firmware.CONFIGS / "hil_flash.conf",), suffix="_flash"),
                            synthetic.FLASH_CONTACTS, 90.0)
    lab.ensure_a(image, keep_flash=True)
    if variant == "hil_flash":
        lab.reset_a(timeout=fill_s)
        lab.dut_a.collect(10)
        with lab.dut_a.polled():
            full_readout(lab, timeout=600)  # drain the blocks of the earlier boots
    lab.reset_a(timeout=fill_s)
    lab.dut_a.collect(10 if variant == "hil_flash" else 1)
    with lab.dut_a.polled():
        result = full_readout(lab, timeout=600)
    own = nearby.own(result.contacts)
    problems = synthetic.check_complete(own, n)
    print(f"G28 {variant}: {foreign} foreign bytes, header {result.tcv[1]}, received {len(result.contacts)}")
    assert result.finished, "readout not finished"
    assert not problems, "; ".join(problems)
    assert result.tcv[1] == len(result.contacts), f"header {result.tcv[1]}, received {len(result.contacts)}"
