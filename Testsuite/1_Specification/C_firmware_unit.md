# Class C – Firmware unit tests on the PC

No hardware, fully automated, run on every commit
(`pytest 2_Implementation/tests/firmware_unit` or `python 2_Implementation/firmware_unit/build.py --run`).

**How it works.** The unmodified firmware sources are compiled for the host
against a Zephyr stand-in (`2_Implementation/firmware_unit/shim/`) and recording fakes
(`2_Implementation/firmware_unit/fakes/`). Kconfig values and the partition table are
generated from the real `Kconfig`, `dsa.conf`, `dsa_runtime.conf` and
`pm_static.yml`, so the tests run the production configuration. Every case
runs in its own process (fresh module state).

**Requirements:** Python, pytest, a C compiler (gcc/clang, or the bundled
`ziglang` package – no installation rights needed); Windows, macOS, Linux.

**Fidelity notes.** Time and work items advance only when a test says so
(deterministic). Mutexes are no-ops, so races are not reproducible here
(→ H8). The NVS fake reproduces the Zephyr NVS behaviour the firmware relies
on, checked against `zephyr/subsys/kvss/nvs/nvs.c` (NCS v3.4.2; same behaviour as `subsys/fs/nvs/nvs.c` of v3.3.0) and on
hardware by F1: reads return the stored length, identical writes return 0,
`nvs_clear()` leaves the file system unmounted, writes are atomic.

**Input signals available to the C tests**

| Signal | Injected through | Meaning |
|---|---|---|
| Time | `shim_set_uptime_ms()`, `shim_advance_ms()` | `k_uptime_*()`; advancing runs every work item that becomes due |
| Work execution | `shim_run_ready_work()` | Runs submitted/expired work (storage flush, status update, command handling) |
| Flash content | `fake_nvs_put_raw()`, records written by earlier steps | NVS records per partition; survive a simulated reboot |
| Reboot | Re-initialising the store struct + `fake_nvs_power_cycle()` | RAM state lost, flash kept |
| Power cut | `fake_nvs_cut_power_after(n)` | The (n+1)-th flash write/delete is lost, all later ones fail until power cycle |
| Flash faults | `fake_nvs_set_read/write/delete_error()`, `fake_nvs_corrupt_partition()`, `shim_flash_set_page_size/page_info_error/erase_error()`, `shim_flash_device.ready` | I/O errors, unmountable partition, wrong geometry, device not ready |
| Settings | `fake_settings_put_raw()`, `fake_settings_set_init/load/save_error()` | Stored parameter records, legacy records, settings errors |
| Button / GPIO | `shim_gpio_set_input(pin, v)` + `shim_gpio_fire(pin)`, `shim_gpio_set_configure_error()` | Button press/release edges (button0 = pin 20), GPIO failures |
| ADC | `shim_adc_set_raw()`, `shim_adc_set_setup/read_error()`, `shim_generic_device.ready` | Battery sample (raw = mV · 16384 / 3600) |
| BLE advertising reports | `shim_bt_deliver_adv(addr, rssi, AD bytes)` → captured scan callback | Raw AD structures `len, type, data` (name 0x09, manufacturer data 0xFF) |
| BLE stack results | `shim_bt.scan_start_err`, `adv_start_err`, `accept_list_err`, `identity` | Controller errors, own identity address |
| Development hooks | `network_development_validation_append_contact(id, t, rssi)`, `self_report_development_validation_append(t)` | Contacts/self-reports with explicit timestamp (code paths of `dsa_dev.conf` builds) |
| Peer behaviour | `fake_peers` (`nus_connected`, `nus_init_err`, `adv_update_err`) | State of neighbouring modules |

---

### C1 – flash_ring_store.c

| | |
|---|---|
| What is tested | The flash FIFO under contacts, self-reports and eco sessions: a ring of slots directly on the RRAM (S22), against the RRAM fake `fakes/fake_flash.c` (16 B write unit, no erase needed, writes counted per 16 B line, power cut tears the interrupted write). |
| Configurations | CONTACT = production contact store (entries 5 B, 804 per block, 242 slots, `flush_batch = 0`, partition `contact_storage`, storage-full bit `STORAGE_FULL_CONTACT`); BATCH = production self-report store (4 B since Q13, 64 per block, 26 slots, `flush_batch = 64`); SMALL = 3 slots × 4 entries of 5 B, storage-full bit `STORAGE_FULL_ECO_LOG` |
| Entry pattern | Entry *i* = bytes derived from *i* (bytes 0–2 carry *i* XOR a fixed pattern), so every entry is self-checking for corruption and order |
| Implementation | `2_Implementation/firmware_unit/tests/test_c1_flash_ring_store.c` |

| Case | Input | Expected result |
|---|---|---|
| `c1_production_geometry` | `network_storage.h`, `*_storage.h` macros | Block 4048 B (20 B header + 804 × 5 B, padded to 16 B), slot 4064 B (+ 16 B retired marker): 242 contact slots in 0xf1000; 26 self-report (4-byte entries, Q13; 34 with 3 bytes) and 56 eco slots in 0x2000 (S22). |
| `c1_crc_is_crc32_ieee` | "123456789"; same in two parts | 0xCBF43926, equal to `crc32_ieee()`, incremental. |
| `c1_init_empty_partition_has_no_entries` | CONTACT, erased flash | Init 0, count 0, not full, no init fault, no write. |
| `c1_append_then_peek_returns_entries_in_order` | CONTACT: append entries 0–9, drain | 10 entries in order, count 0. |
| `c1_append_rejects_invalid_entry_counts` | CONTACT: append NULL; 0 entries; 805; 804 | `-EINVAL` ×3; 804 accepted. |
| `c1_fixed_batch_store_rejects_other_batch_sizes` | BATCH: append 63; 64 | `-EINVAL`; accepted. |
| `c1_peek_returns_whole_entries_only` | CONTACT, 3 entries; peek with 4-byte, 12-byte buffer; NULL buffer | 0 bytes; 10 bytes; `-EINVAL`. |
| `c1_append_is_one_write_of_one_slot` | CONTACT: append 804; append 5 | One write of 4048 B per append; slot 1 holds sequence 1 with 5 entries. |
| `c1_partial_drop_advances_within_block_without_writing` | SMALL: append 4, drop 2, sync, peek | Not retired; no write by the drop or the sync; count 2; peek starts at entry 2. |
| `c1_drop_more_than_remaining_in_oldest_block_is_rejected` | SMALL: blocks of 4 + 4, drop 5 | `-EINVAL`; count 8. |
| `c1_drop_on_empty_store_returns_enoent` | SMALL empty: drop 1; drop 0; drop with NULL flag | `-ENOENT`; 0; `-EINVAL`. |
| `c1_full_block_drop_writes_one_retired_marker` | SMALL: append 4, drop 3, drop 1; reboot | Retired; 2 writes in all (block 48 B + marker 16 B behind it in the slot); count 0 after the reboot. |
| `c1_fifo_order_across_blocks` | SMALL: append 4 + 3 + 2 entries, drain | Entries 0–8 in order. |
| `c1_full_store_discards_oldest_block_on_append` | SMALL: 5 blocks of 4 | 5 writes (a discard is the overwrite, nothing else); count 12; entries 8–19 remain. |
| `c1_discarded_entries_are_counted_until_taken` | SMALL full; drop 1 entry; append twice | `flash_ring_store_take_discarded()` 0 before, 7 after (3 left in the partly read block + 4), then 0 (S6). |
| `c1_is_full_when_every_block_holds_data` | SMALL: `is_full(NULL)`; empty; 2 blocks; a third block of 1 entry; reboot; drop 2, drop 2 | `-EINVAL`; not full, not full, full (a partial block counts), still full after reboot, full while the oldest block is partly read, not full once it is retired (S20). |
| `c1_is_full_reports_an_unusable_store` | Flash device not ready | Error returned, `*full` false. |
| `c1_discard_sets_storage_full_until_store_is_drained` | SMALL (storage-full bit `STORAGE_FULL_ECO_LOG`): 3 blocks of 4; 1 more block; drop 4; drain | Bit clear at capacity; set (and radio status bit 2) after the discard; still set after the partial drop; clear after the drain. |
| `c1_storage_full_survives_reboot_until_drained` | SMALL: 4 blocks (one discard), 1 more; reboot (status bits cleared); drop 4; reboot; drain; reboot | Bit set at init after each reboot while a block with the loss flag is unread (B2); clear after the drain and after the last reboot. |
| `c1_store_at_capacity_without_loss_is_not_reported_full` | SMALL: 3 blocks; reboot | Full (no free slot), storage-full bit clear (nothing lost). |
| `c1_long_run_wraps_slots_and_stays_fifo` | SMALL: 50 rounds of 4 + 3 entries, a reboot every 7th round, drain each round | Always FIFO; slot 0 holds sequence 99 at the end. |
| `c1_fixed_batch_entries_survive_reboot` | BATCH: 3 × 64, reboot | Count 192, entries 0–191. |
| `c1_full_contact_store_survives_reboot` | CONTACT: 245 blocks of 804, reboot | Count 242 × 804 = 194 568, storage-full reported at init, entries from block 3 on in order. |
| `c1_retired_blocks_stay_retired_after_reboot` | SMALL: 2 blocks, drop 4; reboot; drain; reboot; append 2 | Count 4 (first entry 4); then 0; the new block gets sequence 2. |
| `c1_partial_export_is_resent_after_reboot` | SMALL: 2 blocks, drop 3, sync; reboot | Count 5 before, 8 after the reboot, first entry 0: progress within a block is RAM only, at most one block is resent (S22). |
| `c1_boot_writes_nothing` | SMALL: 5 blocks (2 discards); reboot, init, sync | No write. |
| `c1_blocks_carry_the_boot_they_were_recorded_in` | SMALL: 2 blocks; reboot; 1 block; reboot; drain; reboot; 1 block (overwrites block 0) | boot_id of blocks 1–3: 0, 1, then 2: the newest block's + 1 at init, also when it is retired; a boot without a block leaves no trace (Q14 will export it). |
| `c1_torn_newest_block_is_ignored_and_rewritten` | SMALL: block of 4; power cut in the next append (8 B written); reboot; append 2 | Count 4; the new block reuses sequence 1 and its slot; drain 0–3, 100, 101. |
| `c1_torn_overwrite_of_the_oldest_block_when_full` | SMALL: 3 blocks; power cut in the append that overwrites block 0; reboot | Count 8: block 0 gone (torn), blocks 1 and 2 intact, entries 4–11. |
| `c1_wear_each_line_once_per_cycle` | SMALL: 10 × (3 blocks, drain) | No 16 B line of the partition written more than 10 times. |
| `c1_contact_wear_one_write_per_line_per_cycle` | CONTACT: 2 × (242 blocks, export all) | No line written more than twice; storage-full clear. |
| `c1_incompatible_format_is_ignored_and_overwritten` | SMALL with version + 1: 2 blocks; reboot with the current version; append 2 | Count 0; the new block is read back alone (no erase needed). |
| `c1_garbage_in_the_partition_is_ignored` | SMALL partition filled with 0x00; init; append 4; reboot | Count 0, then 4. |
| `c1_init_failure_sets_and_recovery_clears_init_fault` | Page size 2048, then 4096 | `-ENOTSUP` + init fault + storage error bit; then cleared. |
| `c1_slots_larger_than_the_partition_fail_init` | SMALL with a partition 16 B too small for its slots | `-EINVAL`. |
| `c1_flash_device_not_ready_fails_init` | `shim_flash_device.ready = false` | `-ENODEV`. |
| `c1_write_error_sets_write_fault_and_keeps_count` | Write error `-EIO`, append 64; error off, append 64 | `-EIO`, write fault, count 0; then accepted, fault cleared. |
| `c1_read_error_sets_read_fault` | BATCH: read error `-EIO`, init; error off, init | `-EIO`, read and init fault; then 0, read fault cleared. |
| `c1_marker_write_error_sets_delete_fault_and_block_is_resent` | SMALL: 2 blocks; write error; drop 4; error off; reboot; drop 4 | Drop 0, retired in RAM, delete fault, count 4; after the reboot count 8 (resent); the next marker clears the fault. |
| `c1_network_storage_wrapper_validates_byte_lengths` | `network_storage_append_block` with 0, 7, 10 bytes; drop 4 then 7 bytes | `-EINVAL`, `-EINVAL`, 0; count 2, then 1. |
| `c1_power_cut_at_every_write_small` | SMALL script of appends (1–4 entries), whole-block exports and single-entry drops, with discards — repeated with the power cut at write 0, 1 … N (that write torn to 8 B), then reboot | A model of the unread blocks: the drain returns exactly them, in order, uncorrupted (a torn marker leaves its block unread); only the block that the interrupted append was overwriting may survive in addition. |
| `c1_power_cut_at_every_write_fixed_batch` | Same with BATCH (64-entry blocks) | Same. |
| `c1_power_cut_at_every_write_contacts` | Same with CONTACT (1–804 entries per block) | Same (finding 1). |

---

### C2 – ram_log_ring.c

| | |
|---|---|
| What is tested | RAM ring with block-wise flush (S20: a batch as soon as RAM holds one; while the flash is full only at the threshold, replacing the oldest block; none while a central is connected) and flash-then-RAM export, against an in-test flash fake. |
| Configuration | Ring 8 entries × 3 B, flush threshold 6, batch 4, retry 5000 ms; fake `storage_is_full` = no room for one batch |
| Input signals | `ram_log_ring_push(value)` (3-byte big-endian value), export begin/commit/abort with a buffer, `shim_run_ready_work()`, `shim_advance_ms()`, fake-flash errors (`append_err_once`, `init_err`, `peek_err`), fake-flash capacity, fake-flash content (`flash_count`) |
| Implementation | `2_Implementation/firmware_unit/tests/test_c2_ram_log_ring.c` |

| Case | Input | Expected result |
|---|---|---|
| `c2_push_then_export_from_ram_in_order` | Push 10, 11, 12; export (64-byte buffer); commit | 9 bytes, values 10…12; count 0. |
| `c2_export_abort_keeps_entries` | Push 1, 2; export; abort; export | Count 2; first value 1. |
| `c2_export_limited_by_buffer_size` | Push 1, 2, 3; export with 8-byte buffer; commit | 6 bytes; count 1. |
| `c2_overflow_without_flush_overwrites_oldest` | Push 0…9 (no work run) | Count 8; values 2…9. |
| `c2_push_dropped_while_full_and_export_active` | Push 8; export; push 100; commit; push 101 | Push 100 = false; push 101 = true; count 1. |
| `c2_flush_moves_one_batch_as_soon_as_ram_holds_one` | Push 0…2, run work; push 3, run work | No flash write below 4; then one write of values 0…3; count 4. |
| `c2_full_flash_keeps_entries_in_ram_until_threshold` | Flash capacity 4 (one batch), discarding when full; push 0…3; push 4…8 one by one; push 9 | One write, then none while RAM is below 6; at 6 a second write that discards the oldest batch; flash 4…7, RAM 8…9, exported in that order. |
| `c2_flash_export_lets_ram_batches_follow` | Flash capacity 4; push 0…8 one by one; export and commit the flash batch | One write before the export; after it the next RAM batch (4…7) goes to the freed space; count 5. |
| `c2_store_state_error_counts_as_full` | `storage_is_full` fails; push 0…5 one by one | No write below 6, one at 6 (as before S20). |
| `c2_no_flush_while_link_active_then_follows` | Link active; push 0…5; link ends | No write while connected; one batch written when the link ends. |
| `c2_export_drains_flash_before_ram` | Push 0…5, run work; export, commit; export | First 0…3 (flash); then 4, 5 (RAM); count 0. |
| `c2_flush_error_retries_after_retry_delay` | Flash append fails once (`-EIO`); push 0…5; run work; advance 4999 ms; advance 1 ms | 1 attempt, nothing in flash; still 1; 2nd attempt succeeds with 4 entries. |
| `c2_storage_full_is_left_to_the_flash_store` | Flash capacity 0 (append `-ENOSPC`); push 0…5; run work; advance 5 s; bit set by hand, capacity back, 1 entry in flash, export + commit (block retired) | RAM kept, bit not set, retried after 5 s; bit still set after the export (owned by `flash_ring_store`, B2). |
| `c2_count_sums_flash_and_ram_and_saturates` | 2 in RAM; flash count 10; flash count 70000 | 12; 65535. |
| `c2_second_export_begin_is_busy` | Push 1; export; export | `-EBUSY`. |
| `c2_commit_without_export_is_rejected` | Commit only | `-EINVAL`. |
| `c2_empty_export_leaves_no_active_reservation` | Export twice on an empty ring; export with 2-byte buffer | 0 bytes each, no `-EBUSY`. |
| `c2_flush_deferred_while_export_active_then_resumes` | Push 0; export 1 entry; push 1…6; run work; commit; run work | No flash write during export; afterwards one write starting at value 1. |
| `c2_push_dropped_when_full_during_flush` | Push 0…5; during the flash write fill the ring to 8 and push once more | Last push dropped (`dropping newest entry` logged); the next batch follows at once: 8 entries in flash. |
| `c2_storage_init_error_fails_export` | Push 1; storage init `-EIO`; export; error off; export | `-EIO`; then 0. |
| `c2_flash_peek_error_aborts_export` | 2 entries in flash; peek `-EIO`; export; error off; export | `-EIO`; then 6 bytes. |
| `c2_sync_delegates_to_storage` | `ram_log_ring_sync()` | Storage sync called once. |

---

### C3 – network.c (contacts, parameters, data level)

| | |
|---|---|
| What is tested | Contact policy, RAM ring + flash flush, export, network parameters and the advertised data level; real `network_storage.c`, `flash_ring_store.c`, `param_storage.c`, `device.c`. |
| Input signals | `network_evaluate_contact(id, rssi dBm, is_location_tag)` (as from radio.c's scan callback), `network_development_validation_append_contact(id, timer, rssi)` (fill), commands `begin/apply(param, value)/commit`, uptime, settings records `dsa/network` (planted), contacts planted in `contact_storage`, export with a 240-byte buffer (48 contacts = one NUS packet) |
| Implementation | `2_Implementation/firmware_unit/tests/test_c3_network.c` |

| Case | Input | Expected result |
|---|---|---|
| `c3_init_with_empty_storage_uses_defaults` | Empty flash/settings; contacts at −80 and −81 dBm | 1 contact. |
| `c3_location_tag_uses_location_threshold` | Location contacts at −100, −101 dBm; normal at −81 | 1 contact. |
| `c3_tracking_off_records_nothing` | `P_TRACKING_ACTIVE=0`, contact −30; `=1`, contact −30 | 0, then 1. |
| `c3_contact_record_encodes_id_uptime_and_rssi_magnitude` | Uptime 0x123456 s + 999 ms; contact id 0xAB at −67 dBm | Exported `AB 12 34 56 43`. |
| `c3_contact_uptime_is_low_24_bits` | Uptime 0x01000005 s; contact −50 | Timer 5. |
| `c3_rssi_command_validation` | `P_RSSI_NETWORK=256`, contact −81; `=90`, contact −90; `P_RSSI_LOCATION=300`, location contact −101 | 0; 1; still 1. |
| `c3_command_check_matches_the_apply_rules` | `network_command_check()`: RSSI 0, 255, 256; location 255, 300; tracking 1, 2; reset; 0x61 | 0, 0, `-EINVAL`; 0, `-EINVAL`; 0, `-EINVAL`; `-ENOENT`; `-ENOENT`; nothing saved (Q17). |
| `c3_tracking_command_rejects_values_above_1` | `P_TRACKING_ACTIVE=2`; contact −30 | Rejected (logged); contact recorded. |
| `c3_commit_saves_only_when_parameters_change` | `P_RSSI_NETWORK=80` (default); `=70`; commit without begin | 0 saves; 1 save; still 1. |
| `c3_reset_command_restores_defaults` | RSSI 40, tracking 0, then `P_NETWORK_RESET_PARAMS` ; contact −80 | Recorded. |
| `c3_saved_parameters_are_loaded` | Record `{55, 1, 65}`; contacts −56, −55, location −66, −65 | 2 contacts. |
| `c3_v2_record_is_migrated_with_default_location_threshold` | Record `{60, 1}` | −60 and location −100 accepted; re-saved 15-byte record with location 100. |
| `c3_rssi_only_record_is_migrated_with_tracking_enabled` | Record `{45}` | −45 accepted, −46 rejected. |
| `c3_unversioned_legacy_byte_is_migrated` | Raw setting `50` (no header) | −50 accepted, −51 rejected. |
| `c3_corrupt_tracking_value_sets_param_fault` | Record `{55, 2, 65}` | Param fault + param error bit; default threshold applies. |
| `c3_ram_ring_overwrites_oldest_when_no_flush_ran` | 24001 fill contacts, no work run | Count 24000; first exported timer 1. |
| `c3_flush_moves_one_block_as_soon_as_ram_holds_one` | 803 fill contacts; 1 more; 1 613 more | 0, then 804 in flash (total 804); then 2 412 in flash, total 2 417 (S20). |
| `c3_full_flash_keeps_contacts_in_ram_until_threshold` | Fill the flash (239 × 804); 23 699 more; 1 more; export everything | Flash full, nothing overwritten and no storage-full bit below the threshold; at 23 700 one RAM block replaces the oldest flash block (storage-full bit set); export complete and in order from timer 804. |
| `c3_flash_export_lets_ram_blocks_follow_after_the_link` | Flash full + 1 608 in RAM; link active; export the oldest flash block packet by packet; link ends | No flush during the link; afterwards one RAM block fills the freed block. |
| `c3_no_flush_while_a_central_is_connected` | Link active; 1 608 contacts; link ends | Nothing in flash while connected; 1 608 after the link ends. |
| `c3_export_returns_every_contact_once_in_order` | 30000 fill contacts (work every 256); export all | 30000 contacts, timers 0…29999 in order; count 0. |
| `c3_export_abort_keeps_contacts` | 100 contacts; export; abort; commit | Count 100; commit `-EINVAL`. |
| `c3_second_export_begin_is_busy` | 10 contacts; export; export | `-EBUSY`. |
| `c3_contact_dropped_when_ram_full_during_export` | 24000 contacts; export from RAM; contact −30 | Count unchanged; `dropping newest contact` logged. |
| `c3_data_level_thresholds_up_to_level_4` | Fill to 0, 1, 2, 5000, 5001, 40001 contacts; advance 301 ms after each | Levels 0, 1, 2, 2, 3, 4. |
| `c3_data_level_5_reported_above_100000_contacts` | Fill 100001; advance 301 ms | Level 5 (finding 2 fixed, B4). |
| `c3_data_levels_6_and_7_reported` | Fill 150001, then to 210001 | Levels 6, 7. |
| `c3_capacity_allows_data_level_7` | Block count × 804 + ring 24000 | 216156 > 210000. |
| `c3_export_drain_lowers_data_level` | Fill 6000; export all | Level 3, then 0. |
| `c3_storage_full_bit_set_when_contacts_are_discarded` | Fill capacity + 2 × 804 contacts; export and commit one batch; export all | Count < filled; storage-full bit set, still set after the first batch, clear after the complete export (finding 3). |
| `c3_contacts_in_flash_survive_boot` | 50 contacts planted in `contact_storage`; `network_init()` | Count 50 (finding 1). |
| `c3_saved_parameters_loaded_when_contacts_pending_at_boot` | Record `{55, 1, 65}` + 50 planted contacts; `network_init()`; contact −60 | Init 0; −60 rejected (count 50) (finding 1). |
| `c3_saved_parameters_loaded_when_contact_store_fails` | Record `{55, 1, 65}`; flash page size 2048 (contact store init fails); `network_init()`; page size 4096; contacts −60, −50 | Init `-ENOTSUP`; −60 rejected, −50 recorded (count 1). |

---

### C4 – self_report.c and eco_log.c

| | |
|---|---|
| What is tested | Button debounce/long press, 24-bit timestamps, eco session pairing, flush/export order and the storage-full signal. |
| Input signals | Button edges on pin 20 (`press` = input 1 + interrupt, `release` = input 0 + interrupt), time, `self_report_development_validation_append(t)`, `eco_log_enter()` / `eco_log_leave()` at set uptimes (as called by radio.c on mode transitions), export with a 240-byte buffer, flash page-info error, GPIO configure error |
| Implementation | `2_Implementation/firmware_unit/tests/test_c4_self_report_eco_log.c` |

| Case | Input | Expected result |
|---|---|---|
| `c4_long_press_records_one_self_report` | Uptime 100 s; press; advance 40 + 3000 ms | 1 report (4 bytes: kind 0, timer 103 s); LED signalled once. |
| `c4_short_press_records_nothing` | Press; advance 1540 ms; release; advance 6040 ms | 0 reports. |
| `c4_bouncing_contact_is_debounced` | 5 × (press, 5 ms, release, 5 ms); press; advance 3040 ms | 1 report. |
| `c4_holding_button_records_only_once` | Press; advance 15040 ms | 1 report. |
| `c4_button_held_at_boot_records_after_long_press` | Input 1 before init; advance 3000 ms | 1 report. |
| `c4_self_report_time_is_low_24_bits` | Append t = 0x01000010 | Stored 0x10. |
| `c4_self_reports_flush_to_flash_and_export_in_order` | Append t = 0…299 (work run after each); export all | 300 reports (kind 0), values 0…299 in order; count 0. |
| `c4_report_during_full_export_is_not_signalled` | Append 256; export; press 3040 ms | No LED signal. |
| `c4_self_report_storage_full_is_signalled` | Append 712 (work run after each) | Storage-full bit set (finding 3). |
| `c4_self_report_sets_pending_bit_until_exported` | Long press; export begin + abort; export begin + commit | Radio status bit 7 set after the report (one status update), still set after the abort, clear after the commit (S12). |
| `c4_partial_export_keeps_pending_bit` | 300 reports (work run after each); one batch exported and committed; then the rest | Bit 7 set after the partial commit, clear once all are exported. |
| `c4_three_pushes_in_the_window_cancel_the_report` | Uptime 100 s; long press; 2 s; 3 pushes (about 200 ms each); 3 more pushes; long press | Report, then a cancel record (kind 1) with the report's time; cancel LED once; the window closed: no second cancel, the next long press reports at once (Q13). |
| `c4_pushes_spread_over_more_than_the_span_do_not_cancel` | Long press; 4 pushes 1.1 s apart; 2 quick pushes | No cancel while any 3 span more than 2 s; the last slow push and 2 quick ones cancel. |
| `c4_pushes_after_the_window_do_nothing` | Long press; 30 s; 3 pushes | Only the report; no cancel LED. |
| `c4_long_press_in_the_window_is_ignored` | Long press; 5 s; long press; 30 s; long press | 1 report and 1 LED signal after the second press; the third reports. |
| `c4_pushes_without_a_report_do_nothing` | 3 pushes; long press | Nothing stored by the pushes, no window: the long press reports. |
| `c4_the_reporting_press_is_not_a_push` | Long press; 2 pushes | No cancel (the press that made the report does not count). |
| `c4_synthetic_report_opens_no_window` | Synthetic report; 3 pushes; long press | No cancel; the long press reports. |
| `c4_cancel_after_the_report_was_read_out` | Long press; export + commit; 3 pushes | Bit 7 clear after the commit; then a cancel record with the report's time alone in the store, bit 7 set (S12). |
| `c4_self_reports_in_flash_set_pending_bit_at_init` | One flush batch (64) in the store before `self_report_init()` | Bit 7 clear before init, set after it; count 64 (reports kept across a reboot). |
| `c4_self_report_storage_init_failure_is_reported` | Flash page info `-EIO`; `self_report_init()` | `-EIO`; init fault. |
| `c4_button_gpio_failure_keeps_storage_usable` | GPIO configure error on pin 20; init; append 5 | Init 0; 1 report. |
| `c4_eco_session_records_enter_and_leave_uptime` | Enter at 100 s; leave at 160.5 s | 1 entry (100, 160). |
| `c4_leave_without_enter_records_nothing` | Leave | 0 entries. |
| `c4_second_enter_restarts_session` | Enter 10 s; enter 20 s; leave 30 s; leave | 1 entry, enter 20. |
| `c4_eco_times_are_low_24_bits` | Enter 0x01000001 s; leave 0x01000002 s | (1, 2). |
| `c4_eco_sessions_flush_and_export_in_order` | 100 sessions (2i, 2i+1) s; export all | 100 entries in order. |
| `c4_eco_log_storage_full_until_complete_export` | Capacity (flash blocks × batch + ring) + 2 batches of sessions (work run after each); export one batch; export all | Count < sessions; storage-full bit set, still set after the first batch, clear after the complete export. |

---

### C5 – param_storage.c

| | |
|---|---|
| What is tested | Versioned CRC-protected parameter records (magic `0x44534150`, version 1, length, CRC-32/IEEE) and the legacy fallback. |
| Input signals | `param_storage_save/load/load_legacy/delete(key, data, len)`, settings records modified or planted via `fake_settings_put_raw()`, settings error injection |
| Implementation | `2_Implementation/firmware_unit/tests/test_c5_param_storage.c` |

| Case | Input | Expected result |
|---|---|---|
| `c5_settings_init_error_is_propagated` | Settings init `-ENODEV`; save 3 bytes | `-ENODEV`. |
| `c5_crc32_matches_ieee_check_value` | `"123456789"` | 0xCBF43926. |
| `c5_save_then_load_roundtrip` | Save `{7, 1, 99}`; load 3 | Same bytes. |
| `c5_record_layout_is_stable` | Save `{1, 2, 3}`; read raw | 15 bytes: `44 53 41 50`, `00 01`, `00 03`, CRC, payload. |
| `c5_missing_key_is_enoent` | Load unknown key | `-ENOENT`. |
| `c5_length_mismatch_is_ebadmsg` | Saved 3 bytes; load 2, load 4 | `-EBADMSG` both. |
| `c5_corrupted_payload_fails_crc` | Flip one payload bit in the stored record | `-EBADMSG`. |
| `c5_wrong_magic_or_version_is_ebadmsg` | Flip magic byte; version 2 | `-EBADMSG` both. |
| `c5_invalid_arguments_are_rejected` | NULL key; NULL data; len 0; len 65 (load/save); save 64 | `-EINVAL` ×6; 64 accepted. |
| `c5_settings_errors_are_propagated` | Save error `-EIO`; load error `-EIO` | `-EIO` both. |
| `c5_legacy_load_reads_exact_raw_value` | Raw setting `42` (1 byte) | 0, value 42. |
| `c5_legacy_load_rejects_other_lengths` | Raw setting 2 bytes, load 1; unknown key | `-EINVAL`; `-ENOENT`. |
| `c5_delete_removes_record` | Save, delete, load | `-ENOENT`. |

---

### C6 – device.c

| | |
|---|---|
| What is tested | Identity lookup against the real `radio_ids.c` and the advertised status bits. |
| Input signals | Bluetooth addresses (type + 6 bytes), own identity (`shim_bt.identity`), `device_set_storage_fault/full/radio_status_bit/network_status_bits()` calls |
| Implementation | `2_Implementation/firmware_unit/tests/test_c6_device.c` |

| Case | Input | Expected result |
|---|---|---|
| `c6_lookup_known_development_kit_id` | Random `B1 7D 76 1A 92 D1` | 254. |
| `c6_lookup_known_tag_id` | Random `97 57 AF EF E9 F7` | 1. |
| `c6_lookup_every_table_entry_roundtrips` | Every table address | Its own ID. |
| `c6_lookup_unknown_address_returns_0xff` | Random `01 02 03 04 05 06` | 0xFF. |
| `c6_lookup_requires_matching_address_type` | Public `B1 7D 76 1A 92 D1` | 0xFF. |
| `c6_get_device_id_uses_bluetooth_identity` | Identity = tag 1's address | 1. |
| `c6_storage_fault_param_sets_param_error_bit` | Network-params fault on/off | Bit 3 on/off; bit 4 untouched. |
| `c6_every_storage_fault_sets_storage_error_bit` | Each of the 15 storage faults on/off | Bit 4 on/off each time. |
| `c6_storage_error_bit_stays_while_any_fault_remains` | Two faults on, one off, other off | Bit 4 until the last is off. |
| `c6_storage_full_bit_tracks_any_full_domain` | Contact full, eco full, contact clear, eco clear | Bit 2 until both clear. |
| `c6_storage_bits_do_not_touch_radio_bits` | Scan-error + motion bits on; storage bits on/off | Radio status = `0x21`. |
| `c6_status_update_scheduled_only_on_change` | Fault on; second fault (bit already set); both off | 1, 1, 2 update requests. |
| `c6_network_status_bits_respect_mask` | Status 0xFF; set data 0x03; battery 0; eco 0; data 0x13 | 0xF3, 0x83, 0x03, 0x03; 3 update requests. |
| `c6_network_status_field_layout_matches_decision_2026_08_05` | Mask macros | 0x0F / 0x70 / 0x80, shift 4. |

---

### C7 – Base message_parser.c

| | |
|---|---|
| What is tested | The Base's parsed text output per NUS notification. |
| Input signal | `message_parser_feed(beacon_id, notification bytes, len)`; notification = flag + payload as in B (no `"ID"` prefix, no `\r\n`) |
| Implementation | `2_Implementation/firmware_unit/tests/test_c7_base_message_parser.c` |

| Case | Input | Expected result |
|---|---|---|
| `c7_time_package` | ID 5, `01 00 01 02 03` | `ID: 5 Current Timer:66051`. |
| `c7_time_contacts_voltage_package` | ID 48, `05 00 00 10 00 FF FF FF 0B B8` | `ID: 48 Current Timer: 4096 Contact Count: 16777215 Voltage: 3000`. |
| `c7_data_block_with_two_contacts` | ID 1, `02 02` (7, 0x010000, 80) (9, 0xFFFFFF, 45) | Two lines with those values. |
| `c7_data_block_count_mismatch_is_rejected` | `02 02` + one record | No output. |
| `c7_empty_data_block` | `02 00` | No output. |
| `c7_voltage_package` | ID 3, `03 0A 8C` | `ID: 3 VOLTAGE: 2700`. |
| `c7_self_report_block` | ID 4, `06 02 00 00 2A 12 34 56` | Times 42 and 1193046. |
| `c7_eco_log_block` | ID 4, `07 01 00 00 64 00 00 A0` | `ID: 4 Eco session enter: 100 leave: 160`. |
| `c7_eco_log_length_mismatch_is_rejected` | `07 02` + one entry | No output. |
| `c7_finished_control_package_invokes_callback` | ID 2, `04 "finished"` | Line printed; callback once. |
| `c7_other_control_package_is_ignored` | `04 "unknown!"` | No output, no callback. |
| `c7_finished_is_detected_for_the_raw_output` | `message_parser_is_finished()` with `04 "finished"`; `04 "unknown!"`; 8 bytes; 10 bytes; flag `02` + `"finished"`; NULL | True only for the first; no output (the raw output uses it to end the link after `finished`, B19). |
| `c7_wrong_fixed_lengths_are_rejected` | TIME 3 bytes, VOLTAGE 3 bytes, TCV 2 bytes, CONTROL 2 bytes | No output. |
| `c7_unknown_flag_is_dumped_as_default_package` | ID 9, `42 01 02 FF` | `ID: 9 DEFAULT uint8=66 1 2 255`. |
| `c7_empty_notification_is_ignored` | Length 0 | No output. |
| `c7_beacon_id_printed_as_decimal_for_all_ids` | IDs 0…255, `03 00 01` | `ID: <id> VOLTAGE: 1`. |
| `c7_maximum_data_block_fits_one_notification` | `02 30` + 48 records (i, i, 60) | 48 lines. |

---

### C8 – motion.c (no accelerometer, like the DK)

| | |
|---|---|
| What is tested | Motion command validation, persistence and the "motion unavailable" bit. Sensor-driven eco transitions are covered by I4. |
| Input signals | `motion_init()`, commands `P_MOTION_ACTIVE` / `P_MOTION_INACTIVITY_TIMEOUT_S` / `P_MOTION_RESET_PARAMS`, settings record `dsa/motion` `{active, timeout BE16}`, time, settings save error |
| Implementation | `2_Implementation/firmware_unit/tests/test_c8_motion.c` |

| Case | Input | Expected result |
|---|---|---|
| `c8_init_without_sensor_reports_motion_unavailable` | `motion_init()` | Bit 5 set. |
| `c8_command_check_matches_the_apply_rules` | `motion_command_check()`: active 0, 1, 2; timeout 65535, 0; reset; 0xA5 | 0, 0, `-EINVAL`; 0, `-EINVAL`; `-ENOENT`; `-ENOENT`; nothing saved (Q17). |
| `c8_active_command_accepts_0_and_1_only` | Active 2; active 1 | 0 saves; then saved active 1. |
| `c8_timeout_command_rejects_zero` | Timeout 0; 65535 | 0 saves; then saved 65535. |
| `c8_commit_saves_only_on_change` | Timeout 1800 (default); 60 | 0 saves; 1 save. |
| `c8_reset_restores_defaults` | Timeout 60, then reset | Saved 1800 s, inactive. |
| `c8_saved_parameters_loaded_at_init` | Record `{1, 120}`; command timeout 120 | No fault; no save (unchanged). |
| `c8_invalid_saved_record_sets_param_fault` | Record `{2, 120}`; record `{1, 0}` | Param fault; `-EBADMSG`. |
| `c8_no_eco_without_sensor_even_when_enabled` | Timeout 1 s, active 1; advance 10 s | No eco override, no LED suspend, eco bit 0. |
| `c8_save_failure_sets_param_fault` | Settings save `-EIO`; timeout 77 | Param fault. |

---

### C9 – radio.c

| | |
|---|---|
| What is tested | Advertisement content, the scan without accept list (contacts only from known beacons), the parameter-set path from `param_set_submit()` (routing, the all-or-nothing check of `radio_check_parameter_set()`; challenge, signing, versions and result codes in C12; a set in an advertisement is ignored, Q17), radio parameter validation and persistence, eco scanning. |
| Input signals | Own identity = DK address of ID 254; advertising reports via the captured scan callback as raw AD bytes `[len, 0x09, name…][len, 0xFF, manufacturer…]` with an RSSI; parameter sets as the laptop station sends them (`param_set_helper.h`: no name, `FF FF C1 version 'A' (param, HI, LO)… MAC`, signed with the test key, from an address that is not a known beacon; `send_set(p, v)` = the next version with one parameter, `send_empty_set()` = the next version with none); BLE stack errors; `radio_set_eco_override(bool)` (as motion.c calls it); settings record `dsa/radio2` (17 bytes); time |
| Implementation | `2_Implementation/firmware_unit/tests/test_c9_radio.c` |

| Case | Input | Expected result |
|---|---|---|
| `c9_scan_takes_every_advertiser_without_accept_list` | `radio_init()` + `radio_start()` | No accept-list add, no accept-list scan option; no scan error. |
| `c9_advertisement_carries_name_id_and_status_bytes` | Network status 0x35 before boot | Name `DSA`; manufacturer `[254, radio status, 0x35, 0]` (4th byte: parameter-set version). |
| `c9_default_radio_timing_is_applied` | Boot with production Kconfig | Adv 144/192; scan 11200/192, passive, no accept-list filter. |
| `c9_start_fails_when_advertising_fails` | `adv_start_err = -EIO` | `radio_start()` = `-EIO`. |
| `c9_scan_failure_is_degraded_mode` | `scan_start_err = -EIO` | `radio_start()` = 0; scan-error bit. |
| `c9_nus_init_failure_sets_nus_error_bit` | `nus_service_init` → `-EIO` | Bit 1 set. |
| `c9_status_change_updates_advertised_bytes` | Contact write fault after boot; run work | Advertised radio status has bit 4. |
| `c9_status_update_skipped_while_nus_connected` | NUS connected; `adv_update()` | No advertising-data update. |
| `c9_dsa_dst_dsl_advertisements_are_contacts` | `DSA`/`DST`/`DSL` with manufacturer `[7, 0, 0]` at −61/−62/−63 dBm | 3 contacts id 7; only DSL as location tag. |
| `c9_other_names_and_missing_id_are_ignored` | `DSB`, `DSAX`, `DS` with `[7,0,0]`; `DSA` without manufacturer data | No contact. |
| `c9_contacts_only_from_known_beacons` | `DSA` `[7,0,0]` from the laptop address, then from tag 1's address | No contact, then 1 contact. |
| `c9_four_byte_beacon_advertisement_is_a_contact` | `DSA` `[7,0,0,3]` | 1 contact id 7. |
| `c9_malformed_ad_structures_do_not_crash` | `10 09 'D' 'S' 'A'` (length beyond end); `00 FF 01 02` | No contact, no crash. |
| `c9_set_resets_every_domain_then_routes_by_parameter_base` | Set v1: `0x21=1, 0x64=70, 0xA2=600` | Each domain first gets its `*_RESET_PARAMS`, then LED (0x21, 1), network (0x64, 70), motion (0xA2, 600); each domain begin/commit once. |
| `c9_empty_set_resets_every_domain` | Set without parameters | Every domain gets its reset only; version 1. |
| `c9_set_with_partial_triple_is_rejected` | Signed set v1 with one byte appended | `malformed`; nothing applied; version 0. |
| `c9_set_in_an_advertisement_is_ignored` | The Q10 advertised set from an unknown address | Nothing applied; version 0 (sets come over a command connection, Q17). |
| `c9_unknown_parameter_base_rejects_the_set` | Set `0x40=1, 0x64=70` | `unknown parameter`, detail 0x40; no domain touched; version 0. |
| `c9_dsz_command_is_ignored` | `DSZ` `[254, 0x64 00 46]` from the laptop and from tag 1 | Nothing applied, no contact. |
| `c9_version_is_advertised` | Two sets | Manufacturer data 4 bytes, 4th = 2. |
| `c9_adv_interval_command_applies_and_persists` | `P_ADV_INTERVAL_MS = 1000` | Adv 1600/1600; `dsa/radio2` saved. |
| `c9_adv_interval_bounds` | 19, 20, 10240, 10241 ms (one set each) | 19 rejected (default 144); 32; 0x4000; 10241 rejected with `value`, detail 0x81 (0x4000 stays). |
| `c9_scan_window_above_interval_is_rejected` | `P_SCAN_WINDOW_MS = 8000` | `value`, detail 0x85 (valid alone, not with the 7000 ms interval); window stays 192; not saved. |
| `c9_scan_interval_bounds` | 10241, 10240, 100 ms (one set each) | Default 11200; 0x4000; set rejected (below window), 0x4000 kept. |
| `c9_zero_eco_scan_period_is_rejected` | `P_ECO_SCAN_PERIOD_S = 0` | Not saved. |
| `c9_next_set_without_the_parameter_restores_default_timing` | Set adv 1000 ms, then a set without parameters | Adv 1600, then 144. |
| `c9_saved_radio_parameters_are_applied_at_boot` | Record: adv 1600/1600, eco 144/192, scan 11200/192, eco window 160, period 300, mode 1 | Adv 1600; no fault. |
| `c9_invalid_saved_radio_parameters_fall_back_to_defaults` | Record all zero, mode 1 | Adv 144; radio-param fault. |
| `c9_motion_eco_override_scans_in_bursts` | Override on; advance 100 ms; advance 299.999 s; advance 1 ms | Burst 160/160; scan stops after 100 ms; next burst exactly after 300 s; 1 eco enter. |
| `c9_eco_session_logged_only_on_real_transitions` | Override on, on, off, off | 1 enter, 1 leave; normal scanning restored. |
| `c9_eco_override_keeps_normal_advertising_interval` | Override on | Adv min 144. |
| `c9_mode_change_while_connected_leaves_advertising_to_the_restart` | Central connected (advertising off); set `P_SET_RAD_ACTIVE = 0`; set back to high activity; end of the link (`recycled`) | `applied` both; no advertising start during the link, no roll-back; saved; eco session; eco bursts run; the continuous scan starts during the link; at the end the whole mode again: scan stopped, advertising started (normal interval), scan started, `Advertising restarted` (Q17). |
| `c9_end_of_a_link_without_mode_change_restarts_advertising_only` | A set without radio parameter during the link; end of the link | Advertising started; the scan is not restarted. |
| `c9_manual_eco_mode_keeps_periodic_scan_bursts` | Set `P_SET_RAD_ACTIVE = 0`; advance 305 s | ≥ 1 new scan start (finding 4). |
| `c9_manual_eco_mode_can_be_left_by_command` | As above; advance past the first burst, then in 10 ms steps until the next burst scans; `P_SET_RAD_ACTIVE = 1` | Burst within one period; eco leave logged; continuous scan with window 192 (finding 4). |
| `c9_saved_eco_mode_scans_in_bursts_after_boot` | Stored radio record with mode 0 (eco); boot; advance 305 s | 1 eco enter, LED suspended, eco bit set, burst window 160, ≥ 1 new scan start (finding 4). |
| `c9_eco_led_and_status_bit_same_for_both_triggers` | Set eco, set high; override on, override off | Each entry: LED suspend + eco bit set; each exit: LED resume + eco bit clear; 2 enter, 2 leave (finding 4). |
| `c9_motion_override_ends_inside_manual_eco_keeps_bursts` | Set eco; override on, off; advance 305 s | 1 enter, 0 leave, no LED resume, eco bit stays set, new burst with window 160 (finding 4). |
| `c9_leaving_eco_keeps_continuous_scan` | Set eco; advance 50 ms (inside a burst); set high; advance 2 periods | No further scan stop; scanning with window 192 (regression guard). |
| `c9_eco_burst_start_failure_sets_scan_error` | Scan start fails; set eco; clear the failure; advance 305 s | Scan error bit set by the failed burst, cleared by the next good one (finding 4). |

---

### C10 – led.c

| | |
|---|---|
| What is tested | Status blink timing, self-report flash, firework effect, eco suspend/resume, command validation, persistence and migration. |
| Input signals | `led_init()`, commands `P_MAIN_LED_ACTIVE` / `P_MAIN_LED_INTERVAL_S` / `P_MAIN_FIREWORK_ACTIVE` / `P_MAIN_RESET_PARAMS`, `led_signal_self_report()`, `led_suspend_blinking()` / `led_resume_blinking()` (as from motion.c), settings record `dsa/main` (current and older layouts), time, GPIO configure error, random seed. Outputs observed on pins 10 (status), 11 (self-report), 12 (eco) |
| Implementation | `2_Implementation/firmware_unit/tests/test_c10_led.c` |

| Case | Input | Expected result |
|---|---|---|
| `c10_default_is_no_blinking` | Init; advance 60 s | Status LED never set. |
| `c10_enabled_status_led_blinks_once_per_interval` | Active 1; advance 19.999 s, 1 ms, 30 ms, 20 s | Off, on, off, on. |
| `c10_interval_command_changes_blink_period` | Interval 5, active 1; advance 5 s | On. |
| `c10_command_check_matches_the_apply_rules` | `led_command_check()`: LED 1, 2; firework 0, 7; interval 1, 0; reset; 0x29 | 0, `-EINVAL`; 0, `-EINVAL`; 0, `-EINVAL`; `-ENOENT`; `-ENOENT` (Q17). |
| `c10_command_validation` | Active 2; interval 0; firework 2 | 0 saves. |
| `c10_parameters_persisted_in_v3_layout` | Interval 300 | Stored `{0, 01 2C, 0}`. |
| `c10_saved_parameters_loaded_at_init` | Record `{1, 00 07, 0}`; advance 7 s | On. |
| `c10_v2_record_migrates_keeping_default_firework` | Record `{1, 00 09}` | Re-saved `{1, 00 09, 0}`. |
| `c10_v1_record_migrates_with_default_interval` | Record `{1}` | Re-saved `{1, 00 14, …}` (20 s). |
| `c10_unversioned_legacy_byte_migrates` | Raw setting `1` | Re-saved, active 1. |
| `c10_invalid_saved_record_sets_param_fault` | Record `{1, 00 00, 0}` | LED param fault. |
| `c10_self_report_flash_lasts_configured_time` | `led_signal_self_report()`; advance 1999 ms, 1 ms | On, on, off. |
| `c10_suspend_stops_blinking_and_resume_restarts` | Active 1; suspend; advance 60 s; resume; advance 20 s | Off while suspended, eco LED off; on after resume. |
| `c10_suspend_does_not_persist` | Active 1; suspend; resume | Still 1 save. |
| `c10_firework_flickers_and_stops_cleanly` | Firework 1; advance 5 s; firework 0; advance 5 s | > 20 LED writes; all off; no further writes. |
| `c10_firework_keeps_running_through_eco_suspend` | Firework 1; advance 1 s; suspend; advance 2 s | > 5 further LED writes. |
| `c10_led_command_during_eco_does_not_restart_blinking` | Active 1; suspend; interval command 2 s; advance 3 intervals; resume; advance 2 s | No status LED write while suspended; blinking after resume (finding 4). |
| `c10_firework_stop_during_eco_keeps_status_led_off` | Active 1; suspend; firework 1; advance 1 s; firework 0; advance 3 intervals | Status LED off, no further write (finding 4). |
| `c10_saved_firework_starts_at_boot` | Record `{0, 00 14, 1}`; advance 2 s | > 5 LED writes. |
| `c10_reset_restores_defaults` | Active 1, interval 3, then reset | Stored defaults (inactive, 20 s). |
| `c10_missing_status_led_degrades_gracefully` | Configure error on pin 10; active 1; advance 40 s | No writes to pin 10, no crash. |

---

### C11 – battery_voltage.c

| | |
|---|---|
| What is tested | ADC → mV, mV → status 0–3, status field bits 6..4, periodic measurement. |
| Input signals | ADC raw sample (raw = ⌈mV · 16384 / 3600⌉ for 900 mV reference, gain 1/4, 14 bit), ADC setup/read errors, ADC device ready state, time (4 h period), network status before measurement |
| Implementation | `2_Implementation/firmware_unit/tests/test_c11_battery.c` |

| Case | Input | Expected result |
|---|---|---|
| `c11_status_thresholds` | 3300, 2900, 2899, 2750, 2749, 2550, 2549, 0 mV | 0, 0, 1, 1, 2, 2, 3, 3. |
| `c11_status_fits_three_bit_field` | 0…4000 mV in 10 mV steps | Status ≤ 3, inside mask 0x70. |
| `c11_init_measures_and_publishes_voltage` | Sample for 3000 mV; init | Read 3000 mV; status 0. |
| `c11_low_voltage_sets_status_3_without_touching_other_bits` | Network status 0x85; sample 2500 mV; init | Status 3; byte 0xB5. |
| `c11_read_before_measurement_is_enodata` | Read before init; read with NULL | `-ENODATA`; `-EINVAL`. |
| `c11_adc_not_ready_fails_init` | ADC device not ready | `-ENODEV`. |
| `c11_channel_setup_error_fails_init` | Channel setup `-EIO` | `-EIO`. |
| `c11_periodic_measurement_updates_status` | 3100 mV at init; 2600 mV; advance 4 h − 1 ms, 1 ms | 1 read, then 2; 2600 mV; status 2. |
| `c11_failed_read_keeps_last_value` | 3100 mV; read error; advance 4 h; error off; advance 4 h | 3100 mV kept; 3 reads. |
| `c11_negative_sample_is_rejected` | Raw −5 | No value (`-ENODATA`). |

---

### C12 – Parameter sets: command_auth.c, param_set.c (Release 2.0: Q10 content, Q17 transport)

| | |
|---|---|
| What is tested | SHA-256 and HMAC-SHA256 against reference values from Python's `hashlib`/`hmac` (RFC 4231); the fleet key fingerprint; a set signed by Python over a challenge (the same bytes as in D4); the challenge (valid once, only the newest, void at the end of the connection, none without random bytes); format checks, own type only, version rules (higher, same, lower), MAC, the all-or-nothing check of every value, the stored version across a reboot, complete sets, the 32-parameter limit, storage failure; every result code. The `pn` / `ps` framing and the separation of readout and command connections in `nus.c` are tested on DK A (G20). |
| Input signals | `param_set_challenge_new()` (the shim's `bt_rand()`: bytes 10..17, 20..27, …), `param_set_submit()` with sets from `param_set_helper.h` (test key 00..0f) or raw bytes (changed MAC, value, format, count, length, version 0; signed with another key or over an earlier challenge); `param_set_challenge_clear()`; `bt_rand()` error; settings save error; reboot (RAM state reset, settings kept). |
| Builds | `c12_param_set_dsa` (`CONFIG_BT_DEVICE_NAME "DSA"`) and `c12_param_set_dsl` (`"DSL"`): the own type is the last letter of the name; every case runs in both. |
| Implementation | `2_Implementation/firmware_unit/tests/test_c12_param_set.c` |

| Case | Input | Expected result |
|---|---|---|
| `c12_sha256_matches_reference` | `"abc"`, empty, 1000 × `'a'` | Python's SHA-256. |
| `c12_hmac_sha256_matches_rfc4231_case_2` | Key `"Jefe"`, `"what do ya want for nothing?"` | `5bdcc146…3843`. |
| `c12_fingerprint_of_the_test_key` | Boot with the test key | `be45cb26` returned and printed. |
| `c12_set_signed_by_python_is_checked_like_the_beacon` | Challenge 10..17; `02 41 05 01 64 00 46` + Python's 16-byte MAC | Helper builds the same bytes; DSA build: `applied`, version 5; DSL build: `other type`, version 0. |
| `c12_boots_with_version_0` | Boot without a stored version | Version 0, advertised 0. |
| `c12_set_for_own_type_is_applied_saved_advertised_and_confirmed` | Set v7 for the own type | Result `applied`, running 7, detail 0; version 7 advertised and stored (`dsa/paramset`); log `Parameter set accepted: <name> version 7`; reset then value. |
| `c12_version_kept_across_a_reboot_and_the_same_version_is_already_running` | Set v9; reboot; set v9 again | Version 9 after the reboot, advertised; second answer `already running`, not applied again. |
| `c12_missed_version_ends_with_the_complete_newer_set` | v1 motion timeout 600; v2 missed; v3 LED on, RSSI 60 | After v3 motion gets only its reset (v1's value gone); LED and network reset + value. |
| `c12_thirty_two_parameters_fit_thirty_three_do_not` | 32 triples (116 bytes), then 33 | 32 pass the length check (then `malformed`: a parameter twice, detail 0x64); 33 `malformed` by length; nothing applied. |
| `c12_every_parameter_once_is_accepted` | All 15 parameters, valid values | `applied`, version 4; each domain reset + its values. |
| `c12_set_for_other_type_is_rejected` | Set v7 for the other type | `other type`, running 0; nothing applied. |
| `c12_lower_version_is_rejected` | Set v10, then v4 | `lower version`, running 10; log `rejected: version 4 lower than 10`. |
| `c12_wrong_mac_is_rejected` | Last MAC byte flipped | `MAC`; nothing applied; `rejected: MAC (version 2)`. |
| `c12_changed_value_breaks_the_mac` | Value 70 → 99, MAC unchanged | `MAC`; nothing applied. |
| `c12_set_signed_with_another_key_is_rejected` | MAC with key `AA 00 …` | `MAC`; version 0. |
| `c12_set_without_challenge_is_rejected` | `ps` without `pn` | `no challenge`; `rejected: no challenge`. |
| `c12_a_challenge_is_valid_once` | The same set twice after one challenge; a rejected set, then the corrected set on its challenge | `applied`, then `no challenge`; `MAC`, then `no challenge`; version 2. |
| `c12_set_for_an_earlier_challenge_is_rejected` | Set signed over challenge 1, sent after challenge 2 | `MAC`; version 0. |
| `c12_end_of_connection_voids_the_challenge` | Challenge, `param_set_challenge_clear()`, set | `no challenge`. |
| `c12_no_random_bytes_no_challenge` | `bt_rand()` returns `-EIO` | `param_set_challenge_new()` returns `-EIO`; `Parameter set: no challenge (err -5)`. |
| `c12_second_set_while_one_is_checked_is_busy` | Two sets before the work runs | Second `param_set_submit()` returns `-EBUSY` (nus.c answers `busy`); the first is applied. |
| `c12_malformed_sets_are_rejected` | Format 0xC1; count ≠ length; one byte more; 10 bytes; version 0 | `malformed` each; nothing applied. |
| `c12_invalid_value_rejects_the_whole_set` | RSSI 70, motion active 2, LED 0 | `value`, detail 0xA1; no domain touched (not even RSSI); `parameter 0xa1 value invalid (version 2)`. |
| `c12_unknown_parameter_rejects_the_whole_set` | 0x6F; 0x01 (no base); `P_NETWORK_RESET_PARAMS`; `P_RADIO_RESET_PARAMS` | `unknown parameter` each, detail the code; nothing applied. |
| `c12_storage_failure_is_reported_and_the_set_stays_applied` | Settings save `-EIO` | `storage`, running 4; version 4 run; `version not saved` logged. |

---

### C13 – beacon_watchdog.c (Release 2.0: S2)

| | |
|---|---|
| What is tested | Watchdog setup (runs in sleep, paused only while a debugger halts the CPU, configured timeout) and the feed decision: fed only while the storage queue and the NUS transfer queue answer their probe work items and advertising runs or a connection is up. |
| Input signals | Watchdog driver errors, device ready state, probe work run or not (shim work queue; `fake_peers.nus_transfer_hung`), `radio_advertising_ok()`, `nus_is_connected()`, time (feed rounds) |
| Implementation | `2_Implementation/firmware_unit/tests/test_c13_watchdog.c` |

| Case | Input | Expected result |
|---|---|---|
| `c13_init_runs_in_sleep_with_the_configured_timeout` | Init | One timeout of 60 000 ms with SoC reset; option `PAUSE_HALTED_BY_DBG`, not `PAUSE_IN_SLEEP`; feed interval ≤ timeout / 4. |
| `c13_init_fails_without_the_device_or_on_driver_errors` | Device not ready; install `-ENOMEM`; setup `-EIO` | `-ENODEV`, `-ENOMEM`, `-EIO`. |
| `c13_fed_when_queues_answer_and_advertising_runs` | Probes run; two rounds | Fed in each round. |
| `c13_not_fed_before_the_probes_ran` | Round before any work ran | Not fed. |
| `c13_hung_transfer_queue_starves_the_watchdog` | Transfer queue takes the probe and never runs it; 5 rounds | Never fed; the waiting probe is not posted again. |
| `c13_a_late_probe_answer_feeds_again` | Two rounds without work, then the probes run | Not fed twice, then fed. |
| `c13_advertising_must_be_missing_twice` | Advertising off for 3 rounds, then on | Fed, not fed, not fed, fed. |
| `c13_a_connection_counts_as_advertising` | Advertising flag off, connected; 4 rounds | Fed each round. |
| `c13_rounds_run_periodically` | Advance the feed interval 4 times | One feed per interval. |

---

### C14 – boot_info.c and readout_header.c (Release 2.0: S6, S13, Q5)

| | |
|---|---|
| What is tested | Reset cause mapping, boot count across boots, layout of readout header v2 (`DSA_NUS_FLAG_HEADER_V2`). |
| Input signals | hwinfo reset cause and read error (shim), settings (fake), uptime, contact count, discarded count and voltage (stubs in the test), identity address (shim) |
| Implementation | `2_Implementation/firmware_unit/tests/test_c14_readout_header.c` |

| Case | Input | Expected result |
|---|---|---|
| `c14_reset_cause_mapping` | Each hwinfo bit; none; combinations | power-on (also no bit), pin, watchdog, software, lockup, brownout, debugger, wake, unknown; watchdog before pin, lockup before software. |
| `c14_boot_count_rises_per_boot_and_cause_is_cleared` | Three inits; pin, then watchdog | Count 1, 2, 3; cause of the current boot; cause cleared after reading. |
| `c14_unreadable_reset_cause_is_unknown` | hwinfo `-ENOTSUP` | Cause unknown; count still 1. |
| `c14_header_layout` | Uptime 123 456 s, 70 000 contacts, 1 234 discarded, 2 950 mV, boot 2, version 2.1.3, address C4:12:34:56:78:9A, parameter set 7 | 26 bytes; flag 0x0A; parameter set 7 in the last byte (Q8); every field at its `HEADER_V2_POS_*`; address most significant byte first; reported discard count returned. |
| `c14_header_saturates_and_survives_a_missing_voltage` | 2^24 contacts, 2^25 discarded, voltage error | 0xFFFFFF, 0xFFFFFF, 0xFFFF. |
| `c14_no_header_without_the_contact_count` | Contact count `-EIO` | `-EIO`, no header. |
