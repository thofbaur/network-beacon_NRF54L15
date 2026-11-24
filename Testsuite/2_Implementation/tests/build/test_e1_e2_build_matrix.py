"""E1/E2 - every firmware app and configuration builds with west.

Opt-in (`--run-builds`): needs the nRF Connect SDK toolchain environment.
Build directories: <drive>:/dsa_west/<image> on Windows, otherwise Testsuite/.build/west/<image>. See 1_Specification/E_build.md.
"""

from __future__ import annotations

import pytest

import firmware
from repo import CONTROL, PREREQ, kconfig_has_symbol

pytestmark = pytest.mark.build

E1 = [
    firmware.beacon_release(),
    firmware.beacon_release(firmware.TAG),
    firmware.beacon_dev(),
    firmware.beacon_hil(),
    firmware.beacon_hil((firmware.CONFIGS / "hil_flash.conf",), suffix="_flash"),
]
E2 = [
    firmware.base_release(),
    firmware.base_hil(254),
    firmware.control_release(),
    firmware.scan_new_tags(),
]


@pytest.fixture(scope="module", autouse=True)
def toolchain():
    try:
        firmware.west()
        firmware.zephyr_base()
    except firmware.FirmwareError as exc:
        pytest.skip(str(exc))


@pytest.mark.parametrize("image", E1, ids=[i.name for i in E1])
def test_e1_beacon_builds(image):
    assert firmware.build(image).exists()


@pytest.mark.parametrize("image", E2, ids=[i.name for i in E2])
def test_e2_other_apps_build(image):
    assert firmware.build(image).exists()


def test_e2_control_commander_builds():
    if not kconfig_has_symbol(CONTROL / "Kconfig", "DSA_CONTROL_UART_COMMANDS"):
        pytest.skip(f"{PREREQ}: CONFIG_DSA_CONTROL_UART_COMMANDS in Network_Control_nrf54")
    assert firmware.build(firmware.control_commander()).exists()
