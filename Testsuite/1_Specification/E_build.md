# Class E – Build checks

E1/E2 run west builds and are opt-in (`pytest --run-builds 2_Implementation/tests/build`).
Builds use the SDK version the firmware is developed with, pinned in
`hil/firmware.py` (`NCS_VERSION = "v3.4.2"`): SDK `<root>/v3.4.2/zephyr`
and the toolchain registered for v3.4.2 in `<root>/toolchains/toolchains.json`,
`<root>` being `C:/ncs`, `~/ncs` or `/opt/nordic/ncs`. If that version is not
installed, or `ZEPHYR_BASE` points to another version, the tests skip with
the reason. Overrides: `DSA_NCS_VERSION`, `DSA_NCS_ROOT`,
`DSA_NCS_TOOLCHAIN`, `ZEPHYR_BASE`. Build directories:
`<drive>:/dsa_west/<image>` on Windows (TF-M of NCS v3.4 rejects build paths
over 90 characters, which the repository path exceeds), otherwise
`Testsuite/.build/west/<image>`; override `DSA_WEST_BUILD_ROOT`. A build
folder configured with another SDK is rebuilt from scratch.
The apps enable the Partition Manager explicitly (`sysbuild.conf`, Base:
`Kconfig.sysbuild`): NCS v3.4 no longer does by default, and the flash
layout must stay that of `pm_static.yml` (Release 2.0, S18). E3's static part always runs.

**Inputs of a build case:** application directory, board target, extra
configuration files (`EXTRA_CONF_FILE`) and extra Kconfig/CMake
definitions, passed to `west build -b <board> -d <dir> --sysbuild <app> -- …`.

---

### E1 – Beacon builds in every configuration

| | |
|---|---|
| Requirements | nRF Connect SDK v3.4.2 toolchain, west |
| Automated | ✅ per pull request (`--run-builds`) |
| Implementation | `2_Implementation/tests/build/test_e1_e2_build_matrix.py::test_e1_beacon_builds` |

| Case | Input | Expected result |
|---|---|---|
| `beacon_release` | `Network_Beacon_nrf54`, `nrf54l15dk/nrf54l15/cpuapp/ns`, no extra conf | Build succeeds, `merged.hex` produced. |
| `beacon_release_tag` | Same app, `nrf54l15tag/nrf54l15/cpuapp/ns` | Build succeeds. |
| `beacon_dev` | DK, `dsa_dev.conf` | Build succeeds. |
| `beacon_hil` | DK, `dsa_dev.conf` + `2_Implementation/configs/hil.conf` | Build succeeds. |
| `beacon_hil_flash` | DK, `dsa_dev.conf` + `hil.conf` + `hil_flash.conf` | Build succeeds. |

---

### E2 – Base, Control and Scan_New_Tags build

| | |
|---|---|
| Requirements | as E1 |
| Automated | ✅ per pull request (`--run-builds`) |
| Implementation | `2_Implementation/tests/build/test_e1_e2_build_matrix.py` |

| Case | Input | Expected result |
|---|---|---|
| `base_release` | `Network_Base_nrf54`, DK | Build succeeds. |
| `base_hil_254` | Base, DK, `2_Implementation/configs/base_hil.conf`, `-DCONFIG_DSA_TARGET_BEACON_ID=254` | Build succeeds. |
| `scan_new_tags` | `Scan_New_Tags`, DK | Build succeeds. |

---

### E3 – Release configuration guard

| | |
|---|---|
| What is tested | A production build cannot contain development/test options and identifies its version. |
| Requirements | Python, pytest; for the build part `--run-builds` (builds the tag release image) or `--release-build-dir <dir>` of a real release build |
| Automated | ✅ every commit (static part); with a build directory before release |
| Implementation | `2_Implementation/tests/build/test_e3_release_guard.py` |

| Case | Input | Expected result |
|---|---|---|
| `test_e3_release_conf_files_disable_dev_options[<symbol>]` | `CONFIG_*=` lines of `prj.conf`, `dsa.conf`, `dsa_runtime.conf`; symbols: synthetic contacts/self-reports, dev validation, eco LED indicator, watchdog hang trigger, self-report button script (Q13), PRINTK, LOG, CONSOLE, UART_CONSOLE, RTT_CONSOLE, BOOT_BANNER, NCS_BOOT_BANNER | None is `y`. |
| `test_e3_release_conf_files_switch_off_boot_banners[<symbol>]` | Release conf files; `CONFIG_BOOT_BANNER`, `CONFIG_NCS_BOOT_BANNER` (default `y`, each selects `PRINTK`) | Both set to `n` explicitly (B12). |
| `test_e3_release_build_does_not_pull_dev_conf` | `EXTRA_CONF_FILE` list in `Network_Beacon_nrf54/CMakeLists.txt` | Only `dsa.conf`, `dsa_runtime.conf`. |
| `test_e3_no_forced_device_id_in_release_conf` | Release conf files | No `CONFIG_DSA_DEV_FORCE_ID` (Q12; the option depends on `DSA_DEV_VALIDATION`, so a release `.config` has no such symbol). |
| `test_e3_self_report_script_reaches_the_test_build` | With `--run-builds`: `beacon_hil` built with `CONFIG_DSA_DEV_SELF_REPORT_SCRIPT=y` | `.config` has it (G27 tests the script, not a build without it). Skipped without `--run-builds`. |
| `test_e3_forced_id_reaches_the_test_build` | With `--run-builds`: `beacon_hil` built with `CONFIG_DSA_DEV_FORCE_ID=48` | `.config` has `CONFIG_DSA_DEV_FORCE_ID=48` (the dependency on the development options does not drop it in a test image). Skipped without `--run-builds`. |
| `test_e3_base_release_conf_files_do_not_autostart` | `Network_Base_nrf54/prj.conf`, `dsa.conf` | No `CONFIG_DSA_BASE_AUTOSTART=y` (test only: H5, H6, H9, H12). |
| `test_e3_release_build_config` | `.config` of the release build: `--release-build-dir <dir>`, or with `--run-builds` a fresh tag release build (`beacon_release_tag`) | The symbols above not `y` (no `PRINTK`, finding 9 fixed); `CONFIG_BT_DEVICE_NAME="DSA"`; `CONFIG_DSA_WATCHDOG=y` (S2). Skipped without either option. |
| `test_e3_firmware_version_is_embedded` | `Network_Beacon_nrf54/VERSION` | Defines `VERSION_MAJOR/MINOR`, `PATCHLEVEL` (Q5, 2026-12-01: 2.0.0-dev). |
