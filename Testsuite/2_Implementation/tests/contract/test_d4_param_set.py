"""D4 - the laptop station encodes parameter sets as the beacon decodes them
(Release 2.0: Q10 content, Q17 transport).

dsa_command.py (encoder, answers, parameter table) against the beacon
sources: the layout constants, result codes and parameter codes of
shared/common_include.h, the firmware defaults (Kconfig, dsa.conf,
dsa_runtime.conf), the value ranges of led.c/network.c/radio.c/motion.c,
and one set signed by Python over a challenge that the beacon's own code
accepts in C12 (the same bytes in both tests).
See 1_Specification/D_contract.md.
"""

from __future__ import annotations

import hashlib
import hmac
import re

import pytest

from cparse import parse_defines
from repo import BEACON, BEACON_SRC, COMMON_INCLUDE, IMPLEMENTATION, STATION_DIR, load_module, read_text

TEST_KEY = bytes(range(16))
C12 = IMPLEMENTATION / "firmware_unit" / "tests" / "test_c12_param_set.c"


@pytest.fixture(scope="module")
def dc():
    return load_module(STATION_DIR / "dsa_command.py", "dsa_command")


@pytest.fixture(scope="module")
def defines():
    return parse_defines(COMMON_INCLUDE)


@pytest.fixture(scope="module")
def config():
    build = load_module(IMPLEMENTATION / "firmware_unit" / "build.py", "firmware_unit_build_d4")
    values = {name: default for name, (_t, default) in build.parse_kconfig_defaults(BEACON / "Kconfig").items()}
    for conf in ("dsa.conf", "dsa_runtime.conf"):
        values.update(build.parse_conf(BEACON / conf))
    return values


CHALLENGE = bytes(range(0x10, 0x18))


def c12_bytes(name):
    m = re.search(name + r"\[[A-Z_]*\]\s*=\s*\{(.*?)\};", read_text(C12), re.S)
    assert m, f"{name} not found in test_c12_param_set.c"
    return bytes(int(x, 16) for x in re.findall(r"0x[0-9a-fA-F]{2}", m.group(1)))


def test_d4_layout_constants_match_the_beacon(dc, defines):
    assert dc.FORMAT == defines["PARAM_SET_FORMAT"]
    assert dc.MAX_PARAMETERS == defines["PARAM_SET_MAX_TRIPLES"]
    assert dc.MAC_LEN == defines["PARAM_SET_MAC_LEN"]
    assert dc.CHALLENGE_LEN == defines["PARAM_SET_CHALLENGE_LEN"]
    assert dc.FLAG_PARAM == defines["DSA_NUS_FLAG_PARAM"]
    label = re.search(r'#define\s+PARAM_SET_MAC_LABEL\s+"([^"]*)"', read_text(COMMON_INCLUDE)).group(1)
    assert dc.MAC_LABEL == label.encode() and len(label) == defines["PARAM_SET_MAC_LABEL_LEN"]
    payload = dc.encode(TEST_KEY, "DSA", 1, {}, CHALLENGE)
    assert payload[defines["PARAM_SET_POS_FORMAT"]] == dc.FORMAT
    assert payload[defines["PARAM_SET_POS_VERSION"]] == 1
    assert payload[defines["PARAM_SET_POS_TYPE"]] == ord("A")
    assert payload[defines["PARAM_SET_POS_COUNT"]] == 0
    assert len(payload) == defines["PARAM_SET_MIN_LEN"]


def test_d4_result_codes_match_the_beacon(dc, defines):
    names = {"APPLIED": "APPLIED", "ALREADY_RUNNING": "ALREADY_RUNNING", "LOWER_VERSION": "LOWER_VERSION",
             "MAC_WRONG": "MAC", "NO_CHALLENGE": "NO_CHALLENGE", "OTHER_TYPE": "OTHER_TYPE",
             "MALFORMED": "MALFORMED", "UNKNOWN_PARAMETER": "UNKNOWN_PARAMETER", "VALUE": "VALUE",
             "BUSY": "BUSY", "STORAGE": "STORAGE"}
    for py, c in names.items():
        assert getattr(dc, py) == defines[f"PARAM_RESULT_{c}"], py
    assert set(dc.RESULTS) == {defines[f"PARAM_RESULT_{c}"] for c in names.values()}
    assert defines["PARAM_SET_RESULT_LEN"] == 3  # code, version, detail after 09 'R'


def test_d4_largest_set_fits_one_write(dc, defines):
    """32 triples + "ps": one ATT write with the MTU of 247 the laptop
    negotiates (bench 2026-11-30)."""
    max_len = defines["PARAM_SET_POS_TRIPLES"] + 3 * defines["PARAM_SET_MAX_TRIPLES"] + defines["PARAM_SET_MAC_LEN"]
    assert max_len == 116  # PARAM_SET_MAX_LEN
    assert len(dc.SET_COMMAND) + max_len <= 247 - 3


def test_d4_python_vector_is_the_one_the_beacon_accepts_in_c12(dc):
    payload = dc.encode(TEST_KEY, "DSA", 5, {"P_RSSI_NETWORK": 70}, CHALLENGE)
    body = payload[:-16]
    assert payload[-16:] == hmac.new(TEST_KEY, b"DSA-PS" + CHALLENGE + body, hashlib.sha256).digest()[:16]
    assert c12_bytes("python_challenge") == CHALLENGE
    assert payload == c12_bytes("python_set_dsa_v5")


def test_d4_fingerprint_matches_the_beacon(dc):
    assert dc.fingerprint(TEST_KEY) == "be45cb26"  # C12 c12_fingerprint_of_the_test_key
    assert "be45cb26" in read_text(C12)


def test_d4_triples_are_big_endian_in_code_order(dc, defines):
    payload = dc.encode(TEST_KEY, "DSL", 3, {"P_MOTION_INACTIVITY_TIMEOUT_S": 600, "P_RSSI_NETWORK": 70},
                        CHALLENGE)
    assert payload[defines["PARAM_SET_POS_COUNT"]] == 2
    triples = payload[defines["PARAM_SET_POS_TRIPLES"]:-16]
    assert triples == bytes([defines["P_RSSI_NETWORK"], 0, 70, defines["P_MOTION_INACTIVITY_TIMEOUT_S"], 0x02, 0x58])
    assert "sys_get_be16(&triples[3 * i + 1])" in read_text(BEACON_SRC / "radio.c")


def test_d4_every_settable_parameter_is_in_the_table(dc, defines):
    in_header = {name for name in defines if name.startswith("P_") and not name.startswith("P_BASE")
                 and not name.endswith("RESET_PARAMS") and not name.startswith("P_SHIFT") and name != "P_NULL"}
    in_table = {p.key for p in dc.PARAMETERS}
    assert in_table == in_header
    for p in dc.PARAMETERS:
        assert p.code == defines[p.key], p.key
        assert p.group == {0x20: "Main", 0x60: "Network", 0x80: "Radio", 0xA0: "Motion"}[p.code & 0xE0], p.key


def flag(config, name):
    return 1 if config.get(name, "n") == "y" else 0


def test_d4_defaults_are_the_firmware_defaults(dc, config):
    expected = {
        "P_MAIN_LED_ACTIVE": flag(config, "CONFIG_DSA_DEFAULT_LED_ACTIVE"),
        "P_MAIN_LED_INTERVAL_S": int(config["CONFIG_DSA_LED_BLINK_INTERVAL_MS"]) // 1000,
        "P_MAIN_FIREWORK_ACTIVE": flag(config, "CONFIG_DSA_DEFAULT_FIREWORK_ACTIVE"),
        "P_RSSI_NETWORK": int(config["CONFIG_DSA_NETWORK_DEFAULT_RSSI_THRESHOLD"]),
        "P_RSSI_LOCATION": int(config["CONFIG_DSA_NETWORK_DEFAULT_RSSI_THRESHOLD_LOCATION"]),
        "P_TRACKING_ACTIVE": flag(config, "CONFIG_DSA_NETWORK_DEFAULT_TRACKING_ACTIVE"),
        "P_NETWORK_FLUSH_INTERVAL_S": int(config["CONFIG_DSA_NETWORK_DEFAULT_FLUSH_INTERVAL_S"]),
        "P_ADV_INTERVAL_MS": int(config["CONFIG_DSA_ADV_INTERVAL_MIN_MS"]),
        "P_ADV_INTERVAL_ECO_MS": int(config["CONFIG_DSA_ECO_ADV_INTERVAL_MIN_MS"]),
        "P_SCAN_INTERVAL_MS": int(config["CONFIG_DSA_SCAN_INTERVAL_MS"]),
        "P_SCAN_WINDOW_MS": int(config["CONFIG_DSA_SCAN_WINDOW_MS"]),
        "P_ECO_SCAN_WINDOW_MS": int(config["CONFIG_DSA_ECO_SCAN_WINDOW_MS"]),
        "P_ECO_SCAN_PERIOD_S": int(config["CONFIG_DSA_ECO_SCAN_INTERVAL_MS"]) // 1000,
        "P_SET_RAD_ACTIVE": flag(config, "CONFIG_DSA_RADIO_DEFAULT_HIGH_ACTIVITY"),
        "P_MOTION_ACTIVE": flag(config, "CONFIG_DSA_MOTION_DEFAULT_ACTIVE"),
        "P_MOTION_INACTIVITY_TIMEOUT_S": int(config["CONFIG_DSA_MOTION_INACTIVITY_TIMEOUT_S"]),
    }
    assert {p.key: p.default for p in dc.PARAMETERS} == expected
    adv = dc.BY_KEY["P_ADV_INTERVAL_MS"].default_text
    assert adv == f"{config['CONFIG_DSA_ADV_INTERVAL_MIN_MS']}-{config['CONFIG_DSA_ADV_INTERVAL_MAX_MS']}"
    eco = dc.BY_KEY["P_ADV_INTERVAL_ECO_MS"].default_text
    assert eco == f"{config['CONFIG_DSA_ECO_ADV_INTERVAL_MIN_MS']}-{config['CONFIG_DSA_ECO_ADV_INTERVAL_MAX_MS']}"


def ms_to_units(ms):
    return ms * 8 // 5


def test_d4_ranges_are_the_ones_the_beacon_accepts(dc):
    """radio.c adv_ms_to_units: 0x20-0x4000 units; scan_ms_to_units:
    0x0004-0x4000; booleans 0/1 and non-zero periods in led/network/motion."""
    for key in ("P_ADV_INTERVAL_MS", "P_ADV_INTERVAL_ECO_MS"):
        p = dc.BY_KEY[key]
        assert ms_to_units(p.minimum) >= 0x20 and ms_to_units(p.minimum - 1) < 0x20
        assert ms_to_units(p.maximum) <= 0x4000 and ms_to_units(p.maximum + 1) > 0x4000
    for key in ("P_SCAN_INTERVAL_MS", "P_SCAN_WINDOW_MS", "P_ECO_SCAN_WINDOW_MS"):
        p = dc.BY_KEY[key]
        assert ms_to_units(p.minimum) >= 4 and ms_to_units(p.minimum - 1) < 4
        assert ms_to_units(p.maximum) <= 0x4000 and ms_to_units(p.maximum + 1) > 0x4000
    for p in dc.PARAMETERS:
        if p.boolean:
            assert (p.minimum, p.maximum) == (0, 1), p.key
    for key in ("P_MAIN_LED_INTERVAL_S", "P_ECO_SCAN_PERIOD_S", "P_MOTION_INACTIVITY_TIMEOUT_S",
                "P_NETWORK_FLUSH_INTERVAL_S"):
        assert dc.BY_KEY[key].minimum == 1
    for key in ("P_RSSI_NETWORK", "P_RSSI_LOCATION"):
        assert (dc.BY_KEY[key].minimum, dc.BY_KEY[key].maximum) == (0, 255)


def test_d4_type_letters_are_the_last_letter_of_the_name(dc):
    assert dc.TYPE_LETTER == {name: name[-1] for name in ("DSA", "DSL", "DST")}
    assert "CONFIG_BT_DEVICE_NAME[sizeof(CONFIG_BT_DEVICE_NAME) - 2]" in read_text(BEACON_SRC / "param_set.c")
