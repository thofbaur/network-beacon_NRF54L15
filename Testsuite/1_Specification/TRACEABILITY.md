# Traceability: design decisions → tests

Every `##` decision in `Network_Beacon_nrf54/DECISIONS.md` must appear here
with at least one test ID; test A5 enforces this. When you add a decision,
add a row and the test that proves it.

| Decision | Tests | What the tests check |
|---|---|---|
| 2026-06-20: Keep Startup Thin | E1 | Structural rule; builds stay green (E1). Enforced by review. |
| 2026-06-20: Route Commands Through Radio, Execute In Owner Domains | C9, H1, D3 | Command parsing/routing in radio.c, domains validate and apply. |
| 2026-06-20: Keep Persistence Domain-Owned | C3, C5, C8, C10 | Each domain persists, validates and migrates its own parameters. |
| 2026-06-20: Keep Advertised Status Compact | C9, G1 | Advertisement carries only ID + 2 status bytes. |
| 2026-06-20: Treat Contact Export Format As Protocol | A1, B1, D1, G2 | Record layout identical in beacon, Base and logger. |
| 2026-06-20: Known Device Identity Is Centralized | A2, C6 | One table; lookup and accept list use it. |
| 2026-06-20: NUS Export Drains Stored Contacts | C3, G3 | Successful export removes the data. |
| 2026-07-11: Self-Report Uptime Uses 24 Bits | C4, B1 | 24-bit self-report time, 3-byte entries. |
| 2026-07-29: NUS Contact Count Uses 24 Bits | B1, D1 | 24-bit contact count, saturation. |
| 2026-08-03: Export Drop Checkpoints Minimize Flash Writes | C1, G4 | Partial drops checkpointed only by sync; resend after reset. |
| 2026-08-04: Contact Data Packets Carry Per-Packet Count | B1, B3, D1 | Per-packet count byte in DATA packets. |
| 2026-08-05: Battery Status Shares Network Status Byte | C11, A1, G1 | Battery field in the network status byte. |
| 2026-08-05: Energy Conservation Bit Narrows Battery Status To 3 Bits | A1, C6, C11 | Battery field 0x70, eco bit 0x80. |
| 2026-08-05: Inactivity Detection Overrides Radio/LED Without Persisting | C9, C10, C8, I4 | Eco override and LED suspend are not persisted. |
| 2026-08-07: Energy Conservation Keeps Normal Advertising, Duty-Cycles Scanning | C9, H2 | Eco keeps advertising, scans in bursts. |
| 2026-08-07: Development LED Indicator For Energy Conservation Mode | C10, E3, I3 | Indicator only in development builds. |
| 2026-08-07: Low-Activity Radio Mode Fully Replaced By Eco Mode | C9, D3, H2 | P_SET_RAD_ACTIVE selects high/eco; dsa/radio2 key. |
| 2026-08-07: Eco Session History Logged As Paired Enter/Leave Records | C4, C9, H2 | Enter/leave pairs logged on real transitions. |
| 2026-08-09: Advertised Status Byte Redesigned Around Field Diagnosability | C6, C9, G1 | Status byte bit layout. |
| 2026-08-11: Motion Bring-Up Failure Splits Into Two Advertised Bits | C8, F2, I4 | Motion unavailable / probe timeout bits. |
| 2026-08-11: `param_storage_load()` Now Treats A 0-Byte Read As Not-Found | C5 | 0-byte settings read = not found. |
| 2026-08-11: Motion Bring-Up Retries `device_init()` Itself, By Forcing It | F2, I4 | Sensor bring-up retries; needs the ADXL367 (tag). |
| 2026-08-12: `CONFIG_DSA_MOTION_DEFAULT_ACTIVE` Moved To `dsa_runtime.conf` | C8, E3 | Motion default from dsa_runtime.conf. |
| 2026-08-12: Exported Batches Now Require A Base Ack Before Commit | G4, G5, H5 | Batch committed only after the matching ack. |
| 2026-08-13: Firework LED Effect Runs Independent Of Eco Mode | C10 | Firework continues through eco suspend. |
| 2026-11-25: Flash Store Is A Ring Of Slots On The RRAM, Without NVS (S22) | C1, C3, C4, F1, F5, G7, G10, G11, G15, G28 | Slot ring on RRAM, CRC + retired marker, rebuilt at init; no NVS; foreign data of another app in the partition ignored (B15). |
| 2026-11-25: Readout Requests 1M PHY Instead Of 2M (Q10) | G9, G16, G17 | Readout on 1M PHY; duration within the G9 limit; laptop station reads a full readout. |
| 2026-11-26: ATT MTU 498 For The Readout (Q10, Option A) | A1, G9, G18 | Beacon offers its full TX MTU (ACL RX size >= MTU + 4); notifications within MTU − 3; MTU 498 and 98 contacts per batch with the laptop. |
| 2026-11-28: Parameter Sets From The Laptop, Signed, Versioned Per Type (Q10) | C9, C12, D4, B7, E3, G19, G20, H1–H4 | Complete sets (defaults, then the triples); version rules, storage, advertised 4th byte; own type only; MAC against Python's `hmac`; `DSZ` ignored; no accept list, contacts only from known beacons; station encoder, table and defaults against the beacon; versions, limit of 6, rotation, deactivated beacons; build fails without a key, release build not with the test key. |
| 2026-11-30: Parameter Sets Over A Command Connection (Q17) | C3, C8, C9, C10, C12, D4, B7, G19, G20, G21, H1 | Challenge valid once; 16-byte MAC over challenge and set; every result code; all-or-nothing check; answer after the version is saved; readout and command connections never mixed (beacon and station); rollout per beacon with retries; a set in an advertisement is ignored. |
| 2026-12-01: Watchdog And Readout Header V2 (S2, S6, S13, Q5) | C1, C13, C14, A1, B1, B7, E3, F2, F4, G19, G22, G25 | Watchdog runs in sleep, fed only while both queues answer and advertising runs; reset after a hang (F4); header v2 layout shared by beacon and station; boot count, reset cause, discarded contacts (cleared after finished), version, address, parameter-set version (Q8, G19); release builds carry the watchdog and no hang trigger. |
| 2026-12-03: Forced Device ID For Tests (Q12) | E3, G23, H5 | `CONFIG_DSA_DEV_FORCE_ID` (test only, depends on the development options) replaces the looked-up ID; ID 48 arrives as `48` over the station and the Base; never in a release build. |
| 2026-12-05: Self-Report Pending Bit In The Advertisement (S12) | C4, D5, B7, G26 | Bit 7 of the radio status set while self-reports are unread (RAM or flash), clear after the full confirmed export, set at init from flash; the station reads such a beacon regardless of its level, target still applies; station bits and masks equal the firmware's. |
| 2026-12-07: Cancel A Self-Report, Recorded As Its Own Entry (Q13) | C1, C4, A1, B1, B7, E3, G16, G27, I2 | Report stored at once, 30 s window; long press in the window ignored; 3 pushes within 2 s store a cancel with the report's time and close the window; pushes outside a window or too slow do nothing; 4-byte entries under flag 0x0B, decoded to `Self-report cancelled: T`, acked and counted separately; the test-only button script never in a release build. |
| 2026-12-15: Station Heartbeat And Readout Verdict (S8, Q2) | B7 | `Station: alive, <state>, readouts, contacts, connection failures` every 60 s, always (GUI also while stopped), counts reset per line; `resumed, no heartbeat for N s` after more than two intervals; a failed write reported and retried; summary ends `OK` or `CHECK: <reasons>`, a reset only on the first readout of a new boot; console lines timed; GUI marks and counts readouts to check. |
| 2026-12-15: Daily Log Files With A Header (Q3); Early Watchdog Parked (B5) | B4, B7 | New file at local midnight only with `daily`, between two messages, old file synced; hooks write `continued in` / the `Station: file` header (log format, station version, host, time zone, settings, previous file); the UART logger keeps one file; the GUI shows the current file. |
