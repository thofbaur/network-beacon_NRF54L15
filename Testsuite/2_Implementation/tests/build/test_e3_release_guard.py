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
from repo import BASE, BEACON, PREREQ, read_text

RELEASE_CONF_FILES = ["prj.conf", "dsa.conf", "dsa_runtime.conf"]
FORBIDDEN_Y = [
    "CONFIG_DSA_DEV_SYNTHETIC_CONTACTS",
    "CONFIG_DSA_DEV_SYNTHETIC_SELF_REPORTS",
    "CONFIG_DSA_DEV_VALIDATION",
    "CONFIG_DSA_DEV_ECO_LED_INDICATOR",
    "CONFIG_DSA_DEV_UPTIME_LOG",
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
    assert set(appended) <= {"dsa.conf", "dsa_runtime.conf"}, appended


def test_e3_no_forced_device_id_in_release_conf():
    assert "CONFIG_DSA_DEV_FORCE_ID" not in conf_values()


def test_e3_base_release_conf_files_do_not_autostart():
    """CONFIG_DSA_BASE_AUTOSTART is for the hardware tests (H5, H6, H9, H12)
    only: a production Base starts connecting on a button press."""
    for name in ("prj.conf", "dsa.conf"):
        for line in read_text(BASE / name).splitlines():
            assert not re.match(r"^\s*CONFIG_DSA_BASE_AUTOSTART\s*=\s*y", line), f"autostart enabled in Base {name}"


def test_e3_release_build_config(pytestconfig):
    build_dir = pytestconfig.getoption("--release-build-dir")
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
    assert values.get("CONFIG_BT_DEVICE_NAME") == '"DSA"'


def test_e3_firmware_version_is_embedded():
    version = BEACON / "VERSION"
    if not version.exists():
        pytest.skip(f"{PREREQ}: Network_Beacon_nrf54/VERSION (Zephyr app version, reported at boot/readout)")
    text = read_text(version)
    for field in ("VERSION_MAJOR", "VERSION_MINOR", "PATCHLEVEL"):
        assert re.search(rf"^{field}\s*=\s*\d+", text, re.M), f"{field} missing in VERSION"
