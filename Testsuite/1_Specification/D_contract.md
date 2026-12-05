# Class D – Contract tests between implementations

No hardware, fully automated, run on every commit (`pytest 2_Implementation/tests/contract`).

---

### D1 – Base and logger decode the same frames to the same values

| | |
|---|---|
| What is tested | The Base's `message_parser.c` (host build, `2_Implementation/firmware_unit/tools/d1_base_parser_dump.c`) and `dsa_logger.py` decode an identical, generated set of NUS notifications to identical values. Both outputs are normalised to tuples such as `("contact", id2, timer, rssi)` because the two print different text. |
| Input signal | Each notification is fed to the Base dump tool as one stdin line `<beacon id> <hex bytes of flag+payload>` and to the logger as the raw UART frame `"ID" <id> <flag+payload> "\r\n"` (format in `B_logger.md`). |
| Requirements | Python, pytest, C compiler (as class C) |
| Automated | ✅ every commit |
| Implementation | `2_Implementation/tests/contract/test_d1_frame_contract.py` |

| Case | Input | Expected result |
|---|---|---|
| `time-<v>` (beacon 1) | `01` + uptime v ∈ {0, 1, 0xFFFFFFFE, 0xFFFFFFFF} | Equal `("time", v)`. |
| `tcv-<u>-<c>-<mv>` (beacon 2) | `05` + uptime ∈ {0, 0xFFFFFFFF} × count ∈ 24-bit edges × mV ∈ 16-bit edges | Equal timer, count, voltage. |
| `contact-t<t>-r<r>` (beacon 3) | `02 01` + (7, t, r), t ∈ 24-bit edges, r ∈ {0, 1, 128, 255} | Equal contact tuple. |
| `contact-max-batch` | `02 30` + 48 records (i, 997·i, i) | 48 equal tuples. |
| `contact-empty-batch` | `02 00` | Both empty. |
| `id1-<id>` (id 0…255) | Beacon id = id, `02 01` + (id, id, 60) | Equal tuples; the Base prints the same beacon ID. |
| `self-<t>` (beacon 4) | `06 02` + timers t and 0xFFFFFF − t | Equal. |
| `self-max-batch` | `06 50` + timers 0…79 | 80 equal tuples. |
| `eco-<a>-<b>` (beacon 5) | `07 01` + (a, b) ∈ {(0,0), (1,2), (0xFFFFFE, 0xFFFFFF)} | Equal. |
| `eco-max-batch` | `07 28` + 40 sessions (i, i+1) | 40 equal tuples. |
| `finished` (beacon 6) | `04 "finished"` | Both `("finished",)`. |
| `test_d1_voltage_flag_decoded_by_both` | Beacon 6, `03 0B 86` (2950 mV) | Both `("voltage", 2950)`. **Fails today:** the logger drops `0x03`. |

`CONNECT_STATUS` (`0x08`) is not part of the set: the Base synthesises it and
never passes it through `message_parser.c`.

---

### D2 – Beacon encoder round trip through both decoders

| | |
|---|---|
| What is tested | Packets built by the beacon's own encoder decode identically in Base and logger. |
| Input signal | Generated contacts, self-reports and eco sessions at 24-bit edge values, encoded by the beacon's packet builders. |
| Requirements | **Prerequisite:** the NUS packet builders of `Network_Beacon_nrf54/src/nus.c` moved into pure functions (`nus_packets.h/.c`). |
| Automated | ✅ once the prerequisite exists; skipped with `PREREQUISITE MISSING` until then |
| Implementation | `2_Implementation/tests/contract/test_d2_encoder_roundtrip.py` |
| Expected result | Both decoders return the input values. |

---

### D3 – Control tool encodes commands the way the beacon decodes them (retired)

Retired 2026-11-28 with the Control DK and the `DSZ` command (Release 2.0,
Q10): the beacon takes only signed parameter sets from the laptop station.
The beacon side of the new format is tested in C9 and C12; the station's
encoder against the beacon in D4.

---

### D4 – The laptop station encodes parameter sets the way the beacon decodes them (Release 2.0, Q10, Q17)

| | |
|---|---|
| What is tested | `Network_Logger+BT_PC/dsa_command.py` (encoder, result codes, parameter table) against the beacon sources. |
| Inputs | `shared/common_include.h` (`PARAM_SET_*`, `PARAM_RESULT_*`, `DSA_NUS_FLAG_PARAM`, `P_*`), `Network_Beacon_nrf54/Kconfig`, `dsa.conf`, `dsa_runtime.conf`, `src/radio.c`, `src/param_set.c`, `test_c12_param_set.c` (shared vector) |
| Requirements | Python, pytest |
| Automated | ✅ every commit |
| Implementation | `2_Implementation/tests/contract/test_d4_param_set.py` |

| Case | Input | Expected result |
|---|---|---|
| `test_d4_layout_constants_match_the_beacon` | `encode()` of an empty set | Format, limit, MAC and challenge length, flag 0x09, label `DSA-PS`; format, version, type, count at the beacon's positions; minimum length. |
| `test_d4_result_codes_match_the_beacon` | `PARAM_RESULT_*` | Every result code and its name; result length 3. |
| `test_d4_largest_set_fits_one_write` | 32 triples | 116 bytes; with `ps` within one write at MTU 247. |
| `test_d4_python_vector_is_the_one_the_beacon_accepts_in_c12` | v5, type A, `P_RSSI_NETWORK = 70` | MAC = Python `hmac`; the same bytes as `python_set_dsa_v5` in C12. |
| `test_d4_fingerprint_matches_the_beacon` | Test key | `be45cb26`, as in C12. |
| `test_d4_triples_are_big_endian_in_code_order` | Two parameters out of order | Sorted by code, values big endian; the beacon reads `sys_get_be16`. |
| `test_d4_every_settable_parameter_is_in_the_table` | `P_*` in `common_include.h` without bases and resets | Same set of names, codes and groups. |
| `test_d4_defaults_are_the_firmware_defaults` | Kconfig defaults + `dsa.conf` + `dsa_runtime.conf` | Every default and the advertising-interval ranges match. |
| `test_d4_ranges_are_the_ones_the_beacon_accepts` | `adv_ms_to_units`, `scan_ms_to_units`, booleans, non-zero periods, RSSI | Minimum and maximum are the beacon's limits. |
| `test_d4_type_letters_are_the_last_letter_of_the_name` | `TYPE_LETTER`; `param_set.c` | A/L/T = last letter; the beacon takes the same letter. |

### D5 – The laptop station reads the advertised status bytes the way the beacon writes them (Release 2.0, S12)

| | |
|---|---|
| What is tested | `Network_Logger+BT_PC/dsa_station.py` (status bit names, masks, self-report-pending bit) against the beacon sources. |
| Inputs | `shared/common_include.h` (`RADIO_STATUS_*`, `DATA_LEVEL_MASK`, `BATTERY_LEVEL_MASK`, `ECO_MODE_MASK`), `Network_Beacon_nrf54/src/device.h` (`STORAGE_STATUS_*`) |
| Requirements | Python, pytest |
| Automated | ✅ every commit |
| Implementation | `2_Implementation/tests/contract/test_d5_advert_status.py` |

| Case | Input | Expected result |
|---|---|---|
| `test_d5_status_bit_names_match_the_beacon` | `STATUS_BITS` | Every name at the bit of its firmware define, bits 0–7. |
| `test_d5_self_report_pending_bit_matches_the_beacon` | `SELF_REPORT_PENDING` | `RADIO_STATUS_SELF_REPORT_PENDING` (0x80). |
| `test_d5_network_status_masks_match_the_beacon` | `DATA_LEVEL_MASK`, `BATTERY_MASK` | The firmware masks; neither overlaps the eco bit. |
