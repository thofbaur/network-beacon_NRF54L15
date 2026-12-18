"""Session fixtures for the hardware tests (classes F, G, H).

The `lab` fixture owns both development kits: it builds the needed images,
reprograms a board only when its role changes, resets DK A and gives access
to RTT, the BLE central and DK B's UART. Board data comes from
0_Environment/boards.toml (copy 0_Environment/boards.example.toml).
"""

from __future__ import annotations

import contextlib
import time
from pathlib import Path

import pytest

import ble
import firmware
from boards import Boards, load_boards
from dut import Dut
from repo import PREREQ, kconfig_has_symbol, BASE, BEACON


class Lab:
    def __init__(self, boards: Boards):
        self.boards = boards
        self.current: dict[int, str] = {}  # image name per board, this session
        self._app: dict[int, str] = {}  # application (folder name) per board, this session
        self._dut_a: Dut | None = None

    # ---- programming ----------------------------------------------------
    def ensure(self, serial: int, image: firmware.Image, erase: bool = False, keep_flash: bool = False) -> None:
        """Program `image` unless the board already runs it. The flash is
        erased on the first programming of a session and whenever the
        application changes: data another app (e.g. the Nordic LBS sample of
        H7) left in flash otherwise corrupts the beacon's storage - seen as
        0 contacts after the synthetic fill. Same-app updates keep the flash
        (G10 relies on that). The app is compared by folder name, so the
        release worktree of G10 counts as the same app. keep_flash: no
        erase even when the app changes (G28 flashes over another app)."""
        if self.current.get(serial) == image.name and not erase:
            return
        erase = erase or (self._app.get(serial) != image.app.name and not keep_flash)
        if serial == self.boards.dk_a.jlink_serial:
            self._close_a()
        firmware.build(image)
        firmware.flash(image, serial, erase=erase)
        self.current[serial] = image.name
        self._app[serial] = image.app.name
        time.sleep(3.0)

    def ensure_a(self, image: firmware.Image, erase: bool = False, keep_flash: bool = False) -> None:
        self.ensure(self.boards.dk_a.jlink_serial, image, erase, keep_flash)

    def ensure_b(self, image: firmware.Image) -> None:
        if self.boards.dk_b is None:
            pytest.skip("DK B not configured in boards.toml")
        self.ensure(self.boards.dk_b.jlink_serial, image)

    # ---- DK A -------------------------------------------------------------
    @property
    def dut_a(self) -> Dut:
        if self._dut_a is None:
            self._dut_a = Dut(self.boards.dk_a.jlink_serial).connect()
        return self._dut_a

    def _close_a(self) -> None:
        if self._dut_a is not None:
            self._dut_a.close()
            self._dut_a = None

    def reset_a(self, wait_for: str | None = r"Filled network contact buffer", timeout: float = 30.0) -> None:
        """Reset DK A; a hil build refills its synthetic data at boot."""
        self.dut_a.reset()
        if wait_for:
            self.dut_a.wait_for(wait_for, timeout)
        time.sleep(1.0)

    def advert_a(self, timeout: float = 20.0) -> ble.Advert:
        require_ble()
        return ble.find_beacon(self.boards.dk_a.beacon_id, timeout)

    # ---- DK B -------------------------------------------------------------
    @contextlib.contextmanager
    def dk_b_uart(self, cls):
        if self.boards.dk_b is None or not self.boards.dk_b.vcom:
            pytest.skip("DK B vcom not configured in boards.toml")
        link = cls(self.boards.dk_b.vcom)
        try:
            yield link
        finally:
            link.close()

    def close(self) -> None:
        self._close_a()


def require_ble() -> None:
    problem = ble.adapter_problem()
    if problem:
        pytest.skip(problem)


@pytest.fixture(autouse=True)
def _skip_ble_without_adapter(request):
    """Skip `ble` tests before any board is programmed when the computer has
    no Bluetooth adapter (unmarked tests are caught in Lab.advert_a)."""
    if request.node.get_closest_marker("ble") and request.config.getoption("--hil"):
        request.getfixturevalue("boards")  # selects the configured adapter first
        require_ble()


@pytest.fixture(scope="session")
def boards(pytestconfig) -> Boards:
    path = Path(pytestconfig.getoption("--boards"))
    if not path.exists():
        pytest.skip(f"{path} not found: copy 0_Environment/boards.example.toml to 0_Environment/boards.toml")
    loaded = load_boards(path)
    ble.use_adapter(loaded.ble_adapter)
    return loaded


@pytest.fixture(scope="session")
def lab(boards):
    try:
        firmware.west()
        firmware.zephyr_base()
    except firmware.FirmwareError as exc:
        pytest.skip(str(exc))
    lab = Lab(boards)
    yield lab
    lab.close()


@pytest.fixture(scope="module")
def quiet_dk_b(lab):
    """For the tests of DK A alone (F, G). DK B lies next to DK A: as a
    beacon (e.g. left by an H test) DK A records it and exact counts fail;
    as a Base with autostart (H5, H6, H9, H12) it connects to DK A and reads
    it out, so scans and readouts of DK A fail. Scan_New_Tags only scans
    (the Control DK image did this until it was retired, Q10)."""
    if lab.boards.dk_b is not None:
        lab.ensure_b(firmware.scan_new_tags())


@pytest.fixture
def hil_beacon(lab) -> Lab:
    """DK A runs the hil beacon build, freshly reset (500 contacts in RAM).
    Switching from another image erases the flash: since finding 1 is fixed,
    contacts an earlier image flushed (e.g. F2 with hil_flash.conf) survive
    the update and would add to the 500."""
    image = firmware.beacon_hil()
    lab.ensure_a(image, erase=lab.current.get(lab.boards.dk_a.jlink_serial) != image.name)
    lab.reset_a()
    return lab


@pytest.fixture(scope="session")
def require_force_id():
    if not kconfig_has_symbol(BEACON / "Kconfig", "DSA_DEV_FORCE_ID"):
        pytest.skip(f"{PREREQ}: CONFIG_DSA_DEV_FORCE_ID in Network_Beacon_nrf54/Kconfig")


@pytest.fixture(scope="session")
def require_base_autostart():
    """The Base only connects after button0..3 is pressed on DK B."""
    if not kconfig_has_symbol(BASE / "Kconfig", firmware.BASE_AUTOSTART):
        pytest.skip(f"{PREREQ}: CONFIG_{firmware.BASE_AUTOSTART} in Network_Base_nrf54 "
                    "(start connecting at boot, without pressing a button)")


@pytest.fixture
def laptop(hil_beacon):
    """The laptop sends parameter sets (Q10) over command connections (Q17)
    with the test key. If DK A's versions are nearly used up (they survive
    resets), its flash is erased first, which also clears every stored
    parameter."""
    import laptop as laptop_module

    require_ble()
    sender = laptop_module.Laptop()
    a = hil_beacon.boards.dk_a.beacon_id
    version = sender.advertised_version(a)
    if version is not None and version >= laptop_module.VERSION_ERASE_AT:
        hil_beacon.ensure_a(firmware.beacon_hil(), erase=True)
        hil_beacon.reset_a()
    try:
        yield sender
    finally:
        sender.close()
