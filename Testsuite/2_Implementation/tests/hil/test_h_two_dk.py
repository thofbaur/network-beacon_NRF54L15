"""H1-H14 - hardware tests with DK A (beacon under test) and DK B in a
changing role: Commander (Control with UART commands), Beacon partner,
Base, or Scan_New_Tags. See 1_Specification/H_hil_two_dk.md.
"""

from __future__ import annotations

import csv
import time

import pytest

import ble
import firmware
import frames
import synthetic
from repo import SCAN_TAGS, dsa_logger, git, load_module
from uart import BaseLink, Commander, ScannerLink

pytestmark = [pytest.mark.hil, pytest.mark.two_dk]

# P_* parameter values (shared/common_include.h)
P_MAIN_LED_ACTIVE = 0x21
P_MAIN_LED_INTERVAL_S = 0x22
P_RSSI_NETWORK = 0x64
P_RSSI_LOCATION = 0x65
P_NETWORK_RESET_PARAMS = 0x6C
P_TRACKING_ACTIVE = 0x6D
P_ADV_INTERVAL_MS = 0x81
P_SCAN_INTERVAL_MS = 0x83
P_SCAN_WINDOW_MS = 0x85
P_ECO_SCAN_PERIOD_S = 0x87
P_RADIO_RESET_PARAMS = 0x8C
P_SET_RAD_ACTIVE = 0x8D
P_MOTION_INACTIVITY_TIMEOUT_S = 0xA2
BROADCAST = 0xFF

# (parameter, valid value, RTT line on DK A, invalid value or None)
COMMAND_TABLE = [
    (P_MAIN_LED_ACTIVE, 1, r"Status LED enabled", 2),
    (P_MAIN_LED_INTERVAL_S, 5, r"Status LED interval set to 5 s", 0),
    (P_RSSI_NETWORK, 70, r"Network RSSI threshold set to -70 dBm", 256),
    (P_RSSI_LOCATION, 90, r"Location RSSI threshold set to -90 dBm", 300),
    (P_TRACKING_ACTIVE, 0, r"Network contact tracking disabled", 2),
    (P_MOTION_INACTIVITY_TIMEOUT_S, 60, r"Inactivity timeout set to 60 s", 0),
]


@pytest.fixture
def commander(hil_beacon, require_commander):
    hil_beacon.ensure_b(firmware.control_commander())
    with hil_beacon.dk_b_uart(Commander) as cmd:
        yield cmd


@pytest.mark.parametrize("param, valid, rtt, invalid", COMMAND_TABLE, ids=[hex(c[0]) for c in COMMAND_TABLE])
def test_h1_command_applied_and_invalid_rejected(hil_beacon, commander, param, valid, rtt, invalid):
    dut = hil_beacon.dut_a
    dut.clear()
    commander.send(hil_beacon.boards.dk_a.beacon_id, param, valid)
    dut.wait_for(rtt, timeout=15)
    if invalid is not None:
        dut.clear()
        commander.send(hil_beacon.boards.dk_a.beacon_id, param, invalid)
        dut.wait_for(r"Rejecting", timeout=15)


def test_h1_broadcast_and_foreign_target(hil_beacon, commander):
    dut = hil_beacon.dut_a
    dut.clear()
    commander.send(BROADCAST, P_RSSI_NETWORK, 71)
    dut.wait_for(r"Network RSSI threshold set to -71 dBm", timeout=15)
    dut.clear()
    commander.send((hil_beacon.boards.dk_a.beacon_id + 1) & 0xFF, P_RSSI_NETWORK, 72)
    dut.wait_for(r"Ignoring command for target", timeout=15)


def test_h1_parameters_persist_across_reset(hil_beacon, commander):
    dut = hil_beacon.dut_a
    commander.send(hil_beacon.boards.dk_a.beacon_id, P_RSSI_NETWORK, 66)
    dut.wait_for(r"set to -66 dBm", timeout=15)
    hil_beacon.reset_a()
    assert not any("No stored network parameters" in line for line in dut.lines)
    commander.send(hil_beacon.boards.dk_a.beacon_id, P_NETWORK_RESET_PARAMS, 0)
    dut.wait_for(r"Network parameters reset", timeout=15)


def test_h2_manual_eco_mode_round_trip(hil_beacon, commander):
    a = hil_beacon.boards.dk_a.beacon_id
    commander.send(a, P_ECO_SCAN_PERIOD_S, 10)
    commander.send(a, P_SET_RAD_ACTIVE, 0)
    time.sleep(5)
    # In eco mode scanning runs in bursts every 10 s; a command sent for
    # 15 s must be received.
    hil_beacon.dut_a.clear()
    commander.send(a, P_SET_RAD_ACTIVE, 1, duration_ms=15000)
    hil_beacon.dut_a.wait_for(r"Command parameter 0x8d value 1", timeout=5)
    result = ble.readout(hil_beacon.advert_a())
    assert len(result.eco_sessions) == 1, "leaving eco mode must log one eco session"
    enter, leave = result.eco_sessions[0]
    assert 0 < leave - enter < 120
    commander.send(a, P_RADIO_RESET_PARAMS, 0)


@pytest.fixture
def partner_beacon(hil_beacon):
    """DK B runs the partner beacon. If DK B ran something else (e.g. the
    Base of H12, which connects to DK A during its fill), DK A is reset
    again once DK B has been reprogrammed."""
    image = firmware.beacon_partner()
    reprogrammed = hil_beacon.current.get(hil_beacon.boards.dk_b.jlink_serial) != image.name
    hil_beacon.ensure_b(image)
    if reprogrammed:
        hil_beacon.reset_a()
    return hil_beacon.boards.dk_b.beacon_id


def test_h3_contacts_with_partner_recorded(hil_beacon, partner_beacon):
    ble.readout(hil_beacon.advert_a())  # drain synthetic data
    time.sleep(30)  # default scan: 120 ms window every 7 s
    result = ble.readout(hil_beacon.advert_a())
    partner = [c for c in result.contacts if c[0] == partner_beacon and not synthetic.contact_is_synthetic(c)]
    assert partner, f"no contacts with beacon {partner_beacon} recorded in 30 s"
    assert all(-100 <= rssi <= -10 for _, _, rssi in partner)


def test_h3_thresholds_and_tracking(hil_beacon, partner_beacon, require_commander):
    a = hil_beacon.boards.dk_a.beacon_id
    hil_beacon.ensure_b(firmware.control_commander())
    with hil_beacon.dk_b_uart(Commander) as commander:
        commander.send(a, P_RSSI_NETWORK, 0)  # nothing is closer than 0 dBm
    hil_beacon.ensure_b(firmware.beacon_partner())
    ble.readout(hil_beacon.advert_a())
    time.sleep(30)
    none = ble.readout(hil_beacon.advert_a())
    assert not [c for c in none.contacts if c[0] == partner_beacon], "threshold 0 must reject every contact"
    hil_beacon.ensure_b(firmware.control_commander())
    with hil_beacon.dk_b_uart(Commander) as commander:
        commander.send(a, P_NETWORK_RESET_PARAMS, 0)


def test_h4_location_tag_uses_location_threshold(hil_beacon, require_commander):
    a = hil_beacon.boards.dk_a.beacon_id
    hil_beacon.ensure_b(firmware.control_commander())
    with hil_beacon.dk_b_uart(Commander) as commander:
        commander.send(a, P_RSSI_NETWORK, 0)
        commander.send(a, P_RSSI_LOCATION, 255)
    hil_beacon.ensure_b(firmware.beacon_partner(location_tag=True))
    ble.readout(hil_beacon.advert_a())
    time.sleep(30)
    result = ble.readout(hil_beacon.advert_a())
    assert [c for c in result.contacts if c[0] == hil_beacon.boards.dk_b.beacon_id], (
        "DSL partner not recorded although the location threshold accepts everything"
    )
    hil_beacon.ensure_b(firmware.control_commander())
    with hil_beacon.dk_b_uart(Commander) as commander:
        commander.send(a, P_NETWORK_RESET_PARAMS, 0)


def contacts_from_base(transfer) -> list[tuple[int, int, int]]:
    out = []
    for msg in transfer:
        for line in msg.output_lines:
            if line.startswith("ID2: "):
                parts = [p.split(": ")[1] for p in line.split(", ")]
                out.append((int(parts[0]), int(parts[1]), int(parts[2])))  # "RSSI: -r": the sign is in the text
    return out


@pytest.fixture
def base_chain(lab, require_base_autostart):
    """DK A runs the hil beacon build, DK B the Base (autostart) targeting
    it. No reset here: with the Base reading DK A the RTT log is too busy
    for the fill line; base_readouts_after_reset() resets DK A itself."""
    image = firmware.beacon_hil()
    lab.ensure_a(image, erase=lab.current.get(lab.boards.dk_a.jlink_serial) != image.name)
    lab.ensure_b(firmware.base_hil(lab.boards.dk_a.beacon_id))
    return lab


H5_MAX_REAL = 10  # real contacts from tags in range; more point to corruption


def test_h5_production_chain_through_base(base_chain):
    """The Base (autostart) may read DK A while it still fills after the
    reset, so the 500 contacts can arrive in more than one readout; across
    them each must arrive exactly once. Records that are not synthetic come
    from tags in range (e.g. tag 153) and are left out, up to H5_MAX_REAL."""
    a = base_chain.boards.dk_a.beacon_id
    with base_chain.dk_b_uart(BaseLink) as base:
        readouts, finished = base_readouts_after_reset(base_chain, base, a)
    transfer = [m for readout in readouts for m in readout]
    contacts = contacts_from_base(transfer)
    real = [c for c in contacts if not synthetic.contact_is_synthetic(c)]
    assert len(real) <= H5_MAX_REAL, f"{len(real)} records that are not synthetic, e.g. {real[:3]}"
    problems = synthetic.check_complete([c for c in contacts if synthetic.contact_is_synthetic(c)],
                                        synthetic.HIL_CONTACTS)
    assert not problems, "; ".join(problems)
    assert finished, "no 'Transfer complete' after the readout that completed the contacts"
    lines = [line for m in transfer for line in m.output_lines]
    assert any(line.startswith("Contact Count: ") for line in lines)
    assert sum(line.startswith("Self-report time:") for line in lines) == synthetic.HIL_SELF_REPORTS


def test_h5_production_chain_with_id_48(lab, require_force_id, require_base_autostart):
    """End-to-end regression for 2e1f52d: a beacon with ID 48 must arrive
    in the log as ID 48, not as '0'."""
    image = firmware.beacon_hil(defines=("CONFIG_DSA_DEV_FORCE_ID=48",), suffix="_id48")
    lab.ensure_a(image)
    lab.reset_a()
    lab.ensure_b(firmware.base_hil(48))
    with lab.dk_b_uart(BaseLink) as base:
        transfer = base.wait_finished(48, timeout=180)
    assert all(m.beacon_id == "48" for m in transfer)
    assert len(contacts_from_base(transfer)) == synthetic.HIL_CONTACTS


def test_h6_base_recovers_from_beacon_reset_mid_transfer(hil_beacon, require_base_autostart):
    a = hil_beacon.boards.dk_a.beacon_id
    hil_beacon.ensure_b(firmware.base_hil(a))
    with hil_beacon.dk_b_uart(BaseLink) as base:
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            base.poll()
            if any(m.flag_value == frames.FLAG_DATA for m in base.messages):
                break
            time.sleep(0.05)
        hil_beacon.dut_a.reset()  # beacon disappears mid-transfer
        base.messages.clear()
        transfer = base.wait_finished(a, timeout=240)
    assert not synthetic.check_complete(contacts_from_base(transfer), synthetic.HIL_CONTACTS)


def test_h7_scan_new_tags_workflow(lab, tmp_path):
    if lab.boards.dk_b is None or not lab.boards.dk_b.vcom:
        pytest.skip("DK B (with vcom) not configured in boards.toml")
    lab.ensure_a(firmware.nordic_lbs())
    lab.ensure_b(firmware.scan_new_tags())
    with lab.dk_b_uart(ScannerLink) as scanner:
        lab.dut_a.reset(clear_log=False)
        line = scanner.wait_device("Nordic_LBS", timeout=60)
    read_tags = load_module(SCAN_TAGS / "read_tags.py", "dsa_test_read_tags")
    m = read_tags.LINE_RE.match(line)
    assert m, f"scanner line not understood by read_tags.py: {line}"
    addr = m.group("addr").split(":")
    gen = load_module(SCAN_TAGS / "generate_ids.py", "dsa_test_generate_ids")
    gen.SCRIPT_DIR = str(tmp_path)
    with open(tmp_path / "tag_adresses_hil.csv", "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([*read_tags.CSV_HEADER, "physical_id"])  # manual step (see A3)
        writer.writerow(["Nordic_LBS", *addr, "200"])
    gen.main()
    text = (tmp_path / "ids.c").read_text()
    expected = ", ".join(f"0x{b.upper()}" for b in reversed(addr))
    assert expected in text, f"reversed address {expected} not in generated ids.c"
    lab.current.pop(lab.boards.dk_a.jlink_serial, None)  # DK A must be reprogrammed (and erased) next


@pytest.mark.slow
def test_h8_contacts_during_readouts(hil_beacon, partner_beacon):
    """Contacts keep arriving while the store is exported and flushed."""
    seen: dict[int, int] = {}
    neighbours = {partner_beacon, *hil_beacon.boards.tag_ids}  # real contacts: DK B and tags on the bench
    for _ in range(20):
        result = ble.readout(hil_beacon.advert_a())
        for c in result.contacts:
            if synthetic.contact_is_synthetic(c) and c[0] not in neighbours:
                seen[c[1]] = seen.get(c[1], 0) + 1
            elif c[0] not in neighbours:
                pytest.fail(f"corrupted record {c}")
        assert not result.undecodable
        time.sleep(5)
    dupes = {t: n for t, n in seen.items() if n > 1}
    assert len(dupes) <= 48, f"{len(dupes)} synthetic contacts delivered more than once"


@pytest.mark.tags
def test_h9_base_reads_several_beacons(lab, require_base_autostart):
    if not lab.boards.tag_ids:
        pytest.skip("no tags listed in boards.toml [tags]")
    lab.ensure_a(firmware.beacon_hil())
    lab.ensure_b(firmware.base_hil(255))  # 255: any beacon
    with lab.dk_b_uart(BaseLink) as base:
        # Reset DK A only now: the Base autostarts after flashing and would
        # read DK A's 500 contacts (about 2 s) before the UART is open. No
        # wait for the fill line: with the Base reading at once, the RTT log
        # is too busy for it (as base_readouts_after_reset).
        lab.reset_a(wait_for=None)
        for beacon_id in [lab.boards.dk_a.beacon_id, *lab.boards.tag_ids]:
            transfer = base.wait_finished(beacon_id, timeout=600)
            assert contacts_from_base(transfer), f"no contacts from beacon {beacon_id}"


@pytest.mark.slow
def test_h10_contact_detection_rate(hil_beacon, partner_beacon):
    ble.readout(hil_beacon.advert_a())
    minutes = 10
    time.sleep(minutes * 60)
    result = ble.readout(hil_beacon.advert_a())
    partner = [c for c in result.contacts if c[0] == partner_beacon and not synthetic.contact_is_synthetic(c)]
    rate = len(partner) / minutes
    print(f"contacts per minute with a partner at ~1 m: {rate:.1f}")
    # 120 ms scan window every 7 s, partner advertising every 90-120 ms:
    # about 8.6 windows/min with ~1 advert each.
    assert 3 <= rate <= 30, f"unexpected contact rate {rate:.1f}/min"


ECO_PERIOD_S = 20  # configs/hil_eco.conf
RADIO_STATUS_SCAN_ERROR = 0x01
ECO_MODE_MASK = 0x80


def test_h11_eco_mode_scans_in_bursts(lab):
    """DK A boots in eco mode (the mode P_SET_RAD_ACTIVE = 0 selects) and
    must keep scanning in bursts: contacts with DK B arrive, at least one
    burst period apart. Finding 4: the old firmware recorded none."""
    lab.ensure_b(firmware.beacon_partner())
    partner = lab.boards.dk_b.beacon_id
    lab.ensure_a(firmware.beacon_hil((firmware.CONFIGS / "hil_eco.conf",), suffix="_eco"))
    lab.reset_a()
    advert = lab.advert_a()
    assert advert.network_status & ECO_MODE_MASK, "eco bit not advertised in eco mode"
    ble.readout(advert)  # drain the synthetic data
    time.sleep(5 * ECO_PERIOD_S)
    advert = lab.advert_a()
    assert not advert.mfg[1] & RADIO_STATUS_SCAN_ERROR, "scan error bit set in eco mode"
    result = ble.readout(advert)
    timers = sorted({c[1] for c in result.contacts
                     if c[0] == partner and not synthetic.contact_is_synthetic(c)})
    # One 100 ms burst can straddle a second boundary: times within 2 s are
    # one burst.
    bursts = [t for i, t in enumerate(timers) if i == 0 or t - timers[i - 1] > 2]
    print(f"contact times with DK B: {timers}; bursts at {bursts}")
    assert len(bursts) >= 2, (f"contacts with DK B in {len(bursts)} burst(s) during "
                              f"{5 * ECO_PERIOD_S} s of eco mode: the scan bursts do not run")
    gaps = [b - a for a, b in zip(bursts, bursts[1:])]
    # Continuous scanning would give gaps of about 7 s (scan interval).
    assert min(gaps) >= ECO_PERIOD_S - 3, f"contact times {timers}: gaps {gaps} shorter than the burst period"


H12_READOUTS = 100
H12_FINISHED_GRACE_S = 3.0


def base_readouts_after_reset(lab, base, beacon_id: int, timeout: float = 180.0,
                              contacts: int = synthetic.HIL_CONTACTS) -> tuple[list[list], bool]:
    """Reset DK A (500 synthetic contacts) and follow the Base's readouts of
    it until all synthetic contacts arrived: (the readouts up to the one
    that completed them, each a list of Base messages; 'Transfer complete'
    seen for that last readout). A readout starts with the beacon's Status
    line. The Base (autostart) may connect while the beacon still fills, so
    the contacts are counted across readouts. 'Transfer complete' may follow
    within H12_FINISHED_GRACE_S. The reset does not wait for the RTT log: a
    tag in range floods it ('Found target device') and the fill line gets
    lost."""
    base.poll()
    base.messages.clear()
    lab.reset_a(wait_for=None)

    def readouts() -> list[list]:
        own = [m for m in base.messages if m.beacon_id == str(beacon_id)]
        starts = [i for i, m in enumerate(own) if any(line.startswith("Status:") for line in m.output_lines)]
        return [own[a:b] for a, b in zip(starts, starts[1:] + [len(own)])]

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        base.poll()
        seen: set[int] = set()
        for k, readout in enumerate(readouts()):
            seen |= {c[1] for c in contacts_from_base(readout) if synthetic.contact_is_synthetic(c)}
            if len(seen) < contacts:
                continue
            grace = time.monotonic() + H12_FINISHED_GRACE_S
            while True:
                done = readouts()[: k + 1]
                lines = [line for m in done[-1] for line in m.output_lines]
                if "Transfer complete. Disconnecting" in lines or time.monotonic() > grace:
                    return done, "Transfer complete. Disconnecting" in lines
                time.sleep(0.1)
                base.poll()
        time.sleep(0.1)
    raise TimeoutError(f"no complete readout of beacon {beacon_id} through the Base within {timeout}s")


H12_BEACON_TIMEOUT_LINE = "Central still connected after finished"  # nus.c, B17 timeout path


@pytest.mark.slow
def test_h12_finished_through_base_in_every_readout(base_chain):
    """Finding 10 seen from the Base (the production central, raw output):
    100 readouts of DK A, each after a reset (500 contacts), must all end
    with 'Transfer complete' on the Base UART, and the Base must end the
    link itself after 'finished' (B19): DK A's RTT log must not show its
    1 s timeout disconnect."""
    a = base_chain.boards.dk_a.beacon_id
    dut = base_chain.dut_a
    missing = []
    beacon_ended = []
    with base_chain.dk_b_uart(BaseLink) as base, dut.polled():
        for i in range(H12_READOUTS):
            readouts, finished = base_readouts_after_reset(base_chain, base, a)
            if not finished:
                missing.append((i, len(contacts_from_base(readouts[-1]))))
            time.sleep(1.5)  # past the beacon's 1 s timeout, before the next reset clears the log
            if any(H12_BEACON_TIMEOUT_LINE in line for line in dut.lines):
                beacon_ended.append(i)
    print(f"'Transfer complete' missing in {len(missing)} of {H12_READOUTS} readouts: {missing[:10]}; "
          f"beacon ended the link after its timeout in {len(beacon_ended)}: {beacon_ended[:10]}")
    assert not missing, (f"'Transfer complete' missing in {len(missing)} of {H12_READOUTS} readouts "
                         f"(index, contacts received): {missing[:10]}")
    assert not beacon_ended, (f"the Base did not end the link after 'finished' in {len(beacon_ended)} "
                              f"readouts (the beacon's timeout did): {beacon_ended[:10]}")


# Readouts with contacts directly followed by the other beacon. 30: with the
# field's 57 % a loss is certain, at 10 % the chance of none is 4 %. The tag
# is ready about every 20th readout (one contact per 1-2 min), so ~50 min.
H13_SWITCHES = int(__import__("os").environ.get("DSA_H13_SWITCHES", "30"))
H13_SWITCH_GAP_S = 2.0  # "directly": the field's "within 1 s" between whole-second logger stamps (B19)
H13_READOUT_LEVEL = 1  # beacons with contacts (empty readouts hardly ever lose 'finished'); a tag often holds one
H13_IDLE_S = 3.0  # a readout without 'finished' counts as ended after this time without messages
H13_TIMEOUT_S = 3 * 3600  # the tag records about one contact per minute


def _h13_image(kind: str, ref: str | None, tmp_path) -> tuple[firmware.Image, list]:
    """The Base (any beacon, level H13_READOUT_LEVEL, autostart) or the hil
    beacon from the working tree, or from the git ref `ref` (a worktree,
    removed by the caller). Only for the analysis runs of finding 12."""
    level = f"CONFIG_DSA_READOUT_LEVEL={H13_READOUT_LEVEL}"
    if kind == "base":
        if ref is None:
            image = firmware.base_hil(255)
            return firmware.Image(image.name + "_h13", image.app, image.board, image.confs,
                                  (*image.defines, level)), []
    elif ref is None:
        return firmware.beacon_hil(), []
    tree = tmp_path / f"{kind}_{ref}"
    git("worktree", "add", "--detach", str(tree), ref)
    if kind == "base":
        image = firmware.Image(f"base_hil_255_h13_{ref}", tree / "Network_Base_nrf54", firmware.DK,
                               (firmware.CONFIGS / "base_hil.conf",),
                               ("CONFIG_DSA_TARGET_BEACON_ID=255", f"CONFIG_{firmware.BASE_AUTOSTART}=y", level))
    else:
        image = firmware.Image(f"beacon_hil_{ref}", tree / "Network_Beacon_nrf54", firmware.DK,
                               (tree / "Network_Beacon_nrf54" / "dsa_dev.conf", firmware.CONFIGS / "hil.conf"))
    return image, [tree]


def h13_summary(records: list[dict]) -> dict[tuple[str, bool], tuple[int, int]]:
    """(beacon, followed directly) -> (readouts with contacts, of them without 'finished')."""
    out: dict[tuple[str, bool], list[int]] = {}
    for r in records:
        if r["contacts"]:
            entry = out.setdefault((r["beacon"], r["direct"]), [0, 0])
            entry[0] += 1
            entry[1] += not r["finished"]
    return {k: (v[0], v[1]) for k, v in sorted(out.items())}


@pytest.mark.slow
@pytest.mark.tags
def test_h13_finished_when_the_next_beacon_follows(lab, require_base_autostart, tmp_path):
    """Finding 12 (B19) on the bench: the Base (any beacon, level 1) reads
    DK A (500 contacts after each reset) and a tag from boards.toml [tags]
    alternately. Every readout with contacts must end with 'Transfer
    complete', in particular when the other beacon's readout starts within
    2 s (field: next beacon in the same or next logger second, 57 % missing). The tag's storage is read out and emptied.
    Analysis runs: DSA_H13_BASE_REF / DSA_H13_BEACON_REF build the Base /
    DK A from a git ref instead of the working tree."""
    import os

    if not lab.boards.tag_ids:
        pytest.skip("no tags listed in boards.toml [tags]")
    a = str(lab.boards.dk_a.beacon_id)
    trees = []
    try:
        base_image, t = _h13_image("base", os.environ.get("DSA_H13_BASE_REF"), tmp_path)
        trees += t
        beacon_image, t = _h13_image("beacon", os.environ.get("DSA_H13_BEACON_REF"), tmp_path)
        trees += t
        lab.ensure_a(beacon_image, erase=lab.current.get(lab.boards.dk_a.jlink_serial) != beacon_image.name)
        lab.ensure_b(base_image)
        records: list[dict] = []
        with lab.dk_b_uart(BaseLink) as base:
            base.poll()
            base.messages.clear()
            lab.reset_a(wait_for=None)
            reset_after = 0  # DK A is reset once its readout number >= this ended
            deadline = time.monotonic() + H13_TIMEOUT_S
            while time.monotonic() < deadline:
                new = list(base.parser.feed(base.capture.take()))
                now = time.monotonic()
                for m in new:
                    if any(line.startswith("Status:") for line in m.output_lines):
                        if records:
                            prev = records[-1]
                            prev["direct"] = (m.beacon_id != prev["beacon"]
                                              and now - prev["last"] <= H13_SWITCH_GAP_S)
                            prev["ended"] = True
                            print(f"H13 readout {len(records) - 1}: beacon {prev['beacon']}, {prev['contacts']} "
                                  f"contacts, finished {prev['finished']}, next {m.beacon_id} after "
                                  f"{now - prev['last']:.1f} s", flush=True)
                        records.append({"beacon": m.beacon_id, "start": now, "last": now, "contacts": 0,
                                        "finished": False, "direct": False, "ended": False})
                        continue
                    if not records or m.beacon_id != records[-1]["beacon"]:
                        continue  # output of no tracked readout
                    r = records[-1]
                    r["last"] = now
                    r["contacts"] += sum(line.startswith("ID2: ") for line in m.output_lines)
                    r["finished"] |= "Transfer complete. Disconnecting" in m.output_lines
                own = [i for i, r in enumerate(records) if r["beacon"] == a]
                if own and own[-1] >= reset_after:
                    r = records[own[-1]]
                    if r["ended"] or r["finished"] or now - r["last"] > H13_IDLE_S:
                        lab.reset_a(wait_for=None)
                        reset_after = len(records)
                switches = sum(1 for r in records if r["contacts"] and r["direct"])
                if switches >= H13_SWITCHES:
                    break
                time.sleep(0.1)
    finally:
        for tree in trees:
            git("worktree", "remove", "--force", str(tree))
    records = records[:-1]  # the last readout may still be running
    summary = h13_summary(records)
    print(f"H13 base={os.environ.get('DSA_H13_BASE_REF', 'working tree')} "
          f"beacon={os.environ.get('DSA_H13_BEACON_REF', 'working tree')}: {len(records)} readouts")
    for (beacon, direct), (n, lost) in summary.items():
        print(f"  beacon {beacon}, {'next beacon within 2 s' if direct else 'no direct switch'}: "
              f"{lost} of {n} without 'Transfer complete'")
    lost = [(i, r["beacon"], r["contacts"]) for i, r in enumerate(records)
            if r["contacts"] and not r["finished"]]
    assert sum(1 for r in records if r["contacts"] and r["direct"]) >= H13_SWITCHES, (
        f"only {sum(1 for r in records if r['contacts'] and r['direct'])} direct switches in "
        f"{H13_TIMEOUT_S} s: {summary}")
    assert not lost, f"'Transfer complete' missing in {len(lost)} readouts (index, beacon, contacts): {lost[:10]}"


# H14 - logger stall (S4): the logger reads the Base's VCOM in one loop, so a
# stall of the loop (slow disk, virus scanner, loaded PC) must be bridged by
# the receive buffers between the Base UART and pyserial. 5 000 contacts are
# about 26 KB of Base output, 2.2 s at 115 200 baud: a 5 s pause covers the
# whole readout. Measured 2026-11-25 with pyserial's default (4 KB): 0 of 5 000
# contacts missing after a 0.5 s pause, 816 after 1 s, 2 400 after 2 s, 4 088
# after 5 s; with 1 MB none.
H14_CONTACTS = 5000
H14_PAUSES_S = (0.0, 0.5, 1.0, 2.0, 5.0)
H14_IDLE_S = 10.0  # the transfer counts as ended after this time without bytes
H14_QUIET_S = 2.0  # before each reset: no Base output for this long (no readout running)
H14_TIMEOUT_S = 120.0


class H14DefaultBuffer:
    """The logger's read loop with pyserial's default receive buffer (the
    logger before S4): the reference that shows the risk."""

    def __init__(self, port: str):
        import serial

        self._serial = serial.Serial(port, 115200, timeout=0.1)

    def read(self) -> bytes:
        return self._serial.read(self._serial.in_waiting or 1)

    def close(self) -> None:
        self._serial.close()


class H14Logger:
    """dsa_logger's own UartInput (with its receive buffer)."""

    def __init__(self, port: str):
        self._input = dsa_logger().UartInput(port, 115200)
        self._input.open()

    def read(self) -> bytes:
        return self._input.read()

    def close(self) -> None:
        self._input.close()


H14_READERS = {"default buffer": H14DefaultBuffer, "logger": H14Logger}


def h14_capture(lab, port: str, beacon_id: int, pause: float, reader_cls) -> dict:
    """Wait until the Base is quiet, reset DK A and read the Base's output
    with `reader_cls`, stopping the reading for `pause` seconds when the
    first contact line of DK A was decoded."""
    parser = dsa_logger().MessageParser()
    messages: list = []
    received = 0
    reader = reader_cls(port)
    try:
        quiet = time.monotonic()
        while time.monotonic() - quiet < H14_QUIET_S:
            if reader.read():
                quiet = time.monotonic()
        lab.reset_a(wait_for=None)
        stalled = False
        start = time.monotonic()
        last = start
        while time.monotonic() - start < H14_TIMEOUT_S:
            chunk = reader.read()
            now = time.monotonic()
            if chunk:
                received += len(chunk)
                last = now
                messages += parser.feed(chunk)
                if not stalled and contacts_from_base([m for m in messages if m.beacon_id == str(beacon_id)]):
                    stalled = True
                    time.sleep(pause)
            elif stalled and now - last > H14_IDLE_S:
                break
    finally:
        reader.close()
    own = [m for m in messages if m.beacon_id == str(beacon_id)]
    contacts = contacts_from_base(own)
    timers = {c[1] for c in contacts if synthetic.contact_is_synthetic(c)}
    lines = [line for m in own for line in m.output_lines]
    return {
        "bytes": received,
        "missing": len(set(range(1, H14_CONTACTS + 1)) - timers),
        "other": sum(1 for c in contacts if not synthetic.contact_is_synthetic(c)),
        "readouts": sum(line.startswith("Status:") for line in lines),
        "finished": sum(line == "Transfer complete. Disconnecting" for line in lines),
    }


@pytest.mark.slow
def test_h14_logger_stall_bridged_by_the_receive_buffer(lab, require_base_autostart):
    """S4: for each reader and pause, how many of the 5 000 contacts of one
    readout arrive. The logger (1 MB receive buffer) must lose none up to a
    5 s pause; the default buffer is measured for comparison only, but must
    lose none without a pause (otherwise the loss is not the reader's)."""
    a = lab.boards.dk_a.beacon_id
    image = firmware.beacon_hil(defines=(f"CONFIG_DSA_DEV_SYNTHETIC_CONTACT_COUNT={H14_CONTACTS}",),
                                suffix=f"_{H14_CONTACTS}")
    lab.ensure_a(image, erase=lab.current.get(lab.boards.dk_a.jlink_serial) != image.name)
    lab.ensure_b(firmware.base_hil(a))
    if lab.boards.dk_b is None or not lab.boards.dk_b.vcom:
        pytest.skip("DK B vcom not configured in boards.toml")
    results = {}
    for name, reader_cls in H14_READERS.items():
        for pause in H14_PAUSES_S:
            r = h14_capture(lab, lab.boards.dk_b.vcom, a, pause, reader_cls)
            results[(name, pause)] = r
            print(f"H14 {name}, pause {pause} s: {r['missing']} of {H14_CONTACTS} missing, {r['bytes']} bytes, "
                  f"{r['readouts']} readouts, {r['finished']} finished, {r['other']} other records", flush=True)
    baseline = [(k, r["missing"]) for k, r in results.items() if k[1] == 0.0 and r["missing"]]
    assert not baseline, f"contacts missing without a pause (not a reader stall): {baseline}"
    logger = [(k[1], r["missing"]) for k, r in results.items() if k[0] == "logger" and r["missing"]]
    assert not logger, f"the logger lost contacts during a stall (pause s, missing): {logger}"
    assert all(r["finished"] for k, r in results.items() if k[0] == "logger")
