"""E3 - release configuration guard: a production build can never contain
development or test options (synthetic data, forced ID, console output, eco
LED indicator) and identifies its version.

The static part always runs on the configuration files the release build
uses. The generated .config of a release build is inspected with
--release-build-dir <dir>, or with --run-builds on a fresh tag release
build. See 1_Specification/E_build.md.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import firmware
from repo import BASE, BEACON, PREREQ, git, read_text

RELEASE_CONF_FILES = ["prj.conf", "dsa.conf", "dsa_runtime.conf"]
FORBIDDEN_Y = [
    "CONFIG_DSA_DEV_SYNTHETIC_CONTACTS",
    "CONFIG_DSA_DEV_SYNTHETIC_SELF_REPORTS",
    "CONFIG_DSA_DEV_VALIDATION",
    "CONFIG_DSA_DEV_ECO_LED_INDICATOR",
    "CONFIG_DSA_DEV_UPTIME_LOG",
    "CONFIG_DSA_DEV_WATCHDOG_HANG_TRIGGER",
    "CONFIG_DSA_DEV_SELF_REPORT_SCRIPT",
    "CONFIG_PRINTK",
    "CONFIG_LOG",
    "CONFIG_CONSOLE",
    "CONFIG_UART_CONSOLE",
    "CONFIG_RTT_CONSOLE",
    "CONFIG_BOOT_BANNER",
    "CONFIG_NCS_BOOT_BANNER",
]
# Default y in Zephyr / NCS, so the release files must switch them off
# explicitly; either one selects PRINTK (B12, finding 9).
EXPLICIT_N = ["CONFIG_BOOT_BANNER", "CONFIG_NCS_BOOT_BANNER"]


def conf_values() -> dict[str, str]:
    values: dict[str, str] = {}
    for name in RELEASE_CONF_FILES:
        for line in read_text(BEACON / name).splitlines():
            m = re.match(r"^\s*(CONFIG_\w+)=(.*)$", line)
            if m:
                values[m.group(1)] = m.group(2).strip()
    return values


@pytest.mark.parametrize("symbol", FORBIDDEN_Y)
def test_e3_release_conf_files_disable_dev_options(symbol):
    assert conf_values().get(symbol, "n") != "y", f"{symbol}=y in the release configuration files"


@pytest.mark.parametrize("symbol", EXPLICIT_N)
def test_e3_release_conf_files_switch_off_boot_banners(symbol):
    assert conf_values().get(symbol) == "n", f"{symbol}=n missing in the release configuration files"


def test_e3_release_build_does_not_pull_dev_conf():
    cmake = read_text(BEACON / "CMakeLists.txt")
    appended = re.findall(r'"\$\{CMAKE_CURRENT_SOURCE_DIR\}/([\w.]+\.conf)"', cmake)
    assert "dsa_dev.conf" not in appended, "CMakeLists.txt adds dsa_dev.conf to every build"
    assert set(appended) <= {"dsa.conf", "dsa_runtime.conf", "fleet_key.conf"}, appended


def test_e3_build_without_fleet_key_fails():
    """Q10: CMakeLists.txt stops a build whose CONFIG_DSA_FLEET_KEY is not
    32 hex digits (the Kconfig default is empty)."""
    cmake = read_text(BEACON / "CMakeLists.txt")
    assert re.search(r"if\(NOT CONFIG_DSA_FLEET_KEY MATCHES", cmake)
    assert "FATAL_ERROR" in cmake.split("CONFIG_DSA_FLEET_KEY MATCHES", 1)[1].split("endif()", 1)[0]
    kconfig = read_text(BEACON / "Kconfig")
    assert re.search(r'config DSA_FLEET_KEY\s+string[^\n]*\n\s+default ""', kconfig)
    for name in RELEASE_CONF_FILES:
        assert "CONFIG_DSA_FLEET_KEY" not in read_text(BEACON / name), f"a key in the committed {name}"


def test_e3_production_key_is_not_committed():
    ignored = git("check-ignore", "Network_Beacon_nrf54/fleet_key.conf").strip()
    assert ignored == "Network_Beacon_nrf54/fleet_key.conf"
    assert "fleet_key.conf" not in git("ls-files", "Network_Beacon_nrf54").split()


def test_e3_no_forced_device_id_in_release_conf():
    assert "CONFIG_DSA_DEV_FORCE_ID" not in conf_values()



def test_e3_forced_id_reaches_the_test_build(pytestconfig):
    """Q12: DSA_DEV_FORCE_ID depends on the development options. A test image
    (synthetic data on) must still get the value, or H5 / G23 would test the
    looked-up ID without noticing."""
    if not pytestconfig.getoption("--run-builds"):
        pytest.skip("pass --run-builds to build the forced-ID test image")
    image = firmware.beacon_hil(defines=("CONFIG_DSA_DEV_FORCE_ID=48",), suffix="_id48")
    firmware.build(image)
    values = firmware.dot_config(image.build_dir, "Network_Beacon_nrf54")
    assert values.get("CONFIG_DSA_DEV_FORCE_ID") == "48"

def test_e3_self_report_script_reaches_the_test_build(pytestconfig):
    """Q13: DSA_DEV_SELF_REPORT_SCRIPT depends on the development options; the
    G27 image must get it (the release build has no such symbol, checked in
    test_e3_release_build_config through FORBIDDEN_Y)."""
    if not pytestconfig.getoption("--run-builds"):
        pytest.skip("pass --run-builds to build the self-report script test image")
    image = firmware.beacon_hil(defines=("CONFIG_DSA_DEV_SELF_REPORT_SCRIPT=y",), suffix="_srscript")
    firmware.build(image)
    values = firmware.dot_config(image.build_dir, "Network_Beacon_nrf54")
    assert values.get("CONFIG_DSA_DEV_SELF_REPORT_SCRIPT") == "y"


def test_e3_base_release_conf_files_do_not_autostart():
    """CONFIG_DSA_BASE_AUTOSTART is for the hardware tests (H5, H6, H9, H12)
    only: a production Base starts connecting on a button press."""
    for name in ("prj.conf", "dsa.conf"):
        for line in read_text(BASE / name).splitlines():
            assert not re.match(r"^\s*CONFIG_DSA_BASE_AUTOSTART\s*=\s*y", line), f"autostart enabled in Base {name}"


def test_e3_release_build_config(pytestconfig):
    build_dir = pytestconfig.getoption("--release-build-dir")
    production = bool(build_dir)
    if not build_dir:
        if not pytestconfig.getoption("--run-builds"):
            pytest.skip("pass --release-build-dir <dir> or --run-builds to inspect a release build's .config")
        image = firmware.beacon_release(firmware.TAG)
        firmware.build(image)
        build_dir = image.build_dir
    values = firmware.dot_config(Path(build_dir), "Network_Beacon_nrf54")
    enabled = [s for s in FORBIDDEN_Y if values.get(s) == "y"]
    assert not enabled, f"release build enables {enabled}"
    assert values.get("CONFIG_DSA_DEV_FORCE_ID") in (None, "n")
    assert values.get("CONFIG_DSA_WATCHDOG") == "y", "release build without the S2 watchdog"
    assert values.get("CONFIG_BT_DEVICE_NAME") == '"DSA"'
    key = values.get("CONFIG_DSA_FLEET_KEY", '""').strip('"')
    assert re.fullmatch(r"[0-9A-Fa-f]{32}", key), "release build without a fleet key"
    if production:
        # A real release build (--release-build-dir) must not carry the
        # public test key; the suite's own release build (--run-builds) has
        # to, it has no production key.
        test_key = read_text(firmware.TEST_KEY_HEX).strip().lower()
        assert key.lower() != test_key, "release build carries the public test key"


def test_e3_firmware_version_is_embedded():
    version = BEACON / "VERSION"
    if not version.exists():
        pytest.skip(f"{PREREQ}: Network_Beacon_nrf54/VERSION (Zephyr app version, reported at boot/readout)")
    text = read_text(version)
    for field in ("VERSION_MAJOR", "VERSION_MINOR", "PATCHLEVEL"):
        assert re.search(rf"^{field}\s*=\s*\d+", text, re.M), f"{field} missing in VERSION"
