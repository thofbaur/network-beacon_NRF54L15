# Class F – Hardware tests with DK A only

Run with `pytest --hil 2_Implementation/tests/hil/test_f_dk_a.py` (slow ones need `--slow`).
Requirements for all F tests: nRF54L15 DK A connected over USB (J-Link),
`0_Environment/boards.toml`, SEGGER J-Link software + `pylink-square`, nRF Connect SDK
toolchain (found automatically) for building and flashing.

**Input signals available on DK A:** firmware image flashed with
`west flash --dev-id <serial>` (optionally `--erase`), hardware reset over
SWD (`JLink.reset()`), elapsed wall-clock time, and – for F2 – BLE scans
and readouts from the computer's adapter. Outputs: RTT console text, BLE
advertisement and readout data.

---

### F1 – flash_ring_store on the real flash

| | |
|---|---|
| What is tested | `flash_ring_store.c` on the nRF54L15's real RRAM, using the beacon's own `pm_static.yml` partitions. Validates the RRAM model of the host fake (C1): slots are written over without an erase (S22). |
| Input | Image `2_Implementation/firmware_target/flash_ring_store_target` (ztest, `PM_STATIC_YML_FILE` = beacon's `pm_static.yml`), flashed to DK A; one reset; before every ztest case `contact_storage` and `eco_log_storage` are erased. "Reboot" inside a case = re-initialising the store struct with the flash content kept. |
| Requirements | DK A |
| Automated | ⚙️ before release |
| Implementation | `2_Implementation/tests/hil/test_f_dk_a.py::test_f1_flash_ring_store_on_target` (also `west twister --device-testing` via `testcase.yaml`); the module fixture `f1_log` runs the suite once for F1 and F5 |
| Pass criterion | RTT shows `PROJECT EXECUTION SUCCESSFUL` within 600 s |

| ztest case | Input | Expected result |
|---|---|---|
| `test_f1_fixed_batch_entries_survive_reboot` | Eco-log store: 2 blocks × 16 entries; re-init | Count 32. |
| `test_f1_contacts_survive_reboot` | Contact store (`flush_batch = 0`): 10 + 20 entries; re-init | Init 0, count 30. (finding 1). |
| `test_f1_rram_slots_overwritten_without_erase` | Eco-log store: 3 × block_count + 5 blocks of 16; re-init; drain; re-init | Count = block_count × 16; the drain returns the newest block_count blocks in order (every slot written over three times without an erase); after the next re-init count 0 (retired markers kept). |
| `test_f1_format_change_clears_and_store_usable` | 16 entries with version − 1; re-init with current version; append 16 | Init 0, count 0 (old blocks ignored), append works. (finding 1). |
| `test_f1_full_store_discards_oldest_block` | Eco-log store: block_count + 2 blocks | Count = block_count × 16. |
| `test_f1_full_production_contact_capacity` | 242 blocks × 804 contacts, then 50 more full blocks; re-init; drop 804 (retires the oldest block); 1 contact; 1 more contact; peek. Every append, the re-init and the drop are timed and logged for F5. | Count 194568, storage-full not reported; after the 50 discards still 194568, storage-full reported (B2); after re-init count unchanged and storage-full reported again (loss flag); after the drop 193764, block retired; after the first contact 193765 (nothing discarded); after the second 192963 (the oldest block discarded); the oldest block now is block 52 (written over its slot without an erase). |
| `test_f1_contact_reboots_and_partial_export` | Contact store: 5 × (53 blocks, re-init) without export; drop 100 blocks, sync; 150 blocks; re-init; drain. Every append is timed and logged for F5. | After the 5 boots count 194568 and storage-full reported (265 blocks written); after the export 114168; after the refill and after the re-init 194568; the drain returns the newest 242 blocks in order. |

---

### F2 – Boot smoke test

| | |
|---|---|
| Requirements | DK A, Bluetooth adapter (`bleak`) |
| Automated | ⚙️ before release |
| Implementation | `2_Implementation/tests/hil/test_f_dk_a.py` |

| Case | Input | Expected result |
|---|---|---|
| `test_f2_boot_smoke[hil]` | Image beacon + `dsa_dev.conf` + `hil.conf`; reset; RTT for 10 s/60 s; BLE scan for DK A's ID (20 s) | RTT `Starting DSA Network Beacon` and `Filled network contact buffer`, no line with "fail"; advertisement `DSA`, own ID, radio status bits 0–4 clear, bit 5 set. |
| `test_f2_boot_smoke[hil_flash]` | Same with `hil_flash.conf` (30000 contacts, flash flushes at boot) | Same. |
| `test_f2_version_reported_at_boot` | hil image; reset | RTT line `version x.y.z … <git hash>`. Skipped with `PREREQUISITE MISSING`. |

---

### F3 – Timer drift against the PC clock

| | |
|---|---|
| Input | hil image with `configs/hil_uptime.conf` (RTT line `Uptime <ms> ms` every second, `CONFIG_DSA_DEV_UPTIME_LOG`); reset; J-Link detached; 13 checkpoints 5 min apart (60 min). A checkpoint connects for 10 s, stamps each `Uptime` line with the PC clock and keeps the smallest offset (PC time − uptime); `2_Implementation/hil/drift.py` |
| Requirements | DK A **without a tag on its Debug out** (the hil DK image is flashed through DK A's J-Link, which a tag on Debug out would receive); 60 min (`--slow`). No Bluetooth adapter needed. |
| Automated | ⚙️ overnight before release |
| Implementation | `2_Implementation/tests/hil/test_f_dk_a.py::test_f3_timer_drift_against_pc_clock` |
| Expected result | Least-squares line through the offsets: \|drift\| < 50 ppm (drift, span and largest residual printed). The PC clock is the reference; against NTP it was within about 5 ppm (2026-11-23), keep it synchronised. |

The same method measures tags (B5): the tag sits on DK A's Debug out and
gets a tag image with `hil_uptime.conf`; the 2026-11-23 bench (`3_Results/2026-11-23_B5_lfxo_drift_tags_ad35d08-dirty`)
used it with DK B as a simultaneous reference.

---

### F4 – Watchdog recovery

| | |
|---|---|
| Input | `beacon_hil` with `hil_flash.conf` (30 000 synthetic contacts: flash blocks are written) and `CONFIG_DSA_DEV_WATCHDOG_HANG_TRIGGER=y`, flash erased; after the fill the test-only NUS command `hg` blocks the transfer queue for good; readout of the header afterwards |
| Requirements | DK A, Bluetooth |
| Automated | ⚙️ (S2, 2026-12-01) |
| Implementation | `2_Implementation/tests/hil/test_f_dk_a.py::test_f4_watchdog_recovers_from_hang` |
| Expected result | `Watchdog started: timeout 60000 ms`; after `hg` only `Watchdog not fed: … transfer waiting …`; reboot within 60 s + one 15 s feed round (+5 s); after the reboot the beacon advertises again and reports more contacts than one boot's fill (the flash blocks of the first boot survived). 2026-12-01 on DK B by hand: reboot 64 s after the hang, readout afterwards finished. |

---|---|
| Input | Image with watchdog and a test-only hang trigger; the trigger fired over RTT; readout afterwards |
| Requirements | **Prerequisite:** watchdog + hang trigger (open decision). DK A. |
| Automated | ⚙️ once implemented; skipped with `PREREQUISITE MISSING` until `CONFIG_WATCHDOG=y` |
| Implementation | `2_Implementation/tests/hil/test_f_dk_a.py::test_f4_watchdog_recovers_from_hang` |
| Expected result | Reboot within the watchdog timeout, advertising again, flash-stored contacts still delivered. |

---

### F5 – Contact flush time up to a full store

| | |
|---|---|
| Input | RTT log of the F1 run (`f1_log`). From `test_f1_full_production_contact_capacity`: `F5 append <n> <ms> ms` for each of the 292 appends (242 up to capacity, 50 that discard the oldest block), `F5 init <ms> ms` for the re-init with the store at capacity (init reads every slot header and verifies the CRC of every unread block), `F5 drop <ms> ms` for the first retired block of an export of the full store. From `test_f1_contact_reboots_and_partial_export`: `F5 cycle <n> <ms> ms` for its 415 appends (0–264 with a reboot every 53, 265–414 after the partial export). Measured on the target with `k_uptime_get()`. |
| Requirements | DK A |
| Automated | ⚙️ before release |
| Implementation | `2_Implementation/tests/hil/test_f_dk_a.py::test_f5_contact_append_time_up_to_full` |
| Expected result | At least 90 % of the append and cycle times in the log (RTT may drop lines); every append and every cycle append ≤ 250 ms, also the refill after the partial export (S22: no compaction any more); init ≤ 1000 ms; drop ≤ 250 ms. Max and mean per range are printed. |

Background (finding 11, B18): a metadata record does not fit the NVS sector of a
4 KB contact block. With a metadata write per append every append used two sectors,
and from block 120 the NVS garbage collection copied valid blocks (10.9 s per append
near full). The fix writes the metadata only in an export. Any such small record
opens a sector of its own; while it sits in the NVS ring behind unread blocks, the
garbage collection has to move those blocks past it once the ring comes round
(measured: 3 appends, 11 s for 139 unread blocks). This one-time compaction per
partial export was inherent to NVS; a boot save per boot (as the first version of
the fix did) caused it already at block 237 of the G11 fill. Since S22 the store
is a ring of slots directly on the RRAM without NVS: one write per append, one
16 B marker per retired block, nothing else, so nothing is ever copied.
