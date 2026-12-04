# Class H – Hardware tests with DK A and DK B

Run with `pytest --hil 2_Implementation/tests/hil/test_h_two_dk.py` (`--slow` for H8, H10, H12, H13, H14).
Requirements for all H tests: DK A and DK B over USB, `0_Environment/boards.toml`
with DK B's VCOM port, J-Link + `pylink-square`, nRF Connect SDK toolchain,
`pyserial`; most also the computer's Bluetooth adapter. DK A runs the hil
beacon build (500 synthetic contacts, RTT console) and is reset before each
test. Parameter sets come from the laptop's own Bluetooth over a command
connection (Release 2.0, Q10, Q17; `2_Implementation/hil/laptop.py`: the
station's `send_set`, the test key; each set is the next version after the
one DK A advertises; the answer must be `applied` and DK A logs `Parameter
set accepted`). DK B is reprogrammed per test:

| DK B role | Image | Input signal DK B produces |
|---|---|---|
| Beacon partner | `Network_Beacon_nrf54` release config (ID from `boards.toml`, e.g. 253), or + `2_Implementation/configs/beacon_as_location_tag.conf` (name `DSL`) | Contact advertisements `DSA`/`DSL` with manufacturer `[id, status, status]` every 90–120 ms |
| Base | `Network_Base_nrf54` + `2_Implementation/configs/base_hil.conf`, `CONFIG_DSA_TARGET_BEACON_ID` = DK A | Connection, `"st"`, acks to DK A; raw frames on its UART |
| Scanner | `Scan_New_Tags` | Passive scan; `Device,<name>,<addr>` lines on its UART |

The Control DK and its UART commander are retired (2026-11-28, Q10).

---

### H1 – Every parameter applied, invalid values rejected

| | |
|---|---|
| Requirements | Laptop sender (Bluetooth adapter); DK A RTT (hil.conf) |
| Implementation | `test_h1_parameter_applied_and_invalid_rejected[<param>]`, `test_h1_parameters_persist_across_reset` |

| Case | Input (parameter sets from the laptop) | Expected result on DK A |
|---|---|---|
| `P_MAIN_LED_ACTIVE` | Set `0x21 = 1`; then a set signed with `0x21 = 2` | RTT `Status LED enabled`; then the answer `value` with detail 0x21, the version unchanged, `parameter 0x21 value invalid`. |
| `P_MAIN_LED_INTERVAL_S` | `0x22 = 5`; then `0` | `Status LED interval set to 5 s`; then `value`, detail 0x22. |
| `P_RSSI_NETWORK` | `0x64 = 70`; then `256` | `Network RSSI threshold set to -70 dBm`; then `value`, detail 0x64. |
| `P_RSSI_LOCATION` | `0x65 = 90`; then `300` | `Location RSSI threshold set to -90 dBm`; then `value`, detail 0x65. |
| `P_TRACKING_ACTIVE` | `0x6D = 0`; then `2` | `Network contact tracking disabled`; then `value`, detail 0x6D. |
| `P_MOTION_INACTIVITY_TIMEOUT_S` | `0xA2 = 60`; then `0` | `Inactivity timeout set to 60 s`; then `value`, detail 0xA2. |
| persistence | `0x64 = 66`; J-Link reset of DK A; an empty set | `-66 dBm`; after reset no `No stored network parameters`; `Network parameters reset`. |

Each case ends with an empty set (every parameter back to its default). The
invalid values are signed by the test itself: the station refuses them. The
beacon checks every value before it applies anything (Q17): a set with an
invalid value is rejected as a whole.

### H2 – Manual eco mode round trip

| | |
|---|---|
| Requirements | Laptop sender; Bluetooth adapter |
| Input | Set `0x87 = 10, 0x8D = 0` (eco, burst period 10 s); wait 5 s; set `0x87 = 10` (high activity again: the default); BLE readout from the computer; an empty set |
| Implementation | `test_h2_manual_eco_mode_round_trip` |
| Expected result | The second set is accepted within 60 s (a scan burst every 10 s); the readout contains exactly 1 eco session with 0 < leave − enter < 120 s (finding 4). |

### H3 – Contact detection with a partner beacon

| Case | Input | Expected result |
|---|---|---|
| `test_h3_contacts_with_partner_recorded` | DK B = beacon partner at ~1 m; drain DK A (readout); wait 30 s; readout | ≥ 1 contact with ID2 = DK B, RSSI −100…−10 dBm. |
| `test_h3_thresholds_and_tracking` | DK B = partner; set `0x64 = 0` from the laptop; drain; wait 30 s; readout; an empty set | No contact with DK B. |

### H4 – Location tag uses the location threshold

| | |
|---|---|
| Input | Set `0x64 = 0, 0x65 = 255` from the laptop; DK B = partner advertising as `DSL`; drain; wait 30 s; readout; an empty set |
| Implementation | `test_h4_location_tag_uses_location_threshold` |
| Expected result | Contacts with ID2 = DK B are recorded. |

### H5 – Production chain through the Base

**Base autostart (H5, H6, H9, H12):** a production Base connects only after
button0..3 is pressed on DK B. `CONFIG_DSA_BASE_AUTOSTART` (test only, default
n; 2026-11-24) starts scanning at boot with `CONFIG_DSA_READOUT_LEVEL`;
`hil/firmware.py` sets it in the `base_hil` image.

| Case | Input | Expected result |
|---|---|---|
| `test_h5_production_chain_through_base` | DK B = Base targeting DK A; DK B UART captured and decoded with `dsa_logger`; reset of DK A; the readouts until all 500 synthetic contacts arrived (the Base may read DK A while it still fills, ≤ 180 s; as in H12) | Contacts 1–500 exactly once across those readouts; at most 10 records that are not synthetic (tags in range); `Transfer complete` after the last one; a `Contact Count` line; 10 self-report lines. |
| `test_h5_production_chain_with_id_48` | DK A image with `CONFIG_DSA_DEV_FORCE_ID=48` (Q12); Base targeting 48; DK B UART captured, then reset of DK A (as above: the Base may read DK A as soon as it runs) | Every message the Base writes has beacon ID `48` (regression 2e1f52d: never `0`); contacts 1–500 exactly once across the readouts; `Transfer complete` after the last one. |

### H6 – Base recovers from a beacon reset mid-transfer

| | |
|---|---|
| Input | DK B = Base targeting DK A; as soon as the first DATA frame appears on the Base UART: J-Link reset of DK A; capture until the next `finished` (≤ 240 s) |
| Implementation | `test_h6_base_recovers_from_beacon_reset_mid_transfer` |
| Expected result | The later transfer contains contacts 1–500 of the new boot, complete. |

### H7 – Scan_New_Tags workflow

| | |
|---|---|
| Input | DK A = Nordic `peripheral_lbs` sample (advertises `Nordic_LBS`), DK B = Scan_New_Tags; reset DK A; scanner UART up to 60 s; CSV with the scanned address + `physical_id` 200 fed to `generate_ids.py` |
| Implementation | `test_h7_scan_new_tags_workflow` |
| Expected result | Scanner line parsed by `read_tags.LINE_RE`; `ids.c` contains the address byte-reversed. |

### H8 – Contacts arriving during readouts (slow)

| | |
|---|---|
| Input | DK B = partner advertising continuously; 20 × (BLE readout of DK A, wait 5 s) |
| Implementation | `test_h8_contacts_during_readouts` |
| Expected result | No corrupted record, no undecodable notification, ≤ 48 synthetic contacts delivered twice. |

### H9 – Base with several beacons

| | |
|---|---|
| Input | DK A (hil build) + tags from `boards.toml [tags]` (hil builds) in range; DK B = Base with target 255 (any); Base UART opened, then DK A reset (the Base autostarts after flashing and would otherwise read DK A before the UART is open, seen 2026-11-25); Base UART captured up to 600 s per beacon |
| Requirements | Tags |
| Implementation | `test_h9_base_reads_several_beacons` |
| Expected result | A completed transfer with contacts from DK A and every listed tag. |

### H10 – Contact detection rate (slow)

| | |
|---|---|
| Input | DK B = partner at ~1 m; drain DK A; wait 10 min; readout |
| Implementation | `test_h10_contact_detection_rate` |
| Expected result | 3–30 contacts/min with DK B (≈ 8.6 expected: 120 ms scan window every 7 s); rate printed. |

### H11 – Eco mode scans in bursts

| | |
|---|---|
| Input | DK B = partner beacon; DK A = hil build + `2_Implementation/configs/hil_eco.conf` (boots in eco mode, the mode `P_SET_RAD_ACTIVE = 0` selects; burst period 20 s); scan the advertisement; drain; wait 100 s; scan; readout |
| Requirements | Bluetooth adapter |
| Implementation | `test_h11_eco_mode_scans_in_bursts` |
| Expected result | Eco bit (network status bit 7) set; scan error bit clear; contacts with DK B in ≥ 2 bursts (times within 2 s = one burst), bursts ≥ 17 s apart (continuous scanning: about 7 s) (finding 4). |

### H12 – `finished` through the Base in every readout (slow)

| | |
|---|---|
| Input | DK B = Base targeting DK A (`base_hil`, autostart, readout level 1); 100 × (J-Link reset of DK A without waiting for its RTT log, follow the Base UART until all 500 synthetic contacts arrived, counted across readouts because the Base may connect while DK A still fills; then up to 3 s for `Transfer complete`; 1.5 s more with DK A's RTT log read in the background) |
| Requirements | DK A, DK B with vcom; `--slow` |
| Implementation | `test_h12_finished_through_base_in_every_readout` |
| Expected result | Every readout that completes the 500 contacts ends with `Transfer complete. Disconnecting` on the Base UART (finding 10 seen from the production central; the Postprocessing pipeline counts a readout as complete only with that line); DK A's RTT log never shows `Central still connected after finished`: the Base, not the beacon's 1 s timeout, ends the link (B19). |

### H13 – `finished` when the next beacon follows (slow, tags)

| | |
|---|---|
| Input | DK B = Base with target 255 (any beacon), autostart, readout level 1; DK A = hil build (500 contacts after each reset); a tag from `boards.toml [tags]` in range, which records DK A as a contact (about one per 1–2 min) and is read out and emptied. DK A is reset as soon as its readout ended. Each readout is followed on the Base UART (time stamps taken on arrival, 0.1 s); "directly followed" = the other beacon's `Status` line within 2 s after the readout's last line (the field analysis' "within 1 s" between whole-second logger stamps). Until 30 readouts with contacts were directly followed (about 10–15 min). Analysis runs: `DSA_H13_BASE_REF` / `DSA_H13_BEACON_REF` build the Base / DK A from a git ref (worktree) |
| Requirements | DK A, DK B with vcom, a tag; `--slow`, `-m tags` |
| Implementation | `test_h13_finished_when_the_next_beacon_follows` |
| Expected result | Every readout with contacts ends with `Transfer complete. Disconnecting` (finding 12, B19: in the field 57 % missing when the next beacon connects within 1 s); summary per beacon and direct / not direct printed. |

### H14 – Logger stall bridged by the receive buffer (slow)

| | |
|---|---|
| Input | DK B = Base with target DK A, autostart; DK A = hil build with 5 000 synthetic contacts (about 26 KB of Base output, 2.2 s at 115 200 baud). For each reader and each pause (0, 0.5, 1, 2, 5 s): wait until the Base is quiet for 2 s, reset DK A and read the Base VCOM, stopping the reading for the pause when the first contact line was decoded; the transfer ends after 10 s without bytes. Readers: `dsa_logger.UartInput` (the logger, 1 MB receive buffer) and the same read loop with pyserial's default buffer (4 KB on Windows; reference) |
| Requirements | DK A, DK B with vcom; `--slow` |
| Implementation | `test_h14_logger_stall_bridged_by_the_receive_buffer` |
| Expected result | Without a pause all 5 000 contacts arrive with both readers. The logger loses no contact up to a 5 s pause and sees `Transfer complete` every time. The reference is printed only (S4 in `Release 2.0.md`; 2026-11-25: 0 missing after 0.5 s, about 820 after 1 s, about 2 400 after 2 s, about 4 100 after 5 s; no fake records, the parser dropped the cut frames). |

**Since 2026-12-03 (`Release 2.0.md` 6.6):** the DK Base and the UART logger
are retired. The H tests through the Base (H5, H6, H9, H12, H13, H14) stay
runnable for the fallback but are no longer part of the release gate; G24
replaces H9, G25 replaces H12, H13 is dropped (it tested the Base → logger
path of B19).
