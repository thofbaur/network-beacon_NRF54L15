"""F1-F5 - hardware tests that need only DK A (J-Link USB).

See 1_Specification/F_hil_single_dk.md.
"""

from __future__ import annotations

import re
import time

import pytest

import ble
import drift
import firmware
from dut import Dut
from findings import finding
from repo import BEACON, PREREQ, read_text

pytestmark = pytest.mark.hil


@pytest.fixture(scope="module", autouse=True)
def _quiet_dk_b(quiet_dk_b):
    """DK A alone: see conftest.quiet_dk_b."""


F1_TIMEOUT_S = 600


@pytest.fixture(scope="module")
def f1_log(lab) -> list[str]:
    """One run of the on-target storage suite; F1 and F5 read its RTT log."""
    image = firmware.f1_target()
    lab.ensure_a(image)
    dut = lab.dut_a
    dut.reset()
    # RTT sometimes drops the last lines ("PROJECT EXECUTION ...", even
    # "TESTSUITE SUMMARY END"), so the suite result line counts as the end too.
    dut.wait_for(r"PROJECT EXECUTION (SUCCESSFUL|FAILED)|TESTSUITE SUMMARY END|SUITE (PASS|FAIL) - ",
                 timeout=F1_TIMEOUT_S)
    dut.collect(2)
    return list(dut.lines)


def test_f1_flash_ring_store_on_target(f1_log):
    failed = [line for line in f1_log if re.search(r"FAIL - test_|SUITE FAIL|PROJECT EXECUTION FAILED", line)]
    passed = [line for line in f1_log if re.search(r"SUITE PASS - 100\.00%|PROJECT EXECUTION SUCCESSFUL", line)]
    assert passed and not failed, "on-target storage tests failed: " + "; ".join(failed)


F5_BLOCKS = 239 + 50  # production contact capacity, then 50 discards (main.c)
F5_CYCLE_BLOCKS = 5 * 53 + 150  # reboots between fills, partial export, refill (main.c)
F5_APPEND_MAX_MS = 250
F5_INIT_MAX_MS = 1000
F5_DROP_MAX_MS = 250
F5_COMPACTION_APPENDS = 5
F5_COMPACTION_MAX_MS = 20000


def test_f5_contact_append_time_up_to_full(f1_log):
    """Each 4 KB contact flush must stay fast up to a full store and while
    the oldest blocks are discarded (B18: tens of seconds near full); so
    must the boot and the first retired block of an export with the store
    full (a metadata write there made NVS copy every block)."""
    appends = {}
    cycle = {}
    init_ms = drop_ms = None
    for line in f1_log:
        if m := re.search(r"F5 append (\d+) (\d+) ms", line):
            appends[int(m.group(1))] = int(m.group(2))
        elif m := re.search(r"F5 cycle (\d+) (\d+) ms", line):
            cycle[int(m.group(1))] = int(m.group(2))
        elif m := re.search(r"F5 init (\d+) ms", line):
            init_ms = int(m.group(1))
        elif m := re.search(r"F5 drop (\d+) ms", line):
            drop_ms = int(m.group(1))
    assert len(appends) >= 0.9 * F5_BLOCKS, f"only {len(appends)} of {F5_BLOCKS} append times in the RTT log"
    assert init_ms is not None and drop_ms is not None, "no init or drop time in the RTT log"
    slow = {n: ms for n, ms in sorted(appends.items()) if ms > F5_APPEND_MAX_MS}
    for start in range(0, F5_BLOCKS, 40):
        window = [appends[n] for n in range(start, min(start + 40, F5_BLOCKS)) if n in appends]
        if window:
            print(f"blocks {start}-{start + len(window) - 1}: max {max(window)} ms, mean {sum(window) / len(window):.0f} ms")
    print(f"init with full store: {init_ms} ms, first retired block: {drop_ms} ms")
    for lo, hi, what in ((0, 265, "5 boots x 53 blocks"), (265, F5_CYCLE_BLOCKS, "refill after a partial export")):
        window = [cycle[n] for n in range(lo, hi) if n in cycle]
        if window:
            print(f"{what}: max {max(window)} ms, mean {sum(window) / len(window):.0f} ms")
    assert len(cycle) >= 0.9 * F5_CYCLE_BLOCKS, f"only {len(cycle)} of {F5_CYCLE_BLOCKS} cycle times in the RTT log"
    slow_boots = {n: ms for n, ms in sorted(cycle.items()) if n < 265 and ms > F5_APPEND_MAX_MS}
    # An export writes its delete and metadata records behind the blocks it
    # leaves unread; when the refill brings the NVS ring round to them, NVS
    # copies those blocks once (measured 2026-11-24: 3 appends, 11 s for 139
    # blocks). Inherent to NVS; allowed once, bounded, and fast afterwards.
    refill_slow = {n: ms for n, ms in sorted(cycle.items()) if n >= 265 and ms > F5_APPEND_MAX_MS}
    assert not slow, (f"{len(slow)} appends over {F5_APPEND_MAX_MS} ms, first at block {next(iter(slow))}, "
                      f"max {max(slow.values())} ms")
    assert init_ms <= F5_INIT_MAX_MS, f"init with full store took {init_ms} ms"
    assert drop_ms <= F5_DROP_MAX_MS, f"first retired block of the full store took {drop_ms} ms"
    assert not slow_boots, (f"{len(slow_boots)} appends over {F5_APPEND_MAX_MS} ms with reboots between "
                            f"fills, first at {next(iter(slow_boots))}, max {max(slow_boots.values())} ms")
    if refill_slow:
        print(f"one-time compaction after the partial export: {refill_slow}")
        assert len(refill_slow) <= F5_COMPACTION_APPENDS, f"compaction spread over {len(refill_slow)} appends"
        assert sum(refill_slow.values()) <= F5_COMPACTION_MAX_MS, f"compaction took {sum(refill_slow.values())} ms"
        assert max(refill_slow) - min(refill_slow) < F5_COMPACTION_APPENDS, f"more than one compaction: {refill_slow}"


@pytest.mark.ble
@pytest.mark.parametrize("variant", ["hil", "hil_flash"])
def test_f2_boot_smoke(lab, variant):
    image = firmware.beacon_hil() if variant == "hil" else firmware.beacon_hil(
        (firmware.CONFIGS / "hil_flash.conf",), suffix="_flash")
    lab.ensure_a(image)
    dut = lab.dut_a
    dut.reset()
    dut.wait_for(r"Starting DSA Network Beacon", timeout=10)
    dut.wait_for(r"Filled network contact buffer", timeout=60)
    log = "\n".join(dut.collect(2.0) + dut.lines)
    failures = [line for line in log.splitlines() if re.search(r"(?i)\bfail(ed|ure)?\b", line)]
    assert not failures, f"error lines at boot: {failures}"
    advert = lab.advert_a()
    assert advert.name == "DSA"
    assert advert.beacon_id == lab.boards.dk_a.beacon_id, "beacon resolved a different own ID"
    storage_bits = advert.radio_status & 0b0001_1111
    assert storage_bits == 0, f"radio/storage status bits set at boot: 0x{advert.radio_status:02x}"
    assert advert.radio_status & 0x20, "DK has no ADXL367: 'motion unavailable' (bit 5) must be set"


def test_f2_version_reported_at_boot(lab):
    if not (BEACON / "VERSION").exists():
        pytest.skip(f"{PREREQ}: Network_Beacon_nrf54/VERSION (firmware version + git hash in the image)")
    lab.ensure_a(firmware.beacon_hil())
    lab.dut_a.reset()
    lab.dut_a.wait_for(r"(?i)version\s+\d+\.\d+\.\d+.*[0-9a-f]{7}", timeout=10)


@pytest.mark.slow
def test_f3_timer_drift_against_pc_clock(lab):
    """Beacon uptime vs the computer clock over 60 minutes, millisecond
    resolution (hil/drift.py): a checkpoint every 5 min, debugger detached
    in between. Limit 50 ppm (B5: tags ran about +240 ppm in the field)."""
    lab.ensure_a(firmware.beacon_hil((firmware.CONFIGS / "hil_uptime.conf",), suffix="_uptime"))
    lab.reset_a()
    lab.close()  # detach: the chip must sleep as in the field
    result = drift.DriftResult()
    for i in range(13):
        if i:
            time.sleep(300)
        result.checkpoints.append(drift.checkpoint(lab.boards.dk_a.jlink_serial))
    print(f"timer drift: {result.drift_ppm:+.1f} ppm over {result.span_s / 60:.0f} min, "
          f"largest residual {result.residual_ms:.1f} ms")
    assert abs(result.drift_ppm) < 50, f"beacon timer drifts {result.drift_ppm:+.1f} ppm against the computer clock"


def test_f4_watchdog_recovers_from_hang(lab):
    if "CONFIG_WATCHDOG=y" not in read_text(BEACON / "prj.conf"):
        pytest.skip(f"{PREREQ}: watchdog (open decision) and its test-only hang trigger")
    pytest.fail("watchdog present: implement the hang trigger and recovery check (see spec F4)")
