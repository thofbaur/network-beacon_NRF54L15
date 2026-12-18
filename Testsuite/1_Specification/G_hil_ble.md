# Class G – Hardware tests with DK A and the computer's Bluetooth adapter

Run with `pytest --hil 2_Implementation/tests/hil/test_g_ble.py` (`--slow` for G7, G8,
G10, G11). Requirements for all G tests: DK A over USB, `0_Environment/boards.toml`,
J-Link software + `pylink-square`, nRF Connect SDK toolchain, a Bluetooth
adapter usable by `bleak` (Windows, macOS, Linux).

**Setup.** DK A runs `Network_Beacon_nrf54` + `dsa_dev.conf` +
`2_Implementation/configs/hil.conf` and is reset before each test. After every reset it holds
500 synthetic contacts in RAM (contact *i*: id = *i* & 0xFF, timer = *i*,
RSSI 30–99) and 10 self-reports. The fill is paced
(`development_validation.c`, dev builds only): it waits for every due flush,
so a fill of *n* contacts leaves exactly the blocks a slow field fill would
(`synthetic.flushed_contacts()`). Before 2026-11-21 the fill ran ahead of the
storage work queue (lower priority) and every boot flushed once, after the
whole fill: 24 000 contacts per boot at most.

**Beacons nearby.** DK A records real contacts from DK B and from tags
switched on in range, next to its synthetic ones. The counting tests
(G2–G5, G7–G9, G11, G12) leave out records that are not synthetic **and**
come from an ID seen advertising (`ble.nearby_beacon_ids`; DK B's ID from
`boards.toml` is always known, an unknown ID triggers one 6 s rescan).
At most 10 such records per readout (G11, which records for about 11 min:
10 + 2 per minute); the synthetic contacts must still
arrive complete, and every other non-synthetic record counts as
corruption. A real contact recorded during the readout is delivered but
not counted in `TIME_CONTACTS_VOLTAGE`, so G2 accepts a count of
500 … 500 + real. G3 accepts a data level ≠ 0 after the drain only if a
beacon other than DK A is advertising at that moment, and then at most the
level of 10 contacts.

**Input signals from the computer (BLE central, `2_Implementation/hil/ble.py`):**

| Signal | Bytes | Characteristic |
|---|---|---|
| Connect / disconnect | – | – |
| Enable notifications | CCCD write | NUS TX `6e400003-…` |
| Start command | `73 74` (`"st"`) | NUS RX `6e400002-…` (write with response) |
| Acknowledgement | `AC <flag> <count>` – flag and count of the batch just received | NUS RX |
| Wrong acknowledgement | as specified per case | NUS RX |

Default ack policy: every DATA/SELF_REPORT/ECO_LOG batch is acknowledged
immediately. Other inputs: J-Link resets, firmware images, waiting times.
Beacons are identified by the ID byte in their manufacturer data (macOS
hides addresses).

---

### G1 – Advertisement content

| | |
|---|---|
| Input | Reset DK A; passive BLE scan until DK A's ID is seen (≤ 20 s) |
| Implementation | `test_g1_advertisement_content` |
| Expected result | Name `DSA`; ID = DK A; data level 2 (500 contacts); battery field 0–3; eco bit 0; motion-unavailable bit set; bits 0–4 clear. |

### G2 – Full readout of synthetic data

| | |
|---|---|
| Input | Connect, notifications on, `"st"`, ack every batch |
| Implementation | `test_g2_full_readout_of_synthetic_data` |
| Expected result | `finished`; TCV count 500; contacts 1–500 exactly once and uncorrupted; 10 self-reports; no eco sessions; no undecodable notification. |

### G3 – Readout drains the store

| | |
|---|---|
| Input | Full readout; wait 2 s; second full readout; wait 1 s; scan |
| Implementation | `test_g3_readout_drains_the_store` |
| Expected result | Second readout count 0, no data; advertised data level 0. |

### G4 – Interrupted readout loses nothing

| Case | Input | Expected result |
|---|---|---|
| `test_g4_unacknowledged_batch_is_resent` | Readout without the ack of the first DATA batch (beacon waits 2 s); then a normal readout | First readout ≤ one batch (48 contacts at MTU 247, 98 at MTU 498); second contains all 500. |
| `test_g4_disconnect_mid_transfer_loses_nothing` | Readout, disconnect after 3 acknowledged batches; wait 6 s; normal readout | Union of both = timers 1–500; at most one batch (48 / 98 contacts by MTU) delivered twice. |

### G5 – Handshake edge cases

| Case | Input | Expected result |
|---|---|---|
| `test_g5_start_before_notifications_is_ignored` | Connect, `"st"` **before** enabling notifications, wait 8 s; then normal readout | No notification in the first connection; second readout 500 contacts. |
| `test_g5_second_start_command_is_ignored` | Notifications on, `"st"`, `"st"` | One TCV packet; contacts complete. |
| `test_g5_wrong_ack_does_not_commit[wrong-magic]` | First DATA batch acked with `AB 02 <count>` | Next readout still contains all 500. |
| `…[wrong-domain]` | `AC 07 <count>` | Same. |
| `…[wrong-count]` | `AC 02 <count+1>` | Same. |
| `…[too-short]` | `AC 02` | Same. |

### G6 – Idle connection timeout

| | |
|---|---|
| Input | Connect, notifications on, send nothing, wait up to 15 s |
| Implementation | `test_g6_idle_connection_times_out` |
| Expected result | Beacon disconnects after 3.5–8 s (`CONFIG_DSA_NUS_IDLE_TIMEOUT_MS` = 5000). |

### G7 – Reset during flash writes (slow)

| | |
|---|---|
| Input | Image + `hil_flash.conf` (30000 contacts per boot, paced fill → 37 flushes of 804, S20), flashed with `--erase`; 20 J-Link resets at random intervals of 0.5–6 s (seed 7); final reset, wait for fill + 10 s; full readout (≤ 600 s) |
| Implementation | `test_g7_reset_during_flash_write` |
| Expected result | All records uncorrupted (id = timer & 0xFF); TCV count = delivered contacts; timers 1–30000 of the last boot complete. |

### G8 – Flushed contacts survive a reset (slow)

| | |
|---|---|
| Input | `hil_flash` image with `--erase`, boot and full readout (drains the block the boot after `west flash` may write); reset, collect the RTT log 10 s (flushed entries counted from the `Flushed` lines, must be 29 748: 37 blocks, S20); reset; boot, collect the RTT log 10 s; full readout with the RTT log read in the background |
| Implementation | `test_g8_flushed_contacts_survive_reset` |
| Expected result | Every timer 1–30000 of this boot; timers 1..k twice with flushed − (real contacts left out) ≤ k ≤ flushed: real contacts of a beacon in range recorded in boot 1 before or during its fill are among the flushed entries and take the place of synthetic ones (finding 13); no timer more than twice (unless its low byte is a nearby beacon's ID: a real contact looking synthetic); no corrupted record (finding 1). On failure G8 reads out a second time and reports whether the missing contacts arrive then, with the RTT lines about unacknowledged batches, full RAM and failed flushes. |

### G9 – Readout duration and packet size

| | |
|---|---|
| Input | Full readout; negotiated MTU from the BLE stack |
| Implementation | `test_g9_readout_duration_and_packet_size` |
| Expected result | All 500 contacts and `finished` (the computer then disconnects after 50 ms; B17); no notification > MTU − 3; duration < 30 s. Run on Windows **and** macOS. |

### G10 – Firmware update with data on the device (slow)

| | |
|---|---|
| Input | `git worktree` of the newest `v*` tag; old beacon built with its `dsa_dev.conf` + `hil.conf` + `hil_flash.conf` on the pinned SDK (NCS v3.4.2, like all tests; `SB_CONFIG_PARTITION_MANAGER=y` because releases before the move have no `sysbuild.conf`), flashed with `--erase`; boot, collect the RTT log 10 s (flushed contacts counted from the `Flushed` lines; 1.0.0 has no paced fill and flushes 804); current hil image flashed **without** erase; reset; scan; full readout |
| Implementation | `test_g10_firmware_update_keeps_data` |
| Expected result | No storage fault bits. Same contact format version (`NETWORK_STORAGE_VERSION`) in the tag and now: ≥ flushed + 500 contacts delivered (finding 1). Format changed (1.x → 2.0, S22: the beacons are read out before the update): contacts 1–500 of the new boot complete, none of the old ones read back. |

### G11 – Storage full (slow)

| | |
|---|---|
| Input | Image + `hil_full.conf` (65535 contacts per boot, paced fill → a block every 804 contacts, S20) with `--erase`; 5 × (reset, wait 60 s) without readout: the flash (242 blocks, S22) is full in boot 3, from boot 4 on RAM fills to 23 700 and each further block replaces the oldest; scan; full readout (≤ 1800 s) |
| Implementation | `test_g11_storage_full` |
| Expected result | Radio status bit 2 (storage full) set (B2, B18); data level 7 (B4); all records uncorrupted. |

### G12 – Open readout (documented risk)

| | |
|---|---|
| Input | Full readout from the computer, whose address is not in `radio_ids.c` |
| Implementation | `test_g12_unknown_central_can_read_out` |
| Expected result | Today: all 500 contacts delivered (`finished` not required, finding 10). **Invert when the readout-security decision adds a protection.** |

### G13 – `finished` in every readout (slow)

| | |
|---|---|
| Input | 100 × (reset DK A, full readout of the 500 synthetic contacts; the computer disconnects 50 ms after `finished`) |
| Implementation | `test_g13_finished_delivered_in_every_readout` |
| Expected result | Every readout ends with the `finished` control packet (finding 10: before B17, 1–3 in 40 readouts lost it on Windows because the beacon dropped the link right after it). |

### G14 – Beacon ends the link when the central stays

| | |
|---|---|
| Input | Full readout; the computer stays connected after `finished` (`close_after_finished=None`) |
| Implementation | `test_g14_beacon_disconnects_when_central_stays` |
| Expected result | All 500 contacts and `finished`; the beacon ends the link 0.7–2.0 s after `finished` (`CONFIG_DSA_NUS_FINISH_DISCONNECT_TIMEOUT_MS` = 1000, B17). |

### G15 – A reset keeps every full block (S20)

| | |
|---|---|
| Input | Image with 2 000 synthetic contacts (`CONFIG_DSA_DEV_SYNTHETIC_CONTACT_COUNT`), flashed with `--erase` and drained; reset, collect the RTT log 5 s (flushed entries from the `Flushed` lines); reset; full readout |
| Implementation | `test_g15_reset_keeps_every_full_block` |
| Expected result | Boot 1 flushed 1 608 contacts (two blocks); the readout has timers 1..1 608 twice (boot 1 from flash, boot 2) and 1 609..2 000 once (boot 1's RAM part is lost); real contacts of a tag in range may take the place of synthetic ones in the first block (as G8); no corrupted record; `finished`. |

### G16 – Laptop station reads out and drains (Q10)

| | |
|---|---|
| Input | `dsa_station.run_station` (level 1, target DK A, one readout) on the computer's adapter, log into a temporary folder; then a full readout with `ble.readout` |
| Implementation | `test_g16_laptop_station_reads_out_and_drains` |
| Expected result | The readout finishes; every log line in the dsa_logger format with DK A's ID; first line `Status: …`, last `Transfer complete. Disconnecting. Received contacts: N, self-reports: N, self-report cancels: N, eco sessions: N` with the numbers of contact, self-report, cancel and eco lines of this readout (Q1, Q13); all 500 synthetic contacts and 10 self-reports; nothing rejected, nothing unacked; the second readout has no own contacts and no self-reports. |

### G17 – Readout on 1M PHY (Q10)

| | |
|---|---|
| Input | Full readout; RTT log of DK A |
| Implementation | `test_g17_readout_runs_on_1m_phy` |
| Expected result | All 500 contacts and `finished`; the beacon logs `PHY updated: TX=1 RX=1` (1M; bench 2026-11-25: 2M lost the link to the laptop at −12 dBm beacon TX power, 1M read a full store at −20 dBm). |

### G18 – Readout with ATT MTU 498 (Q10, option A)

| | |
|---|---|
| Input | Full readout; RTT log of DK A; raw notifications |
| Implementation | `test_g18_readout_uses_mtu_498` |
| Expected result | All 500 contacts and `finished`; the beacon logs `negotiated MTU 498`; the largest contact batch carries 98 contacts (bench 2026-11-26: full fill of 65 535 in 24.1 s instead of 44.3 s with MTU 247). |

### G19 – Parameter set over a command connection: confirmed, kept and advertised (Q10, Q17)

| | |
|---|---|
| Input | The laptop (bleak, the station's `dsa_command.send_set`, test key; `2_Implementation/hil/laptop.py`) sends the next version with `P_RSSI_NETWORK = 70` over a command connection; the same version again; J-Link reset of DK A; scan |
| Requirements | Bluetooth adapter |
| Implementation | `test_g19_parameter_set_confirmed_kept_and_advertised` |
| Expected result | Boot line `Fleet key fingerprint be45cb26`; answer `applied`, `Parameter set accepted: DSA version n` and `Network RSSI threshold set to -70 dBm`; the second answer `already running` (running n), `Parameter set: version n already running`, no RSSI line; after the reset `Parameter set: DSA version n`, no `No stored network parameters`; the advertisement's 4th byte is n; a readout's header v2 has `Parameter Set: n` (Q8). |

### G20 – Parameter sets rejected; readout and command connections apart (Q10, Q17)

| | |
|---|---|
| Input | Version n with `P_RSSI_NETWORK = 70`. In one connection, each set on a new challenge: n+1 with the last MAC byte flipped; a DSL set n+1; n−1 (older); n+1 with RSSI 60 and motion active 2 (invalid); the last set again without a new challenge. A new connection: one challenge, a valid n+1 twice. Version n+2 with only `P_MOTION_INACTIVITY_TIMEOUT_S = 600`; an empty set. Then a connection `st`, `pn`, and a connection `pn`, `st` (2 s); a full readout. |
| Requirements | as G19 |
| Implementation | `test_g20_parameter_set_rejections`, `test_g20_readout_and_command_connections_stay_apart` |
| Expected result | Answers `MAC` (running n), `other type`, `lower version` (or `already running` for n = 1), `value` with detail 0xA1, `no challenge`; no `RSSI threshold set to -60`; `Parameter set rejected: MAC (version n+1)`; the advertised version stays n. The valid n+1 `applied`, the same bytes again `no challenge`. n+2 accepted after `Network parameters reset` (complete set). `pn` after `st`: answer `busy`, `Parameter command in a readout connection: busy`; `st` after `pn`: no notification within 2 s, `Readout start ignored in a command connection`; the readout afterwards `finished`. |

### G21 – Duration of a command connection (Q17)

| | |
|---|---|
| Input | DK A runs version n (`P_RSSI_NETWORK = 70`); 20 × a command connection with the station's `send_set` and the same version n (no flash write), 0.5 s apart |
| Requirements | as G19 |
| Implementation | `test_g21_command_connection_duration` |
| Expected result | Every answer `already running`; median below 5 s; median, minimum, maximum and the setups Windows aborted (tried again) printed. 2026-11-30: median 0.25 s (0.23–0.57 s), no abort: a beacon Windows has already discovered. A first connection to a beacon took 1.9 s on the bench (service discovery). |

### G22 – Readout header v2 (S6, S13, Q5)

| | |
|---|---|
| Input | `beacon_hil`; a full readout; reset of DK A; a second full readout |
| Requirements | DK A |
| Implementation | `test_g22_readout_header_v2` |
| Expected result | Both readouts carry header v2 (after 0x05): `Firmware: 2.0.0`, an address `XX:XX:XX:XX:XX:XX` (the same both times), `Contacts Discarded: 0`, a `Parameter Set` number (Q8); the boot count of the second is one more; its reset cause is pin, debugger or software. |

### G23 – Station reads a beacon with ID 48 (Q12)

| | |
|---|---|
| Input | `beacon_hil` with `CONFIG_DSA_DEV_FORCE_ID=48` (`beacon_hil_id48`), flashed with `--erase`; reset; scan for ID 48; `dsa_station.run_station` (level 1, target 48, one readout) |
| Requirements | DK A, Bluetooth adapter |
| Implementation | `test_g23_station_reads_forced_id_48` |
| Expected result | Boot line `Forced device ID 48`; the advertisement carries ID 48; the readout finishes; every log line in the station format with `ID: 48` (regression 2e1f52d: ID 48 is the ASCII digit `'0'`), all 500 synthetic contacts, last line `Transfer complete. Disconnecting`. |

### G24 – Station reads several beacons (6.6, replaces H9)

| | |
|---|---|
| Input | `beacon_hil` on DK A (500 contacts), the tags of `boards.toml [tags]` in range; DK B quiet (Scan_New_Tags); `dsa_station.run_station` with no target, level 1, the default parallel links, until DK A and every tag finished a readout (≤ 600 s); results collected through the station's `state` hook |
| Requirements | DK A, Bluetooth adapter, tags; `-m tags` |
| Implementation | `test_g24_station_reads_several_beacons` |
| Expected result | A finished readout of DK A and of every tag (with contacts); nothing rejected; every log line in the station format; DK A's 500 synthetic contacts complete. 2026-12-03: DK A and tag 153 on parallel links, one connection attempt aborted by Windows and retried. |

### G25 – `finished` in every station readout (slow; 6.6, replaces H12)

| | |
|---|---|
| Input | `beacon_hil` on DK A; 100 × (reset of DK A, wait for the fill line in the RTT log read in the background, one station readout with target DK A, level 1; 1.5 s more of RTT log); DK A's RTT log of every round kept in `<tmp_path>/<nnn>/rtt.txt` |
| Requirements | DK A, Bluetooth adapter; `--slow` |
| Implementation | `test_g25_finished_in_every_station_readout` |
| Expected result | Every readout finished, the log ends with the station's `Transfer complete` line with the readout's counts (Q1), DK A's 500 synthetic contacts complete; no boot of DK A with reset cause `watchdog` in the readout header (finding 15). Counted only: readouts whose link DK A's 1 s timeout ended (`Central still connected after finished`): Windows keeps the link for a while after the station's disconnect (2026-12-03: 88 and 99 of 100); no data is lost. |

### G26 – Station reads a beacon with pending self-reports below its level (S12)

| | |
|---|---|
| Input | `beacon_hil` on DK A (500 contacts = level 2, 10 self-reports); advertisement of DK A; `dsa_station.run_station` (level 3, target DK A, one readout); advertisements for 5 s; a second `run_station` (level 3, target DK A, scan 15 s) |
| Requirements | DK A, Bluetooth adapter |
| Implementation | `test_g26_station_reads_pending_self_reports_below_the_level` |
| Expected result | Before: radio status bit 7 set, level below 3. The readout finishes with the 10 self-reports; afterwards bit 7 is clear and the second run reads nothing. |

### G27 – Self-report cancel from the button script (Q13)

| | |
|---|---|
| Input | `beacon_hil` with `CONFIG_DSA_DEV_SELF_REPORT_SCRIPT=y` (`beacon_hil_srscript`), flashed with `--erase`; reset; RTT log until `Self-report script done` (≤ 30 s); full readout |
| Requirements | DK A, Bluetooth adapter |
| Implementation | `test_g27_self_report_cancel_from_the_button_script` |
| Expected result | RTT: one `Self report ignored: cancel window open`, one `Cancelled self report of uptime T s` and after it one `Stored self report` line (the second report). Readout (flag `0x0B`): the 10 synthetic reports and both script reports, one cancel with time T, nothing undecodable. |

### G28 – Beacon flashed over another app keeps its contacts (B15)

| | |
|---|---|
| Input | Nordic LBS sample on DK A, flashed with `--erase`, run 5 s; bytes other than 0xFF counted in `contact_storage` (0x6E000, 0xF1000); then the beacon flashed **without** erase: `hil` (500 contacts in RAM) or `hil_flash` (30 000 contacts, 37 blocks written over the foreign data; one boot and a full readout drain the blocks of the earlier boots first); reset; full readout |
| Requirements | DK A, Bluetooth adapter |
| Implementation | `test_g28_beacon_flashed_over_another_app_keeps_its_contacts[hil, hil_flash]` |
| Expected result | LBS left data in the partition (else the test proves nothing). The readout finishes with DK A's synthetic contacts complete (500 or 30 000), no corrupted record, header count = received. Until S22 the beacon reported 0 contacts here (B15, 2026-11-20). |
