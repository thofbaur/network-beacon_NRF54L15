"""D5 - the laptop station reads the advertised status bytes the way the
beacon writes them (Release 2.0 S12).

dsa_station.py (status bit names, data-level and battery masks, the
self-report-pending bit) against shared/common_include.h and device.h.
See 1_Specification/D_contract.md.
"""

from __future__ import annotations

import pytest

from cparse import parse_defines
from repo import BEACON_SRC, COMMON_INCLUDE, STATION_DIR, load_module


@pytest.fixture(scope="module")
def st():
    return load_module(STATION_DIR / "dsa_station.py", "dsa_station_d5")


@pytest.fixture(scope="module")
def defines():
    values = parse_defines(COMMON_INCLUDE)
    values.update(parse_defines(BEACON_SRC / "device.h"))
    return values


def test_d5_status_bit_names_match_the_beacon(st, defines):
    bits = {"scan error": "RADIO_STATUS_SCAN_ERROR", "NUS error": "RADIO_STATUS_NUS_ERROR",
            "storage full": "STORAGE_STATUS_STORAGE_FULL", "parameter error": "STORAGE_STATUS_PARAM_ERROR",
            "storage error": "STORAGE_STATUS_STORAGE_ERROR", "motion unavailable": "RADIO_STATUS_MOTION_UNAVAILABLE",
            "motion probe timeout": "RADIO_STATUS_MOTION_PROBE_TIMEOUT",
            "self-report pending": "RADIO_STATUS_SELF_REPORT_PENDING"}
    assert {name: 1 << bit for bit, name in st.STATUS_BITS} == {name: defines[c] for name, c in bits.items()}


def test_d5_self_report_pending_bit_matches_the_beacon(st, defines):
    assert st.SELF_REPORT_PENDING == defines["RADIO_STATUS_SELF_REPORT_PENDING"]


def test_d5_network_status_masks_match_the_beacon(st, defines):
    assert st.DATA_LEVEL_MASK == defines["DATA_LEVEL_MASK"]
    assert st.BATTERY_MASK == defines["BATTERY_LEVEL_MASK"]
    assert st.BATTERY_MASK >> defines["P_SHIFT_STATUS_BATTERY"] == 0x07
    assert st.DATA_LEVEL_MASK & defines["ECO_MODE_MASK"] == 0
    assert st.BATTERY_MASK & defines["ECO_MODE_MASK"] == 0
