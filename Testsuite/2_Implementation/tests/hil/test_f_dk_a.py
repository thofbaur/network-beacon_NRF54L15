"""F1-F4 - hardware tests that need only DK A (J-Link USB).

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


def test_f1_flash_ring_store_on_target(lab):
    image = firmware.f1_target()
    lab.ensure_a(image)
    dut = lab.dut_a
    dut.reset()
    # RTT sometimes drops the very last line ("PROJECT EXECUTION ..."), so
    # the end of the summary block counts as the end too.
    dut.wait_for(r"PROJECT EXECUTION (SUCCESSFUL|FAILED)|TESTSUITE SUMMARY END", timeout=300)
    dut.collect(2)
    failed = [line for line in dut.lines if re.search(r"FAIL - test_|SUITE FAIL|PROJECT EXECUTION FAILED", line)]
    passed = [line for line in dut.lines if re.search(r"SUITE PASS - 100\.00%|PROJECT EXECUTION SUCCESSFUL", line)]
    assert passed and not failed, "on-target storage tests failed: " + "; ".join(failed)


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
