"""A1 - the NUS protocol constants agree across all implementations.

Sources compared: shared/common_include.h (beacon + Base), the Base parser
(Network_Base_nrf54/src/message_parser.c), the beacon's entry sizes and
dsa_logger.py. See 1_Specification/A_static.md.
"""

from __future__ import annotations

import re

import pytest

from cparse import parse_defines
from repo import BASE, BASE_SRC, BEACON, BEACON_SRC, COMMON_INCLUDE, dsa_logger, read_text

FLAG_NAMES = [
    "DSA_NUS_FLAG_TIME",
    "DSA_NUS_FLAG_DATA",
    "DSA_NUS_FLAG_VOLTAGE",
    "DSA_NUS_FLAG_CONTROL",
    "DSA_NUS_FLAG_TIME_CONTACTS_VOLTAGE",
    "DSA_NUS_FLAG_SELF_REPORT",
    "DSA_NUS_FLAG_ECO_LOG",
    "DSA_NUS_FLAG_CONNECT_STATUS",
    "DSA_NUS_FLAG_HEADER_V2",
    "DSA_NUS_FLAG_SELF_REPORT_V2",
]


@pytest.fixture(scope="module")
def header() -> dict[str, int]:
    return parse_defines(COMMON_INCLUDE)


@pytest.fixture(scope="module")
def base_parser() -> dict[str, int]:
    return parse_defines(BASE_SRC / "message_parser.c")


@pytest.mark.parametrize("name", FLAG_NAMES)
def test_a1_flag_values_match_logger(header, name):
    logger = dsa_logger()
    assert name in header, f"{name} missing from common_include.h"
    assert getattr(logger, name) == header[name]
    assert logger.DSA_NUS_FLAGS[header[name]] == name


def test_a1_logger_knows_no_extra_flags(header):
    logger = dsa_logger()
    assert set(logger.DSA_NUS_FLAGS) == {header[n] for n in FLAG_NAMES}


def test_a1_flags_are_unique(header):
    values = [header[n] for n in FLAG_NAMES]
    assert len(values) == len(set(values))


def test_a1_ack_magic_cannot_collide(header):
    magic = header["DSA_NUS_ACK_MAGIC"]
    assert magic == 0xAC
    assert magic not in {header[n] for n in FLAG_NAMES}
    assert magic not in (ord("s"), ord("t")), "ack must not look like the 'st' start command"


@pytest.mark.parametrize(
    "flag, base_define",
    [
        ("DSA_NUS_FLAG_TIME", "DSA_TIME_LEN"),
        ("DSA_NUS_FLAG_VOLTAGE", "DSA_VOLTAGE_LEN"),
        ("DSA_NUS_FLAG_CONTROL", "DSA_CONTROL_LEN"),
        ("DSA_NUS_FLAG_TIME_CONTACTS_VOLTAGE", "DSA_TIME_CONTACT_VOLTAGE_LEN"),
    ],
)
def test_a1_fixed_payload_lengths_match_base(header, base_parser, flag, base_define):
    logger = dsa_logger()
    assert logger.DSA_NUS_PAYLOAD_LENGTHS[header[flag]] == base_parser[base_define]


def test_a1_header_v2_layout_matches_logger(header):
    """S6, Q8: offsets in common_include.h, decoded the same way by dsa_logger."""
    import frames

    logger = dsa_logger()
    assert header["HEADER_V2_LEN"] == logger.HEADER_V2_LEN == 25
    assert logger.DSA_NUS_PAYLOAD_LENGTHS[header["DSA_NUS_FLAG_HEADER_V2"]] == header["HEADER_V2_LEN"]
    positions = [header[n] for n in ("HEADER_V2_POS_TIMER", "HEADER_V2_POS_CONTACTS", "HEADER_V2_POS_VOLTAGE",
                                     "HEADER_V2_POS_BOOT_COUNT", "HEADER_V2_POS_RESET_CAUSE",
                                     "HEADER_V2_POS_DISCARDED", "HEADER_V2_POS_VERSION", "HEADER_V2_POS_ADDRESS",
                                     "HEADER_V2_POS_PARAM_VERSION")]
    assert positions == [0, 4, 7, 9, 11, 12, 15, 18, 24]
    # the decoder reads the set version from the last byte
    lines = logger.parse_payload(header["DSA_NUS_FLAG_HEADER_V2"], frames.header_v2(1, 1, 1, param_set=9)[1:], b"")
    assert lines[-1] == "Parameter Set: 9"
    # the first three fields are those of 0x05
    v2 = frames.header_v2(1234, 56, 3000)
    assert v2[1:10] == frames.time_contacts_voltage(1234, 56, 3000)[1:]


def test_a1_reset_causes_match_logger(header):
    logger = dsa_logger()
    causes = {v: k for k, v in header.items() if k.startswith("RESET_CAUSE_")}
    assert set(causes) == set(logger.RESET_CAUSES)
    for value, name in logger.RESET_CAUSES.items():
        assert causes[value].removeprefix("RESET_CAUSE_").lower().replace("_", "-") in (
            name, {"debugger": "debug"}.get(name)), (value, name)


def test_a1_connect_status_payload_is_one_byte(header):
    assert dsa_logger().DSA_NUS_PAYLOAD_LENGTHS[header["DSA_NUS_FLAG_CONNECT_STATUS"]] == 1


@pytest.mark.parametrize(
    "logger_name, base_define, beacon_header, beacon_define",
    [
        ("DSA_DATA_SET_LEN", "DSA_DATA_SET_LEN", "network.h", "NETWORK_CONTACT_ENTRY_SIZE"),
        ("DSA_ECO_LOG_ENTRY_LEN", "DSA_ECO_LOG_SET_LEN", "eco_log.h", "ECO_LOG_ENTRY_SIZE"),
    ],
)
def test_a1_entry_sizes_agree(base_parser, logger_name, base_define, beacon_header, beacon_define):
    beacon_value = parse_defines(BEACON_SRC / beacon_header)[beacon_define]
    assert getattr(dsa_logger(), logger_name) == base_parser[base_define] == beacon_value


def test_a1_self_report_v1_entry_size_agrees(base_parser):
    """Flag 0x06 (3-byte times, firmware 1.x): the retired Base and the
    decoder (old logs and old tags); the beacon sends 0x0B since Q13."""
    assert dsa_logger().DSA_SELF_REPORT_ENTRY_LEN == base_parser["DSA_SELF_REPORT_SET_LEN"] == 3


def test_a1_self_report_v2_layout_agrees(header):
    """Q13: the beacon's self-report entry is the 0x0B entry the decoder reads."""
    logger = dsa_logger()
    assert re.search(r"#define\s+SELF_REPORT_ENTRY_SIZE\s+\(\(uint16_t\)SELF_REPORT_V2_ENTRY_LEN\)",
                     read_text(BEACON_SRC / "self_report.h"))
    assert logger.DSA_SELF_REPORT_V2_ENTRY_LEN == header["SELF_REPORT_V2_ENTRY_LEN"] == 4
    assert (header["SELF_REPORT_V2_POS_KIND"], header["SELF_REPORT_V2_POS_TIME"]) == (0, 1)
    assert logger.SELF_REPORT_KIND_REPORT == header["SELF_REPORT_KIND_REPORT"]
    assert logger.SELF_REPORT_KIND_CANCEL == header["SELF_REPORT_KIND_CANCEL"]


def test_a1_logger_frame_limit_matches_base_mtu():
    mtu = re.search(r"^CONFIG_BT_L2CAP_TX_MTU=(\d+)", read_text(BASE / "prj.conf"), re.M)
    assert mtu, "CONFIG_BT_L2CAP_TX_MTU not set in Network_Base_nrf54/prj.conf"
    assert dsa_logger().MAX_NUS_RAW_PAYLOAD_LEN == int(mtu.group(1))


def _conf_value(text: str, name: str) -> int:
    m = re.search(rf"^CONFIG_{name}=(\d+)", text, re.M)
    assert m, f"CONFIG_{name} not set"
    return int(m.group(1))


def test_a1_beacon_offers_its_full_tx_mtu():
    """The stack offers min(L2CAP RX MTU, TX MTU) in the MTU exchange and
    the RX MTU is ACL_RX_SIZE - 4: below TX MTU + 4 the beacon would offer
    less than it can send (247 instead of 498 until 2026-11-26)."""
    conf = read_text(BEACON / "prj.conf")
    tx_mtu = _conf_value(conf, "BT_L2CAP_TX_MTU")
    assert tx_mtu == 498
    assert _conf_value(conf, "BT_BUF_ACL_RX_SIZE") >= tx_mtu + 4
    assert _conf_value(conf, "BT_BUF_ACL_TX_SIZE") >= tx_mtu + 4


def test_a1_finished_marker_matches(header):
    beacon_nus = read_text(BEACON_SRC / "nus.c")
    base_parser = read_text(BASE_SRC / "message_parser.c")
    assert '"finished"' in beacon_nus
    assert '"finished"' in base_parser
    assert dsa_logger().DSA_CONTROL_FINISHED_PAYLOAD == b"finished"


def test_a1_status_byte_fields_are_disjoint(header):
    data = header["DATA_LEVEL_MASK"]
    battery = header["BATTERY_LEVEL_MASK"]
    eco = header["ECO_MODE_MASK"]
    assert (data, battery, eco) == (0x0F, 0x70, 0x80)
    assert data & battery == battery & eco == data & eco == 0


def test_a1_laptop_station_matches_base(header):
    """dsa_station (Q10) does the Base's job: same ack magic, accepted
    names, idle timeout and disconnect delay after finished."""
    from repo import dsa_station

    station = dsa_station()
    radio = read_text(BASE_SRC / "radio.c")
    nus = read_text(BASE_SRC / "nus.c")
    assert station.ACK_MAGIC == header["DSA_NUS_ACK_MAGIC"]
    names = re.search(r"dsa_allowed_adv_names\[\] = \{(.*?)\};", radio, re.S).group(1)
    assert tuple(re.findall(r'"(\w+)"', names)) == station.DEFAULT_NAMES
    idle = int(re.search(r"#define NUS_RX_IDLE_TIMEOUT K_SECONDS\((\d+)\)", nus).group(1))
    assert station.IDLE_TIMEOUT_S == idle
    delay = int(re.search(r"#define DSA_FINISH_DISCONNECT_DELAY K_MSEC\((\d+)\)", radio).group(1))
    assert station.FINISH_DISCONNECT_DELAY_S == delay / 1000
    assert station.MANUFACTURER_PAYLOAD_LEN == 3 and station.DATA_LEVEL_MASK == header["DATA_LEVEL_MASK"]


def test_a1_laptop_station_uses_the_nus_uuids():
    import ble
    from repo import dsa_station

    station = dsa_station()
    assert (station.NUS_RX, station.NUS_TX) == (ble.NUS_RX, ble.NUS_TX)
