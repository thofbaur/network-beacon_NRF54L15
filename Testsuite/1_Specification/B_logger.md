# Class B – Python unit tests (logger, Scan_New_Tags)

No hardware, fully automated, run on every commit
(`pytest 2_Implementation/tests/logger 2_Implementation/tests/scan_tags`). Requirements: Python ≥ 3.10, pytest,
pyserial (B5 imports it; the port itself is faked).

**Input signal format.** The logger's input is the Base's raw UART byte
stream (`CONFIG_DSA_OUTPUT_FORMAT_RAW`), one frame per NUS notification:

```
"ID" | beacon id (1 byte) | flag (1 byte) | payload | "\r\n"
```

| Flag | Payload (big-endian) |
|---|---|
| `0x01` TIME | uptime (4) |
| `0x02` DATA | count (1), count × [id2 (1), timer (3), RSSI magnitude (1)] |
| `0x03` VOLTAGE | mV (2) |
| `0x04` CONTROL | `"finished"` (8) |
| `0x05` TIME_CONTACTS_VOLTAGE | uptime (4), contact count (3), mV (2) |
| `0x06` SELF_REPORT | count (1), count × timer (3) |
| `0x07` ECO_LOG | count (1), count × [enter (3), leave (3)] |
| `0x08` CONNECT_STATUS | status byte (1) |

Frames are built with `2_Implementation/lib/frames.py`. B1 feeds payloads directly to
`parse_payload(flag, payload, raw)`; B2–B6 feed complete frames to
`MessageParser.feed()`.

---

### B1 – Payload decoders with edge values

| | |
|---|---|
| What is tested | `dsa_logger.parse_payload`/`validate_payload` for every flag; the 16-, 24- and 32-bit fields at 0, 1, max−1 and max. |
| Implementation | `2_Implementation/tests/logger/test_b1_payload_decode.py` |
| Automated | ✅ every commit |

| Case | Input | Expected result |
|---|---|---|
| `test_b1_uint16/24/32_decode[<value>]` | Big-endian bytes of 0, 1, max−1, max (e.g. `FF FF FE` for 24 bit) | The value exactly. |
| `test_b1_time[<uptime>]` | Flag `0x01`, uptime ∈ {0, 1, 0xFFFFFFFE, 0xFFFFFFFF} | `Current Time: <uptime>`. |
| `test_b1_time_contacts_voltage[...]` (64 combinations) | Flag `0x05`, uptime × count ∈ {0, 1, 0xFFFFFE, 0xFFFFFF} × mV ∈ {0, 1, 0xFFFE, 0xFFFF} | `Current Timer: …`, `Contact Count: …`, `Voltage: …`. |
| `test_b1_data_contact[...]` | Flag `0x02`, one contact id2 42, timer ∈ 24-bit edges, RSSI magnitude ∈ {0, 1, 127, 128, 255} | `ID2: 42, Timer: <t>, RSSI: -<r>`. |
| `test_b1_data_multiple_contacts_in_order` | 48 contacts (id2 = i, timer = 1000·i, RSSI 40+i) | 48 lines in order. |
| `test_b1_data_empty_batch` | `02 00` | No line. |
| `test_b1_self_report[<t>]` | Flag `0x06`, one timer at 24-bit edges | `Self-report time: <t>`. |
| `test_b1_self_report_v2_report_and_cancel[<t>]` | Flag `0x0B` (Q13), a report and a cancel at 24-bit edges | `Self-report time: <t>`, `Self-report cancelled: <t>`. |
| `test_b1_self_report_v2_mixed_in_order` | Reports 10, 500, cancel 500, report 900 | Four lines in that order. |
| `test_b1_self_report_v2_unknown_kind_is_kept` | Kind 0x07 | `Self-report record kind 0x07: 42` (logged, not lost). |
| `test_b1_self_report_v2_length_is_validated[...]` | Count 0, 1 × 4 B, 1 × 3 B, 2 with one entry, empty | Valid only when the length is count × 4 + 1. |
| `test_b1_eco_session[...]` | Flag `0x07`, (enter, leave) ∈ {(0,0), (1,2), (0xFFFFFE,0xFFFFFF), (0xFFFFFF,0)} | `Eco Session Enter: <a>, Leave: <b>`. |
| `test_b1_header_v2_adds_the_new_fields` | `0A` header v2: boot 0xFFFF, cause 3, discarded 0xFFFFFF, version 2.10.255, address C4:12:34:56:78:9A, parameter set 200; one byte short; cause 99 | `Boot Count: 65535`, `Reset Cause: 3 (watchdog)`, `Contacts Discarded: 16777215`, `Firmware: 2.10.255`, `Address: C4:12:34:56:78:9A`, `Parameter Set: 200` (timer, contacts and voltage come from the 0x05 before it); nothing for the short one; `unknown` for 99. |
| `test_b1_connect_status[<s>]` | `08 <s>`, s ∈ {0, 1, 0x7F, 0xFF} | `Status: <s>`. |
| `test_b1_finished_control` | `04 "finished"` | `Transfer complete. Disconnecting`. |
| `test_b1_other_control_payload_is_ignored` | `04 "unknown!"` | No line. |
| `test_b1_wrong_length_is_rejected[...]` | TIME with 3 bytes; TCV with 8; DATA count 2 with 1 record; SELF_REPORT count 1 with 2 bytes; ECO count 1 with 5 bytes; CONNECT_STATUS empty; DATA without count | No line. |
| `test_b1_voltage_package_is_decoded` | `03 0B 86` (2950 mV) | `Voltage: 2950`. **Fails today.** |

---

### B2 – All 256 beacon IDs, regression 2e1f52d

| | |
|---|---|
| What is tested | Every ID byte 0–255 is written as its decimal value for ID1 (frame header) and ID2 (contact record); no two IDs produce the same text. |
| Implementation | `2_Implementation/tests/logger/test_b2_ids_full_range.py` |
| Automated | ✅ every commit |

| Case | Input | Expected result |
|---|---|---|
| `test_b2_id1_rendered_as_decimal[0..255]` | Frame `"ID" <id> 08 07 "\r\n"` | `beacon_id == str(id)`. |
| `test_b2_id2_rendered_as_decimal[0..255]` | Frame from beacon 1 with one contact (id2 = value, timer 5, RSSI 50) | `ID2: <value>, Timer: 5, RSSI: -50`. |
| `test_b2_ids_never_collide` | `format_beacon_id(b)` for b = 0…255 | 256 distinct strings. |
| `test_b2_all_ids_in_one_stream` | 256 concatenated status frames, IDs 0…255 (includes `'I'` = 73, `'D'` = 68) | IDs 0…255 in order. |
| `test_regression_2e1f52d_ascii_digit_ids` | Status frames with IDs 48…57 (`'0'`…`'9'`) | `48`…`57`, never `0`…`9`. |

---

### B3 – Stream parser resynchronisation

| | |
|---|---|
| What is tested | `MessageParser.feed` on a complete transfer under arbitrary splitting and corruption. |
| Reference input | One transfer from beacon 7: `08 00` · `05` (123456, 3, 2950) · `02` 3 contacts (1,100,50), (2,101,60), (0x49 `'I'`, 0x444944 `"DID"`, 0x49) · `06` timers 5000, 6000 · `07` (10, 20) · `04 "finished"` |
| Implementation | `2_Implementation/tests/logger/test_b3_stream_parser.py` |
| Automated | ✅ every commit |

| Case | Input | Expected result |
|---|---|---|
| `test_b3_whole_stream` | Reference transfer in one chunk | 11 lines, first `Status: 0`, contact `ID2: 73, Timer: 4475204, RSSI: -73`, last `Transfer complete`. |
| `test_b3_every_split_point` | Reference transfer split into two chunks at every byte offset | Identical to the whole stream each time. |
| `test_b3_byte_by_byte` | Reference transfer, one byte per `feed()` | Identical. |
| `test_b3_garbage_between_frames` | `00 FF "boot banner\r\n"` + transfer + `"network_base: reconnect\r\n"` + transfer | Both transfers complete. |
| `test_b3_text_containing_id_does_not_lose_following_frames` | `"VALID config\r\nIDLE\r\n"` + transfer | Transfer complete. |
| `test_b3_bad_terminator_drops_only_that_frame` | Status frame ending `"XX"` + valid status frame (ID 3, status 1) | Only `Status: 1` from ID 3. |
| `test_b3_unknown_flag_is_skipped` | `"ID" 05 42 01 02 "\r\n"` + valid frame | Only the valid frame. |
| `test_b3_implausible_count_resyncs_immediately` | `"ID" 05 02 3C` + 10 zero bytes (count 60) + valid frame | Only the valid frame. |
| `test_b3_maximum_data_frame` | DATA frame with 48 contacts (242-byte notification) | 48 lines. |
| `test_b3_flush_discards_partial_frame` | First 4 bytes of a frame, `flush()`, the remaining bytes | No output. |
| `test_b3_exclude_option_omits_matching_lines` | `MessageParser(exclude_substrings=["Voltage"])`, TCV frame (1, 2, 3000) | No line containing `Voltage`. **Fails today.** |

---

### B4 – Log line format

| | |
|---|---|
| What is tested | `LogOutput` writes log format v2 (S5) `<YYYY-mm-ddTHH:MM:SS.mmm+hh:mm>,ID: <id>,<decoded line>` (local time, milliseconds, UTC offset) with LF endings to `dsa_YYYYMMDD_HHMM.log`; the stamp is the message's arrival time when it has one. |
| Reference input | Frames from beacon 48: TCV (10, 1, 3000), DATA (5, 9, 70), `finished` → 5 decoded lines |
| Implementation | `2_Implementation/tests/logger/test_b4_log_output.py` |
| Automated | ✅ every commit |

| Case | Input | Expected result |
|---|---|---|
| `test_b4_file_name_pattern` | `LogOutput(tmp_path)` | `dsa_<8 digits>_<4 digits>.log` in `tmp_path`. |
| `test_b4_line_format` | Reference frames | 5 lines matching the format, ID `48`, LF only. |
| `test_b4_appends_to_existing_file` | Reference frames written twice to the same file | 10 lines. |
| `test_b4_missing_output_folder_is_created` | Output folder `new/day` that does not exist yet | Folder created, 5 lines written (no `FileNotFoundError` at start). |
| `test_b4_lines_are_flushed_per_message` | Reference frames, file not closed | 5 lines readable on disk. |
| `test_b4_write_without_open_raises` | `write_message()` before `open()` | `RuntimeError`. |
| `test_b4_timestamp_is_wall_clock` | Clock fixed at 2026-08-15 22:00:01.250, messages without arrival time | File `dsa_20260815_2200.log`, lines start `2026-08-15T22:00:01.250<local offset>,ID: 48,`. |
| `test_b4_timestamp_round_trips_through_the_summer_time_end` | `format_timestamp()` at 5 instants from 30 min before to 1 h after 2026-10-25 01:00 UTC (end of summer time in Europe) | The local-time stamp with offset; parsed back the same instant within 1 ms; 30 min before and after give different stamps. |
| `test_b4_arrival_time_is_written_not_the_write_time` | Status frame fed with arrival time 14:03:25.123, written with the clock 5 s later | `received_at` set; the line carries 14:03:25.123. |
| `test_b4_daily_switch_at_local_midnight` | `daily`, clock 23:59:30 → 23:59:59 → 00:00:20, hooks writing lines | Q3: `dsa_20261215_2359.log`, then `dsa_20261216_0000.log`; hooks `opened(None)`, `closing(next)`, `opened(previous)`; every message once, in the file of its write; the line after midnight keeps its arrival time 23:59:59.900. |
| `test_b4_daily_sync_covers_the_new_file` | Switch inside a write, then the caller's sync | The old file synced at the switch, the caller's sync on the new file. |
| `test_b4_without_daily_no_switch` | No `daily`, write after midnight | One file (UART logger unchanged); `LOG_FORMAT_VERSION` 2. |

---

### B5 – read_tags.py

| | |
|---|---|
| What is tested | Parsing of the Scan_New_Tags firmware output, de-duplication and the CSV, with a fake serial port. |
| Input signal | UART lines `Device,<name>,<AA:BB:CC:DD:EE:FF>[ (random)]\r\n`, delivered by a fake `serial.Serial`; the fake raises `KeyboardInterrupt` when exhausted |
| Implementation | `2_Implementation/tests/scan_tags/test_b5_read_tags.py` |
| Automated | ✅ every commit |

| Case | Input | Expected result |
|---|---|---|
| `test_b5_line_regex` | `Device,Nordic_LBS,D7:D0:FF:94:FF:04 (random)`; `Device,Nordic_LBS,D7:D0:FF` | Name and address extracted; incomplete address rejected. |
| `test_b5_new_devices_written_once` | Same address twice, a second address, an empty line | Header + 2 rows, bytes in `addr1..addr6`. |
| `test_b5_other_lines_ignored` | `00 "garbage"`, `Device,broken`, one valid line | 1 row; `Unrecognized line: Device,broken` printed. |

---

### B6 – Logger robustness during a capture

| | |
|---|---|
| What is tested | `run_logger`/`main` with a scripted input source. |
| Input signal | `ScriptedInput`: returns the listed byte chunks from `read()`, then raises the given exception (default `KeyboardInterrupt` = user stops the capture) |
| Implementation | `2_Implementation/tests/logger/test_b6_logger_robustness.py` |
| Automated | ✅ every commit |

| Case | Input | Expected result |
|---|---|---|
| `test_b6_base_reboot_mid_frame_resyncs` | First 7 bytes of a DATA frame, `00 00 "*** Booting nRF Connect SDK ***\r\n"`, the full frame twice | 2 log lines; input closed. |
| `test_b6_idle_reads_do_not_end_capture` | `b""`, `b""`, frame, `b""`, frame | 2 log lines. |
| `test_b6_capture_across_midnight_keeps_correct_dates` | Clock 2026-08-15 23:59:59 then 2026-08-16 00:00:01, one reading per read; two frames | Lines dated 15th and 16th. |
| `test_b6_stamp_is_the_arrival_of_the_last_byte` | A frame split over two reads (clock +0, +0.123 s), a second frame (+0.456 s) | Stamps 14:03:25.123 and .456: the read that completed each frame (S5). |
| `test_b6_lost_port_keeps_already_written_lines` | Two frames, then `OSError` | 2 lines on disk, `OSError` raised, input closed. |
| `test_b6_lost_port_is_reported_as_error` | `main([])` with one frame then `OSError` | Return code 1. **Fails today:** unhandled `OSError`. |
| `test_b6_disk_write_failure_is_not_silent` | One frame; `write_message` raises `OSError(28, "No space left on device")` | `OSError` raised, input closed. |
| `test_b6_uart_requests_large_receive_buffer[windows\|posix]` | `UartInput("COM6", 115200).open()` with a fake pyserial, with and without `set_buffer_size` (Windows / POSIX) | Port opened with 115200 baud, timeout 0.1 s; on Windows a receive buffer of 1 MB requested (S4, H14), on POSIX nothing requested. |

---

### B7 – Laptop station (Base and logger on the laptop, Q10)

| | |
|---|---|
| What is tested | `Network_Logger+BT_PC/dsa_station.py`: advertisement filter, one readout over a link, the station loop, parallel readouts (S23); `Last_Beacon_State.log`, the GUI's `StationController` and its HTTP API (`station_gui.py`, Q15). |
| Input signal | `FakeLink`: plays the beacon's side of a readout (on `"st"` it sends TIME_CONTACTS_VOLTAGE, then each batch after the ack of the previous one, then `finished`; optionally drops the link, fails the ack write or stays silent). `FakeScanner`: replays advertisements to the scan callback. Parallel readouts: `SlowLink` (a `FakeLink` that answers each ack after a delay, so links overlap, and records which links are open and whether the beacon's last write was synced when its ack was written), `ManyScanner` (every scan sees all given beacons at level 5), 20 batches of 48 contacts per beacon. Advertisements as bleak delivers them (manufacturer data: first two bytes as company ID). |
| Implementation | `2_Implementation/tests/logger/test_b7_station.py`, `test_b7_command.py` (Control part, Q10 content, Q17 transport: a fake beacon answers `pn` / `ps` like `param_set.c` and records what each connection carried, a fake fleet of recorded beacons, a fake clock for the retries), `test_b7_station_gui.py` (Q15: a scanner that stays open and delivers advertisements on demand, links answering each ack after a delay, a fake clock for the state file) |
| Automated | ✅ every commit (no Bluetooth adapter needed) |

| Case | Input | Expected result |
|---|---|---|
| `test_b7_parse_advert_reads_id_and_status` | `DSA`, manufacturer data `30 20 15` | ID 48, radio 0x20, network 0x15, level 5; no parameter-set version (firmware 1.x). |
| `test_b7_parse_advert_reads_the_parameter_set_version` | `DSA`, manufacturer data `30 20 15 07` | ID 48, level 5, version 7. |
| `test_b7_parse_advert_rejects_others[...]` | Name `DSZ` or none; manufacturer data missing or 2 bytes | Not a beacon. |
| `test_b7_dsl_is_accepted` | `DSL` | Accepted (as the Base's name list). |
| `test_b7_should_read[...]` | Network status 0x03/0x02/0x87/0x70 against level 3 or 1; target ID 48 or 49 | Read only at level ≥ threshold (low nibble only) and matching target. |
| `test_b7_should_read_pending_self_report[...]` | Radio status 0x80/0xA4/0x7F, network status 0x00/0x31, level 3 or 7, target none/48/49 | Read regardless of the level while bit 7 is set (S12); bits 0–6 do not count; the target still applies. |
| `test_b7_parse_advert_pending_self_report` | Advertisement with radio status 0x80, and 0x7F | `self_report_pending` true, false. |
| `test_b7_full_readout_log_lines` | TCV, DATA (3), SELF_REPORT (2), ECO_LOG (1), `finished` | `Status: 32`, TCV lines, 3 contacts, 2 self-reports, 1 eco session, `Transfer complete. Disconnecting. Received contacts: 3, self-reports: 2, self-report cancels: 0, eco sessions: 1` (Q1, Q13), all with the advertised ID; the station disconnects. |
| `test_b7_transfer_complete_counts_only_this_readout` | Two readouts (5 and 2 contacts) into one log | Q1: each `Transfer complete` line carries the counts of its own readout (5, then 2), not a running total. |
| `test_b7_transfer_complete_prefix_is_the_decoders_line` | `transfer_complete_line` | Q1: starts with the decoder's `Transfer complete. Disconnecting` and `. `, so readers of the old line find the new one. |
| `test_b7_acks_match_batches` | as above | Acks `AC 02 03`, `AC 06 02`, `AC 07 01`. |
| `test_b7_self_report_v2_counts_reports_and_cancels` | TCV, `0x0B` with report 7, cancel 7, report 9, `finished` | The three lines; `Transfer complete … self-reports: 2, self-report cancels: 1, eco sessions: 0`; ack `AC 0B 03` (Q13). |
| `test_b7_batch_is_on_disk_before_its_ack` | as above | For every ack: the batch's lines were written and synced before it. |
| `test_b7_status_line_comes_before_start` | as above | `Status` logged before `"st"` is written. |
| `test_b7_empty_data_batch_is_acked_without_lines` | `02 00`, `finished` | Acked, no contact line. |
| `test_b7_invalid_notification_is_neither_logged_nor_acked[...]` | DATA count 2 with one record; DATA without count; flag 0x42 | Rejected, no line, no ack (the beacon keeps the batch); idle timeout. |
| `test_b7_link_lost_mid_transfer` | The beacon drops the link after the DATA batch | 3 contacts logged; no self-reports; not finished. |
| `test_b7_ack_failure_is_counted_as_unacked` | Ack write fails | Lines on disk, counted as unacked (sent again next time). |
| `test_b7_idle_timeout_ends_the_link` | No notification after `"st"` | Idle timeout, the station disconnects. |
| `test_b7_readout_with_header_v2` | 0x05, header v2 (boot 7, watchdog, 12 discarded, 2.0.1, address, parameter set 4), 2 contacts, finished | Lines: status, timer, contacts, voltage, then the six header v2 lines once; result fields set; summary names firmware, parameter set, boot, reset and the discarded contacts. |
| `test_b7_summary_line` | as the full readout | `ID 48: 3 contacts, of 3 reported, 2 self-reports, 0 cancelled, 1 eco sessions, …, finished`. |
| `test_b7_scan_returns_first_matching_beacon` | Level 1, a `DSZ` with level 9, level 4 (threshold 3) | The level-4 beacon. |
| `test_b7_scan_times_out` | Only a level-1 beacon | None after the timeout. |
| `test_b7_station_reads_beacons_in_turn_and_retries_failed_connects` | Three scans (ID 1, 1, 2); the first connect fails with the Windows abort error | Readouts of ID 1 and 2, both finished; the failure reported; a fresh scan for each readout. |
| `test_b7_parallel_readouts_overlap_and_lose_nothing` | Beacons 1, 2, 3, `parallel=3` | Three links open at once; per ID every contact in the log, once, in order. |
| `test_b7_parallel_every_ack_follows_the_sync_of_its_own_batch` | as above | 60 acks, each after the sync of that beacon's batch. |
| `test_b7_parallel_never_reads_a_beacon_twice_at_once` | Beacon 1 only, seen in every scan; `parallel=4`, 3 readouts | Never on two links; read again only after the previous readout ended (also when that readout ends during a scan). |
| `test_b7_parallel_limit_is_kept` | 5 beacons, `parallel=2` | At most 2 links open. |
| `test_b7_parallel_does_not_start_more_than_the_readouts_asked_for` | 4 beacons, `parallel=4`, 2 readouts | 2 links started. |
| `test_b7_parallel_stop_keeps_unacked_batches_on_the_beacons` | 3 beacons with 200 batches, the station cancelled after 0.3 s (Ctrl+C) | All links closed; no ack before its sync; no `Transfer complete`. |
| `test_b7_parallel_shared_log_file_has_every_line` | 3 beacons at once into the real `LogOutput` | Every line in the B4 format; per ID 480 contacts, `Status` first, `Transfer complete` with `Received contacts: 480` last. |
| `test_b7_parallel_must_be_positive` | `parallel=0` | `ValueError`. |
| `test_b7_state_decodes_battery_and_status` | Network status 0x05–0x35, 0x85; radio status 0x00, 0x24, 0x7F, 0x80, 0xFF | Battery ok / low / very low / critical (eco bit ignored); status names of bits 0–7 (bit 7 `self-report pending`, S12), `-` for none. |
| `test_b7_state_readout_is_written_at_once_with_all_columns` | One finished readout (uptime, voltage, 2 self-reports, 1 eco session) | `Last_Beacon_State.log` written at once: two comment lines, the 22-column header (with `self_report_cancels` (Q13), `param_version`, `deactivated` and the header v2 columns `firmware`, `boot_count`, `reset_cause`, `discarded`, `address`), the row with every value (version 4); no temporary file left. |
| `test_b7_state_keeps_the_header_v2_fields` | A readout with header v2 values, then one without | `param_version` from the header (Q8); `firmware`, `boot_count`, `reset_cause`, `discarded`, `address` of the first kept. |
| `test_b7_state_advertisements_alone_are_written_at_most_every_5_min` | Advertisements at 0, 299, 300, 310 s | File written at 300 s, not before; `flush()` writes what is pending. |
| `test_b7_state_connection_failure_keeps_the_last_readout` | Readout, then a failed connection | Result `connection failed`, last readout unchanged; never read: empty (sorts first). |
| `test_b7_state_is_read_at_start` | File with a comment, an older column order, a broken line, a non-numeric ID | One beacon loaded by header names, 2 lines skipped; written and read again unchanged. |
| `test_b7_state_file_without_the_deactivated_column_loads_as_all_active` | File of the station before the `deactivated` column | Loaded with every beacon active and the other values; written back with the column. |
| `test_b7_state_deactivated_mark` | Mark an unknown ID; mark beacon 5 twice; advertisement, readout and failed connection after it; reload; clear; reload | `KeyError`; first call changes and writes at once, second does not; the mark (time of the first call) kept by records and across a restart; cleared and written. |
| `test_b7_state_write_failure_does_not_stop_the_readout` | Folder path is a file | Error reported, no exception, the row kept in memory. |
| `test_b7_station_cli_loop_writes_the_state_file` | `run_station` with a state store, a level-5 and a level-1 beacon | The readout in the file (finished, voltage, battery); the unread beacon after `flush()`. |
| `test_b7_controller_reads_a_deactivated_beacon` | Beacon 1 deactivated through the controller, then started and heard; bad bodies (ID as text, flag as number, missing or extra key) | Event `ID 1: deactivated …`; bad bodies `ValueError`; beacon 1 read out (`finished`), the mark stays. |
| `test_b7_controller_settings_are_checked` | Settings with bad level, parallel, mode, name, ID, key, type | `ValueError`; IDs sorted and unique. |
| `test_b7_controller_reads_nothing_until_started` | A beacon in range, station stopped | No readout, shown as `to read`; read after Start. |
| `test_b7_controller_collects_before_the_first_pick` | Mode oldest; a read beacon, 20 ms later one never read | The never-read beacon is read first (collection window after Start). |
| `test_b7_controller_oldest_first_order` | 4 beacons, read out 2026-11-26, -20, -25 and never; one link | Order: never, -20, -25, -26. |
| `test_b7_controller_default_order_is_level_then_rssi` | Levels 3, 5, 5 with RSSI −50, −80, −60 | Order: level 5 / −60, level 5 / −80, level 3. |
| `test_b7_controller_shows_why_a_beacon_is_not_read` | Only DSA, level 3; a DSL, a level-2 beacon, then an ID list | `type DSL not selected`, `level 2 below 3`, `to read`, `not in the ID list`. |
| `test_b7_controller_only_listed_ids_and_an_empty_list_reads_nothing` | Mode IDs with an empty list, then IDs 2, 3 | Nothing read; then 2 and 3, never 1. |
| `test_b7_controller_reads_again_only_after_a_new_advertisement` | One beacon, one advertisement | One readout, then `read out, waiting for its next advertisement`; read again after the next advertisement. |
| `test_b7_controller_keeps_the_parallel_limit_and_applies_changes_to_the_next_pick` | 6 beacons, parallel 2, then 3 | At most 2 links, then 3. |
| `test_b7_controller_stop_after_current_finishes_the_running_readouts` | 4 beacons, parallel 2, stop after current | The 2 running readouts finish, none starts; mode `stopping`, then `stopped`. |
| `test_b7_controller_stop_now_ends_the_links_without_losing_acked_batches` | 3 long readouts, stop now | All links closed, no ack before its sync, result `stopped` in the state file, no `Transfer complete`. |
| `test_b7_controller_retries_a_failed_connection_later` | The first connect fails | Failure noted, the beacon read after the retry delay. |
| `test_b7_controller_snapshot_shows_progress_and_load` | A long readout running | Snapshot (JSON) with contacts, reported, rate; load with 2 in range, 1 link busy. |
| `test_b7_http_api` | Real server on a free port: GET `/`, `/api/status`, `/api/beacons`; POST settings (good, bad), start, stop now; `/api/beacons/deactivate` (deactivate, activate, flag not a bool, unknown ID); unknown path | Page, status, beacon table; settings applied or 400; start and stop work; mark set and cleared in the answer and the store, 400, 404; 404. |
| `test_b7_http_refuses_foreign_requests[...]` | POST without `X-DSA-Station` (start, deactivate); foreign `Host` (POST and GET); PUT | 403, 403, 403, 403, 405; the station stays stopped. |
| `test_b7_http_listens_on_localhost_only` | Server started | Bound to 127.0.0.1 only. |
| `test_b7_page_uses_only_the_api_routes` | `station_gui.html` | Uses the six routes and the header; loads nothing from outside. |
| `test_b7_command_normalize_drops_defaults_and_checks_values` | Values equal to the default; 90 ms advertising interval; out of range, unknown, text, scan window above the interval, zero timeout | Defaults dropped; the interval kept (its default is 90-120 ms); `ValueError` for the rest. |
| `test_b7_command_encode_matches_the_beacon_vector` | Challenge 10..17, DSA v5, RSSI 70; version 0; a 7-byte challenge | The bytes of C12 / D4; `ValueError`. |
| `test_b7_command_first_send_gives_version_1_per_changed_type` | DSA with RSSI 70, DSL all defaults | DSA version 1, DSL none; sending. |
| `test_b7_command_unchanged_set_keeps_its_version` | Send, stop, send the same set (defaults included), send a changed one | Not sending after Stop; version 1 kept, one log line; then version 2. |
| `test_b7_command_version_counts_past_versions_advertised_by_beacons` | A DSA beacon advertises 7, a DSL beacon 40 | Next DSA version 8. |
| `test_b7_command_every_parameter_fits_into_one_set` | All 15 parameters different from the defaults; 33 parameters to `check_size()` | Version 1, 4 + 45 + 16 bytes; limit 32. |
| `test_b7_command_parameter_without_effect_on_the_type_is_refused` | Motion detection on for DSL; at its default | Refused; accepted. |
| `test_b7_command_version_255_is_the_last` | A beacon advertises 255 | Refused. |
| `test_b7_command_without_key_sends_nothing` | No fleet key | Refused; key state in the snapshot; no beacon wanted. |
| `test_b7_command_connection_applies_the_set` | `send_set()` to a fake beacon, v3, RSSI 70 | `applied`, running 3; the beacon applied 64 00 46; the connection carried `pn`, `ps` only; disconnected. |
| `test_b7_command_connection_answers` | Beacon on v3 (same), on v9, another key, type L, busy; texts | `already running`, `lower version`, `MAC`, `other type`, `busy` (answer to `pn`); value error text names the parameter; `storage` counts as confirmed. |
| `test_b7_command_connection_without_answer_raises` | Silent beacon; link dropped | `TimeoutError`; `ConnectionError`. |
| `test_b7_command_connection_ignores_other_notifications` | `finished` and an unknown 09 answer before each answer | `applied`. |
| `test_b7_command_want_follows_the_rollout` | Not sending; running the set; deactivated; DST; open connection; no answer; busy; MAC; a new version; Stop | No set / the set as listed; a failed connection tried again after `QUICK_RETRY_S` (2 s) twice, then after `RETRY_S` (30 s, also `busy`); not after a rejection until the next version. |
| `test_b7_command_confirmed_beacon_counts_before_its_next_advertisement` | Beacon 1 `applied`, beacon 2 `value`, beacon 3 deactivated | Behind [2]; counts 2 / 1 / rejected [2]; state text of beacon 2. |
| `test_b7_command_log_keeps_history_results_and_active_sets_but_not_sending` | Two sends, a result, a failure (with `;` in the text), a stop; a new controller on the same folder | `set`/`send`/`result`/`stop` lines; active versions and history loaded, no line skipped; not sending after the restart. |
| `test_b7_command_rollout_without_readout` | Beacons 5, 6 (DSA, v0) and 7 (DSL) in range; Send DSA; readout not started | One command connection each for 5 and 6 (`pn`, `ps`), none for 7, no readout; `result … applied` in `Commands.log`; activity line. |
| `test_b7_command_and_readout_use_separate_connections` | Beacons 5, 6 at level 5; Send and Start; one link | Every connection either `pn`, `ps` or `st`; the command connection first; never more than one link. |
| `test_b7_command_failed_connection_is_tried_again` | The first connect fails | `result … -;no answer (OSError…)`, then `applied`. |
| `test_b7_command_rejected_set_is_not_sent_again` | A beacon with another key | One connection, rejected [5]. |
| `test_b7_command_deactivated_beacon_gets_no_set` | Beacon 6 deactivated | No connection to 6. |
| `test_b7_command_beacon_views_come_from_the_state_file` | Readout with version 3; DSL advert without version, deactivated | Type, version and the mark as the controller sees them. |
| `test_b7_command_make_command_without_key_file` | Missing key file | No key, error text. |
| `test_b7_command_http_routes` | Real server: GET `/api/control`; POST send without header, with a wrong body, with a value out of range, valid; POST stop | Fingerprint `be45cb26`, beacons with command state, table, limit 32, no advertising fields; 403; 400; 400; version 1, beacon 5 behind, none rejected; stopped. |
| `test_b7_command_page_uses_the_control_routes` | `station_gui.html` | Uses `/api/control`, `/api/control/send`, `/api/control/stop`; no advertising fields. |
| `test_b7_log_file_format_and_sync` | A readout into the real `LogOutput` | 10 lines in the B4 format with ID 7. |
| `test_b7_station_line_format` | `log_station` into the real `LogOutput` | Q6: `<time>,ID: Station,Station: <text>`. |
| `test_b7_station_version_is_a_commit_or_unknown` | `station_version()` | A short commit hash (with `-dirty`) or `unknown`. |
| `test_b7_cli_logs_start_and_readout_limit` | `main` with level 2, target 44, readouts 2, parallel 1; readout replaced, 2 finished | Q6: first line `start, version …, level 2, target 44, types DSA,DSL, parallel 1, readouts 2`; a `clock` line (S14); last `stop (readout limit reached)`. |
| `test_b7_cli_logs_no_beacon_ctrl_c_and_error` | `main` ending with no readout, Ctrl+C, an error | `stop (no beacon to read out)`, `stop (Ctrl+C)`, `stop (error: no adapter)` and exit code 1. |
| `test_b7_gui_logs_start_settings_stop_and_deactivation` | Controller: start twice, the same level twice, an ID list, deactivate and activate, stop, stop now | Q6: one `start`, two `settings` lines (none for the same values), `ID 5 deactivated`, `ID 5 activated`, `stop (after the current readouts)`; nothing for a stop when already stopped. |
| `test_b7_gui_snapshot_shows_the_clock` | Controller without, then with a clock check 1.5 s ahead | `clock` None; then +1.5 s with a warning naming the server. |
| `test_b7_ntp_offset_and_round_trip` | Local fake NTP server 2.5 s ahead, 50 ms each way | S14: offset and round trip as RFC 4330 (0.19 s). |
| `test_b7_ntp_rejects_an_unusable_answer[...]` | Answer to another request, mode 3, stratum 0 | `ValueError`. |
| `test_b7_ntp_no_answer_is_an_oserror` | A socket that never answers, timeout 0.2 s | `OSError`. |
| `test_b7_clock_check_lines_and_warning` | Answers 0.5 s, −1.5 s, timeout, unreachable | Lines `clock -0.500 s …`, `clock +1.500 s …`, `clock not checked (no answer …)`, `(unreachable …)`; warnings for the last three. |
| `test_b7_clock_check_repeats_every_interval` | Interval 0.05 s for 0.18 s | 3–5 checks; production interval 3600 s, warning above 1 s. |
| `test_b7_cli_logs_heartbeat_and_console_time` | `main` ending with no readout; `console()` | S8: an `alive, running, readouts 0, contacts 0, connection failures 0` line; Q2: console lines start with `HH:MM:SS`. |
| `test_b7_verdict_ok_for_a_clean_readout` | Finished, contacts as reported (and more), power-on reset; a 1.x readout | Q2: no problems, `OK` at the end of the summary. |
| `test_b7_verdict_reasons[...]` | Not finished (idle timeout, link lost, stopped), 3 contacts missing, rejected, unacked, discarded, watchdog / software / brownout reset | Q2: the one reason, summary ends `, CHECK: <reason>`. |
| `test_b7_verdict_not_finished_skips_the_contact_comparison` | Not finished with fewer contacts | Only `not finished (stopped)`. |
| `test_b7_verdict_joins_several_reasons` | Rejected and discarded | `CHECK: 1 invalid notifications; 5 contacts discarded`. |
| `test_b7_verdict_reset_only_on_a_new_boot` | Watchdog reset, boot 4; previous boot 3, unknown, 4; pin reset | Reported for 3 and unknown, not for 4; pin never. |
| `test_b7_previous_boot_from_the_state_file` | State store before and after a readout with boot 9 | None, then 9. |
| `test_b7_cli_loop_reports_reset_once_per_boot` | Two readouts of the same watchdog boot | First `CHECK: reset watchdog`, second `OK`. |
| `test_b7_gui_marks_readouts_to_check` | Controller: a clean readout and one with 6 contacts missing | Summaries end `OK` / `CHECK: …`; snapshot `to_check_last_10_min` 1; the page marks `, CHECK: `. |
| `test_b7_heartbeat_line_and_counts` | Three beats 60 s apart, two readouts and a failure between the first two | S8: `alive, running, links 1/3, readouts N, contacts N, connection failures N`, counts reset per line, each line synced; interval 60 s. |
| `test_b7_heartbeat_resumed_after_a_gap` | Beats after 120 s and after 3412 s | `resumed, no heartbeat for 3412 s` before the third line only. |
| `test_b7_heartbeat_repeats_until_cancelled` | Interval 0.05 s for 0.18 s | 3–5 lines, none after cancel. |
| `test_b7_heartbeat_write_failure_is_reported_and_retried` | The first write fails | Reported on the console, the next beat is written. |
| `test_b7_heartbeat_counts_in_the_cli_loop` | `run_station` with a failed connect and one readout, parallel 2 | State `running, links 0/2`; `readouts 1, contacts 5, connection failures 1`. |
| `test_b7_file_header` | `file_header` with a fixed host; with a previous file; `time_zone_text` at UTC+1 | Q3: `file, log format 2, station abc1234, host STATION-LAPTOP, time zone … UTC+hh:mm, <settings>`; `, continued from <file>`; `UTC+01:00`. |
| `test_b7_daily_log_switches_with_header_and_continued_lines` | `daily_log` across midnight, settings changed before it | Old file: header with the old settings, lines, `continued in <new>`; new file: header with the new settings and `continued from <old>`. |
| `test_b7_gui_log_file_follows_the_switch` | Controller with a daily log across midnight | The snapshot's `log_file` names the new file. |
| `test_b7_gui_heartbeat_state` | Controller stopped; running with a scanner error | `stopped, links 0/3, in range 0`; `running, …, scanner error: …`. |
| `test_b7_messages_carry_their_arrival_time` | A readout with a clock that advances on every reading | Every message has `received_at`, one reading each, in arrival order (S5: stamped in the callback, not at the write). |
