# Findings register

Defects and document mismatches found by the test suite. A finding is
closed when the fix is committed **and** the listed tests pass in a
recorded run (`pytest --record`, see `3_Results/<run>/summary.md`).

Status values: **Open** · **Fix in progress** · **Fixed (commit)** · **Accepted (decision)**

| # | Severity | Finding | Failing tests | Found | Status |
|---|---|---|---|---|---|
| 1 | High | Stored contacts are wiped on every reboot (details below) | C1 `contacts_survive_reboot`, `incompatible_format_is_cleared_and_store_usable_in_same_boot`, `power_cut_at_every_write_contacts`; C3 `contacts_in_flash_survive_boot`, `saved_parameters_loaded_when_contacts_pending_at_boot`; hardware: F1, G7, G8, G10, G11, I6 | 2026-10-02 | Fixed (commit "Fix B1: contact flash survives a reboot", 2026-11-22; host, F1/G7/G8/G10 on DK A, I6 on tag 153) |
| 2 | Medium | Data levels 5–7 are never advertised | C3 `data_level_5_reported_above_100000_contacts`, `data_levels_6_and_7_reported`; G11 | 2026-10-02 | Fixed (commit "Fix B4: data levels 5-7 advertised", 2026-11-24; host, E1/E2/E3 builds, G11 on DK A) |
| 3 | Medium | The storage-full bit is never set | C3 `storage_full_bit_set_when_contacts_are_discarded`, C4 `self_report_storage_full_is_signalled`; G11 | 2026-10-02 | Fixed (commit "Fix B2: storage-full bit set when flash data is discarded", 2026-11-23; host, F1 on DK A; G11 shows the bit on DK A since the B18 fix, 2026-11-24) |
| 4 | High | Manual eco mode stops scanning for good (details below) | C9 `manual_eco_mode_keeps_periodic_scan_bursts`, `manual_eco_mode_can_be_left_by_command`, `saved_eco_mode_scans_in_bursts_after_boot`, `eco_led_and_status_bit_same_for_both_triggers`, `motion_override_ends_inside_manual_eco_keeps_bursts`, `eco_burst_start_failure_sets_scan_error`; C10 `led_command_during_eco_does_not_restart_blinking`, `firework_stop_during_eco_keeps_status_led_off`; hardware: H11, H2 | 2026-10-02 | Fixed (commit "Fix B3: manual eco mode behaves like automatic eco", 2026-11-22; host, E1/E2, quick hardware suite and H11 on DK A, leaving by command checked once, automatic eco on tag 153; H2 waits for Q7) |
| 5 | Low | Logger drops `DSA_NUS_FLAG_VOLTAGE` packets | B1 `voltage_package_is_decoded`, D1 `voltage_flag_decoded_by_both` | 2026-10-02 | Fixed (commit "Fix B10: decode the VOLTAGE flag in dsa_logger.py", 2026-12-22; host B1, D1) |
| 6 | Low | Logger `--exclude` / `--omit-*` options have no effect | B3 `exclude_option_omits_matching_lines` | 2026-10-02 | Open |
| 7 | Low | Logger crashes with a traceback when the COM port disappears | B6 `lost_port_is_reported_as_error` | 2026-10-02 | Open |
| 8 | Low | Scan_New_Tags workflow gap and outdated HowTo | A3 `read_tags_csv_is_accepted_by_generate_ids`, `howto_matches_generate_ids_cli`; H7 works around it | 2026-10-02 | Fixed (commit "Fix B14: Scan_New_Tags writes and uses physical_id", 2026-12-22; host A3; H7 workaround no longer needed, not rechecked on hardware) |
| 9 | Low | Release build still contains printk | E3 `release_build_config` (with `--run-builds` or `--release-build-dir`), `release_conf_files_switch_off_boot_banners` | 2026-10-02 | Fixed (commit "Fix B12: no printk in the beacon release build", 2026-11-24; E1/E2, E3 on the tag release build) |
| 10 | Medium | Last notification (`finished`) sometimes lost because the beacon disconnects right after it (details below) | G13; G9, G14, H12 | 2026-11-22 | Fixed (commit "Fix B17", 2026-11-24; G9, G13, G14 on DK A; the Base was not affected, H12) |
| 11 | High | Contact flush slows down to tens of seconds as the flash fills (details below) | C1 `append_writes_only_the_block_record`, `no_metadata_write_while_full`, `power_cut_at_every_write_while_full`; F5; G11 | 2026-11-23 | Fixed (commit "Fix B18", 2026-11-24; host, F1/F5 and G on DK A; one compaction per partial export remains, see below) |
| 12 | Medium | `Transfer complete` missing in 22 % of the field readouts that delivered all contacts; not finding 10 (details below) | C7 `finished_is_detected_for_the_raw_output`; H12 (Base ends the link); field data | 2026-11-24 | Fix in progress (Base fix 2026-11-24; the field condition is not reproduced, check with the next field logs) |
| 13 | Low | One contact missing in G8 (36431 of 36432): test expectation, not a firmware defect (details below) | G8 | 2026-11-24 | Fixed (test, commit "Fix B17", 2026-11-24) |
| 14 | Medium | A logger stall of 1 s or more loses Base output: pyserial's default receive buffer (4 KB on Windows) is too small (details below) | H14; B6 `uart_requests_large_receive_buffer` | 2026-11-25 | Fixed (commit "Fix S4 buffer: logger requests a 1 MB receive buffer", 2026-11-25; B6, H14 on DK A + DK B) |
| 15 | Medium | The S2 watchdog resets a beacon that boots again within 15 s of a software or debugger reset (details below) | C13 `init_feeds_once_at_start`; G25 | 2026-12-03 | Fixed (commit "G24 + G25: station tests, watchdog start feed, station readout limit", 2026-12-04; C13, F4, G25 on DK A: 0 watchdog boots in 100 readouts) |
| 16 | Low | The station's readout limit ends a run after a connection Windows aborted, without a result (details below) | B7 `readout_limit_survives_a_failed_connect`; G16, G23, G25 | 2026-12-03 | Fixed (commit "G24 + G25: station tests, watchdog start feed, station readout limit", 2026-12-04; B7, G16, G23, G25 on DK A) |

## Details

### 1 – Stored contacts are wiped on every reboot

`flash_ring_store_init()` rejects stored metadata when
`pending_entries > pending_blocks * flush_batch`. The contact store uses
`flush_batch = 0` (variable block size), so every non-empty contact store
is treated as invalid and cleared at boot. `nvs_clear()` then leaves NVS
unmounted, so the following metadata write fails with `-EACCES`:

- all contacts flushed to flash before the reset are lost;
- `network_init()` returns early, so the saved network parameters (RSSI
  thresholds, tracking on/off) are not loaded for that boot;
- the same unmount problem breaks the store after any format/version
  change (the "incompatible format" path).

Fix direction: skip the `pending_entries` bound for `flush_batch == 0` (use
`block_entry_capacity`), and remount after `nvs_clear()`.

Reanalysis 2026-11-21: the store is **not** unusable for the rest of the
boot. The next access calls `flash_ring_store_init()` again, which mounts
the cleared partition and succeeds (shown with a host test); the init and
meta fault bits are cleared again then. The 24 000 contacts G8 delivered on
2026-11-20 came from the synthetic fill, which ran ahead of the storage work
queue (main has priority 0, the queue 10): all 30 000 contacts went into the
RAM ring before the first flush, so every boot ended with 804 in flash +
23 196 in RAM. G7, G8 and G11 would have failed even with the fix.

Fix (2026-11-21, Release 2.0 B1):

1. Bound `pending_blocks × (flush_batch or block_entry_capacity)`.
2. Implausible metadata is rebuilt from the block headers
   (`recover_meta_from_blocks()`), not cleared; clearing only on an
   incompatible format/version/size.
3. `reset_storage()` remounts after `nvs_clear()`.
4. `network_init()` loads the network parameters before the contact store
   and sets the data level even when the store fails.
5. Test only: the synthetic fill waits for every due flush; G8/G10 count
   the flushed contacts from the RTT log; G11 uses 5 boots.

Storage format unchanged (`NETWORK_STORAGE_VERSION` 5): metadata written by
1.0.0 passes the new check, so an update keeps the stored contacts (G10).
Hardware 2026-11-21 (DK A, runs `2026-11-21_183619`, `…_185042` and the
G10 rerun): F1, G7, G8, G10 passed. Three test defects found on the way and
fixed: `west flash` starts the beacon and its fill wrote a first block before
the test's reset (G8 now drains the storage first); real contacts from DK B
(ID 253, next to DK A) counted as corrupted (G7/G8 ignore them); the lab
erased on a G10 update because the release worktree was a different app
path (now compared by app name). A stale build folder of an earlier G10
worktree is rebuilt pristine.

I6 on a tag 2026-11-22 (`3_Results/2026-11-22_I6_tag153_c84fa9d-dirty`):
battery removed with 7 236 contacts in flash; all 7 236 delivered after the
reboot, in order, ahead of the new boot's 30 000. G11 stays marked for
findings 2 and 3 only.

New tests: C1 `full_contact_blocks_survive_reboot`,
`invalid_metadata_is_rebuilt_from_blocks`; C3
`saved_parameters_loaded_when_contact_store_fails` (all three fail on 1.0.0).

### 2 – Data levels 5–7 are never advertised

`network.c` clamps the contact count to `UINT16_MAX` (65535) and
`contact_status_from_count()` takes a `uint16_t`, but the thresholds of
levels 5–7 are 100000 / 150000 / 210000. Fix direction: use `uint32_t`
end to end.

**Fixed 2026-11-24 (B4).** `contact_status_from_count()` takes the
`uint32_t` count of `network_get_contact_count()` (flash + RAM, at most
216 156), the three clamps to `UINT16_MAX` in `network.c` are gone. C3 has a
new case for levels 6 and 7; G11 is no longer marked: on DK A the full
store (above 210 000 contacts) advertises level 7 with the storage-full bit.

### 3 – The storage-full bit is never set

`STORAGE_STATUS_STORAGE_FULL` is only set when a flash append returns
`-ENOSPC`. `flash_ring_store_append()` never does: when full it silently
discards the oldest block. Data loss is invisible in the field. Fix
direction: report "full" when the oldest block is discarded (and clear it on
export), or decide that discarding is not "full" and document it.

**Fixed 2026-11-23 (B2).** `flash_ring_store` owns the bit
(`storage_full_bit` in its config): set when the oldest block is discarded
and at init when the store is at capacity, cleared when an export drains the
store completely. The dead `-ENOSPC` paths in `network.c` and
`ram_log_ring.c`, which also cleared the bit on the first exported batch,
are removed. C3, C4 pass; C1, C4 have new cases.

### 4 – Manual eco mode stops scanning for good

After `P_SET_RAD_ACTIVE = 0`, `radio_apply_mode_locked()` stops scanning and
schedules `eco_scan_handler()`, which returns immediately unless the motion
override is active. No scan bursts run, so no contacts are recorded and no
commands are received; the mode is persisted, so the tag stays deaf after a
reboot. DECISIONS 2026-08-07 says manual eco should behave like automatic
eco. Fix direction: run bursts whenever the effective mode is eco.

Reanalysis 2026-11-22: the same path runs at boot (`radio_start()` applies
the saved mode), so a beacon with eco saved is deaf from every boot; a
reflash without erase keeps the saved mode. Manual eco also differed from
automatic eco in two more points: the status LED kept blinking and the eco
bit (network status bit 7) was not set, because `motion.c` switched both
itself. A burst start failure was printed only (scan error bit cleared on
entering eco), and an LED or firework command during eco restarted the
status blink (both triggers).

Fix (2026-11-22, both triggers now behave the same):

1. `radio_apply_mode_locked()` switches everything eco mode does on a real
   change of the applied mode: eco log, `led_suspend_blinking()` /
   `led_resume_blinking()`, eco bit, scan bursts. `motion.c` only sets its
   override.
2. `eco_scan_handler()` checks the applied mode (`last_applied_mode`), not
   the motion override.
3. A failed burst start or stop sets the scan error bit; the next good burst
   start clears it (same rule as the continuous scan).
4. `led.c` remembers the suspend: no status blink is scheduled while in eco,
   also not by an LED or firework command.

No storage change (`dsa/radio2`): a beacon deaf because of a saved eco mode
bursts again after the update and can be switched back by command.

Hardware 2026-11-22 (DK A): H11 passed (`3_Results/2026-11-22_165851`):
contacts with DK B at uptime 20, 40, 60, 80, 100 s, one per 20 s burst; eco
bit set, scan error bit clear. On the old firmware H11 fails (no eco bit).
Leaving by command checked once with a one-off Control build aimed at DK A
(`3_Results/2026-11-22_B3_leave_eco_by_command_…`): received in the third
burst, eco bit cleared, 1 eco session 0..60 s. H2 (automated) waits for Q7.
Test defect fixed: `c9_manual_eco_mode_can_be_left_by_command` checked for a
scan at 305 s, between two bursts; it now waits for the next burst.

Automatic eco on tag 153 (2026-11-22, `3_Results/2026-11-22_B3_tag153_automatic_eco_…`,
overlay `configs/tag_motion_eco.conf`): eco entered after 30 s still (eco bit
set, scan error clear), contacts with DK B at uptime 34, 54, 74, 94 s (one
per 20 s burst), status LED dark (tester); after the movement the LED blinks
again, eco bit clear, 1 eco session 34..106 s.

Regression run 2026-11-22: E1/E2 9 passed; quick hardware suite
(`3_Results/2026-11-22_182904`) 19 passed, G9 failed once (`finished` packet
missing after 500 contacts) and passed 3 times alone - intermittent, not in
the changed code. Three test defects fixed on the way: `hil_beacon` erases
DK A when it switches from another image (since finding 1 is fixed, F2's
flushed contacts survived into G1/G2); the G tests put DK B on the Control
release image (its real contacts broke the exact counts of G5); F1 accepts
the end of the test summary when RTT drops the last line.

### 5 – Logger drops VOLTAGE packets

`parse_payload()` has no branch for `DSA_NUS_FLAG_VOLTAGE` (0x03); the Base
decodes it. The beacon does not send this flag today.

### 6 – Logger options without effect

`--exclude` and `--omit-network-base/--omit-timestamped-lines` only decide
whether discarded garbage text may be skipped; decoded lines are never
filtered, contrary to the option help.

### 7 – Logger crash on port loss

`main()` only handles `RuntimeError`; an `OSError` from the serial port
(USB unplugged, Base reset) ends the capture with a traceback. Lines
already received are kept.

### 8 – Scan_New_Tags workflow

`read_tags.py` writes no `physical_id` column, which `generate_ids.py`
requires (`KeyError`). `HowTo.md` documents a non-existent `--start-id`
option and sequential IDs.

### 9 – printk in the release build

`prj.conf` sets `CONFIG_PRINTK=n`, but NCS's default
`CONFIG_NCS_BOOT_BANNER=y` selects `PRINTK`. Every `printk()` stays in the
production image (output goes nowhere because the console is off – flash
and CPU cost only). Fix candidate: `CONFIG_NCS_BOOT_BANNER=n`.

**Fixed 2026-11-24 (B12).** `CONFIG_NCS_BOOT_BANNER=n` alone is not enough:
Zephyr's own `CONFIG_BOOT_BANNER` (default `y`) selects `PRINTK` as well.
`prj.conf` now switches both off; `hil.conf` switches them on again for the
test builds (SDK version in the RTT log). The tag release build has
`CONFIG_PRINTK=n` and 173 208 bytes of code (187 668 before). E3 checks
both options in the release files and, with `--run-builds`, builds the tag
release image itself and checks its `.config`. The Base keeps the banner on
its data UART; that belongs to S9.

### 10 – `finished` lost when the beacon disconnects right after it

After the eco log, `nus.c` sends the `finished` control packet with
`nus_send_confirmed()` and, once the stack reports it sent, disconnects at
once (`disconnect_when_sent`). In 2026-11-22 readout loops on DK A with the
computer's adapter (Windows), the computer missed `finished` in 3 of 15, 0
of 20 and 3 of 40 readouts with the B3 firmware and in 1 of 40 with the
firmware before it; all 500 contacts and the 10 self-reports arrived every
time, and the RTT log shows `Sent finished message` before the disconnect.
Two harness changes (reading the queued notifications on every exit path,
waiting 1 s for late ones) did not change the rate, so the notification is
lost below the test code, most likely in the computer's Bluetooth stack when
the link ends just after it. Not yet checked: whether the Base (Zephyr
central) or the logger is affected (a readout without `finished`).

Fix direction: after `finished`, wait for the central to disconnect, with a
timeout (about 1 s), before the beacon disconnects itself. G9 and G12 no
longer require `finished`; G13 (slow, 100 readouts) is marked with this
finding.

The Base (Zephyr central) is not affected: H12 (2026-11-24, DK B as Base
with autostart, DK A with the firmware before the fix, 100 readouts after a
reset each) saw `Transfer complete` in 100 of 100 readouts. The loss is
specific to the Windows central of the test suite.

Fix (2026-11-24, "Fix B17"): after `finished` the beacon waits for the
central to disconnect and disconnects itself only after
`CONFIG_DSA_NUS_FINISH_DISCONNECT_TIMEOUT_MS` (1000 ms); the computer
disconnects 50 ms after `finished`. Correction: the production Base (raw
output) does not parse `finished` and does not disconnect, so with it the
beacon ends the link after the 1 s timeout (each readout 1 s longer); only a
Base with parsed output disconnects 50 ms after `finished`. See finding 12. G9 requires
`finished` again; G14 checks the timeout path.

### 11 – Contact flush slows down to tens of seconds as the flash fills

Found while checking the B2 fix with G11 (2026-11-23, DK A, NCS v3.4.2,
`hil_full.conf`, flash erased, 5 boots, the time of
`network_storage_append_block()` per flush measured with a temporary log):

| Boot | Blocks in flash after the boot | Flush time median / max |
|---|---|---|
| 1 | 53 | 76 / 92 ms |
| 2 | 106 | 76 / 92 ms |
| 3 | 159 | 673 / 697 ms |
| 4 | 212 | 1.9 / 4.4 s |
| 5 | 238 (of 239) | 6.7 / 39.7 s |

The synthetic fill gives up pacing after 2 s per flush, so boot 5 stored
only 26 blocks, the store never reached 239 blocks and nothing was
discarded: G11 cannot show the storage-full bit (radio status 0x20).

Suspected cause: every append writes a block record (4032 B + ATE) and then
the metadata record. With the RRAM write block of 16 B a block record fills
a 4 KiB NVS sector except 16 B, so the metadata goes into the next sector
and the next block into the one after: two sectors per append. With 239
blocks in 241 sectors almost every sector holds a valid block, and NVS
garbage collection copies valid blocks from sector to sector until it finds
a stale one; the closer to full, the more copies per write. The lookup cache
(`CONFIG_NVS_LOOKUP_CACHE`) is off as well.

Effect in the field: from about two thirds full every flush blocks the
storage work queue for seconds, near full for tens of seconds, with RRAM
writes the whole time (energy); contacts arriving while the RAM ring is full
and a flush runs are dropped. Fix direction: no metadata write per append
(the blocks carry their own headers, `recover_uncommitted_blocks()` already
rebuilds the count), or a block size that leaves room for the metadata in
the same sector, and slack sectors for the garbage collection; check
`CONFIG_NVS_LOOKUP_CACHE`. G11 was marked with this finding.

Confirmed on the store alone with F5 (2026-11-24, DK A, F1 target app, one
`flash_ring_store_append()` of 804 contacts per block, nothing else running):

| Blocks | Append max / mean |
|---|---|
| 0–119 | 38 / 34 ms |
| 120–159 | 131 / 127 ms |
| 160–199 | 315 / 218 ms |
| 200–238 | 10.9 s / 1.7 s |
| 239–243 (each discards the oldest) | 10.9 / 10.9 s |

The step at block 120 fits two sectors per append in 241 sectors. Init with
the store at capacity takes 3 ms.

Fix (2026-11-24, "Fix B18"): the metadata is written only by an export (no
write per append or discard, none at boot, none by sync at capacity); init
rebuilds the ring from the blocks written since the last metadata save; an
export deletes a retired block before it writes the metadata. Any small
record outside the block sectors makes NVS copy the unread blocks older than
it once the sector ring comes round (with the store full every block: 9 s for
a metadata save at boot; one save per boot made the G11 fill copy from block
237 on). F5 after the fix (DK A): appends 29–31 ms up to full, 49 ms per
discard (the reclaimed sector is erased), 5 boots × 53 blocks max 54 ms, init
with the store full and the ring gone round since the last metadata save
469 ms, first retired block of the full store 22 ms. Remaining and inherent
to NVS: after an export that leaves blocks unread, the refill copies those
blocks once (3 appends, 11 s for 139 blocks), then fast again; F5 allows
this once.

### 12 – `Transfer complete` missing in field readouts

Found while analysing finding 10 (2026-11-24) in the Postprocessing readout
table (`Postprocessing/Output/pipeline/timer_zero/readout_overview.csv`, field
logs from 2026-08): of 6169 readouts that delivered all contacts of
their `Contact Count`, 1359 (22 %) have no `Transfer complete` line. Samples
end right after the last contact or eco session, and the Base's next beacon
starts in the same second. The Postprocessing pipeline counts a readout as
complete only with that line, so the uptime model loses the real-time bound
of these readouts.

Not finding 10: with the Base as central `finished` arrived in 100 of 100
readouts on the bench (H12). Open candidates: the transfer ends after the
contacts (self-report or eco export failing, a disconnect before
`finished`), the Base output queue dropping lines under load (several
beacons, `output_queue_is_drained`), or the UART/logger path (findings 5, S1).
Next step: a Base readout loop with several beacons and real self-report/eco
data, and the Base log of a field readout without the line.

Analysis 2026-11-24:

- Only `finished` is missing: the line before the end has the same mix as
  in complete readouts (contact 70 % vs 64 %, eco session 16 % vs 14 %,
  self-report 14 % vs 11 %). Readouts without any acknowledged batch
  (`Voltage` before the end) almost never lose it (5 of 444).
- It depends on the next connection: when the Base connects another beacon
  within 1 s after the end, `Transfer complete` is missing in 57 % (1251 of
  2196); otherwise in 2.6 % (102 of 3922). By hour it follows the daytime
  activity (25–39 % from 9 to 15 h, 7 % around midnight). It rises with the
  readout size (1 % without contacts, 17 % below 100, 26–31 % above 5000).
- The production Base (raw output) does not parse `finished` and does not
  disconnect after it; with the field firmware the beacon disconnected right
  after the stack reported `finished` sent (B17).
- Bench (DK B as production Base, DK A only): 0 of 100 lost with 500
  contacts (H12) and 0 of 10 with 30000 contacts, both with the beacon
  disconnecting right after `finished` and with the B17 fix. The Base's RTT
  log shows no ack timeout. The field condition, another beacon with data
  waiting, is not reproduced yet (needs a second beacon).
- Code: the Base drops a notification that arrives for a connection other
  than `tagged_conn` (cleared on disconnect); host and HCI driver keep the
  order data → disconnect, so the loss is not explained by the code read so
  far. The field logs are from 2026-08-12 to 08-29, before the v1.0.0 tag
  (09-17); the Base had acks from 08-12 and the output drain and
  `tagged_conn` from 08-15, with the same rate before and after.

Fix direction independent of the exact race: the Base ends the link itself
after it has queued `finished` (raw output too: detect the control packet in
`data_received()` and start the 50 ms finish disconnect), and the beacon
keeps the link up to 1 s (B17). Then the link never ends before the Base has
`finished`, and readouts through the production Base no longer wait for the
beacon's timeout. Next step: a bench test with two beacons with data, the
Base connecting the second right after the first (field condition), with
the field-like beacon behaviour and with the fix.

Fix (2026-11-24, Base `nus.c`, `message_parser.c`): with the raw output too
the Base ends the link after `finished`. `data_received()` checks each
forwarded notification with `message_parser_is_finished()` (new, shared with
the parsed output) and, once `finished` is queued for output, calls
`parser_finished()`: the existing 50 ms finish disconnect. The link no longer
ends before the Base has `finished`, and with the B17 beacon fix a readout
through the production Base no longer waits for the beacon's 1 s timeout
(button 1, "stop after finished", now works with the raw output as well).
Tests: C7 `finished_is_detected_for_the_raw_output`; H12 checks in addition
that DK A's RTT log never shows its timeout disconnect (100 of 100 readouts
ended by the Base; with the Base before the fix H12 fails: the beacon's
timeout disconnect in 50 of 100, every second readout, not explained).

Bench with the field condition (H13, 2026-11-24): DK B as production Base
for any beacon (level 1), DK A with 500 contacts after each reset and tag
153 (read out whenever it had recorded DK A), 30 readouts with contacts
directly followed by the other beacon per run (next `Status` within 2 s;
the field's "within 1 s" is between whole-second logger stamps):

| Base | DK A | Readouts | Directly followed (DK A / tag) | Without `Transfer complete` |
|---|---|---|---|---|
| before the fix (9b4bdf8) | before B17 (b9caa9c), disconnects at once | 277 | 15 / 15 | 0 |
| with the fix | before B17 | 264 | 15 / 15 | 0 |
| with the fix | with B17 (and B12, B4) | 199 | 15 / 16 | 0 |

The field loss is therefore not reproduced on the bench even with the
field firmware and the field condition (the bench Base connects the next
beacon after 1.2 s at the earliest, readouts of 500 contacts). Remaining
differences to the field: many beacons in range (Base log and scan load,
S19), larger readouts, the PC and logger of the field setup (findings 5,
B8, S4). The fix stays (it removes the beacon's timeout from every readout
and the order data → disconnect no longer depends on the beacon); whether
it removes the field loss is shown by the next field logs.

### 13 – One contact missing once in G8

In the regression run after the B17 fix (2026-11-24, DK A, DK B as Control,
tag 153 in range) G8 delivered 36431 of 36432 contacts after the reset. It
passed in 10 further runs without a tag in range and failed in 1 of 5 runs
with DK B as a partner beacon next to DK A (temporary variant, not kept),
with the new diagnosis: timer 6432 came only once, a second readout did not
deliver it, no RTT event, and among the records left out as nearby was a
tag contact with timer 0.

Cause, in the test: G8 expected timers 1..6432 twice, because boot 1
flushed 6432 entries before the reset. But a real contact recorded at boot,
before the synthetic fill, is the oldest RAM entry and goes into the first
flushed block, so boot 1 flushed timers 1..6431 and that contact. The beacon
kept every entry; nothing was lost.

Fix (test only): G8 now expects timers 1..k twice with `flushed` minus the
real contacts left out ≤ k ≤ `flushed`, every timer of the boot once, no
timer more than twice (unless it can be a real contact looking synthetic)
and no corrupted record. On failure it reads out a second time and reports
the missing timers, whether they arrive then, and the RTT lines about
unacknowledged batches, full RAM and failed flushes (RTT read in the
background during the readout).

### 14 – Logger stall loses Base output

H14 (2026-11-25, DK B as Base, DK A with 5 000 contacts, 25 808 bytes): the
reader stops reading for a pause when the first contact line arrives, as a
stalled logger loop would.

| Pause | Missing with pyserial's default buffer | Missing with 1 MB |
|---|---|---|
| 0 s | 0 | 0 |
| 0.5 s | 0 | 0 |
| 1 s | 816 | 0 |
| 2 s | 2 400 / 2 448 (two runs) | 0 |
| 5 s | 4 088 / 4 136 | 0 |

The buffers between the Base UART and pyserial together hold about 7 KB,
about 0.65 s of Base output at 115 200 baud. What arrives after that is
dropped while the Base keeps acknowledging, so the contacts are lost on the
beacon too. The parser rejected the cut frames: no fake records in these
runs. The Windows / J-Link VCOM driver honours `set_buffer_size`; with 1 MB
nothing is lost up to 5 s (a whole readout).

Fix: `UartInput.open()` requests `UART_RX_BUFFER_SIZE` (1 MB) with
`set_buffer_size` where pyserial offers it (Windows). Tests: B6
`uart_requests_large_receive_buffer`, H14 (the logger's own `UartInput`).
The rest of S4 (reader thread) is in `Release 2.0.md`.

### 15 – Watchdog resets after short boots

G25 (2026-12-03, the station form of H12: 100 × reset of DK A by the J-Link,
then a station readout, about 12 s per round) found DK A booting after a
watchdog reset 9 and 13 times in two runs, about every 70 s. No RTT log
showed `Watchdog not fed`: the beacon never saw a hang.

Cause: the watchdog keeps counting through a software or debugger reset
(only power-on and its own reset stop it), and `beacon_watchdog_init()`
fed it first in the round after `CONFIG_DSA_WATCHDOG_FEED_INTERVAL_MS`
(15 s). A boot reset again before that never fed the count left running
by an earlier boot, so it expired 60 s after the last real feed. In the
field this needs a software reset (a fault) near the end of a feed
interval; the beacon is then reset a second time and the header reports
`watchdog` instead of the first cause.

Fix: `beacon_watchdog_init()` feeds once right after `wdt_setup()`. Tests:
C13 `init_feeds_once_at_start`; G25 now fails on any boot with reset
cause watchdog; F4 (a real hang still resets).

### 16 – Station readout limit and aborted connections

In the same G25 run, 9 of 100 station runs (`run_station(readouts=1)`)
returned without a result. Each followed a connection Windows aborted
(`OSError 22`). The failed readout holds its link for `RETRY_DELAY_S`, and
the loop condition `finished() + len(active) < readouts` counted it as the
outstanding readout, so the loop ended and the run returned. Continuous
operation (no limit) was not affected; G16, G23 and G25 were.

Fix: the loop runs while `finished() < readouts` and waits while the
running readouts would reach the limit; a failed connection lets it scan
again. Test: B7 `readout_limit_survives_a_failed_connect` (fails without
the fix); G25 2026-12-03: 0 of 100 without a result.

