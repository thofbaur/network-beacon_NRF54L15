# Release 2.0 – Firmware and logger

Planned changes to the beacon, Base and Control firmware and to the logger
(`Network_Logger/dsa_logger.py`) for the next deployment. Postprocessing is
out of scope; only its follow-ups are listed (chapter 5).

**Sources.** The former firmware and logger ToDo (#; merged into this plan
on 2026-11-21, the file is in `retired/ToDo.md`), the former bugfix plan
(merged into chapter 6 on 2026-11-26, `retired/Bugfix Plan.md`),
`Background Information.md` (BI x.y),
`Testsuite/3_Results/Findings.md` (F#), and a code review of the current
`main` (2026-11-17). Items marked **new** are not yet in any of these.

**Columns.** *Prio*: 1 = must be in 2.0 (loses or corrupts data in operation,
or makes a beacon unusable), 2 = should (limited or visible loss, or a risk
in operation or deployment), 3 = nice to have (no effect on the recorded
data, or only in rare setups).
*Proto*: ✔ = changes the protocol / log format (see chapter 4).

**State.** 2026-12-18 (B15 rechecked, fixed; 2026-12-16: 6.1 and 6.3 brought up to date, G16, G23, G26 green with DK B; 2026-12-15: Q2, S8, Q3 done, B5 follow-up parked; 2026-12-08: Q13 done; 2026-12-05: S12 done; 2026-12-04: Q1, Q8, Q6, S14 done, S16 dropped; Base and UART logger retired 2026-12-03, 6.6). Chapter 6 lists what is done, what is still open,
the suggested order of the open items and the bugs ranked by that order
(6.4) with their effect, cause and fix (6.5).

---

## 1. Bugfixes

| ID | Comp. | Bug | Source | Prio | Proto |
|---|---|---|---|---|---|
| B1 | Beacon | Contact flash wiped at every boot; network settings not loaded after it | F1, BI 3.1.1 | 1 | fixed 2026-11-21 (DK A green), I6 on tag 153 passed, committed 2026-11-22 |
| B2 | Beacon | Storage-full bit never set | F3, BI 3.1.2 | 1 | fixed 2026-11-23 (host, E1/E2, F1 and G on DK A); G11 shows the bit since B18 (2026-11-24) |
| B3 | Beacon | Manual eco mode stops scanning for good; LED and eco bit only in automatic eco | F4, BI 3.1.3 | 1 | fixed 2026-11-22 (host, E1/E2, H11 and quick suite on DK A, automatic eco on tag 153), H2 waits for Q7; committed 2026-11-22 |
| B4 | Beacon | Data levels 5–7 never advertised | F2, BI 3.1.5 | 2 | fixed 2026-11-24 (C3, G11 green on DK A: level 7 with the full store) |
| B5 | Beacon | Clock about 240 ppm fast on all tags | #21, BI 3.4.3 | 1 | cause found on the bench 2026-11-23 (LFXO load setting of the tag board); fixed by moving to NCS v3.4.2 (Nordic corrected the tag board: LFXO 17 pF, HFXO 15 pF), builds green, drift +28 … +31 ppm on three tags and hardware suites F, G (incl. G10), H green on v3.4.2 2026-11-23; start-up / sleep-current checks open |
| B6 | Beacon | Uptime stops without reboot (15 p2, 2026-08-14) | #24 | 1 | **not reproducible, parked 2026-12-02**: bench tests 2026-11-30 (4 h) and 2026-12-01/02 night (15.8 h, command at 13 h uptime as in the field) with the field firmware did not reproduce it; not investigated further unless another stop appears. Protection: S2 watchdog, stops visible in the readouts |
| B7 | Beacon | Contacts out of order within a readout | #28 | 2 | explained 2026-12-02: an already read-out flash block of 1.0.0 (NVS) came back after reboots; not possible with the S22 store; what remains (a block resent across a boot) is Q14 |
| B8 | Logger | Truncated data messages produce fake records | #23, BI 3.2.2 | 1 | solved by the laptop station (Q10, option D, 2026-11-25): no UART, every notification a complete message, ack after fsync; the UART path (fallback) keeps the parser as it is |
| B9 | Logger | Traceback and end of capture when the COM port disappears | F7, BI 3.2.4 | – | **irrelevant: Base / logger retired 2026-12-03** (6.6): no COM port; before: no logger fix; solved with S17 (decided 2026-11-25) |
| B10 | Logger | `DSA_NUS_FLAG_VOLTAGE` not decoded | F5 | 3 | |
| B11 | Logger | `--exclude` / `--omit-*` have no effect | F6 | – | **irrelevant: Base / logger retired 2026-12-03** (6.6): options of the UART logger only |
| B12 | Beacon, Base | `printk` and boot banner stay in the release build | F9 | 2 | beacon fixed 2026-11-24 (both banners off, E3 builds the tag release image: no `PRINTK`, 14.5 KB less); Base part with S9; **station only (6.6, 2026-12-03):** the Base part is no longer needed; with the beacon part fixed, B12 is done |
| B13 | Base | Name allow-list in `main` accepts only `DSL` | **new** | 1 | fixed 2026-11-22 (`"DSA"` active again); configurable filter later |
| B14 | Tools | Scan_New_Tags: `read_tags.py` → `generate_ids.py` breaks; HowTo outdated | F8 | 3 | prio 2 → 3 (2026-12-02): no new tags to register for some time |
| B15 | Beacon | Foreign data in the storage partitions: beacon reports 0 contacts | **new** (Testsuite HIL, 2026-11-20) | 3 | **fixed by S22, rechecked 2026-12-18** on DK A (LBS with erase, then the beacon without erase): all contacts read out, no corrupted record; test G28 |
| B16 | Base | Message in transit at the switch to the next beacon is discarded after it was acknowledged | BI 3.3.2 | – | **irrelevant: Base / logger retired 2026-12-03** (6.6): each station link writes and acks its own batches; no shared output queue |
| B17 | Beacon | `finished` sometimes lost: the beacon disconnects right after sending it | **new** (Testsuite G13, 2026-11-22), F10 | 2 | fixed 2026-11-24 (G9, G13, G14 on DK A); the Base was not affected (H12); with the production Base (raw output) the beacon's 1 s timeout ended the link until the Base part of B19 |
| B18 | Beacon | Contact flush slows to tens of seconds as the flash fills | **new** (Testsuite G11, 2026-11-23), F11 | 1 | fixed 2026-11-24 (host, F1/F5 and G on DK A); the remaining compaction per partial export and the slow writes near full after torn writes (G7) go with S22 (no NVS; F5 and G7 on DK A green 2026-11-25) |
| B19 | Base, Logger | `Transfer complete` missing in 22 % of the field readouts that delivered all contacts | **new** (field data, 2026-11-24), F12 | – | **irrelevant: Base / logger retired 2026-12-03** (6.6): fault of the Base → UART path; the Base fix stays committed (cfd5bef); the old field logs stay a postprocessing question; before: Base fix 2026-11-24 (Base ends the link after `finished`, raw output too); field loss not reproduced on the bench |

### B1 – Contact flash wiped at boot

`flash_ring_store_init()` rejects the metadata when
`pending_entries > pending_blocks * flush_batch`; the contact store has
`flush_batch = 0`, so every non-empty store is cleared. `nvs_clear()` leaves
NVS unmounted, the next write fails with `-EACCES`, and `network_init()`
returns before `network_params_load()` has run.

The store is not unusable for the rest of the boot: the next access runs
the init again, which mounts the cleared partition and succeeds. The storage
error bit is set only until then, which is why it never showed in the study
data. The 24 000 contacts of G8 (2026-11-20) came from the synthetic fill,
which runs in `main` (priority 0) ahead of the storage work queue
(priority 10): the whole fill went into RAM before the first flush.

Fix (implemented 2026-11-21):

1. Bound `pending_entries ≤ pending_blocks × (flush_batch or
   block_entry_capacity)`.
2. Implausible metadata is rebuilt from the block headers
   (`recover_meta_from_blocks()`) instead of clearing the store; clearing
   only on an incompatible format, version or size.
3. `reset_storage()` remounts after `nvs_clear()`.
4. `network_init()` loads the network parameters before the contact store
   and sets the data level even when the store fails.
5. Test only: the synthetic fill waits for each due flush
   (`development_validation.c`); G8/G10 count the flushed contacts from the
   RTT log; G11 uses 5 boots.

Storage format unchanged (`NETWORK_STORAGE_VERSION` stays 5); 1.0.0
metadata passes the new check, so the update keeps the stored contacts.
Tests: C1, C3 (incl. 3 new cases), E1/E2, and F1, G7, G8, G10 on DK A green
(2026-11-21); I6 on tag 153 passed (2026-11-22). G11 waits for B2 and B4.

### B2 – Storage-full bit

`flash_ring_store_append()` discards the oldest block silently and never
returns `-ENOSPC`. Set `STORAGE_FULL_CONTACT` when a block is discarded,
clear it after a complete export. The same for self-reports and eco
sessions. Together with S6 (discard counter in the header) the loss becomes
visible in the data, not only in `Status`.
Tests: C3 `storage_full_bit_set_when_contacts_are_discarded`, C4, G11.

Fix (2026-11-23):

1. `flash_ring_store` owns the bit (`storage_full_bit` in its config, set
   for contacts, self-reports and eco sessions): set when the oldest block
   is discarded (log `Discarded <n> <domain> entries (storage full)`) and
   at init when the store is at capacity, so it survives a reboot; cleared
   only when an export drains the store completely. The Base logs it as
   `Status` at the start of every readout, so a loss stays visible until
   the next complete readout.
2. The `-ENOSPC` paths and `nvm_full` flags in `network.c` and
   `ram_log_ring.c` are removed; they never ran, and they cleared the bit
   on the first exported batch.

Storage format unchanged. Tests: C1 (2 new cases), C2 (rewritten), C3, C4
(1 new case), F1 checks the bit on the real flash; host, E1/E2, F1, F2 and
G1–G10, G12 on DK A green (2026-11-23). G11 stays marked: the store does not
reach the discard because the flushes slow down near full (B18). Since the
B18 fix (2026-11-24) G11 shows the bit; it stays marked for the data level (B4).

### B3 – Manual eco mode

`eco_scan_handler()` returns unless `eco_override_active`; after
`P_SET_RAD_ACTIVE = 0` no burst runs. The same happens at every boot with
eco saved, and a reflash without erase keeps the saved mode. Manual eco also
left the status LED blinking and did not set the eco bit (only `motion.c`
did both). Both triggers must give the same mode behaviour.

Fix (2026-11-22):

1. `radio_apply_mode_locked()` switches everything eco mode does on a real
   mode change: eco log, LED suspend/resume, eco bit, scan bursts;
   `motion.c` only sets its override.
2. `eco_scan_handler()` checks the applied mode (`last_applied_mode`).
3. Failed burst start/stop sets the scan error bit, the next good burst
   clears it.
4. `led.c` keeps the LED off during eco, also after an LED or firework
   command.

Tests: C9 (5 new cases), C10 (2 new cases), E1/E2, H11 on DK A green
(2026-11-22); leaving by command checked once with a one-off Control build;
automatic eco (LED, eco bit, bursts, session) checked on tag 153; H2 waits
for Q7.

### B4 – Data levels 5–7

`network.c` clamps the count to `UINT16_MAX` and
`contact_status_from_count()` takes a `uint16_t`. Use `uint32_t` end to end.
No effect on readouts with minimum level ≤ 3, but a Base threshold of 5–7
would never trigger. Tests: C3, G11.

### B5 – Clock drift (#21)

**Status 2026-11-23:** cause found on the bench (see *Bench result*
below). The LFXO runs on every tag; it runs about 220 ppm fast because the
tag board's load setting (internal 9 pF) does not load the crystal as
intended. The LFXO-not-started candidate is ruled out.

**Fix: NCS v3.4.2.** Nordic corrected the tag board file upstream
(Zephyr `bf226c622b`, 2026-08-26, "boards: nrf54l15tag: correct xtal load
capacitance": the crystals' own load capacitance had been entered instead of
the setting that matches it). In NCS the fix is in **v3.4.2** (not in
v3.3.x, v3.4.0 or v3.4.1): LFXO 9 → **17 pF** (the value proposed from the
bench) and HFXO 8 → **15 pF** (the 32 MHz crystal was mis-loaded as well;
not measurable with the drift bench). The firmware moved to v3.4.2 on
2026-11-23 instead of overriding the value in an overlay; see *Move to NCS
v3.4.2* below. Measured +29 ppm at 17 pF (tag 153) and +7 … +21 ppm at
18 pF on three tags (153, 70, 26). With the v3.4.2 image: +28 ppm on tag 153,
+28 ppm on tag 70 and +31 ppm on tag 26 (2026-11-23, 59 min each,
NTP-corrected). Target < 50 ppm; acceptance: the drift bench (F3 method)
passes on three tags with the v3.4.2 image — **passed 2026-11-23**. Done together
with B6.

#### Analysis (#21, BI 3.4.3)

The beacons' uptime runs about **21 s/day (about 240 ppm) fast**, the same on
all tags within about ±2 s/day. Measured from the timer-zero times of the
deployment and confirmed with delay-free readouts after 2026-08-29 19:30.

The build selects the 32.768 kHz crystal (`CONFIG_CLOCK_CONTROL_NRF_K32SRC_XTAL=y`,
50 ppm; GRTC source LFXO). A crystal should stay within a few tens of ppm, so
240 ppm does not fit. nRF54L15 datasheet v1.0:

| Source | Tolerance |
|---|---|
| LFRC, uncalibrated (fTOL_LFRC) | ±4.5 % |
| LFRC, calibrated (fTOL_CAL_LFRC, 3 sigma) | ±250 ppm |
| LFXO requirement BLE / ANT | ±500 ppm / ±50 ppm |
| HFINT (fTOL_HFINT) | −10 … +6 % |

The default LFCLK source after reset is the LFRC; the GRTC system counter
runs off the 16 MHz fast clock while active and off the LFCLK while
sleeping. Candidates:

- The crystal is not started: the application is a non-secure build
  (`CONFIG_NRF_SKIP_CLOCK_CONFIG=y`), the oscillators are configured by TF-M.
  Check whether TF-M starts the LFXO; otherwise the LFRC is used.
- A systematic error of the system counter during active phases (fast clock
  from HFINT) or when it wakes from sleep.

That all tags show the same value points to a systematic cause, not to a
random oscillator tolerance.

Steps: run the beacon firmware on a DK for 24 h and compare `Current Timer`
with the PC clock; repeat with the clock source forced (LFXO / LFRC); read
the active LFCLK source at runtime. Expected gain with a working crystal:
time error reduced by about a factor of 5–10.

#### Bench result (2026-11-22/23)

**Setup.**

- Tag on DK A's Debug out; DK B (bare DK) measured at the same time as a
  reference.
- Beacon image with `configs/hil.conf` + `configs/hil_uptime.conf`
  (`CONFIG_DSA_DEV_UPTIME_LOG`: RTT line `Uptime <ms> ms` every second).
- Checkpoint every 5 min: 10 s RTT window, smallest (PC time − uptime)
  kept, J-Link disconnected in between, so the chip sleeps as in the field.
  Method in `Testsuite/2_Implementation/hil/drift.py`.
- Drift = slope of a straight line through the checkpoints, 40–90 min per
  setting; the PC clock is corrected with an NTP log (pool.ntp.org every
  5 min).
- Fits stay within 2–6 ms of the line, so the error per value is about
  ±2 ppm.
- The load setting is varied with `configs/tag_lfxo_7pf.overlay`,
  `tag_lfxo_12pf.overlay` and 17 / 18 pF overlays; the RC oscillator with
  `configs/lfclk_rc.conf`.
- After each run the registers are read over SWD: INTCAP (OSCILLATORS
  0x50120904) and LFCLK SRC / STAT (CLOCK 0x4010E440 ff.).

**Results** (ppm, positive = beacon clock fast; "vs DK B" is the difference
measured at the same time, independent of the PC clock):

| Setting | INTCAP | Tag 153 | Tag 153 vs DK B | Tag 70 | Tag 70 vs DK B | Tag 26 | Tag 26 vs DK B |
|---|---|---|---|---|---|---|---|
| 7 pF | 0x07 | +357 | +368 | | | | |
| 9 pF (board default) | 0x0B | +225 | +245 | ≈ +220 | +238 | +225 | +236 |
| 12 pF | 0x10 | +128 | +140 | ≈ +126 | +138 | +131 | +142 |
| 17 pF | 0x19 | +29 | +41 | | | | |
| 18 pF (binding maximum) | 0x1A | +21 | +32 | ≈ +7 | +21 | +16 | +26 |
| LFRC (calibrated RC) | – | +19 | +30 | | | | |

- Tag 70 has no NTP log for its runs; its values are corrected by the
  PC's offset of about −4 ppm from the other runs (hence ≈).
- DK B (17 pF, its own crystal) measured −10 … −20 ppm in every run.
- With the crystal selected the LFCLK runs from the LFXO on every tag (STAT
  0x00010001), and INTCAP follows the requested value. With `lfclk_rc.conf`
  it runs from the LFRC (STAT 0x00010000).

**Hardware.**

- Nordic's hardware files (PCA20072 v1.0.0) list X1 as TXC
  9HT11-32.768KDZC-T: 32.768 kHz, 9 pF, ±20 ppm.
- In the schematic, X1 sits directly on P1.00/XL1 and P1.01/XL2 with no
  external load capacitors.
- The board file's 9 pF therefore matches the BOM. The marking read on one
  tag is "LBL 29" / "IBL 29"; the part number cannot be read from it.

**Datasheet and other boards** (checked 2026-11-23).

- nRF54L15 PS, LFXO parameters: CL_LFXO 6 / 9 pF, C0 1.0 / 2.0 pF,
  RS 60 / 100 kΩ, drive level 0.5 µW, pin capacitance 3 pF (INTCAP = 0).
  The INTCAP formula takes "the desired capacitor value", 3–18 pF:
  `INTCAP = round((2*CAPACITANCE - 12) * (SLOPE + 0.765625*512)/512 + OFFSET/64)`.
- The nRF54L15 DK (PCA10156 v1.0.0) has **the same crystal**: X1 TXC
  9HT11-32.768KDZC-T, 9 pF, ±20 ppm. Its board file sets 17000 fF, and DK B
  measured −10 … −20 ppm with it.
- Every other nRF54L board in NCS v3.3.0 sets 17000 fF (nrf54l15dk,
  nrf54lm20dk, nrf54lm20dongle, nrf54ls05dk, nrf54lv10dk). Only
  `nrf54l15tag` sets 9000.
- So the tag's board file most likely entered the crystal's rated CL where
  Nordic's other boards enter the internal capacitor value. The value is not
  the CL seen by the crystal: two internal capacitors in series plus pin and
  PCB capacitance give that CL.
- DevZone 121037 (Nordic staff): the "maximum internal load capacitance for
  external LFXO on nRF54L15 is 9 pF" (the crystal's CL). A 12.5 pF crystal
  set to 15 pF did not start, at 5 pF it did. That is a different crystal,
  so it says nothing about this one at 17 pF.
- Errata: no LFXO / INTCAP anomaly found. The only CLOCK anomaly found
  ([39], XOSTART) concerns the HFXO. The errata document itself was not
  readable on 2026-11-23.

**Interpretation.**

- The time base behind the uptime is fine: with the LFRC the tag is within
  about 20 ppm.
- The error is in the LFXO path. The tag runs fast at its nominal load, and
  the drift falls steeply as the internal load rises: about 60 ppm/pF
  between 7 and 9 pF, about 8 ppm/pF between 17 and 18 pF.
- Three tags show the same curve within a few ppm, and the field showed the
  same drift on all tags. The cause is therefore systematic (board design
  or batch), not one crystal.
- A ±20 ppm crystal at its rated 9 pF should not run 220 ppm fast. Either
  the crystal sees much less load than the setting requests, or the fitted
  part differs from the BOM. The bench data cannot tell the two apart:
  pulling models of both kinds fit within a few ppm.
- 9 pF on the bench gives the field value (about 19.5 s/day against about
  21 s/day).

**Fix (NCS v3.4.2, 2026-11-23).**

The tag board file of NCS v3.4.2 sets:

```dts
&lfxo { load-capacitors = "internal"; load-capacitance-femtofarad = <17000>; };
&hfxo { load-capacitors = "internal"; load-capacitance-femtofarad = <15000>; };
```

- 17 pF / 15 pF are also the values of Nordic's DK board file for the same
  crystals; the DK build is unchanged by the move.
- Checked in the build: the tag image's `zephyr.dts` carries 17000 and
  15000 fF. The application overlay does not override them.
- Measured at 17 pF (v3.3.0 build with an overlay): +29 ppm on tag 153.
  From their 12 and 18 pF values, tags 70 and 26 should be at about
  +15 … +25 ppm.
- Measured with the v3.4.2 image (no overlay): **+28 ppm on tag 153**,
  **+28 ppm on tag 70**, **+31 ppm on tag 26** (2026-11-23, 59 min and
  12 checkpoints each, NTP-corrected; DK B −9 … −11 ppm as in the earlier
  runs). Tag 153 matches its earlier 17 pF overlay run (+29 ppm); tags 70
  and 26 are slightly above the expectation. Acceptance (< 50 ppm on three
  tags) met.
- HFXO: affects the radio carrier frequency and the HFXO-timed BLE events;
  no bench measurement here. Checked indirectly by the BLE tests (G, I) on a
  tag.

**Move to NCS v3.4.2 (2026-11-23).** What changed for the firmware:

- **Partition Manager**: deprecated in v3.4 and no longer enabled by
  default. The apps enable it explicitly (`sysbuild.conf`; Base:
  `Kconfig.sysbuild`, default y for the non-secure build). The generated
  `partitions.yml` of the beacon (DK, tag), Base and Control builds is
  identical to v3.3.0, so the data on deployed tags stays where it is.
  Devicetree partitions: S18.
- **NVS** moved to `zephyr/subsys/kvss/nvs` and the header to
  `<zephyr/kvss/nvs.h>` (the old header is deprecated and warns); the
  on-flash entry format is unchanged, `nvs_mount`/`nvs_clear` are
  unchanged, the entry validity check is stricter (data must end before
  its entry). Flash written by v3.3 firmware: checked by G10 (update keeps
  the data).
- **Bluetooth controller** fixes that may matter for readouts (B17, F10):
  peripheral connections with latency and a tight supervision timeout,
  after a Connection Subrate Update, and a peripheral missing the first
  packet when the central sends late in the transmit window.
- Zephyr 4.4.2, TF-M 2.3.1, Mbed TLS 4.1.1, Zephyr SDK 1.0.1 toolchain,
  J-Link ≥ v9.82; v3.4 is an LTS branch (5 years).
- Test suite: `NCS_VERSION = "v3.4.2"`; TF-M rejects build paths over
  90 characters, so the west builds of the test suite moved to
  `<drive>:/dsa_west` on Windows.

Downsides and checks before release:

- **Oscillator start-up margin.** It drops with a higher load, so the
  oscillator starts more slowly and is more at risk of not starting
  (cold, weak crystal). It started after every reboot on the bench, at
  room temperature; the DK runs the same crystal at 17 pF. Check: about
  100 power cycles (coin cell) with the v3.4.2 image,
  ideally also cold. Also check what the firmware does if the LFXO does
  not start.
- **LFXO current.** It rises slightly with the load. Check: sleep current
  at 9 and 17 pF with the power profiler (I9).
- **Little headroom.** 18 pF is the top of the range (±650 fF), so a tag
  that runs fast at 17 pF can gain only about 8 ppm more. At 18 pF three
  tags spread over +7 … +21 ppm. The datasheet's CL_LFXO = 6–9 pF limits the crystal's
  rated load, not this setting (see *Datasheet and other boards*).
- **Cause confirmed** by Nordic's own board fix (see above); the DevZone
  question is no longer needed.
- **Postprocessing.** Tags on old firmware keep their drift of about
  +240 ppm and tags with the fix are near zero, so the dating needs the
  firmware per tag and segment. The drift comes from the readout pairs
  (S16 dropped 2026-12-04).

#### Analysis 2026-12-03: an LFXO that does not start

From the code of NCS v3.4.2 and the beacon's `.config`; not measured.

- **Source and fallback.** `CONFIG_CLOCK_CONTROL_NRF_K32SRC_XTAL`, accuracy
  50 ppm. There is no fallback to the RC oscillator: MPSL takes the source
  at build time (`mpsl_init.c`, `m_config_clock_source_get()`).
- **Boot waits without a timeout.** `CONFIG_SYSTEM_CLOCK_WAIT_FOR_STABILITY=y`,
  so MPSL is set up with `skip_wait_lfclk_started = false`: `mpsl_init()`
  (a `SYS_INIT`, priority 40) waits for LFCLKSTARTED. The low-frequency
  clock starts on the RC first and switches to the crystal; the wait ends
  only once the crystal runs. There is no timeout in this path.
- **The watchdog does not cover it.** S2 starts the watchdog in `main()`
  (`beacon_watchdog_init()`), after all `SYS_INIT` levels. A beacon whose
  crystal does not start hangs before `main()`: no advertising, no LED,
  no watchdog, until the battery is taken out.
- **When it matters.** Only at power-on (battery inserted or changed, a
  brown-out): a reset keeps the crystal running. In the field a tag that
  does not start looks the same as a flat battery; at deployment it is
  seen because it does not advertise (class I). A crystal that stops
  later is B6 (parked).
- **Possible protection (not decided):** start the watchdog before MPSL in
  an early `SYS_INIT`, so a hanging start resets and tries again (a cold
  crystal may start on a later try). To check first: that the nRF54L15
  watchdog runs while the crystal has not started (on the nRF52 it
  forces the RC oscillator on), and the interaction with S2's feeding
  (the early start must use the same channel and timeout). A switch to
  the RC oscillator at run time is not offered by MPSL.
- **The B5 power cycles (6.7)** show how often the crystal fails to start;
  this decides whether the protection is needed. **Parked 2026-12-15**
  until then (6.2): no failed start seen; the Zephyr watchdog driver
  initialises after `mpsl_init()` (PRE_KERNEL_1 50 against 40), so the
  protection would have to start the watchdog through its registers.

Related (B6): beacon 15 stopped twice on 2026-08-14 with its uptime
frozen and its radio silent, which fits a 32 kHz clock that did not run
while the chip slept. The bench tests of both items go together.

Postprocessing works with the measured drift (about −21 s/day of timer-zero
time per day of uptime) until this is fixed.

### B6 – Uptime stop without reboot (#24)

Leading hypothesis: LFXO stopped while the chip slept. Steps from #24
(bench test with repeated eco commands, crystal part vs 9 pF). Independent of
the cause, add the guard of S2 (watchdog running in sleep) and a stop
detector: compare the uptime with an independent time base at every wake
(e.g. HFXO-timed radio events or an LFRC-clocked timer) and store a
self-diagnostic record (`clock stop`, start, length) that is read out with
the next readout.

*Bench test 2026-11-30 (20:53–00:54).* Tag 153 with the field firmware
v1.0.0 (NCS v3.3.0, flash erased: motion off as before 2026-08-14 21:00);
DK B with the Control image of 2026-08-14 (broadcast `P_MOTION_ACTIVE = 1`).
Phases: baseline 30 min, command 15 min, quiet 60 min, command repeated
15 min, quiet 30 min, command toggled 1/0 every 60 s for 60 min, quiet
30 min. Watched: every advertisement (a gap > 10 s counts as silence) and a
readout every 10 min (uptime against the PC clock).

- Not reproduced: no silence (240 one-minute windows, at least 93
  advertisements each), 23 complete readouts, the offset uptime − PC
  stayed within 376.4 … 380.2 s, a steady −275 ppm (the clock about 275 ppm
  fast, as in B5 on v3.3.0), with no upward jump.
- The command was received (motion flag in the advertisement) and the tag
  went into eco twice while lying still (uptime 3 627–4 657 s and
  6 462–9 463 s) and came back out; the clock ran through both.
- So a command (first, repeated or toggled) and eco on their own do not
  stop the clock on this tag. Still open: the 9 pF crystal part of 15
  (#24), a longer run (the field stops came about 13 h after boot), and
  the stop detector and S2 as protection independent of the cause.

*Night run 2026-12-01 17:05 – 2026-12-02 08:51.* Same setup (tag 153,
field firmware v1.0.0, flash erased; DK B with the Control image of
2026-08-14), but the first command only after 13 h uptime, when beacon 15
stopped about a minute after it (timer 47 252 s): baseline 13 h, command
15 min, quiet 60 min, toggled 1/0 every 60 s for 60 min, quiet 30 min.

- Not reproduced: no silence (942 one-minute windows), 95 complete
  readouts, none failed; offset uptime − PC from 1 158.3 to 1 145.7 s
  (relative), a steady −222 ppm (fast clock, B5 on v3.3.0); largest step
  between two readouts +1.6 s (resolution 1 s plus connection time), no
  upward jump.
- The command arrived at 13 h uptime (06:06), the tag went into eco while
  lying still (uptime 48 651 – 51 652 s) and came back out; the clock ran
  through it, and through the hour of toggling.
- Together with 2026-11-30: neither the command (first, repeated,
  toggled), eco, nor a long uptime stops the clock of this tag with the
  field firmware. Open: the 9 pF crystal part of beacon 15 (#24),
  temperature or supply conditions of the field, and the S2 watchdog
  (since 2026-12-01) as protection; the stop itself is found from the
  header uptime against the station's arrival time.

*Status 2026-12-02: not reproducible, parked.* Decided: B6 is not
investigated further unless another stop appears in the field or on the
bench. The worktrees of the field images (`D:/dsa_west/wt/v100`,
`ctl0814`) are removed; a new bench run would recreate them from commits
ad420de (beacon v1.0.0) and 2079d24 (Control of 2026-08-14).

#### Analysis (#24, BI 3.4.1, `Postprocessing Method.md` 19.2)

Beacon 15 (period 2) stopped twice on the evening of 2026-08-14, about
21:01–22:04 and 22:36–23:56: no partner recorded it (no advertising, no
scanning), its uptime stood still, and it went on by itself without a
reboot (contacts in RAM kept, uptime continuing where it had stopped; the
timers run on without a drop or gap). Its records after the stops are
dated 8 550 s too early on the period's boot. Repaired since 2026-10-23:
`clock_stop_check.py` finds the stops generically (silent in an active
group, confirmed by the beacon's own records and H1 at the later readouts)
and the dating shifts the records after each stop (3 820 s and 4 763 s;
Method 19.3); before, all records of 15 p2 were marked unreliable. Located against the partners' records: two abrupt stops
(two-stop model 538 matched contacts, slow timer 344, no loss 263), first
between timer 47 252 and 47 259, second at about 49 262; normal running in
between and in the following night (eco session from about 00:00, lost at
most about 30 s). `timer_step_check.py` finds no other such period; 138 of
139 other eco sessions show no loss.

Firmware analysis (2026-10-23, beacon firmware as deployed, NCS v3.3.0):

- All recorded times come from `k_uptime_seconds()`, derived from the
  52-bit GRTC `SYSCOUNTER`. The application never touches clocks, power,
  the system timer or interrupt locking (only delayed work, semaphores,
  sleeps, SAADC and GPIO). No application code can stop the uptime; a
  blocked CPU would not either (the counter runs on the fast clock while
  the CPU is active).
- Button: a press runs a GPIO interrupt, a 40 ms debounce and a 3 s
  delayed work item, stamps a self-report and lights the red LED for 2 s.
  Button P0.00, LEDs P2.08–P2.10, LFXO pins P1.00/P1.01: no shared pin. No
  press at either stop (nearest 91 s before stop 1, about 1 000 s before
  stop 2). Not the cause.
- What fits: the chip asleep while its 32 kHz clock (LFCLK) did not run. In
  sleep the `SYSCOUNTER` runs off the LFCLK; without it no compare event
  fires (kernel and radio), the chip sleeps until the clock runs again and
  then continues as if no time had passed. The end of stop 2 was no motion
  interrupt (eco mode began 230 s later, before the 1 800-s inactivity
  timer could have run out again) and no self-report.
- Clock setup: crystal selected (`CONFIG_CLOCK_CONTROL_NRF_K32SRC_XTAL=y`),
  LFCLK managed by MPSL (`CONFIG_CLOCK_CONTROL_MPSL=y`). The app skips the
  oscillator setup (`CONFIG_NRF_SKIP_CLOCK_CONFIG=y`); TF-M compiles
  Zephyr's `soc/nordic/nrf54l/soc.c` against the app's devicetree and sets
  the LFXO load capacitance from the board (`nrf54l15tag`: internal, 9 pF).
  The hard-coded 15.5 pF variant in TF-M's `nrf54l_init.c` is not used.
- Errata (nRF54L15 Rev 2): 39 (device unresponsive after XOSTART while the
  CPU sleeps) is applied by MPSL; 30 (GRTC at low temperature with HFINT)
  is fixed since NCS 3.0 and irrelevant at body temperature. No erratum
  describes a `SYSCOUNTER` or LFXO stopping in System ON idle. The DevZone
  report on NCS v3.3.0 of a lost GRTC compare event (race in
  `nrfx_grtc_syscounter_cc_abs_set()`) has another signature: the uptime
  keeps running and the system does not recover by itself.
- Context: at 21:00 eco mode was enabled on all participant beacons in the
  Aula by broadcast commands (experiment log). The first reception saves the
  motion parameters (settings write to RRAM in an MPSL timeslot) and starts
  the inactivity timer; later receptions change nothing. Beacon 58 fell
  silent at 21:53 (77 min, inside a group of 28 that stayed together) and
  rebooted before its next readout: not checkable. 88 (last seen 21:01:53)
  had left its group in the Aula before 21:00 and came back among other
  partners: probably no stop. Among the silences that can be checked, the
  clock ran on in almost all (Method 19.3), so a silence alone is no
  evidence of a stop.

Hypotheses:

1. The 32.768 kHz crystal oscillator stopped and started again. A Pierce
   oscillator at a few hundred nW keeps running only while its loop gain
   exceeds 1; leakage across the crystal pins (moisture, condensation,
   residue), a mismatched load capacitance or drive level, mechanical
   shock or coupled noise can drop it below. It restarts on its own when
   the cause goes away. The uniform +240 ppm of all tags (B5) shows
   that their LFCLK does not run at the crystal's nominal frequency, which
   points to the crystal circuit or its configuration as well. The B5
   bench (2026-11-23) confirmed that the LFXO runs on the tags but is not
   loaded as intended at 9 pF; a mis-loaded crystal also has a smaller
   start-up and running margin.
2. A race in the SDK's sleep / clock path (MPSL, GRTC driver) triggered by
   the command handling (flash write in an MPSL timeslot while the radio is
   busy). Weaker: the second stop had no logged command.

Steps:

- Bench test together with B5: read the active LFCLK source and
  `LFXO` status at runtime (done for B5 2026-11-23: LFXO running); measure the LFCLK frequency; a tag sleeping
  with the radio on, `Current Timer` compared with the PC clock every few
  minutes, while the control device broadcasts the same eco-enable command
  (and the opposite) repeatedly; watch whether its advertising stops.
- Ask which commands the control script sent on 2026-08-14 between 21:00
  and 23:00 (and whether again at about 22:36).
- Check the tag's crystal (part, specified load capacitance) against the
  9 pF of the board file.
- If reproducible: a firmware guard (watchdog that runs in sleep, or a
  comparison of the uptime with the HFXO-timed radio events) that stores a
  record of the stop.

### B7 – Contacts out of order (#28)

One unexplained case (105, 2026-08-23 16:39, timer 7 after 778). Candidate
named in #28: the flash flush path (`Contact RAM changed during reserved
flash flush`) appends a block to flash but keeps it in RAM, so the same
contacts are sent twice and out of order. At uptime 778 the flush threshold
cannot have been reached, so check also the boot path (B1: stale flash
content after a clear that failed half-way). Fix: make the flush
transactional (drop the appended block again, or never let RAM change while
a flush is reserved); add a test with an export interleaved with a flush.
With S1 (sequence numbers) such a case becomes detectable on the PC.

#### Analysis (#28, BI 2.1)

Contacts are sent oldest first (flash, then RAM), so their timers do not
fall within a readout. A scan of all 51 466 readouts (2026-10-21) found two
exceptions, both in the same uptime period and not sent in any other readout:

- 68, `dsa_20260822_1818.log` line 253234 (2026-08-22 18:53:55): after timer
  83 772, 15 contacts with timers 21 041–21 062 — not a firmware case: they
  are 55's contacts under 68's ID (logger, change of beacon; relabelled in
  the pipeline, Method 5a);
- 105, `dsa_20260823_1514.log` line 896657 (2026-08-23 16:39:34): after
  timer 778, contacts with timer 7.

They are dated correctly (same boot). The lost-records check takes the
oldest contact of a readout as its start and could miss a gap behind such a
block. Candidate in the firmware: the export or the flash write of
`network.c` handling a block out of order (`Contact RAM changed during
reserved flash flush`).

#### Analysis 2026-12-02: an old block came back

The 105 readout of 2026-08-23 16:39 (`dsa_20260823_1514.log` from line
895 849; uptime 5 351 s, `Contact Count` 5 204) consists of exactly two
parts:

- 804 contacts (one flash block), timers 15 – 778, then
- 4 400 contacts, timers 7 – 5 348: the RAM of the current boot (it began
  about 15:10; the flush threshold was not reached, so no block of this
  boot was in flash).

The 804 are not contacts of this boot: none of them is among the 4 400,
their timers lie on a different 7 s scan grid (15, 22, 36 … against 7, 14,
21 …), and they name other neighbours. They are, record for record, the
first block of 105's boot of 2026-08-13 (about 19:29): read out on
2026-08-14 11:42:01 (that readout broke off after 144 contacts, the next
one 17 s later continued from timer 253 and finished). 105 then rebooted
at least three times (new boots visible on 08-16, 08-19, 08-23); no other
readout in between contains the block. It came back in the first readout
after the reboot of 2026-08-23 and was counted in the header.

Cause: the contact store of 1.0.0 (NVS, `flash_ring_store.c` at ad420de).
A block is an NVS record with id `sequence % block_count`; at boot
`recover_uncommitted_blocks()` takes every record from `next_seq` on whose
stored sequence matches as a new pending block, and `reset_storage()`
(B1: every non-empty store was cleared at boot) set the sequence back to
0. A read-out block whose NVS record was still readable after its
`nvs_delete()` (the delete record lost, or the record restored by the NVS
garbage collection) is taken again as soon as the restarted sequence
reaches its number. Which of the NVS paths it was cannot be shown without
the beacon's console; the result, an old block in front of the RAM, is
what the log shows. Not reproducible on the bench without that state.

Release 2.0 (S22, 2026-11-25) has no NVS and no sequence restart: at boot
`find_newest()` takes the newest sequence of all slots, read-out ones
included, so the sequence only grows, and a retired block stays retired
(retired marker; C1 `c1_retired_blocks_stay_retired_after_reboot`). Two
cases remain where a block is sent again: a reset during a partial export
(progress within a block is kept in RAM only) and a failed retired-marker
write (C1 `c1_marker_write_error_sets_delete_fault_and_block_is_resent`).
Both send the block once more right after its first export, as
duplicates. And since the B1 fix, blocks of an earlier boot are kept and
read out after a reboot, with the timers of that boot in front of the
current boot's contacts: the same pattern as here, but correct data. In
both cases only the export can tell the postprocessing which boot a block
belongs to and whether it was sent before: Q14 (block sequence and boot
number in the export). With the watchdog (S2) resets in the field become
more likely, so Q14 gains weight.

For the postprocessing (not changed here): the 804 records of 2026-08-23
under ID 105 are duplicates of the 2026-08-14 readout and are dated wrong
if taken as part of the 2026-08-23 boot; the earlier analysis above ("dated
correctly (same boot)") does not hold for them.

### B8 – Fake records from truncated data messages (#23)

In `MessageParser._parse_data_message` (and the eco / self-report
variants):

- after an accepted message the next bytes must be `ID` or the end of the
  buffer; otherwise discard the message and resync at the next `ID`
  (wait for at least 2 more bytes before deciding);
- discard a data message whose payload contains a complete embedded message
  (`ID` ⟨id⟩ ⟨flag⟩ … `CR LF`), as found by `base_mislabel_check.py`;
- write a `Discarded: <n> bytes` line for each rejected message, so losses
  are visible in the log.

The permanent fix is the framing of S1. Tests: B3 stream resync (new cases
with truncated messages followed by `Status`).

**Status (2026-11-25).** Solved by the transfer rework instead of a parser
patch: option D, the laptop Base `dsa_station.py` (Q10). There the Bluetooth
stack delivers each notification as one complete message, the ID comes
from the advertisement, and a batch is acked only after it is on the disk;
nothing can be truncated or mixed. Bench result and options in Q10. The
UART path stays as a fallback without this fix; if it is still to be used
in operation after the release gate, the parser checks above (or S1) are
still needed.

#### Analysis (#23, BI 3.2.2)

`MessageParser._parse_data_message` in `dsa_logger.py` reads the count byte,
takes count × 5 bytes and only checks that `CR LF` follows. If bytes of the
message were lost (receive buffer overflow during the internal
postprocessing, 3.2.3), it fills the message up with the bytes of the
following messages, mostly the Base's 7-byte `Status` messages, which end
with `CR LF` as well, so the check passes by chance. The fix of
2026-08-15 13:53 only rejects counts that do not fit a single message.

Reject such messages:

- After an accepted message, the next bytes must be the start of a message
  (`ID`) or the end of the received data; otherwise discard the message and
  resync at the next `ID`.
- Discard a data message whose payload contains a complete embedded message
  (`ID` ⟨ID⟩ ⟨type⟩ ⟨payload⟩ `CR LF`), as found by
  `Postprocessing/base_mislabel_check.py` (T7).
- Long term: a length or checksum field in the Base's UART framing.

### B9 – Port loss

`main()` only catches `RuntimeError`; a `serial.SerialException` from
`in_waiting` / `read` ends the logger with a traceback. The lines written
so far are kept (flush after every message).

Analysis 2026-11-25: the port loss itself loses no data. The port usually
disappears because the DK with the Base is switched off; that stops the
readout, and the beacons keep their records. A production Base does not
start reading again by itself (it waits for a button; autostart is test
only). Data is lost only when the Base reads out again while the ended
logger is not restarted: the DK is switched on again and the button
pressed, or the port drops while the DK stays powered (PC sleep, USB hub
reset, a loose plug). Then every readout until the logger restarts is
acknowledged and deleted on the beacons. That is the case of S17, not a
logger bug.

Decision 2026-11-25: no logger fix (no reconnect); B9 is solved with S17,
later. With S17 the Base reads out only while the logger's `ready` is
fresh, so a logger that ended on a port loss stops the readout within
30 s. Test: B6 `lost_port_is_reported_as_error` stays marked until then;
acceptance with S17: a capture with the port unplugged, no readout while
no logger runs.

### B10, B11 – Logger options

Decode flag 0x03 (`Voltage: <mV>`). Apply `--exclude` / `--omit-*` to
decoded lines as the help text says, or remove the options.
Tests: B1, D1, B3.

### B12 – printk in release builds

`CONFIG_NCS_BOOT_BANNER=y` selects `PRINTK`. Set
`CONFIG_NCS_BOOT_BANNER=n` in the beacon release config. On the Base the
banner and every `printk` go to the **same UART as the binary data** (see
S9). Test: E3 with `--release-build-dir`.

Analysis 2026-11-23 (release tag build on NCS v3.4.2): `CONFIG_NCS_BOOT_BANNER=n`
alone is not enough, Zephyr's own `CONFIG_BOOT_BANNER` (default `y`) then
selects `PRINTK` again. With both off `PRINTK` is gone and the image is
14.5 KB smaller (187 668 → 173 168 bytes of code); the release build has no
UART driver, so the gain is flash and the formatting time of 221 `printk`
calls, not UART current. Fix: both options `n` in `prj.conf`,
`CONFIG_NCS_BOOT_BANNER=y` in the test suite's `hil.conf` (SDK version in the
RTT log), E3 checks both options statically and the release build's
`.config` without `--release-build-dir`. The Base part belongs to S9.

### B13 – Base reads only location tags

`dsa_allowed_adv_names` in `Network_Base_nrf54/src/radio.c` has `"DSA"`
commented out; a Base built from `main` reads out only `DSL` tags. Make the
name filter a Kconfig option (default: `DSA` and `DSL`) and log it at start
(Q6), so a test setting cannot go into the field unnoticed.

2026-11-22: `"DSA"` uncommented, the Base reads `DSA` and `DSL` again. The
configurable filter and its log line come later with a more specific
readout selection. Reanalysis: commented out since 2026-08-15 08:59
(`b992833`); the field Base after that was evidently built from a working
tree with `"DSA"` active (not in git; Q5). An empty list still means "accept
any name". No test covers the name filter (H5, H9 wait for Q11).

### B14 – Scan_New_Tags

`read_tags.py` writes no `physical_id` column, `generate_ids.py` requires
it; `HowTo.md` documents a non-existent `--start-id`. Tests: A3.

### B15 – Foreign data in the storage partitions

Seen in the hardware tests (2026-11-20): after the Nordic LBS sample had run
on DK A, the beacon (flashed without erase) reported 0 contacts after its
boot fill, although the RAM buffer had been filled. A full erase cured it;
the suite now erases whenever the application changes. Cause not analysed;
the mount-erase-retry path of `flash_ring_store_init()` and the B1 clear
path are the candidates. In the field only relevant when a tag is flashed
over another application without erase. Fix: reproduce on the DK (flash LBS,
then the beacon without `--erase`, RTT log), fix together with B1; until
then the production HowTo requires `--erase`. S22 (2026-11-25) removes the
NVS mount and its erase-retry path; foreign data in a partition fail the
block checks and are ignored (C1 `c1_garbage_in_the_partition_is_ignored`).
Recheck on DK A with the LBS sample.

**Rechecked 2026-12-18, fixed (by S22).** DK A: the LBS sample flashed with
erase and run, then the beacon flashed without erase, as on 2026-11-20. The
LBS left 31 796 bytes other than 0xFF in `contact_storage`. hil build (RAM
only): header 500, 500 of 500 synthetic contacts received, `finished`. With
`hil_flash.conf` (30 000 contacts, blocks written over the foreign data):
header 55 728, all received, no corrupted record, contacts 1..30 000 of the
last boot complete; the other 25 728 (32 blocks of 804) are blocks flushed
by the earlier boots of the same run (`west flash` starts the beacon, the
script's flash dump reset it), as S20 intends. Production flashing keeps
`--erase` (clean start); without it, foreign data no longer cost contacts.
Kept checked by G28 (both builds; `hil_flash` drains the blocks of the
earlier boots first, then expects exactly 30 000): green on DK A 2026-12-18.

### B16 – Messages between two connections

Since 2026-08-15 18:43 the Base discards a message that is still in its
output queue when it switches to the next beacon, so that it is not filed
under the wrong ID (BI 3.3.2). The batch was already acknowledged to the
beacon (the ack is sent once the batch is queued), so it is lost. Fix: tag
each queued item with the connection it came from and write it out under
that ID (header first) instead of discarding it, or acknowledge only after
the UART has sent it (S3). Verify first how often it occurs (Base log line
for each discarded item).

### B17 – `finished` lost at the end of a readout

`nus.c` disconnects as soon as the stack reports the `finished` packet sent.
A central on Windows missed it in about 1–3 of 40 readouts (2026-11-22,
DK A), although all data arrived; the cause is below the test code, most
likely the central's stack dropping a notification just before the link
ends. Fix: after `finished`, wait for the central to disconnect, with a
timeout of about 1 s, then disconnect. Check first whether the Base and the
logger see readouts without `finished`. Tests: G13 (100 readouts).

Checked 2026-11-24 with the Base as central (Testsuite H12: DK B as Base
with the new test-only `CONFIG_DSA_BASE_AUTOSTART`, 100 readouts of DK A with
the firmware before the fix): `Transfer complete` in 100 of 100. The loss is
specific to the Windows central; the field gap is a separate item (B19).

Fix (2026-11-24, `nus.c`): after `finished` the beacon no longer
disconnects when the stack reports it sent (`disconnect_when_sent` and
`disconnect_if_drained()` removed). It starts a delayed work item and
disconnects only if the central is still connected after
`CONFIG_DSA_NUS_FINISH_DISCONNECT_TIMEOUT_MS` (default 1000 ms); the
`disconnected` callback cancels it. Correction (2026-11-24, found in the
B19 analysis): only a Base with parsed output disconnects 50 ms after
`finished`; the production Base (`CONFIG_DSA_OUTPUT_FORMAT_RAW`) forwards the
packets without parsing them and does not, so with it the beacon ends the
link after the 1 s timeout and every readout holds the Base 1 s longer. The
Base should end the link itself after it has queued `finished` (see B19).
Tests: the computer central disconnects 50 ms after `finished`; G9 requires `finished` again; G13 (100 readouts) unmarked;
G14 (new) keeps the link open and expects the beacon to end it after about
1 s; H12 (new) counts `Transfer complete` on the Base UART.

### B19 – `Transfer complete` missing in field readouts

In the Postprocessing readout table (field logs from 2026-08) 1359 of the
6169 readouts that delivered all contacts of their `Contact Count` have no
`Transfer complete` line (22 %). The pipeline counts a readout as complete
only with that line, so the uptime model loses those readouts' real-time
bound. Not B17 (H12: 100 of 100 with the Base). Candidates: the transfer
ends after the contacts (self-report or eco export failing, a disconnect
before `finished`), the Base output queue dropping lines with several
beacons, or the UART and logger path (B10, S1). Next step: a Base readout
loop with several beacons and real self-report and eco data, and the Base
log of a field readout without the line. Finding F12.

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
timeout disconnect in 50 of 100, every second readout, not explained). Open: the field condition (a second beacon with data
connected right after) is not reproduced on the bench; whether the fix
removes the field loss is shown by the next field logs.

### B18 – Contact flush slows down as the flash fills

Measured 2026-11-23 on DK A (`hil_full.conf`, 5 boots from an erased flash):
a flush of 804 contacts takes 76 ms up to 106 blocks, 0.7 s at 159, 1.9 s
(max 4.4 s) at 212 and 6.7 s (max 39.7 s) at 238 of 239 blocks. Suspected
cause: each append writes the block and then the metadata record; a block
fills a 4 KiB NVS sector except 16 B, so every append uses two sectors, and
near capacity the NVS garbage collection copies valid blocks from sector to
sector before it finds a stale one. `CONFIG_NVS_LOOKUP_CACHE` is off.
Effect: seconds to tens of seconds of RRAM writes per flush from about two
thirds full (energy), the storage work queue blocked meanwhile, contacts
dropped while the RAM ring is full. Fix direction: no metadata write per
append (block headers carry the data, `recover_uncommitted_blocks()` exists),
or a block that leaves room for the metadata in its sector, plus slack
sectors; storage format and G10 to be kept in mind. Tests: G11 (marked
F11), a flush-time check near full to be added.

Confirmed 2026-11-24 on the store alone (Testsuite F5, F1 target app): 34 ms
per append up to block 119, 127 ms from block 120 (two sectors per append in
241 sectors: the sector ring wraps there), 10.9 s near full and per discard.

Fix (2026-11-24, `flash_ring_store.c`, storage format unchanged):

1. `flash_ring_store_append()` writes only the block record, no metadata;
   one NVS sector per append. A discard writes nothing: the new block has
   the oldest block's slot ID, NVS replaces it, and its garbage collection
   skips the old copy because the pending write has the same ID.
2. Init rebuilds the ring from the blocks written since the last metadata
   save (`recover_blocks_since_meta()`, replaces
   `recover_uncommitted_blocks()`): walk forward from the saved `next_seq`
   while the slot holds exactly that sequence; move `oldest_seq` up to
   `next_seq − block_count` and past missing blocks, recount the entries
   then and reset the partial-export offset (its block is gone). If the slot
   after the saved metadata already holds a newer block (more than
   `block_count` appends since), scan all slots
   (`recover_meta_from_blocks()`). One empty slot followed by the next
   sequence is skipped (power cut between an export's delete and its
   metadata write).
3. Any small record outside the block sectors opens a sector of its own,
   and NVS reclaims sectors strictly in ring order: once the ring comes
   round to unread blocks older than such a sector, the garbage collection
   copies them past it. With the store full every sector holds a valid
   block and one record makes NVS copy every block (9 s on DK A for the
   metadata save at boot); a save per boot below capacity made the G11 fill
   copy from block 237 on. So the metadata is written only by an export:
   boot never writes it (it stays dirty in RAM), `sync` not at capacity (a
   reboot before the next export resends a partial export, as a reboot
   before `sync` always did), and `flash_ring_store_drop()` deletes a
   retired block before it writes the metadata, so the sector NVS reclaims
   for that write holds a stale block.

Remaining, inherent to NVS: the delete and metadata records of an export
that leaves blocks unread sit behind those blocks, so the refill copies
them once when the ring comes round (F5: 3 appends, 11 s for 139 unread
blocks; at most about 20 s for 238). Once per partial export, then fast
again. Avoiding it needs a store without NVS (own ring on the RRAM), a
format change not planned for 2.0.

`CONFIG_NVS_LOOKUP_CACHE` is not needed: a read costs at most 1.5 ms per
block without it (measured), and the cache would cost 1 KB RAM per NVS
instance (about 7.7 KB free).

---

## 2. Stability and performance

| ID | Comp. | Change | Source | Prio | Proto |
|---|---|---|---|---|---|
| S1 | Base, Logger | UART framing v2: length, sequence number, CRC-16 | #23 (long term), BI 3.2.2 | – | **irrelevant: Base / logger retired 2026-12-03** (6.6): no UART between Base and PC; before: ✔ |
| S2 | Beacon | Hardware watchdog | BI 3.4.1, Testsuite F4 | 1 | implemented 2026-12-01, committed (dfcfc7b) (host, E, F incl. F4, G incl. G22, H on DK A/B green); reset 64–65 s after a hang; 2026-12-03: fed once at start (Findings 15: the count runs through a software or debugger reset; G25 saw watchdog resets after boots shorter than the 15 s feed interval), C13, F4, G25 green |
| S3 | Base, Logger | UART hardware flow control (RTS/CTS) | **new**, BI 3.2.3 | – | **irrelevant: Base / logger retired 2026-12-03** (6.6): no UART; the station acks a batch only after fsync |
| S4 | Logger | Reader thread, large receive buffer, no processing in the logger | **new**, BI 3.2.3 | – | **irrelevant: Base / logger retired 2026-12-03** (6.6): UART logger only; the station has no serial reading; before: checked 2026-11-25: cause removed 2026-08-29, residual risk; prio 1 → 2. Large receive buffer done 2026-11-25 (H14, F14, commit ebbf81c); reader thread open |
| S5 | Logger | Millisecond time stamps, taken on arrival, with UTC offset | #22, BI 3.6 | 1 | ✔; implemented 2026-11-30 (UART logger and laptop station; B4, B6, B7) |
| S6 | Beacon | Readout header v2 (boot count, reset cause, discards, version, address) | **new**, #1 | 1 | ✔; slimmed 2026-12-01 for the station (counts and clock-stop field dropped); implemented 2026-12-01, committed (dfcfc7b) (host, E, F incl. F4, G incl. G22, H on DK A/B green); sent after 0x05 |
| S7 | Logger | Raw byte capture next to the log | **new** | – | **irrelevant: Base / logger retired 2026-12-03** (6.6): each station notification is a complete message, the B8 parser fault cannot occur |
| S8 | Base, Logger | Heartbeat lines | **new**, BI 3.2.4 | 2 | ✔; **station only (6.6, 2026-12-03):** no Base heartbeat; implemented 2026-12-15 in the station: `Station: alive, …` every 60 s, always, `Station: resumed, …` after a gap (B7; G16, G23, G26 and a live station run on DK A green), committed (fb73efd); G16, G23, G26 green again with DK B 2026-12-16 (G16 failed once in setup: no fill line after the reset of DK A, right after the laptop had connected again; passed alone) |
| S9 | Base | Console and asserts off the data UART | **new** | – | **irrelevant: Base / logger retired 2026-12-03** (6.6): no Base firmware in operation |
| S10 | Beacon | Checkpoint self-reports and eco sessions per domain | BI 3.1.4 | 3 | |
| S11 | Base | Output drain check includes the item in transmission | **new** | – | **irrelevant: Base / logger retired 2026-12-03** (6.6): no Base output queue |
| S12 | Beacon, Base | "Self-report pending" bit: read out regardless of the level | **new**, BI 2.1 | 2 | ✔; **station only (6.6, 2026-12-03):** beacon bit; the station reads a beacon with the bit regardless of the level; implemented 2026-12-05 (bit 7 of the radio status; host C4, D5, B7, E1–E3, G on DK A incl. G26 green) |
| S13 | Beacon | Physical device ID in the readout header | **new**, BI 3.3 | 1 | ✔; 2026-12-01: the Bluetooth identity address in header v2 (S6) instead of FICR `DEVICEID`; implemented 2026-12-01, committed (dfcfc7b) (host, E, F incl. F4, G incl. G22, H on DK A/B green) |
| S14 | Logger | Logger clock check against NTP, offset in the log | **new**, BI 3.2.5 | 2 | ✔; **station only (6.6, 2026-12-03):** the laptop's clock (station), not a separate logger PC; implemented 2026-12-04 (own SNTP query, no new package; B7; laptop −0.02 s against pool.ntp.org) |
| S15 | Logger | Hourly backup of the logs, disk-full warning | **new** | 3 | |
| S16 | Beacon, Base, Logger | Time sync: the Base advertises UTC, the beacons log (uptime, UTC) pairs | **new**, #21, #24, B5, B6, BI 3.4.3 | – | **dropped 2026-12-04:** not needed with the B5 fix and the station (see S16) |
| S17 | Base, Logger | Base connects and reads out only while the logger reports ready | **new**, BI 3.2.4 | – | **irrelevant: Base / logger retired 2026-12-03** (6.6): built into the station (the logger is the reader); before: ✔ |
| S18 | Beacon, Base, Control, Scan_New_Tags | Flash partitions in the devicetree instead of the Partition Manager | **new**, NCS v3.4 migration (B5) | 3 | **station only (6.6, 2026-12-03):** beacon and Scan_New_Tags only; Base and Control need no migration |
| S19 | Base | A log line for every advertisement received | **new** (Base RTT log, 2026-11-24) | – | **irrelevant: Base / logger retired 2026-12-03** (6.6): no Base; the station's scan sees every advertisement |
| S20 | Beacon | Flush every full block of contacts, self-reports and eco sessions to flash | **new**, BI 3.4.1 | 1 | implemented 2026-11-25, committed 55bdc73 (host tests, E builds green; with S22 all F and G on DK A green, G7 included); RRAM wear checked |
| S21 | Beacon | Periodic flush of partial blocks (about 6 h) | **new**, split from S20 (2026-11-25) | 3 | |
| S22 | Beacon | Flash store without NVS: a ring of slots directly on the RRAM | **new** (G7 on DK A for S20, 2026-11-25), B18 | 1 | implemented 2026-11-25, committed 55bdc73 (host tests, E builds, F and G on DK A green) |
| S23 | Beacon, Station | Readout throughput of the laptop station: ATT MTU 498 (done), parallel readouts | **new** (Q10 bench, 2026-11-26) | 1 | MTU 498 committed 2026-11-26 (b0fcf7f); parallel readouts committed 2026-11-26 (4127178; B7, bench 2 DKs) |
| S24 | Beacon | Full batches across the end of a flash block | **new** (MTU bench, 2026-11-26) | 3 | |
| S25 | Beacon, Station, Base | Several batches per ack (window) | **new** (2026-11-26) | 3 | ✔; **station only (6.6, 2026-12-03):** beacon and station; no Base part |

### S1 – UART framing v2

Today a message is `ID` ⟨id⟩ ⟨flag⟩ ⟨payload⟩ `CR LF`; the logger has to
infer the length and cannot detect corruption. New frame:

```
0xA5 0x5A | ver | len (2) | seq (2) | id | flag | payload | crc16 (CCITT)
```

- `len` makes truncation detectable without guessing (fixes B8 for good);
- `seq` (Base counter, per message) shows every lost message on the PC,
  including whole readouts lost while the logger was stalled (BI 3.2.3,
  3.2.4), which today leave no trace at all;
- `crc16` rejects corrupted bytes instead of producing fake records.

The logger keeps the v1 parser for old logs / old Bases and selects it by the
start bytes.

### S2 – Watchdog

A hung beacon stays silent until its battery is removed (BI 3.4.1). Enable
the WDT (`CONFIG_WATCHDOG`, running in sleep, e.g. 60 s), fed from a work
item that also checks that scanning and advertising run. After a watchdog
reset the beacon records the cause (S6). Test F4 already exists in the
specification.

### S3 – Flow control

The Base confirms a batch to the beacon once it is queued for the UART; the
PC can still lose it (BI 3.2.3). With RTS/CTS the Base's UART blocks when
the PC does not read, the output queue fills, `output_item_submit()` blocks,
the ack is delayed, and the beacon keeps its data (2-s ack timeout) instead
of losing it. Check first that the DK's interface MCU supports HWFC on the
VCOM port; otherwise use a PC → Base `ack` over the UART RX line for each
`seq` (S1) and acknowledge to the beacon only after it.

### S4 – Logger robustness

- read the port in a dedicated thread into a queue; parse and write in a
  second thread, so a slow disk or console never stops the reading; best
  together with S5, which takes the line time in the reader thread;
- request a large receive buffer (`serial.set_buffer_size(rx_size=1 MB)` on
  Windows): **done 2026-11-25** (`UART_RX_BUFFER_SIZE`, commit ebbf81c); the
  driver honours it (H14 below);
- rule for 2.0: no postprocessing, no file scans, nothing that blocks in the
  logger process (the cause of BI 3.2.3);
- keep `flush()` after every message (cheap; a logger that ends loses no
  line the Base has already acknowledged) and add an `fsync` at most once
  per second, in the writer thread only, so it never stops the reading.

Check 2026-11-25. The cause of BI 3.2.3, the internal postprocessing, has
had practically no data since 2026-08-29 19:30. Since then the loop only
reads, parses and writes one line with `flush()`; no console output, no
file scans. Field logs: 239 traces of truncated messages
(`base_mislabel_check_original.csv`, T1/T5/T6/T7) in 8 574 readouts before,
0 in the 32 readouts after; too few readouts to prove the cause gone (at
the old rate about one trace would be expected). Residual risk: any stall
of the loop longer than the receive buffer bridges. pyserial's Windows
default of 4 KB lasts about 0.35 s at 115 200 baud (11.5 KB/s) (measured
with H14: all buffers up to pyserial together about 0.65 s); a virus
scanner on the growing log file, cloud sync of the folder or a fully
loaded PC can stall that long, rarely. PC sleep is not covered by S4 (S17).
Prio lowered from 1 to 2: no loss shown since the cause was removed.

Tests:
- Bench stall test H14 (done 2026-11-25): a readout of 5 000 contacts
  (about 26 KB) while the reader pauses for 0.5, 1, 2 and 5 s. With
  pyserial's default buffer 0 contacts missing after 0.5 s, 816 after 1 s,
  about 2 400 after 2 s and about 4 100 after 5 s (the buffers hold about
  7 KB, 0.65 s of Base output; the Base still acknowledges, so the contacts
  are lost); no fake records. With 1 MB none missing up to 5 s. The large
  buffer is therefore in the logger (finding 14); the reader thread stays
  for longer stalls and S5.
- Class B host tests of the reader / writer threads with a fake input
  source (no message lost or reordered while the writer is slow; Ctrl+C
  ends both threads and writes the queued lines).

### S5 – Time stamps (#22)

Line format `2026-11-17T14:03:25.123+01:00,ID: …`. The time is taken when
the bytes are read (S4 reader thread), not when the line is written, so a
slow writer cannot shift `Current Timer` (BI 3.6). The UTC offset removes the
ambiguous hour at the end of summer time. Resolution and offset are part of
the documented log format v2.

**Implemented 2026-11-30.** Plan and result:

- Format (`dsa_logger.format_timestamp`): ISO 8601 local time with
  milliseconds and the UTC offset of the instant itself
  (`datetime.fromtimestamp(t, timezone.utc).astimezone()`), so the
  repeated hour at the end of summer time gets `+01:00` / `+02:00` apart.
  The file name (`dsa_YYYYmmdd_HHMM.log`) and everything after the time
  stamp stay as they are.
- Arrival time: `ParsedMessage.received_at` (optional, `time.time()`).
  The laptop station stamps every notification in the Bluetooth callback,
  before the queue, the parsing and the write, and the `Status` line at the
  connect. The UART logger stamps each `read()`; every message completed by
  that read gets it (the read with its last byte). `LogOutput` uses the
  write time only for a message without an arrival time.
- Without the S4 reader thread a stall of the UART logger still delays the
  read and so the stamp by the stall: the logger stalls only in the write
  (fsync is in the station only), and with the 1 MB receive buffer no data
  is lost. The reader thread (S4) removes that delay too.
- Documented in `Network_Logger+BT_PC/README.md` (log format v2) and the B
  specification. Postprocessing has to read both formats: chapter 5 (the
  2026 pipeline reads only `YYYY-MM-DD HH:MM:SS` and would reject v2 lines).
- Tests: B4 (format, arrival time over write time, round trip through the
  end of summer time 2026-10-25), B6 (midnight, stamp of the read that
  completed a frame), B7 (the station stamps each notification on arrival).

### S6 – Readout header v2

New `DSA_NUS_FLAG_HEADER_V2` replacing 0x05:

| Field | Size | Purpose |
|---|---|---|
| Current Timer | 4 | as today |
| Contact count | 3 | as today |
| Voltage | 2 | as today |
| Boot count | 2 | a reset is visible directly, not only as a timer-zero jump (BI 3.4.1) |
| Reset cause | 1 | power-on / watchdog / fault / pin (`hwinfo_get_reset_cause()`); tells an S2 watchdog reset from a battery change |
| Contacts discarded | 3 | lost through full storage since the last readout (BI 3.4.2); the B2 bit says only *that* data was lost |
| Clock-stop records | 1 | from the B6 detector |
| Firmware version | 2 | Q5; the station sees which beacons still need an update |
| Identity address | 6 | S13; the beacon's Bluetooth identity address (the key of the ID table) |

24 bytes, one notification. The station writes each field as its own line
(`Boot Count: 12`, …) and the new values into `Last_Beacon_State.log`.

*Slimmed 2026-12-01 (station only, 6.6).* Checked field by field against
the laptop station:

- Dropped: self-report count and eco-session count. They were
  completeness checks against the UART path (B8, BI 2.2); the station
  receives every notification complete and acks a batch only after fsync.
  A loss inside the beacon shows through the discard counter and the
  storage-full bits.
- Kept: boot count, reset cause, contacts discarded, clock-stop records,
  firmware version. Only the beacon knows them; no receiver can see them
  from outside. S2 (reset cause) and the B6 detector (clock stops) need
  the header.
- Device ID (S13): the beacon advertises with its identity address
  (`BT_LE_ADV_OPT_USE_IDENTITY`, no privacy), the chip's static address,
  and takes its table ID from it (`device.c`, `radio_ids.h`). Windows and
  Linux give the station that address, so the station could log it
  without a firmware change, but macOS (CoreBluetooth) hides it behind a
  per-computer UUID. Kept in the header, as the identity address (6 bytes)
  instead of FICR `DEVICEID` (8 bytes): one physical identity for the ID
  table, the scan tables and the log.
- Station only: no Base or UART logger change (they stay on header v1 as a
  fallback and are not updated); the station decodes v1 and v2.

#### Implementation plan: S6 + S13 + Q5 + S2 (2026-12-01)

One change for beacon and station, in this order. Each step ends with its
tests green; one commit per step.

**Step 0 – Bench check: what runs while the 32 kHz clock stops (DK A,
about 1 h).** Decides the clock-stop field and whether S2 also catches
B6. Test image with the watchdog on; over the J-Link stop the low-frequency
clock (`TASKS_LFCLKSTOP`) while the chip sleeps, start it again after
2 min. Questions: does the watchdog keep counting (on the nRF54L it may
run on its own RC clock), does the uptime stand still as in the field,
does the beacon resume without a reset? Outcomes:

- Watchdog keeps counting: a stop longer than the timeout becomes a
  watchdog reset. Boot count and reset cause then show it, and the
  clock-stop field is dropped (a separate detector cannot measure time
  while the clock is stopped).
- Watchdog stops too: the clock-stop field is dropped as well; stops are
  found from the header uptime against the station's arrival time stamp
  (S5) per readout (S16 dropped 2026-12-04). The `clock_stop_check.py`
  method of the postprocessing stays the tool.

Either way the header has no clock-stop field unless step 0 finds a
working detector (then 1 byte, as planned).

**Step 1 – Q5 version.** `Network_Beacon_nrf54/VERSION` (Zephyr app
version, `2.0.0` in development as `1.99.x`), version and git hash in the
boot output. E test prerequisite (the current skip) becomes green.

**Step 2 – S2 watchdog.**

- `CONFIG_WATCHDOG`, timeout 60 s, running in sleep, paused while halted
  by the debugger (`WDT_OPT_PAUSE_HALTED_BY_DBG`, so test halts and B6
  runs do not reset).
- Fed every 15 s by a work item on the system work queue, only if every
  queue answered: a no-op work item posted to the storage and the
  transfer queue in the previous round has run, advertising is on (or a
  connection is up), scanning runs when the mode wants it. A legitimate
  long operation (full readout about 10 s, store init) stays well below
  60 s.
- Test-only hang trigger (Kconfig, refused by E3 in release images) for F4.
- Tests: C (feed only when all checks pass; no feed when a queue hangs),
  E (release image without the trigger), F4 on DK A (reset within 60 s,
  advertising again, flash contacts still delivered).

**Step 3 – S6 header v2 (beacon).**

- `DSA_NUS_FLAG_HEADER_V2` 0x0A, sent instead of 0x05 at the start of a
  readout: timer 4, contacts 3, voltage 2, boot count 2, reset cause 1,
  contacts discarded 3, firmware version 3 (major, minor, patch),
  identity address 6 = 24 bytes plus the flag (plus 1 if step 0 keeps the
  clock-stop field).
- Boot count: settings key, incremented once per boot (one write per
  boot, settings partition as today).
- Reset cause: `hwinfo_get_reset_cause()` at boot, cleared afterwards;
  mapped to power-on / pin / watchdog / fault (lockup, soft reset) /
  other; the value of the current boot.
- Contacts discarded: counter in `flash_ring_store` (`discard_oldest_block()`
  and the RAM overwrite path), cleared after a complete readout (like the
  storage-full bit, B2); RAM only, a reset in between shows in the boot
  count.
- Identity address: `bt_id_get()` (the same address the ID table uses).
- Tests: C (header layout, counter clear only after `finished`, reset
  cause mapping), D (flag and layout shared with the station), G on DK A
  (header v2 in a readout, boot count rises with a reset, discards after
  an overfull store, F1 setup).

**Step 4 – Station.**

- `dsa_logger.parse_payload` decodes 0x0A: the first three lines exactly
  as for 0x05 (`Current Timer`, `Contact Count`, `Voltage`, so the
  postprocessing reads them unchanged), then `Boot Count`, `Reset Cause`,
  `Contacts Discarded`, `Firmware`, `Address`. 0x05 stays (beacons with
  1.x, DK Base fallback).
- `dsa_station.py`: the readout result takes both; `Last_Beacon_State.log`
  gets `boot_count`, `reset_cause`, `discarded`, `firmware`, `address`
  (appended, older files load with the columns empty); the GUI shows
  firmware and a reset or discard as a warning in the beacon table.
- Tests: B (decode, state file, GUI snapshot), G (live readout).

**Step 5 – Docs and gate.** Specs (C, D, E, F4, G, B), `DECISIONS.md`,
`Kurzanleitung.md`, station README; full A–H on DK A/B, F4 included.

Not part of it: the DK Base and the UART logger (stay on header v1 as a
fallback), the postprocessing repo (the new lines are additional; the
pipeline's handling of unknown lines is checked there, not changed here).

Decided as written (2026-12-01): watchdog timeout 60 s; discard counter in
RAM only; version as 3 bytes.

*Results 2026-12-01.*

- Step 0: stopping the 32 kHz clock with `TASKS_LFCLKSTOP` does not
  reproduce B6. With the debugger attached the chip simply runs on; after
  a power cycle without any debug session (DK B) the uptime kept running
  normally for 35 s with the clock reported stopped. The nRF54L keeps its
  time base by other means, so a failing crystal cannot be imitated in
  software; whether the watchdog counts through a real crystal stop stays
  open. As planned, no clock-stop field.
- Steps 1–2: `VERSION` 2.0.0-dev, `version 2.0.0-dev <hash>` at boot. Watchdog
  `beacon_watchdog.c` (wdt31, 60 s, fed every 15 s while the storage and
  transfer queues answer and advertising runs). Hang over `hg` on DK B:
  reset after 64 s; F4 on DK A: 65 s, flash contacts kept.
- Step 3, changed against the plan: the beacon sends 0x05 as before and
  header v2 (0x0A) right after it. The DK Base writes an unknown flag as a
  `DEFAULT` line, so with 0x0A alone a Base fallback readout would have had
  no `Current Timer` for the postprocessing. One notification more per
  readout.
- Step 4: `dsa_logger.parse_payload` decodes 0x0A into the five new lines;
  station result, summary, `Last_Beacon_State.log` (5 columns) and GUI
  (last reset and discarded contacts marked).
- Tests: host 1 483 passed (C 305 with C13, C14 and a C1 case; A1, B1, B7
  new cases); E 30; F 6 (F4 included); G 24 (G22 included); H 16 (the DK
  Base reads beacons with header v2 as before).

### S7 – Raw capture

Write every received byte also to `dsa_<start>.bin` (append-only). A parser
bug like B8 can then be fixed afterwards by re-decoding instead of
reconstructing fake records. Costs about the same disk space as the log.

### S8 – Heartbeat

- Base: every 60 s a `Base alive` message with its uptime and mode (level,
  single-beacon target, see Q6); shows a running Base and logger in the log.
- Logger: every 60 s without data a `Logger alive` line.

A gap without heartbeats is then a logger or Base outage, not "no beacon
read out" (BI 3.2.4).

#### Implementation plan (2026-12-15, station only)

**Done 2026-12-15** as planned, committed (fb73efd): host suite green
(B7), G16, G23, G26 on DK A green; a live station run against DK A
(heartbeat 20 s for the test) logged `alive` lines with the right counts
(7 readouts, 500 contacts) and the verdicts `CHECK: reset software` on
the first readout of the boot, `OK` on the following ones.

Decided 2026-12-15: the heartbeat is written **always**, every **60 s**,
not only without data (an outage is simply a missing heartbeat; 1 440
lines a day).

- **Line:** `Station: alive, <state>, readouts N, contacts N, connection
  failures N` through `log_station()` (line format and fsync of Q6 / S14);
  the counts are those since the previous heartbeat. State: command line
  `running, links 1/3`; GUI `running | stopping | stopped, links 1/3, in
  range 42`, so an operator stop is told from an outage; a scanner error is
  appended (`, scanner error: …`). The GUI writes it while stopped too.
- **Sleep or hang:** more than 2 × 60 s of wall-clock time since the last
  heartbeat: first `Station: resumed, no heartbeat for N s` (wall clock,
  since `time.monotonic()` may or may not count a sleeping laptop on
  Windows).
- **Code:** class `Heartbeat` in `dsa_station.py` next to `ClockCheck`: a
  `run()` task started and cancelled with the clock check (command line
  `main`, GUI `run_gui`); `run_station` and the GUI's `_readout` count
  readouts, contacts and connection failures into it; the state text comes
  from the entry point. A failed write (disk) is reported on the console,
  the heartbeat goes on.
- **Postprocessing (§5):** the v2 parser skips or reads `Station: alive` /
  `Station: resumed`; a station outage is a gap of more than about 2 min
  between heartbeats.
- **Tests (B7, host only):** a line every interval with its counts (reset
  after each line), the `resumed` line after a wall-clock jump, no line
  after cancel, the GUI line while stopped, both `main`s start it.

### S9 – Base console

`CONFIG_UART_CONSOLE=y` puts `printk`, the boot banner and assert/fault
output on the data UART, outside `uart_output_mutex`. A message printed
from another thread can land inside a binary frame. Route the console to
RTT (as `LOG` already is) or disable it; send the "ready" text as a framed
message.

### S10 – Duplicates from deferred bookkeeping

DECISIONS 2026-08-03 defers the checkpoint to the end of the export to save
flash writes; a reset in between resends confirmed self-reports and eco
sessions (BI 3.1.4). These domains are small: checkpoint after each domain.
Keep the deferral for contacts. With S1 duplicates are also easier to spot.
Since S22 (2026-11-25) export progress within a block is not written at
all, a whole block is retired by its marker once delivered: a reset during
an export resends at most the rest of one block per domain (64
self-reports, 16 eco sessions). Q14 makes them exactly removable; S10 may
then be closed.

### S11 – Output drain

`output_queue_is_drained()` is true as soon as the last item has left the
queue, while the output thread may still be transmitting it. Add an
in-flight flag so the next readout's header is never queued behind it.

### S12 – Self-reports read out promptly

Today a beacon is read out only when its contact count reaches the Base's
level (BI 2.1), and its self-reports wait with it. A participant who
presses the button while few contacts are stored may not be read out for
days. Add a `self-report pending` bit to the status byte of the
advertisement, set while unconfirmed self-reports are stored. The Base (DK
or laptop, Q10) reads a beacon with this bit set regardless of the level.
Since the bit clears after the confirmed export, a beacon is read out only
once per self-report. Tests: C-class (bit set / cleared), H-class (Base
reads a level-0 beacon with a pending self-report).

#### Implementation plan (2026-12-05, station only)

**Done 2026-12-05** as planned: host suite (C4, D5 new, B7), E1–E3,
G on DK A incl. G26 green; `DECISIONS.md` 2026-12-05.

- **Bit:** bit 7 of the advertised radio status byte (reserved until now;
  firmware 1.x sends 0), `RADIO_STATUS_SELF_REPORT_PENDING` in
  `shared/common_include.h`. The network status byte has no free bit
  (level, battery, eco).
- **Beacon (`self_report.c`):** `self_report_update_pending()` sets the bit
  while `self_report_get_count()` (RAM and flash) is above 0 and schedules
  an advertisement update when it changes. Called after a stored self-report,
  after `self_report_export_commit()` (a partial commit leaves it set) and at
  the end of `self_report_init()` (reports kept in flash across a reboot;
  before `radio_init()`, so the first advertisement carries it). No change to
  the export, the header or the flash layout.
- **Station:** `should_read()` reads a beacon whose level reaches `--level`
  or whose bit 7 is set; `--target`, the deactivated and the busy filters
  still apply. The report line names the reason (`self-report pending`);
  `STATUS_BITS` gets bit 7 (GUI, `Last_Beacon_State.log`).
- **Tests:** C (set on push, clear after the full commit, kept after a
  partial commit, set at boot from flash; advertised byte), D (bit in the
  station matches the firmware), B (`should_read`, state decoding with 0x80),
  G on DK A (synthetic self-report build: the station at level 3 reads the
  beacon at a lower level, bit clear after the readout, no second readout).
- **Edge cases, no extra code:** a button press during a readout after the
  self-report export sets the bit again (read at the next scan); an aborted
  readout commits nothing, the bit stays and the station retries; a full
  self-report store keeps the bit, the loss is bit 2 as before.

### S13 – Device ID in the header

The log carries only the table ID. Exchanged tags, the 0–9 / 48–57 ID
defect and the ID mapping in the postprocessing all follow from that
(BI 3.3). Add the beacon's Bluetooth identity address (6 bytes; the key of the ID
table in `radio_ids.h`) to header v2 (S6); the station writes
`Address: XX:XX:XX:XX:XX:XX`. Decided 2026-12-01 instead of FICR
`DEVICEID`: the address is the identity every table already uses; the
station cannot take it from the connection on macOS (S6). Every readout then names its physical tag, independent of
the ID table and of a mislabelling on the way.

### S14 – Logger clock check

All line times depend on the PC clock (BI 3.2.5), and nothing in the log
shows whether it was right. At start and every hour the logger queries an
NTP server (`ntplib`, or `w32tm /stripchart /dataonly /samples:1` without
a new dependency) and writes `Logger clock: offset +0.012 s (pool.ntp.org)`.
It warns on the console above 1 s and writes `Logger clock: no NTP` when
offline, so an unchecked period is visible too. With the laptop Base (Q10)
this covers the whole time chain from the beacon to the log.

### S15 – Backup and disk space

The logs exist on one disk only. Copy the current files every hour to
`--backup-dir` (USB stick or network share) and warn on the console and in
the log when free space on either drops below 1 GB. Low priority: it
protects against a disk failure, not against a design error.

### S16 – Time sync: the Base advertises UTC, the beacons log it

**Dropped 2026-12-04.** With the B5 fix (+28 … +31 ppm) a beacon's clock
runs ahead by 12–13 s in 5 days and 44–48 s in 18 days (before the fix,
about 240 ppm: 104 s and 6 min). Every readout already gives an (uptime,
UTC) pair: the header uptime (1 s) with the station's arrival time stamp
(S5, ms); two readouts give the drift, the residual error after the
correction is about 1–2 s, the resolution of the contact times. Without
the Base and the laptop advertising (Q17) the pairs between readouts are
gone anyway; time over the connection would only repeat the readout pair.
Kept: S14 (laptop clock against NTP), since every pair rests on the
laptop clock. The text below is the plan as it was.

Today the beacon timer is linked to real time only at readouts, and the
postprocessing reconstructs timer zero from them (drift B5, clock stops B6,
late line times). Instead the Base advertises its UTC time and every beacon
that hears it logs the pair (own uptime, received UTC).

**Base.**

- Gets UTC from the logger over the UART: `time <unix seconds>.<ms>` at
  logger start and every 10 min (the logger PC's clock, checked against NTP
  by S14). The Base keeps it on its own uptime in between and writes
  `Base time: set <utc>, offset <ms> to the previous value` to the log.
- While it has a valid time, advertises a non-connectable time
  advertisement once per second, also while scanning and while connected to
  a beacon (multi-role):
  - name `DSB`
  - manufacturer data: marker, UTC seconds (4 bytes), milliseconds
    (2 bytes), Base ID
- Without a valid time (no logger since boot) it does not advertise one.

**Beacon.**

- Accepts the time advertisement from the Base's address. The Base goes
  into `radio_ids.c` like the beacons, so the scan accept list lets it
  through. Without that, it needs the "accept from any address" of Q10.
- Stores a record (own uptime in ms, received UTC, Base ID, RSSI) at most
  once per 10 min, in a new small storage domain:
  - RAM ring and flash, like the eco log
  - read out after the eco sessions with a new flag (`DSA_NUS_FLAG_TIME_REF`)
- Eco tags hear it during their scan bursts; with a 300 s burst period a
  record every 10 min is still reached.

**Logger and postprocessing.**

- The logger decodes the new flag as `Time reference: uptime <ms> UTC <utc>
  Base <id>`.
- The postprocessing uses the pairs as anchors:
  - the drift becomes a straight-line fit per tag and segment (B5)
  - a clock stop shows as a jump between two pairs (B6)
  - the dating no longer depends on the line time of a readout

**Accuracy.**

- The advertisement's transmit time is known to a few milliseconds.
- Logging at most every 10 min gives about 6 × 24 pairs per day. Over one
  day that pins the drift to well under 1 ppm.

**Tests.**

- C (beacon): parsing, rate limit, storage domain, readout
- D (contract): advertisement format, Base and beacon
- G: readout with records
- H: DK B as Base sends the time; DK A logs pairs; drift against the PC
  over 1 h (replaces the seconds-resolution F3 for B5)

**Dependencies.** Only the Base and the beacon change; no laptop Base is
needed. On the laptop path (Q10) the laptop sends the same advertisement.
It complements, but does not replace, the bench fix of B5.

### S17 – Readout only while the logger is ready

Today the Base reads out and acknowledges as soon as a button is pressed,
whether or not a logger is running: the beacon then deletes the data
(BI 3.2.4). Instead:

- the logger sends `ready` over the UART RX line at start and then every
  10 s while it writes the log;
- the Base starts a new connection only if the last `ready` is younger than
  30 s, and logs `Base: waiting for logger` otherwise;
- if `ready` lapses during a readout, the Base sends no further ack and
  disconnects; the beacon keeps the unacknowledged data (2-s ack timeout)
  and is read out again later;
- the logger writes a `Logger: ready` line when it starts, so the log shows
  the gate.

The per-batch PC ack of S3 is the stronger form (no ack to the beacon before
the PC has the batch); S17 is the simple first step and uses the same RX line
as Q6. On the laptop path (Q10) the logger is the Base, so the gate is
built in.

### S18 – Devicetree partitions instead of the Partition Manager

NCS v3.4 deprecates the Partition Manager and no longer enables it by
default; it stays supported on the v3.4 LTS branch and is removed from the
NCS main branch by the end of 2026. For the move to v3.4.2 (B5) the apps
enable it explicitly (`sysbuild.conf`, Base: `Kconfig.sysbuild`), so the
flash layout stays exactly that of v3.3 (`Network_Beacon_nrf54/pm_static.yml`).

Before moving past the v3.4 branch:

- describe the same layout as devicetree partitions (board overlay per app):
  TF-M secure image and storage, app, `contact_storage`,
  `self_report_storage`, `settings_storage`, `eco_log_storage`, the reserved
  FLPR area; same addresses and sizes, so the data on deployed tags stays
  where it is;
- drop `pm_static.yml`, `CONFIG_PM_PARTITION_SIZE_*` and
  `SB_CONFIG_PARTITION_MANAGER=y`;
- check: generated partition addresses equal to the v3.3 `partitions.yml`,
  E1/E2, F1, G7, G8, G10 (flash survives an update from 1.0.0 and from the
  Partition Manager build), I6 on a tag.

The same code area as B1 and B15, so not combined with other flash changes.

---

### S19 – Base logs every advertisement

`scan_recv()` logs `DSA beacon detected: id=<n>` (`LOG_INF`) for every DSA
advertisement: 322 of 458 RTT lines in one minute on the bench with two
beacons in range (2026-11-24); in operation with dozens of beacons far
more. The log goes to RTT in blocking mode with nobody reading it. Check
what this costs the Base (log thread, dropped messages, scan callback
time) with many beacons; likely fix: `LOG_DBG`, or log only the beacon
that is connected. Related: S9, B19 (a busy Base is the field condition
there).

### S20 – Flush every full block to flash

Contacts are written to flash only when the RAM buffer holds 23 700 of its
24 000 records (`CONFIG_DSA_NETWORK_FLUSH_THRESHOLD`), self-reports at 254
of 256, eco sessions at 63 of 64. Between two readouts almost everything is
therefore in RAM only, and any reset (battery contact, brown-out, crash,
and from S2 on every watchdog reset) loses all of it (BI 3.4.1). With B1
fixed the flash survives a reset, so the data only has to get there
earlier.

**Decided 2026-11-25, implemented 2026-11-25** (committed 55bdc73 with S22; the regression run on DK A found G7 failing with NVS near full; with S22 G7 and all F and G on DK A green, 2026-11-25):

1. **A full block goes to flash at once.** As soon as RAM holds one block
   (contacts 804 = `NETWORK_STORAGE_BLOCK_CONTACTS`, self-reports 64 =
   `SELF_REPORT_STORAGE_BLOCK_ENTRIES`, eco sessions 16 =
   `ECO_LOG_STORAGE_BLOCK_ENTRIES`), it is written to flash. A reset then
   loses at most one block minus one record. Full blocks only, so no flash
   capacity is lost. The periodic flush of partial blocks is not part of
   S20 (S21).
2. **Flash full: RAM fills.** When all flash blocks hold data (contacts
   239, self-reports 4, eco sessions 4), nothing is flushed and new records
   stay in RAM.
3. **RAM full too: the oldest flash block is overwritten.** When RAM
   reaches the flush threshold (the current values 23 700 / 254 / 63, so a
   flush in progress does not fill the last RAM slots), one block goes from
   RAM to flash and replaces the oldest flash block (as today when the
   flash is full: `discard_oldest_block()`, `Discarded <n> ... entries
   (storage full)`, storage-full bit, B2). Then RAM fills again up to the
   threshold, the next oldest flash block is overwritten, and so on. The
   oldest records are lost, the newest kept; the readout order (flash
   oldest first, then RAM) stays.
4. **Not during a readout.** No flush while a central is connected; a
   block that becomes due waits until the link ends (keeps export and
   flush apart, B7). Before S20 only an export reservation
   (`contact_export_source`) blocked the flush, so a flush could run
   between two packets of a readout; with blocks every 804 contacts that
   would happen often, so the whole link now blocks it
   (`network_set_link_active()`, `self_report_set_link_active()`,
   `eco_log_set_link_active()` from `nus.c` on connect / disconnect).

Consequence of 2 and 3: while the flash is full the newest records (up to
23 700 contacts) are in RAM only, and a reset loses them. Accepted
(decision 2026-11-25); with readouts every day or two the flash is never
full (239 blocks = 192 156 contacts, about 8 days at the field mean).

Implementation. Contacts (`network.c`):
`network_schedule_flush_if_needed()` and `network_flush_handler()` use a
flush level of `NETWORK_STORAGE_BLOCK_CONTACTS` while the flash has a free
block and `CONFIG_DSA_NETWORK_FLUSH_THRESHOLD` while it is full; the flash
state comes from a new `network_storage_is_full()` (`flash_ring_store`:
`pending_blocks >= block_count`). After an export the flush is rescheduled
(already before S20) and the flash state is refreshed after a flash
export, so RAM blocks move into the freed space once the link has ended.
The flash state is cached (`contact_flash_full`) and refreshed only on the
storage work queue and after a flash export, because contacts are
recorded from the radio context. An unreadable store counts as full (flush
only at the threshold, as before S20).
Self-reports and eco sessions (`ram_log_ring.c`): the same rule with the
ring's `flush_batch` as the normal level and `flush_threshold` when the
store is full (an `is_full` callback in `ram_log_ring_config`). The paced
synthetic fill (`development_validation.c`,
`network_development_validation_flush_due()`) follows the new level. The
storage format stays the same (no `NETWORK_STORAGE_VERSION` change, no
migration).

**RRAM wear** (checked 2026-11-25). The nRF54L15's RRAM is specified for
10 000 writes per 128-bit word line (typical; Nordic gives no minimum, and
a Nordic engineer noted the nRF54L15 value may differ from other parts);
every write rewrites the whole word line. A contact block fills one 4 KB
sector; NVS writes the 241 sectors of `contact_storage` in turn, and the
erase of a sector is itself a write on RRAM, so about 2 writes per word
line per round: about 241 x 10 000 / 2 = 1.2 million blocks before the
rated endurance. With S20 every contact is written once (one block per
804). Field logs 2026-08-12 to 08-30, 167 beacons with at least 3 days,
contacts divided by the calendar days between first and last readout:

| Beacon | Contacts / day | Blocks / day | Expected endurance |
|---|---|---|---|
| Mean | 24 700 | 31 | about 39 000 days (100 years) |
| Median | 21 700 | 27 | about 45 000 days |
| 90th percentile | 46 500 | 58 | about 21 000 days (57 years) |
| Busiest beacon | 65 000 | 81 | about 15 000 days (40 years) |
| Busiest single day (216 000) as a permanent rate | - | 269 | about 4 500 days (12 years) |

The 2-sector partitions (self-reports, eco sessions) see far less: about
1.8 self-reports per beacon and day in the field, at most a few writes per
word line per week. Even at a tenth of the rated endurance the busiest
beacon lasts about 4 years; the battery, not the RRAM, limits a beacon.

Still to check: energy and duration of a block write on the tag (I class),
and the B18 residual (one compaction after a partial export becomes more
likely with more blocks in flash).

Tests:
- Host (C3 contacts, C4 self-reports, the eco tests): a block is flushed
  at 804 / 64 / 16 records while the flash has a free block; with the
  flash full no flush below the threshold; at the threshold one flush that
  discards the oldest flash block and sets the storage-full bit; no flush
  while a central is connected; after a (partial) export the RAM blocks
  move to the freed space; readout order oldest first across flash and
  RAM.
- Existing expectations of the 23 700 rule to adapt: C3,
  `synthetic.flushed_contacts()` and the G tests built on it (G7, G8, G11,
  F5), `hil_flash.conf`.
- DK A (G): a reset after 2 000 synthetic contacts keeps 1 608 (two
  blocks); G11 (full storage) still shows the storage-full bit and level 7.
- Class I: power cut on a tag.

Related: S2 (a watchdog reset should not cost the data since the last
readout), S21, S10, B7, B18.

### S21 – Periodic flush of partial blocks

Not part of S20 (decision 2026-11-25), noted for later. In addition to
S20 a flush when the oldest record in RAM is older than
`CONFIG_DSA_NETWORK_FLUSH_INTERVAL_S` (proposal 6 h), so a beacon with few
contacts does not keep them in RAM for days; the same rule for
self-reports and eco sessions. Each such flush writes a partial block, and
a block takes a whole slot (S22; the whole block is written, padded): the
interval bounds the lost capacity (6 h: at most 4 slots per day of 242)
and the extra wear (at most 4 block writes per day, small against the S20
rates above). At the field contact rates a block is full after about
45 min, so the rule matters only for quiet beacons and for self-reports
and eco sessions (64 / 16 per block). Not during a readout, as S20.
Tests: host test of the age rule; DK A: a reset 6 h after a few contacts
keeps them.

**Implemented 2026-12-22** (host tests only; no DK on this machine, DK A
recheck still open). Made runtime-configurable rather than a fixed
Kconfig-only value, decided at 12 h default instead of the 6 h proposal:
`P_NETWORK_FLUSH_INTERVAL_S` (network.c, default
`CONFIG_DSA_NETWORK_DEFAULT_FLUSH_INTERVAL_S` = 43200 s), persisted and
migrated like the other network parameters (`network_params_save/load`,
record size 3 -> 5). Contacts compare the oldest RAM entry's own embedded
uptime against `k_uptime_seconds()` (mod 2^24, guarded against deltas
≥ 2^23 so this can't misfire - matters only for the synthetic test helper,
which embeds uptimes unrelated to the simulated clock). Self-reports and
eco sessions share the same setting through a new optional
`ram_log_ring_config.get_flush_interval_s` callback and track the age of
their own oldest entry by push time instead (`oldest_push_uptime_s`),
since `ram_log_ring` only ever sees opaque entry bytes; both storage
configs (`self_report_storage.c`, `eco_log_storage.c`) dropped their fixed
`flash_ring_store_config.flush_batch` to 0 so a shorter-than-usual append
is accepted, same as contacts. A periodic poll (every 300 s, one per ring
plus one in network.c) catches the case where no new push would otherwise
retrigger the check. C2 (ram_log_ring), C3 (network) test the age rule and
the migration; C4, D4 (parameter table) updated for the new parameter.

### S22 – Flash store without NVS

Found with S20 (2026-11-25): G7 (20 resets at random moments of the boot
fill, then a readout) failed on DK A twice in a row. The RTT log with debug
output showed:

- after the resets 238 of 239 blocks held data, the store did not count as
  full;
- the one append of the next boot, into the last free block, took well over
  15 s (the fill's 2 s wait for it ran out, a first connection meanwhile
  ended on the 5 s idle timeout);
- in the readout the packet that completed the first block (delete of the
  block and metadata write) blocked again until the idle timeout ended the
  connection: 804 of 215 352 contacts delivered.

Cause (consistent with all observations, not measured directly): a block
fills a whole 4 KiB NVS sector; a reset during a write leaves a torn
sector that takes space; with such remains NVS is full at 238 blocks,
before `flash_ring_store` counts the store as full and discards its
oldest block, so the next write makes the NVS garbage collection copy valid
blocks one after another (B18 behaviour). Before S20 G7 never got there
(a few blocks per boot); with S20 the flash fills block by block, and
"nearly full" becomes the normal state in the field. B18's own remark
already named a store without NVS as the way out of its remaining
compaction.

**Decided 2026-11-25, implemented 2026-11-25** (not committed). What the
store really needs: contacts survive a reset; the readout delivers what was
not read, oldest first; what was read does not come again (not in bulk);
when full the oldest is overwritten and the Base learns it (B2); a power cut
during a write destroys at most the block being written; little wear;
nothing blocks for more than tens of milliseconds. NVS is a key-value store
for flash that must be erased before writing and moves valid data when it
reclaims space. The store has only a sequence of equal blocks, and the RRAM
of the nRF54L is written over directly (`no_explicit_erase` in the driver).
So `flash_ring_store.c` keeps its interface (append, peek, drop, sync,
count, is_full) and drops NVS:

1. **Slots.** The partition is an array of equal slots; block *s* goes to
   slot *s* mod *n*. A slot is the block (20 B header + entries, padded to
   the 16 B RRAM write unit) and a 16 B *retired marker* behind it.
   Contacts: 804 per block as before (the S20 thresholds stay), block
   4 048 B, slot 4 064 B, **242 slots** in 0xf1000 (239 with NVS);
   self-reports 34 slots of 64, eco sessions 56 slots of 16 (each 4 with
   NVS).
2. **Header.** Magic, version, entry count, sequence, flags, boot number,
   CRC-32 over header and entries. A torn block fails its CRC and is
   ignored. Flag *loss*: this block, or one written before it since the
   store was last drained, replaced a block that had not been read out.
   Boot number: the newest block's + 1 at init, no write of its own; the
   entry times are uptimes of that boot. Not exported yet (Q14).
3. **Retired marker.** Written once, when the Base has acknowledged the last
   entry of the block. It names the block's sequence (a marker of an
   earlier block in the slot does not count) and ends in a constant, so a
   marker torn by a power cut never reads as valid.
4. **No metadata record.** Init reads every slot header, takes the newest
   sequence as the write position (a torn newest block is written again
   under its sequence), and counts the unbroken run of intact, unretired
   blocks below it as unread. The storage-full bit is set at init while an
   unread block carries the loss flag, so it survives a reboot until the
   store is drained, as before; a store at capacity without a loss is full
   (S20) but not reported. Boot writes nothing.
5. **Progress within a block in RAM only.** Every acknowledged packet moves
   a RAM offset; `sync` writes nothing. A reboot in the middle of a block's
   export resends the rest of that block: at most 804 duplicate contacts
   (64 self-reports, 16 eco sessions), and only in that case. The pipeline
   has to drop them; exact with Q14, until then by comparing records.
6. **Writes.** An append is exactly one write of one slot (about 30 ms for
   a contact block), a discard when full is the overwrite itself, a retired
   block one 16 B write. Nothing is ever copied, so nothing grows slow near
   full. Each 16 B line is written once per round of the ring (the marker
   line once more), about half the wear of NVS (erase + write per round,
   plus the copies); the RRAM budget of S20 roughly doubles.

Migration: none. The format version changes (contacts 6, self-reports 4,
eco sessions 2); a beacon updated from 1.x finds no valid block, ignores
the old data and overwrites it, without a fault bit. **Every beacon is read
out completely before the update to 2.0** (decision 2026-11-25; Q9 puts it
into `Kurzanleitung.md` / `Production_HowTo.md`). G10 checks for a format
change: no fault bit, the new contacts complete, none of the old ones read
back; for updates within 2.x it still checks that the data are kept.

Also affected: B15 (the NVS mount-erase-retry path is gone; foreign data in
a partition is ignored like a torn block, C1), S10 (partial export progress
is no longer written at all; duplicates after a reset are bounded to the
rest of one block per domain), S21 (a partial block takes a whole slot).

Tests: C1 rewritten against an RRAM fake (`fakes/fake_flash.c`: 16 B write
unit, no erase, writes counted per line, a power cut tears the interrupted
write): one write per append, boot and sync write nothing, torn newest
block, torn overwrite when full, torn marker, loss flag across reboots,
boot number, wear (each line once per round), power cut at every write in
three configurations against a model of the unread blocks. F1 on the
target: slots written over without erase three times round, full contact
store, reboots with partial export; F5: no compaction any more after a
partial export (every append ≤ 250 ms). G7, G8, G10, G11, G15 on DK A.

Status 2026-11-25: host tests green (C1 42 cases, all C, 1 295 in total);
E builds green (27 passed, 2 skipped); DK A 2026-11-25: F and G green
(26 passed, 2 skipped for missing prerequisites). F5: every append ≤ 29 ms
up to full and across 5 boots, init with a full store 184 ms; G7 green;
G8 29 748 timers twice; G10 format-change branch green; G11 242 blocks.

### S23 – Readout throughput of the laptop station

The readout is stop-and-wait: one notification, then the ack after fsync,
two connection intervals of 15 ms per batch (Windows). Bench results in Q10.

1. **ATT MTU 498 – done 2026-11-26** (b0fcf7f): the beacon offers the MTU
   it could already send (`CONFIG_BT_BUF_ACL_RX_SIZE=502`, four TX buffers
   instead of ten for the RAM). 98 instead of 48 contacts per batch: 2 720
   instead of 1 479 contacts/s. The DK Base stays at 247 (UART). Tests A1,
   G4, G18; DECISIONS 2026-11-26.
2. **Parallel readouts – done 2026-11-26.** `dsa_station.py --parallel N`
   (default 3; GUI setting in Q15): the scan runs while a link is free and
   picks one beacon at a time; a beacon is never on two links at once and
   is read again only from an advertisement received after its last
   readout ended (the beacon updates its data level with every acked
   batch, so that advertisement is current). All links write into the one
   log; each batch is written and synced in one step, every ack follows the
   sync of its own batch; a stop ends all links, unacked batches stay on
   the beacons. Tests: B7 (8 new cases with overlapping fake links, every
   line once and in order per ID, stop in the middle, real log file).
   Bench with MTU 247 before: two links about 3 000 contacts/s in 4 of 6
   runs, about 2 000/s in 2 of 6; three links about 4 060/s for 3 s.
   **Bench with the station, MTU 498, 2026-11-26** (DK A and DK B, 65 535
   contacts each, two rounds; wall time from the start to the last
   readout end):

   | `--parallel` | Contacts/s (round 1, 2) | Per link |
   |---|---|---|
   | 1 | 2 552, 2 622 | 2 680–2 760 |
   | 2 | 4 094, 3 462 | 2 760 + 2 090; 1 880 + 1 820 |
   | 3 (scan running for the free third link) | 4 686, 4 384 | 2 520–2 560 |

   All 12 readouts finished, no notification rejected, no batch unacked;
   in every run the contact lines per ID in the shared log equal the
   contacts of the readout results. The scan for the free link does not
   slow the two others. Open (6.2): why one of two links sometimes runs at
   about 1 850/s instead of 2 700 (seen with MTU 247 too; interval 15 ms),
   and a test with more beacons in range than links.

Why: with many beacons in range one link cannot keep up. Estimate for 150
beacons all within −80 dBm of each other: 1 900–3 500 contacts/s are
recorded (every advertisement in the 120 ms scan window every 7 s is a
contact; fewer records would be the encounter summaries of chapter 7), one link reads about 1 500 (MTU 247) or 2 700 (MTU 498);
stores fill in 2.6–4.6 h and then discard their oldest contacts.

### S24 – Full batches across the end of a flash block

With MTU 498, 81 of the 733 batches of a full readout carry only 20
contacts: the export does not cross the end of a flash block (804 = 8 × 98
+ 20). Filling the batch from the next block saves about a tenth of the
readout time. Beacon only (`network_contact_export_begin`); the ack and the
deletion stay per batch. Check: G18 (98 in every batch but the last), G4,
G7.

### S25 – Several batches per ack (window)

Option B of the throughput comparison (2026-11-26): the beacon sends up to
N batches before it waits, the central acks them together after fsync. The
rate is then set by air time and by the packets Windows allows per
connection event, not by the round trip: about 4–8 times today. Protocol
change (chapter 4) in beacon, station and DK Base; the durability stays the
same (deleted is only what is acked and on the disk). Only if S23 is not
enough.

---

## 3. Quality of life

| ID | Comp. | Change | Source | Prio | Proto |
|---|---|---|---|---|---|
| Q1 | Logger | Received counts in `Transfer complete` | #1 | 1 | ✔; **station only (6.6, 2026-12-03):** station log only; implemented 2026-12-04 in the station (B7, G16, G23 on DK A green); the UART decoder keeps the old line |
| Q2 | Logger | Console summary per readout | **new** | 2 | **station only (6.6, 2026-12-03):** implemented 2026-12-15: verdict `OK` / `CHECK: <reasons>` at the end of the summary, time on the console, GUI marks and counts readouts to check (B7; live on DK A), committed (fb73efd); log unchanged |
| Q3 | Logger | Session header, daily files, configurable output folder | **new** | 2 | ✔; **station only (6.6, 2026-12-03):** station log only; implemented 2026-12-15: a new file at local midnight, `Station: file, …` header at the top of every file, `continued in` / `continued from` (B4, B7) |
| Q4 | Logger | Port auto-detect and auto-reconnect | **new**, F7 | – | **irrelevant: Base / logger retired 2026-12-03** (6.6): no COM port |
| Q5 | All | Firmware version and git hash | #56, Testsuite prerequisite | 1 | ✔; beacon implemented 2026-12-01, committed (dfcfc7b) (`VERSION` 2.0.0-dev, boot output, header v2) |
| Q6 | Base | Mode in the log; control from the PC instead of buttons | **new**, BI 2.1 | 2 | ✔; **station only (6.6, 2026-12-03):** station form: a `Station: ...` line at start, at every settings change and at stop (gap 1 of 6.6); implemented 2026-12-04 (B7) |
| Q7 | Control | Commands from the PC instead of reflashing; command log | Testsuite prerequisite | 2 | dropped 2026-11-28: Control DK retired, commands from the laptop (Q10) |
| Q8 | Beacon, Station | Settings state in the readout (was: checksum in the advertisement) | **new** | 2 | ✔; **changed 2026-12-04:** no checksum; the parameter-set version (Q17) goes into every readout, see Q8; implemented 2026-12-04 (host, E1–E3 builds, G on DK A incl. G19, G22 green) |
| Q9 | Docs | `Kurzanleitung.md`, `Production_HowTo.md` for 2.0 | **new** | 2 | **station only (6.6, 2026-12-03):** no Base, Control or UART logger instructions |
| Q10 | Base, Control, Logger | Base and Control as laptop software over Bluetooth; no development kit in operation | **new** | Base part 1 (carries B8), Control part 2 | ✔; Control part implemented 2026-11-28 (C9, C12, D4, B7, E, live on DK A), committed (d8099a2); replaced by Q17 (3923981) |
| Q11 | Base | Test-only: start connecting at boot without a button press | #55, Testsuite prerequisite | – | **irrelevant: Base / logger retired 2026-12-03** (6.6): Base test autostart; done, stays for the remaining Base tests |
| Q12 | Beacon | Test-only forced device ID | #57, Testsuite prerequisite | 2 | implemented 2026-12-03 (host suite, E3 with `--run-builds`, G1, G23, H5 incl. ID 48 on DK A/B green), committed; prio 1 → 2 (test only, no effect on the recorded data) |
| Q13 | Beacon | Cancel a self-report by a button sequence | **new** | 2 | ✔; implemented 2026-12-08 (cancel as its own record, flag 0x0B; host C4, B1, B7, A1, E1–E3, G on DK A incl. G27 green) |
| Q14 | Beacon, Logger | Block sequence and boot number in the export (duplicates, dating contacts of earlier boots) | **new**, split from S22 (2026-11-25) | 2 | **station only (6.6, 2026-12-03):** beacon and station log only |
| Q15 | Station | GUI for the laptop station; `Last_Beacon_State.log` | **new** (2026-11-26) | 2 | implemented 2026-11-26 (B7, live with DK A/B and tag 153), committed (1e2fe82); follow-up "mark a beacon deactivated" implemented 2026-11-27 (B7, live with DK A), committed (d8099a2) |
| Q16 | Beacon, Station | Potential: switch a beacon between DSA and DSL at runtime | **new** (2026-11-27, Q10 types) | 3 | ✔ |
| Q17 | Beacon, Station | Parameter sets over a connection instead of advertising: direct confirmation, larger sets, no replay | **new** (2026-11-30, 6.6) | 2 | implemented 2026-11-30 (broadcast removed); host A–E, F, G (incl. G19–G21), H green on DK A/B |

### Q1 – Counts in `Transfer complete` (#1)

```
Transfer complete. Disconnecting. Received contacts: 18234, self-reports: 3, eco sessions: 1
```

Counted since the readout's `Status` line. (The header counts for a
`complete` / `incomplete` comparison were dropped from S6 on 2026-12-01.)

**Implemented 2026-12-04 (station only).** `dsa_station.transfer_complete_line`
replaces the decoder's line when `finished` arrives; the counts are the
batches of this readout (all acked by then). The line starts with the old
`Transfer complete. Disconnecting`, so a reader matching that prefix finds
old and new readouts alike; the postprocessing parser for log format v2
(chapter 5) reads the counts. The UART decoder (old logs) is unchanged.
Tests: B7 (`full_readout_log_lines`, `transfer_complete_counts_only_this_readout`,
`transfer_complete_prefix_is_the_decoders_line`), G16 (counts equal the
logged lines), G23, G25.

Purpose: each readout documents its own completeness. The contact count can
be compared directly with the readout's `Contact Count` (it can be slightly
higher, because contacts recorded during the readout are sent too). For the
logs already recorded, task 3 of the postprocessing ToDo does the same check
afterwards.

### Q2 – Console summary

One line per readout on the console, e.g.
`14:03:25 ID 44  contacts 18234/18230  self 3  eco 1  2.4 s  OK`; warnings
for missing `Transfer complete`, resyncs, discarded bytes, `seq` gaps (S1).
The operator sees problems during the deployment, not in the
postprocessing.

#### Implementation plan (2026-12-15, station only)

**Done 2026-12-15** as planned, committed (fb73efd): host suite green
(B7), G16, G23, G26 on DK A green; a live station run against DK A
(heartbeat 20 s for the test) logged `alive` lines with the right counts
(7 readouts, 500 contacts) and the verdicts `CHECK: reset software` on
the first readout of the boot, `OK` on the following ones.
The reset rule (watchdog, fault and other resets as a reason) was not
decided separately; taken as proposed.

Already there (Q10, Q15): `ReadoutResult.summary()`, one line per readout
on the console (command line) and in the GUI's list of finished readouts
(with the time): contacts of reported, self-reports, cancels, eco
sessions, duration, end, header v2 fields, discards, rejected
notifications, batches without ack. Left:

- **Verdict at the end of the line:** `OK`, or `CHECK: <reasons>` with
  the reasons `not finished (<end>)`; `N contacts fewer than reported` (a
  finished readout only; more than reported is normal: contacts recorded
  during the readout); `N invalid notifications`; `N batches without ack`;
  `N contacts discarded`; `reset <cause>` for a reset other than power-on
  or pin (the GUI's rule), only on the first readout of a new boot (boot
  count differs from the one in `Last_Beacon_State.log`), not on every
  readout of that boot.
- **Time at the start of every console line** of the command-line station
  (`HH:MM:SS`), as the GUI has.
- **GUI:** finished readouts with `CHECK` marked in the list; a tile
  `readouts to check (10 min)`.
- **Dropped from the spec:** resyncs, discarded bytes and `seq` gaps
  belong to the UART path (S1 irrelevant); the station's form is the count
  of rejected notifications, covered above.
- **Log unchanged:** the completeness is in the log with the Q1 counts of
  `Transfer complete`; Q2 is console only, no format change.
- **Tests (B7):** each reason, `OK` for a clean readout, reset only on a
  new boot, the time prefix, the GUI marking and count.

### Q3 – Session header and files

- first lines of each file: logger version, port, baud, host, time zone,
  log format version;
- `--out-dir` instead of the current working directory;
- a new file every day at 00:00 (smaller files, a damaged file loses less).

#### Implementation plan (2026-12-15, station only)

Already there: `--output-dir` in both entry points; every time stamp with
its UTC offset (S5); the station's version and settings in its `start` /
`open` line (Q6). Not taken over: port and baud (UART only); the backup
is S15. Decided 2026-12-15: a new file at local midnight; the host name
goes into the header.

- **Daily files:** `LogOutput(..., daily=True)`, used by the station only
  (the UART logger unchanged): before a message is written, if the local
  date changed since the file was opened, the old file gets
  `Station: continued in <file>`, is synced and closed, and
  `dsa_YYYYMMDD_HHMM.log` of the switch is opened. Switching only between
  two messages: every ack still follows the sync of its own batch, in the
  new file. A message is in the file of the moment it is written; its
  time stamp is its arrival (S5), so a line of 23:59:59.9 may open the new
  file.
- **Header at the top of every file:** `Station: file, log format 2,
  station <git version>, host <name>, time zone <name> UTC+01:00,
  <settings>[, continued from <file>]`; the settings come from the entry
  point (command line as in its `start` line, GUI `Settings.text()`).
  Each file can be read on its own.

**Done 2026-12-15** as planned: host suite green (B4, B7).
- **Postprocessing (§5):** a session is all its files in name order; the
  `Station: file` and `continued in` lines are skipped or read.
- **Tests:** B4 (switch at midnight with a fake clock, no message lost or
  doubled, hooks, without `daily` no switch), B7 (header contents in the
  first and the next file, `continued` lines, the station's ack after the
  sync in the new file, the GUI's log file name follows the switch).

### Q4 – Port handling

Default `COM11` is hard-coded. Find the Base by its USB VID/PID (SEGGER
J-Link VCOM) or `--port`; after a port loss retry every 2 s and continue in
the same file with a `Logger: port reconnected` line.

Reconnect not planned (2026-11-25): B9 is solved with S17; left of Q4 is
the auto-detect.

### Q5 – Version

`VERSION` file per app, version and git hash in the boot output, in the
readout header (S6) and in the Base heartbeat (S8). Enables tests E3 and F2.
The log then shows which firmware each beacon ran.

First step (#56, small, done early): `Network_Beacon_nrf54/VERSION` and a
`version <x.y.z> <git hash>` line at boot (`APP_VERSION_STRING`,
`APP_BUILD_VERSION`). Header and heartbeat follow with S6 / S8.

### Q6 – Base mode and PC control

The readout level is chosen with a button and noted in the experiment log
(BI 2.1). Instead: the Base writes a `Base mode: level 3, target any,
names DSA,DSL` line at every change, and accepts the same settings as
simple commands from the logger (`level 2`, `stop`, `target 44`) over the
UART RX line. The logger offers them as keyboard shortcuts.

### Q7 – Control from the PC

**Dropped 2026-11-28:** the Control DK is retired (Q10, *Control DK*);
commands come from the laptop. Kept below for reference.

`Network_Control_nrf54` needs a reflash for each command (edit `mfg_data`).
Add `CONFIG_DSA_CONTROL_UART_COMMANDS` (protocol already specified in
`Testsuite/1_Specification/H_hil_two_dk.md`) and a small PC script that
sends a command and writes it with time stamp to a command log. Enables
H1–H4 and D3.

### Q8 – Settings checksum

A beacon does not confirm a command; whether it arrived is only visible
later in the data. Add one byte to the manufacturer data: a CRC-8 of all
persisted settings. The Base (and a phone app) can then show which tags run
which settings; the Base logs it in the `Status` line.

**Changed 2026-12-04 (decision).** No checksum in the advertisement. The
settings are set over a connection (Q17), and a set is always complete
(defaults first, then the set), so the parameter-set version together with
the firmware version (header v2) is the full settings state of a beacon.
The version is already advertised (4th byte, Q10); it now also goes into
every normal readout, so the log holds the full state of each beacon at
each readout:

- Header v2 gets one more byte, the running parameter-set version
  (`HEADER_V2_POS_PARAM_VERSION` 24, `HEADER_V2_LEN` 24 → 25); header v2
  is not released yet (2.0.0-dev). Decoded as `Parameter Set: <version>`
  (0 = never set: the firmware's defaults).
- Station: the version from the readout in the result, the summary and
  `Last_Beacon_State.log`.
- Tests: C (header build), B1 (decode), D (header layout beacon against
  decoder), B7, G22 (header v2 on DK A after a set of G19).
- DECISIONS.md: header v2 entry extended.

*Implemented 2026-12-04:* host suite 1 489 passed; E builds (31) green;
G on DK A 26 passed (6 slow skipped), G19 reads `Parameter Set: n` after the
set. Tags with an earlier 2.0.0-dev image send a 24-byte header v2, which
the station now rejects: reflash them (header v2 is not released).

### Q9 – Documentation

`Kurzanleitung.md` still refers to Extraputty and 112 500 baud; describe
the logger, the 2.0 log format and the new Base/Control handling. Keep
`Background Information.md` for the 2026 deployment and start a new one
for the next deployment.

### Q10 – Base and Control on a laptop

Today operation needs two development kits next to the laptop: the Base
(BLE central, forwards over UART to the logger) and the Control (sends
commands as advertisements). Both move into Python software on the logger
laptop, using its Bluetooth adapter (e.g. `bleak`, already used by the test
suite). Operation then needs only the laptop and the tags.

**Base + logger combined (`dsa_station.py`).**

- Scans for `DSA` / `DSL` advertisements, applies the readout level and
  target ID (Q6), connects, subscribes to NUS, sends `st`, and acknowledges
  each data batch with the existing `0xAC` write – but only **after the
  records are written to the log file**. The durability boundary moves from
  the Base's output queue to the disk; the loss on the serial line and in
  the PC receive buffer (BI 3.2.3, 3.2.4) disappears, because there is no
  serial line any more.
- Each notification is one complete message from the Bluetooth stack:
  no framing, no resync, no fake records. ID1 is taken from the
  advertisement of the connected device, so a mislabelling as in BI 3.3.1
  is not possible.
- Time stamps are taken when a notification arrives (S5) – no UART or
  queue delay between the beacon's `Current Timer` and the line time.
- The log format stays the same (plus the lines of Q1, Q3, S8), so the
  postprocessing needs no new parser for this.
- No beacon change needed: NUS, `st` and the ack write are standard GATT.

To check before the decision (bench test with a full beacon, G-class):

- throughput: one ack round trip per batch costs at least two connection
  intervals, and the laptop chooses the interval (Windows typically
  15–30 ms). Estimate for a full beacon (about 216 000 contacts, 48 per
  batch): a few minutes per readout. If too slow: larger batches (the
  beacon allows MTU 498, about 99 contacts per batch) or one ack for
  several batches;
- range and reliability of the laptop's built-in adapter; if needed a
  plain USB Bluetooth 5 adapter with an external antenna;
- the laptop must not sleep or turn off Bluetooth (power settings, a
  heartbeat warning when the adapter disappears).

**Control on the laptop.** The laptop advertises the command (manufacturer
data: target, parameters) for a set time. This needs **beacon changes**:

- today a command is recognised by the name `DSZ` and accepted only from an
  address in `radio_ids.c` (accept-list filter). A laptop advertises with
  a random address that changes, and Windows does not allow setting the
  advertising name. Recognise commands by a company ID and a command marker
  in the manufacturer data instead, and accept them from any address while
  scanning;
- since any device could then send commands, authenticate them: a command
  counter and a short MAC (e.g. 4 bytes of HMAC-SHA256 with a key
  shared by the fleet), and reject a counter that is not higher than the
  last one accepted (no replay);
- the laptop writes every command sent to the command log (Q7) and, with
  Q8, can check in the advertisements which tags have taken over the new
  settings.

**Bench result (2026-11-25).** DK A with a full store (242 blocks, 217 491
contacts), read out from the laptop's built-in adapter (Windows, bleak) the
way `dsa_station.py` does it: each batch written and fsynced before its ack.
Distance simulated by lowering the beacon's TX power (0 dBm in operation);
DK A cannot be moved away from the PC without losing its USB connection.

| Beacon TX | Laptop, 2M PHY | Laptop, 1M PHY | DK Base, 2M PHY |
|---|---|---|---|
| 0 dBm | 150 s, all 217 491 | 149 s, all 217 491 | – |
| −12 dBm | link lost after 24 s (13 716 contacts) | 149 s, all 217 491 | 141 s, finished¹ |
| −16 dBm | link lost after 16 s (11 976 contacts) | 157 s, all 217 491 | 142 s, finished¹ |
| −20 dBm | no connection (5 of 5 setups aborted by Windows) | 225 s, all 217 491 | 153 s, finished¹ |
| −26 dBm | no connection (5 of 5) | – | – |

¹ Duration from the start of the Base; the first seconds of its output were
not captured (see below).

- Throughput at 0 dBm: about 1 450 contacts/s, MTU 247 (47 contacts per
  notification), median gap 30 ms between batches = two connection
  intervals of 15 ms (Windows). The ack round trip is 27 ms with response,
  0.9 ms without; without response the throughput does not change, so the
  station writes the ack with response. fsync per batch 0.5 ms (p99
  0.9 ms). No gap over 1 s in any finished run.
- 1M instead of 2M costs no throughput (the rate is set by the ack round
  trip) and gives the laptop at least 8 dB more link margin; at −20 dBm
  retransmissions slow it to about 970 contacts/s. With 2M even the
  connection setup failed at −20 dBm, with 1M it succeeded at once.
- The DK Base has the better radio (2M still fine at −20 dBm). The test
  script counted 214 407 … 214 983 of the 217 491 contacts on its UART,
  but it opened the UART only after flashing the Base, which autostarts
  and had read about 2 s (≈ 2 900 contacts) by then: the difference is the
  measurement, not a loss on the UART path. The laptop delivered exactly
  the count the beacon reported in every finished run.
- Chain DK Base → UART → `dsa_logger.py` with the current firmware (1M
  PHY, S20/S22), checked with the real logger (2026-11-25; DK A halted
  while the Base was flashed, the logger running before the readout):
  a full store in one readout of 145 s, 217 502 contact lines = 217 490
  synthetic + 12 real ones of tag 153 in range, none corrupted, one
  `Status`, `Transfer complete`. The DK Base stays usable as the fallback;
  it still differs from the station in its ack boundary (the Base's output
  queue, not the disk), in reading without a running logger (S17) and in
  the parser of B8.
- Parallel readouts (2026-11-26): the laptop station reads several beacons
  at the same time over the built-in adapter, one shared log, each batch
  fsynced before its ack. DK A and DK B with the full synthetic fill
  (65 535 contacts per boot), 1M PHY, interval 15 ms in every run:

  | Links | Contacts/s in total | Per link | Runs |
  |---|---|---|---|
  | 1 | about 1 450–1 500 | – | 4 |
  | 2 | about 3 000 | about 1 500 | 4 of 6 |
  | 2 | about 2 000 | about 1 000 | 2 of 6 |
  | 3 (with tag 153) | about 4 060 | 1 481 / 1 508 / 1 070 | 1, all three sending for 3.1 s only |

  - Two links mostly double the throughput: the rate is set by the ack
    round trip per link, not by air time. In 2 of 6 runs both links ran
    at about 1 000 contacts/s for the whole readout; the interval was
    15 ms there as well. 1 000 instead of 1 500 fits three connection
    intervals per batch instead of two (presumably the two connections'
    events overlapping in Windows' scheduling; not proven).
  - Tag 153 (3 369 real contacts, emptied with the user's consent) was the
    third link; its short readout gives only a 3 s window with three
    links. A third beacon with a full store is needed for a firm number.
  - No data lost: in all 17 readouts of both measurements every synthetic
    timer 1–65 535 is in the log, every readout ended with `Transfer
    complete`, no line unparsable, 0 rejected, 0 unacked, and the contact
    lines per beacon equal what the station counted (e.g. DK A 327 284 =
    327 284). The duplicates in the first readout after flashing are the
    blocks the previous boot had flushed (DK A 65 124 = 81 blocks), not a
    station effect.
  - Consequence for many beacons in range (estimate for 150 beacons, all
    within −80 dBm: 1 900–3 500 contacts/s generated, every advertisement
    in the scan window is a contact): one link (about 1 500/s) cannot keep
    up, 2–3 parallel links can. The station gets a setting for the number
    of parallel readouts (default 3). Open: a firm number for 3 links;
    whether reconnecting a link that runs at about 1 000/s restores
    1 500/s.
- Larger ATT MTU (option A, 2026-11-26): the beacon had a TX MTU of 498
  but offered only 247, because the stack offers min(RX MTU, TX MTU) and its
  RX buffer was 251 bytes. With `CONFIG_BT_BUF_ACL_RX_SIZE=502` it offers
  498 and a batch carries 98 contacts instead of 48. Bench, DK A with
  65 535 synthetic contacts, laptop station, 1M PHY, 15 ms:

  | Beacon build | MTU | Contacts per batch | Readout | Contacts/s |
  |---|---|---|---|---|
  | until now | 247 | 48 | 44.3 s | 1 479 |
  | option A (2 runs) | 498 | 98 | 24.1 s | 2 720 |

  Every synthetic contact in the log, 0 rejected, 0 unacked. The larger RX
  size grows the shared RX pool by about 3.3 KB and overflowed the RAM by
  2 380 bytes; four ACL TX buffers instead of ten pay for it (stop-and-wait:
  one notification in flight). 81 of the 733 batches carry only 20
  contacts: the export stops at the end of a flash block (804 = 8 × 98 +
  20); filling them would save about a tenth of the time. The DK Base stays
  at MTU 247: its UART of 115 200 baud (about 11.5 KB/s) would not keep up
  with twice the rate. Implemented in the beacon `prj.conf`, DECISIONS
  2026-11-26, tests A1 and G18. With parallel links (measured 2 × 1 500)
  the station could reach about 2 × 2 700 contacts/s; not measured yet.
- Decision (2026-11-25): option D – the laptop Base – for B8; the beacon
  and the DK Base request 1M PHY. Open: a range test over real distance (a
  tag on a power bank); if the built-in adapter is too weak in the field,
  a USB Bluetooth 5 adapter with an external antenna.

**Implementation (2026-11-25), Base part.** Own folder `Network_Logger+BT_PC/`
(README, `requirements.txt` with `bleak`; decoder and log writer imported
from `Network_Logger/dsa_logger.py`, one implementation of the format): `dsa_station.py`
(Base and logger in one; `bleak`). It scans for `DSA` / `DSL` with the
3-byte manufacturer data, reads a beacon at `--level` (default 3, as
button 0) and `--target` (any by default), logs `Status`, sends `st`,
writes each batch, fsyncs, then acks; after `finished` it disconnects
after 50 ms, after 10 s without a notification too (constants as the Base,
checked by A1). A notification that fails validation is neither logged nor
acked, so the beacon keeps it; a batch logged whose ack write failed is
counted (it comes again, a duplicate as S10). Each readout starts a fresh
scan, so a stale advertisement is never used. The log file and line format
are those of `dsa_logger.py`. Console: one summary line per readout. Tests:
B7 (fake link and scanner), A1 (constants against the Base), G16 (full
readout of DK A through the station), G17 (1M PHY). Beacon and DK Base
request 1M PHY (DECISIONS.md 2026-11-25). Not part of it: the Control part
below, Q6 control from the PC, the laptop power settings (Q10 list above).

**Control part – implementation plan (2026-11-26).** **Beacon, station
and page implemented 2026-11-28, not committed** (status below the plan).
The laptop sends commands from a new page *Control* of the station GUI
(Q15); the beacon accepts them from any address, authenticated. This
replaces the PC script of Q7 and the Control DK in operation.

*Step 0 – bench check, no firmware change (done 2026-11-27).* A Python
script on the laptop (WinRT `BluetoothLEAdvertisementPublisher`; the package
is already in the venv through `bleak`), DK B with a bench scanner (passive,
continuous, no accept list; not in the repository), DK A as the beacon next
to it. Adapter: TP-Link Bluetooth Dongle 6.0.

- Legacy only: Windows reports `IsExtendedAdvertisingSupported = False`,
  `MaxAdvertisementDataLength = 31`; a publisher with
  `UseExtendedAdvertisement` aborts with `NotSupported`.
- Company ID 0xFFFF is accepted. The packet goes out non-connectable and
  non-scannable (`ADV_NONCONN_IND`) **without flags**: 27 bytes after the
  company ID arrive complete (31 bytes of advertising data).
- Interval 100 ms. TX power: Windows always selects 6 dBm; the preferred
  power (−20 … +20 dBm) is ignored. RSSI at DK B −46 dBm, DK A's beacon
  advertisement (0 dBm) at the same place −53 dBm. The Control DK sends at
  +8 dBm, so the laptop is about 2 dB weaker than the Control DK.
- Address: a non-resolvable private address, new every few minutes (three
  different ones within 20 min), the same for every publisher in between.
  Option A of the address filter is not possible.
- **Windows shares the advertising with its own one.** With "Share across
  devices" on, Windows advertises a Connected Devices Platform beacon
  (company ID 0x0006, continuously) and gives the publisher only about 1 s
  in 5 s; the first packet left 5 s after the start. With it off
  (`HKCU\Software\Microsoft\Windows\CurrentVersion\CDP`,
  `RomeSdkChannelUserAuthzPolicy = 0`, takes effect at once) the Microsoft
  beacon stops and the publisher sends from the start, without gaps (about
  9 of 10 packets per second heard on the scanner's channel). Turned off on
  the station laptop on 2026-11-27.
- Readout of DK A (65 535 contacts, one link) while sending continuously:
  24.7–24.8 s instead of 23.4–23.6 s (about 5 % slower), every contact
  logged, the packets go on at the full rate. With the 1-in-5 sharing the
  readout time did not change.

> **Note for the ToDo (laptop setup):** on every station laptop turn off
> "Share across devices" (Settings → Apps → Advanced app settings), or
> commands go out only about 1 s in 5 s. To be taken into the ToDo and the
> Kurzanleitung (Q9); the station should warn when the setting is on.

*Parameter sets and versions (2026-11-27).* The laptop does not send single
changes but numbered **parameter sets**. A set is the complete
configuration of the fleet: every parameter not listed has its firmware
default. Each set gets a version, 1 byte (1–255; 0 = no set received,
firmware defaults). The beacon advertises the version it runs, so the
station sees which beacon has which set, also long after sending.

- A beacon that accepts version N first resets every parameter to its
  firmware default and then applies the parameters of set N. A beacon that
  missed earlier versions therefore ends up with exactly set N; the
  advertised version always tells its full configuration.
- Consequence: the limit per packet counts the parameters that **differ
  from the firmware defaults** in the set, not the ones changed since the
  previous version.
- Commands to single IDs (e.g. switching on the LED of one tag to find it)
  are not part of this plan; they would get a marker of their own.
- Decided 2026-11-28: the limit stays at 6 parameters different from the
  defaults per set (one advertisement). Splitting a set over several
  advertisements (fragments, proposed 2026-11-27) is not done.

*One set per beacon type (decided 2026-11-27).* DSA and DSL beacons run the
same firmware; the type is the advertised name, fixed at build time
(`CONFIG_BT_DEVICE_NAME`; Q16 for switching at runtime). Values that are to
differ by type (e.g. advertising interval or motion timeout of the
stationary DSL beacons) get a set per type:

- The target byte carries the type (`'A'` DSA, `'L'` DSL, `'T'` DST, ASCII
  of the last letter of the name). A beacon accepts only sets for its own
  type. DST is accepted as a contact name but no build advertises it
  today; it gets a set only when one does.
- Each type has its own version sequence (DSA v4 and DSL v2 can be active
  at the same time). The beacon advertises the version of its own type's
  set; the station knows the type from the name and compares the version
  against that type's active set.
- A set is relative to that type's firmware defaults; the station's
  parameter table holds defaults per type (today the same for DSA and DSL,
  until a build gives DSL other Kconfig defaults).
- While sending, the laptop sends a type's set only as long as not every
  beacon of that type is on the type's active version (decided
  2026-11-27). Counted are all beacons of the type ever recorded (the
  beacons table), by the version they advertised last. It rotates only
  between the types that still have such a beacon; with one type left it
  sends that set alone; with none it sends nothing but stays in the
  sending state, and a beacon heard again on an older version (or a new
  one) puts its type back into the rotation at once. Stop ends this.
- A beacon that is never heard again (lost, broken) would keep its type in
  the rotation until Stop; the page shows which beacons hold it (filter
  *not on the active version*). The operator marks such a beacon
  *deactivated* on the *Beacon states* page (Q15, follow-up 2026-11-27); a
  deactivated beacon does not count for the rotation nor for the per-type
  counts.
- Parameters that already split by type stay as they are (e.g.
  `rssi_threshold_location`, the threshold every beacon uses for contacts
  from DSL beacons); they are part of each type's set.
- 255 versions are enough (more are not expected); at 255 the GUI stops
  and a new key or reflash starts again at 0.

*Format* (one legacy advertisement of 31 bytes; Windows sends it without
flags, step 0):

| Field | Bytes |
|---|---|
| AD length, type manufacturer data | 2 |
| Company ID 0xFFFF (reserved by the Bluetooth SIG for internal and test use) | 2 |
| Marker 0xC1 (parameter set, format 1) | 1 |
| Parameter version, 1–255 | 1 |
| Beacon type, `'A'` DSA / `'L'` DSL / `'T'` DST | 1 |
| Triples parameter + 16-bit value, as today (`common_include.h`) | 3 each, up to 6 |
| MAC: the first 6 bytes of HMAC-SHA256(key, company ID … last triple) | 6 |

- No name: the beacon recognises a set by company ID and marker. A beacon
  advertisement cannot be taken for one, it carries `DSA`, `DSL` or `DST`.
- Up to 6 parameters different from the defaults per set; with 6 the 31
  bytes are used up exactly (2 + 2 + 1 + 1 + 1 + 18 + 6).
- A forged MAC is guessed with a chance of 1 in 2^48 per advertisement.

*Version and replay.*

- Laptop: the GUI gives a set the next version of its type (highest
  version of that type in `Commands.log` or advertised by a beacon of that
  type, + 1) when Send is pressed for a set that differs from the type's
  active one. Stopping and sending the same set again keeps its version:
  the packet is the same, byte for byte.
- Beacon: stores the version it runs in the parameter storage (one write
  per accepted set) and accepts only a higher one. The same version
  (repeated while it is sent) is skipped silently; a lower one is rejected
  with a log line.
- Remaining risk, accepted: a recorded set reaching a beacon that runs an
  older one applies a set the operator did send, late.

*Key.*

- One 128-bit fleet key. Beacon: `CONFIG_DSA_FLEET_KEY` (hex) from a
  `fleet_key.conf` that is not committed, passed as an extra conf file. A
  release build without it fails; the test suite has its own test key,
  which a release build refuses too (E3 checks both).
- Laptop: a key file, `station_gui.py --key-file` (default
  `%APPDATA%\DSA\fleet_key.hex`).
- The beacon prints the key's fingerprint (first 4 bytes of its SHA-256) at
  boot, the GUI shows the same: a wrong key is visible before sending.
- Whoever reads out the flash of one tag has the key of the fleet. Check
  that production tags lock the debug access (APPROTECT, Production_HowTo).

*Address filter.* Step 0: the laptop's address changes every few minutes,
so it cannot go into the accept list. The scan runs without the accept
list; the scan callback checks contacts against `known_device_table` in
software (same result as today), commands are checked by their MAC. Costs
more CPU wake-ups among many foreign devices (phones); current measured in
the I class.

*Beacon changes.*

- `command_auth.c`: HMAC-SHA256 through PSA Crypto (CRACEN on the nRF54L15);
  flash and RAM cost from the build.
- New parse path in `radio.c`; the MAC is checked in the command work, not
  in the scan callback; an advertisement identical to the previous one is
  dropped before the queue.
- A set for another type is skipped before the MAC check (no log line;
  sets of all types are on the air).
- Accepting a set: every module back to its defaults (the existing
  `*_RESET_PARAMS` paths), then the triples, then one save of all
  parameters and the version.
- `DSZ` is removed; otherwise the authentication is pointless.
- Version byte: the beacon advertisement gets a 4th byte, the parameter
  version it runs. Base (`DSA_MANUFACTURER_PAYLOAD_LEN`), station and
  `Scan_New_Tags` accept 3 or more bytes. To be released together (table in
  chapter 4).
- Q8 (settings checksum) is covered by the version for everything set over
  the air; it would only add a check that the stored settings are intact.
- Log lines `Parameter set accepted: DSL version …` and one per rejection
  reason (MAC, version, format).

*Station: page Control.*

- `dsa_command.py`: parameter table (name, group, unit, firmware default
  per type, range as the beacon validates it, the types it applies to),
  encoder and signer, publisher (WinRT; rotates the active sets of
  the types that still have a beacon on an older version, idle when every
  beacon is current), `Commands.log` (one line per version: time, type, version, every
  parameter that differs from the defaults; and lines for start and stop
  of sending).
- `Last_Beacon_State.log` gets a column `param_version` (from the
  advertisement).
- `station_gui.py`: a command controller next to the readout controller; it
  shares the scan. Routes `GET /api/control`, `POST /api/control/send`,
  `POST /api/control/stop`, with the same header and `Host` checks as
  today.
- Page, tab *Control* (`#control`):
  - key state and fingerprint; without a key only the history and the
    beacons;
  - **parameter set**, full width, with a type selector (DSA / DSL): every
    parameter grouped by module (Main, Network, Radio, Motion), each with
    its default, its value in the type's active set and a field for the
    new value (with unit and range); an invalid value is marked and blocks
    sending; parameters without effect for the type are greyed out (e.g.
    motion settings on DSL);
  - per parameter a checkbox *all types* (on by default, to be confirmed):
    the change goes into the set of every type, so one Send creates a new
    version for each type whose set changes; the limit of 6 is checked per
    type;
  - a counter "n of 6 parameters differ from the defaults"; above 6 the
    Send button is disabled with a warning that too many parameters are
    set;
  - Send: a changed set gets the next version; an unchanged one is sent
    again under its version. Stop sending. Discard changes.
  - **beacons**: every beacon ever recorded (from `Last_Beacon_State.log`),
    with its type, the version it advertises, its current RSSI (empty when
    not heard for 30 s), last seen, and a state against its type's active
    version: on the active version, older version, not in range; filters
    as on *Beacon states*, plus type;
  - **history**: every version with time, type and the parameters it
    changed against the previous version of that type; a button to load a
    version into the editor (sent as a new version).
  - No packet view.
- Sending runs until Stop (no automatic end: a set may take days to reach
  every beacon); Stop and Send act on all types together; the page shows
  per type how many beacons run the active version and whether its set is
  on the air or idle (every beacon of the type current).
- Nothing is sent by itself: only the Send button starts sending. Sending
  is not resumed after a restart of the application or the laptop; the
  active set and its version stay, Send continues it. The scan runs from
  the program start, as for the readout.
- Readouts go on while a set is sent (step 0: about 5 % slower).
- Each version also as a line `Parameter set: DSL version …` in the
  readout log, so the evaluation sees when settings changed.

*Tests.*

- C: format, MAC (vectors from Python's `hmac`), version rules (higher,
  same, lower), set of another type skipped, reset to defaults before the
  set, `DSZ` ignored, version kept across a reboot; the host build uses a software SHA-256 behind the
  same interface.
- D: Python encoder against the beacon's decoder (shared vectors);
  parameter table (defaults, ranges) against `common_include.h` and the
  beacon.
- B7: command controller and API with a fake publisher: version only for a
  changed set, own sequence per type, *all types* change, limit of 6 per
  type, rotation only over the types with a beacon on an older version
  (one type alone, none: idle, a beacon on an older version heard again:
  back in the rotation), history, beacons table.
- E3: release build without a key or with the test key fails.
- G on DK A, the laptop sending: accepted, wrong MAC, replay, lower
  version, version across a reset, version byte in the advertisement, a
  beacon that missed a version ends with the full newer set; DK A as DSA
  and as DSL (`beacon_as_location_tag.conf`) with sets for both types on
  the air, each takes only its own.
- Bench, before the station part: how fast Windows switches the payload
  (stop/start of the publisher or a second publisher), for the rotation of
  the types' sets.
- H1–H4 with the laptop instead of the Control DK (the UART protocol of Q7
  is no longer needed).
- I: current without the accept list among many devices.

**Control part – status (2026-11-28).** Implemented as planned, not
committed:

- Beacon: `command_auth.c` (software SHA-256 and HMAC instead of PSA
  Crypto: the build runs under TF-M, PSA would go through the secure
  partition for one MAC per new set; the host tests run the same code),
  `param_set.c` (cheap checks in the scan callback, queue of 4, MAC and
  version in the storage work queue, version in `dsa/paramset`),
  `radio_apply_parameter_set()` (every domain's `*_RESET_PARAMS`, then the
  triples, one batch per domain), version as the 4th advertised byte, no
  accept list (contacts only from `known_device_table`, checked in
  `radio.c`), `DSZ` removed. `CONFIG_DSA_FLEET_KEY` from the git-ignored
  `fleet_key.conf`, the build stops without a key; the test suite's public
  test key in `configs/test_fleet_key.conf`. DECISIONS.md entry
  2026-11-28.
- Receivers: DK Base and station accept 3 or more manufacturer bytes; the
  station keeps `param_version` in `Last_Beacon_State.log`.
- Station: `dsa_command.py` (parameter table, encoder, `Commands.log`,
  controller, WinRT publisher), routes `/api/control`, `/api/control/send`,
  `/api/control/stop`, `--key-file`; tab *Control* as the approved draft
  plus the type selector, *All types* (on by default) and the "Share
  across devices" state.
- Deviation: no `Parameter set: …` line in the readout log. Its lines are
  beacon messages that the postprocessing parses; an operator line would
  be a log format change (chapter 4). `Commands.log` has every version
  with its time.
- Tests: C9 reworked, C12 new (19 cases, built as DSA and as DSL; SHA-256
  and HMAC against Python's `hashlib`/`hmac`), D3 retired, D4 new (9),
  B7 +18 (`test_b7_command.py`) and the version in the station tests, E3
  (key in the build), A2 without the accept-list size. Host: A–E 1 445
  passed. E1/E2: beacon release (DK, tag), HIL, HIL flash and DK Base
  build with NCS v3.4.2. Page checked in headless Chrome against a
  simulated station (initial, too many parameters, sending with rotation).
- Live on DK A (beacon_hil, laptop's own Bluetooth, RTT log), 12 of 12:
  boot with fingerprint `be45cb26` and version 0, 4 advertised bytes; set
  accepted 4 s after sending started and the value applied; the same set
  for 20 s without a log line; wrong MAC rejected; a DSL set ignored
  silently; a set with only another parameter accepted after 1 s, the
  RSSI threshold back to its default first; an older recorded set
  rejected ("lower than 3"); version 3 kept across a reset and
  advertised.
- G on DK A with the new firmware: 19 passed, 5 slow cases not run (--slow); readouts, drain, laptop station (G16), 1M PHY (G17) and MTU 498 (G18) work without the accept list.
- Next steps (2026-11-28): G19, G20 in the suite (`hil/laptop.py`: the
  station's encoder and WinRT publisher with the test key); run once on
  DK A: 2 passed. H1–H4 rewritten with the laptop as sender (not run:
  long tests). Control DK retired: `Network_Control_nrf54` moved to
  `retired/` (out of git, kept in its history), its build cases (E1/E2),
  the UART commander (`hil/uart.py`, `configs/control_uart_commands.conf`),
  `repo.CONTROL` and the H specification's commander protocol removed; DK B
  is kept quiet with the `Scan_New_Tags` image instead. I9 extended
  (current among many foreign advertisers). Production_HowTo and
  Kurzanleitung: fleet key and the Control tab (the full Kurzanleitung for
  2.0 stays Q9). Host suites: 1 446 passed.
- Committed d8099a2. Full run 2026-11-28 (`--hil --slow --run-builds`,
  6 h 09 min, `Testsuite/3_Results/2026-11-28_095117_d8099a2-dirty`):
  1 478 passed, 4 failed, 4 skipped (missing prerequisites), 6 xfailed.
  All A–G passed, including G19/G20 and the E builds with the key; H1–H3
  passed. Failures:
  - H4 (DSL partner not recorded): passed when rerun alone and after H3
    (3 passed), so it is a flake in the full run.
  - H9 and H13: tag 153 was not advertising (a 25 s scan showed only DK A),
    so this is the bench, not the firmware. H13 ran out its full 3 h. Rerun
    with the tag switched on.
  - H12: the Base did not end the link in readout 0 of 100 (the beacon's
    timeout did). The same failure happened on 2026-11-26 before Q10, so
    it is the test's first readout, not Q10.
- Rerun 2026-11-29 with tag 153 on (`Testsuite/3_Results/2026-11-29_202007_d8099a2-dirty`):
  H9 and H13 passed (2 passed, 11 min 46 s).
- Tag 153 on the 2.0 firmware (2026-11-29): release build for the tag
  with the test key (no production fleet key exists yet), flashed with
  erase via DK A's debug out. Bench checks from the advertisement and the
  readout, 11 of 11 passed: advert `99 00 00 00` (4 bytes, version 0);
  readout with MTU 498; set v1 (eco) accepted after 3 s, eco bit set; wrong
  MAC, a DSL set and an older version ignored; empty set v2 accepted after
  9 s, eco bit cleared; version 2 kept over a J-Link reset; contacts with
  DK B (253, partner beacon) recorded. (Script in the session scratchpad,
  not part of the suite.)
- H12 readout 0 (test, not firmware): `Dut.clear()` read only 4096 bytes
  of the J-Link's host-side RTT buffer, so a backlog from before the test
  could put an old `Central still connected after finished` line into
  readout 0. `clear()` now drains the buffer; H12 prints the lines around
  a timeout line. Host suites 1 430 passed. H12 rerun needs DK A without
  the tag on its debug out.
- H12 rerun 2026-11-29 with the fix (`Testsuite/3_Results/2026-11-29_212356_d8099a2-dirty`):
  passed, 100 of 100 with 'Transfer complete', no beacon timeout. H12 also
  passed once before the fix (2026-11-26), so the next full run confirms it.
- Open: class I on tag 153 (I9 optional), production fleet key.

*Control DK.* **Retired (decided 2026-11-28).** It is not ported to the new
format; the laptop is the only sender of parameter sets. Removed together with `DSZ` (done 2026-11-28):
`Network_Control_nrf54` to `retired/`, together with its build cases (E1,
E2 `test_e2_control_commander_builds`), the `DSZ` encoding contract (D3,
replaced by the new format), the UART commander (`hil/uart.py`,
`configs/control_uart_commands.conf`), its references in `repo.py`, the
H specification and `Testsuite/README.md`, and the Control sections of
`Kurzanleitung.md` and `Production_HowTo.md`. Q7 (UART commands for the
Control DK) is dropped.

*Order.* Step 0 (done) → format and DECISIONS.md → beacon (C, D, E3, G) → station
and page (B7) → H1–H4, I → docs (README, specifications, Kurzanleitung,
Q9).

**Effect on other items.** S1, S3, S9, S11 and B13 are not needed for the
laptop path (no UART, no DK Base); Q6 becomes part of the laptop
software, Q7 is dropped with the Control DK (retired 2026-11-28, see
*Control DK*). Keep the DK Base buildable as a fallback until the laptop
path has passed the release gate, and decide then whether the UART items
are still implemented.

### Q11 – Base autostart (#55)

`CONFIG_DSA_BASE_AUTOSTART` (bool, default `n`) in `Network_Base_nrf54`:
after `dk_buttons_init()` start connecting as button0 does (data level 3).
The test suite's `base_hil` image sets it as soon as it exists. Enables H5,
H6 and H9, which are skipped today because the Base waits for a button.

**Test only, never in operation:** the Base may start reading out only when
the logger is ready, otherwise the beacons delete data that nobody writes.
The release configuration must not set it; E3 gets a check for that, like
for `CONFIG_DSA_DEV_FORCE_ID`. Once S17 exists, the hardware tests send the
logger's ready message themselves.

Done 2026-11-24 (with B17/B19): `CONFIG_DSA_BASE_AUTOSTART` starts scanning at
boot with `CONFIG_DSA_READOUT_LEVEL` (production 3, `base_hil` 1); E3
`base_release_conf_files_do_not_autostart` keeps it out of the release
configuration. H5, H6 and H12 run on DK B; H9 needs a tag listed in
`boards.toml` `[tags]`.

### Q12 – Forced device ID for tests (#57)

`CONFIG_DSA_DEV_FORCE_ID` (int, default 0 = off) next to the other
`DSA_DEV_*` options; when set, it replaces the ID looked up from the device
address in `radio_ids.c`. Enables H5 with ID 48. E3 already checks that no
release configuration sets it.

**Implemented 2026-12-03**, committed:

- Kconfig: `int`, range 0–254 (255 stays "unknown"), `depends on
  DSA_DEV_VALIDATION`. With a plain `int` a release `.config` would always
  contain `CONFIG_DSA_DEV_FORCE_ID=0` and fail E3; with the dependency a
  release build has no such symbol. The test images turn the development
  options on through their synthetic data.
- `get_device_id()` (`device.c`) returns the forced ID without the address
  lookup; boot line `Forced device ID 48`. Only the advertisement uses the
  ID; the contact filter checks other beacons' addresses, header v2 carries
  the address and the station does not check it against the ID.
- Tests: E3 `test_e3_forced_id_reaches_the_test_build` (`--run-builds`: the
  test image gets 48); G23 `test_g23_station_reads_forced_id_48`: the same
  regression as H5 (2e1f52d, ID 48 = ASCII `'0'`) over the laptop station,
  so it stays covered if the DK Base retires (6.6).
- H5 with ID 48 reworked: it reset DK A before the Base was flashed and
  its UART captured, so the autostarted Base read DK A unseen and the test
  timed out. Now as the other H5 case (UART first, then the reset; the
  contacts counted across readouts), and every message the Base writes
  must carry ID 48.
- Results: host suite 1 484 passed; E3 with `--run-builds` 23 passed (the
  test image has 48, the release build no symbol); on DK A/B G1, G23, both
  H5 cases green.

### Q13 – Cancel a self-report

Today a 3 s press stores a self-report at once (BI 2.2); a press by mistake
cannot be taken back, and the analysis cannot tell it from a real one.

Proposal:

1. **Pending window:** after the 3 s press the report is held as pending
   for `CONFIG_DSA_SELF_REPORT_CANCEL_WINDOW_S` (proposal 30 s) with the
   time of the press, the LED signals as today. When the window ends
   without a cancel it goes into the RAM ring as now, with the original
   time.
2. **Cancel sequence:** within the window, three short presses (each
   < 1 s, at most 1 s apart) drop the pending report; the LED confirms with
   three short blinks. A sequence outside a window does nothing, and a
   long press never counts as a short one, so normal handling of the tag
   does not cancel anything.
3. **Edge cases:** a second 3 s press within the window commits the first
   report and starts a new window; a readout during the window sends only
   the committed reports, the pending one goes with the next readout; a
   reset during the window loses the pending report (at most 30 s).

No protocol change. Alternative, if cancelled reports must stay visible
in the data: store the report at once and the cancel as its own record
(new domain or flag); that changes the format and belongs to protocol v2
(chapter 4, with S6). To decide before implementing.

Tests: host test of the press state machine (window, sequence timing, long
press, second report, reset); on DK A through a test-only hook that feeds
press events (button not drivable from the PC); class I by hand on a tag
(`TAG_CHECKLIST.md`). Documentation: BI 2.2 and `Kurzanleitung.md` (Q9).
Related: S10, S20 (same self-report storage path).

#### Implementation plan (2026-12-07, decided)

**Done 2026-12-08** as planned: host suite (C4 with 8 new cases, B1, B7,
A1), E1–E3 (incl. the script build), G on DK A incl. G27 new and G16, G26,
G24 green (G21 flaky once, green alone); `DECISIONS.md` 2026-12-07. Self-report
flash: 26 slots instead of 34 (4-byte entries). BI 2.2 not changed (BI
describes the 1.x deployment only); class I on a tag still open.

Decided 2026-12-07: the report is stored at once and the cancel is its own
record, exported with the self-reports (the alternative above; replaces the
pending window of the proposal).

- **Behaviour:** a 3 s press stores the report at once (LED as today) and
  opens a window of `CONFIG_DSA_SELF_REPORT_CANCEL_WINDOW_S` (30 s). In the
  window a 3 s press is ignored (no report, no record, no LED); 3 pushes
  (debounced presses, `CONFIG_DSA_SELF_REPORT_CANCEL_PRESSES`) within
  `CONFIG_DSA_SELF_REPORT_CANCEL_SPAN_MS` (2 s) store a cancel record, the
  LED confirms with 3 short blinks and the window closes (a correct report
  can follow at once; one cancel per report). Outside a window pushes do
  nothing. The press that made the report does not count. A reset in the
  window keeps the report (no cancel possible any more). Synthetic dev
  reports open no window.
- **Record:** entry 3 → 4 bytes `[kind][24-bit time]`; kind 0 report (its
  time), kind 1 cancel (time of the cancelled report: matched across
  readouts when the report went out during the window). S12 bit set for a
  cancel as well. `SELF_REPORT_STORAGE_VERSION` 4 → 5 (old blocks are not
  read; dev boards only).
- **Export:** new NUS flag `0x0B` (`DSA_NUS_FLAG_SELF_REPORT_V2`), header as
  today (flag, count), 4-byte entries; `0x06` stays for old firmware.
- **Decoder / station:** `0x0B` decoded to `Self-report time: T` and
  `Self-report cancelled: T`; ackable; `Transfer complete ... self-reports: N,
  self-report cancels: M, eco sessions: K` (decided 2026-12-07); state file
  column `self_report_cancels`.
- **Tests:** C4 (state machine at GPIO level: cancel, too slow, after the
  window, long press in the window, report after a cancel, pushes in idle;
  4-byte records), C1/C2 where the entry size enters, B1/B7 (decoding,
  counts, ack), D (flag and layout), G on DK A through a test-only
  `CONFIG_DSA_DEV_SELF_REPORT_SCRIPT` (debounced events at boot: report,
  long press in the window, cancel, pushes in idle), G16/G26 adjusted, E3
  (script refused in release builds), I by hand (`TAG_CHECKLIST.md`).
- **Docs:** `DECISIONS.md`, chapter 4 and 5 here, BI 2.2, `Kurzanleitung.md`.

### Q14 – Block sequence and boot number in the export

Split from S22 (2026-11-25), not now. S22 stores per flash block its
sequence number and the boot it was recorded in (boot number, the newest
block's + 1 at init). The export does not send them yet. With them:

- duplicates after a reboot during a block's export (S22 point 5) are
  dropped exactly by beacon + sequence + index in the block, instead of by
  comparing records (which fails if the same ID can occur twice in one
  second with the same RSSI);
- contacts from flash recorded before a reboot can be dated: their timer is
  the uptime of an earlier boot, and the pipeline can take that boot's
  timer zero from an earlier readout of the same boot number; today they
  are dated with the current boot's timer zero (wrong when the beacon
  rebooted after them).

Change: the export marks each flash block (sequence, boot number) and the
RAM part (current boot); protocol v2 (chapter 4, with S6), logger decodes
it, pipeline uses it. No firmware storage change needed.

### Q15 – GUI for the laptop station; beacon state file

Proposal 2026-11-26 (mock-up "DSA Station GUI", claude.ai artifact). The
station serves one page on 127.0.0.1 (`aiohttp` in the same asyncio loop as
`bleak`; optionally `pywebview` for a window); the CLI stays.

- **Control:** start; stop after the current readouts or stop now (safe:
  every acked batch is on the disk); minimum data level; types DSA / DSL;
  which beacons: every one, only listed IDs (several, ranges), or the one
  read out longest ago first (priority order, reading until stopped);
  parallel readouts (S23). Settings apply from the next scan.
- **Display:** current readouts with progress, beacons in range with the
  reason why each is or is not read, finished readouts, a load estimate.
- **`Last_Beacon_State.log`:** one line per beacon, `;`-separated with a
  header line: `id;type;last_readout;result;self_reports;eco_sessions;
  voltage_mv;battery;status_byte;status;uptime_s;last_seen;rssi;level`.
  Read at start, rewritten after every readout (temporary file, fsync,
  `os.replace`), advertisement values at most every 5 min. Shown as a
  sortable table (every column) with filters.
- **Implementation:** a `StationController` (settings, start/stop, events)
  instead of the fixed loop of `run_station`; scan with a collection window
  of about 1 s (priority order), passive scanning; GUI updates at most once
  per second. Tests in B7 (controller, state file, both stops) and against
  the HTTP API.

**Implemented 2026-11-26**, committed (1e2fe82): `station_gui.py` (controller,
HTTP server; `python station_gui.py` opens the page) and `station_gui.html`;
`Last_Beacon_State.log` in `dsa_station.py`, written by the CLI as well.
Deviation from the proposal: the HTTP server is the standard library's
asyncio instead of `aiohttp` (nothing to install on the field laptop; one
page and five routes). It listens on 127.0.0.1 only; changing requests need
the header `X-DSA-Station` and a local `Host` (no foreign page, no DNS
rebinding). The collection window is 1 s after Start; afterwards the scan
runs on and every pick takes the best beacon heard so far. Tests: B7, 27
new cases (state file, controller with both stops and the orders, HTTP
API). Live with the laptop adapter: passive scan works, DK A, DK B and tag
153 read on up to 3 links, state file with voltage, uptime, battery and
status; page checked in Chrome against a simulated station (20 beacons).
Not done: `pywebview` (the page opens in the browser).

**Follow-up (2026-11-27, with Q10 Control): mark a beacon deactivated.**
**Implemented 2026-11-27**, not committed: as planned below. B suite green
(730 passed, 3 known xfail; B7 +3 tests, 4 extended). Page checked in
headless Chrome against a simulated station (button with confirmation,
filter and count, *deactivated, heard again* after a restart). Live with the
laptop adapter: DK A (ID 254) deactivated, read out after Start
(`finished`), mark kept; a state file without the column loaded as all
active; mark kept across a restart of the GUI. The Control part uses the
mark later.

*Behaviour.*

- *Beacon states* table: per row a button *Deactivate* / *Activate*
  (deactivating asks for confirmation); a deactivated beacon is shown greyed
  with a tag *deactivated* and the date; filter *hide deactivated* (on by
  default).
- Heard again: the mark stays (a retired tag in a drawer may still
  advertise); the row shows *deactivated, heard again* when `last_seen` is
  later than the mark, and the operator decides whether to activate it.
- The readout is unchanged: a deactivated beacon that is heard is still
  read out, so no data is lost.
- Control part (Q10, later): a deactivated beacon does not count for the
  rotation nor for the per-type counts.

*Implementation plan.*

1. `dsa_station.py`, `BeaconStateStore`:
   - `STATE_COLUMNS` gets `deactivated` as the last column (date and time,
     empty when active). `load()` already reads a file without it as "all
     active" (missing columns are empty); an older station that reads a new
     file ignores the extra column.
   - New `set_deactivated(beacon_id, on) -> bool` (`KeyError` for an unknown
     ID; returns whether it changed); writes the file at once, like a
     readout. `record_advert`, `record_readout`, `record_failure` leave the
     column alone, so the CLI keeps the mark too.
2. `station_gui.py`:
   - Route `POST /api/beacons/deactivate`, body `{"id": <int>, "deactivated":
     <bool>}`; the same header and `Host` checks as the other changing
     routes; 400 for a wrong body, 404 for an unknown ID; answers with the
     beacons table (`beacons()`, which carries the new column by itself).
   - The change is shown in the page's event list (`_note`: `Beacon 52
     deactivated`). Deviation from the first idea: no line in the readout
     log. Its lines are beacon messages (`<time>,ID: <id>,<message>`) that
     the postprocessing parses; an operator line would be a log format
     change (chapter 4). The date of the mark is in
     `Last_Beacon_State.log`.
   - Readout selection (`reason`, `candidates`) unchanged.
3. `station_gui.html`, `renderStates()`:
   - column `deactivated` as a tag (*deactivated* with date, or
     *deactivated, heard again*); rows greyed with a class; a last column
     with the button (event delegation on the table, `post()` with the
     header, then reload the table);
   - checkbox *Hide deactivated* (on) next to the other filters; the count
     line says how many are hidden.
4. Tests B7 (`test_b7_station.py`, `test_b7_station_gui.py`):
   - state file: header with 15 columns; a file without the column loads as
     all active and is written back with it; `set_deactivated` writes at
     once, an unknown ID raises, a second call changes nothing; a readout
     and an advertisement keep the mark; the mark across a restart (load);
   - controller: a deactivated beacon in range is still read out;
   - HTTP: the route (activate, deactivate), without the header 403, wrong
     body 400, unknown ID 404; `test_b7_page_uses_only_the_api_routes` with
     the new route.
5. Docs: `Network_Logger+BT_PC/README.md` (column, button, filter),
   `Testsuite/1_Specification/B_logger.md` (new rows; the 14-column test
   becomes 15), this section and the Q15 row (status).
6. Check: whole B suite (`pytest tests/logger`), the page in Chrome against
   a simulated station (deactivate, filter, heard again), then live with the
   laptop adapter: the running GUI restarted, DK A deactivated and still
   read out, mark kept after a restart of the GUI.

Size: about 60 lines of code in the station and the page, about 10 tests.
Firmware unchanged.

**Requirement (2026-11-27):** after a start of the laptop or of the
application the station may scan at once (the page shows the beacons in
range), but it connects and reads out only after Start, and it sends a
command only on the Send button. Nothing starts the station by itself (no
autostart entry, no resumed state). The implementation does this already
(B7 `test_b7_controller_reads_nothing_until_started`).

**Fixed 2026-11-27:** with an `--output-dir` that did not exist yet, the GUI
(and `dsa_station.py`, `dsa_logger.py`) ended at once with
`FileNotFoundError`. `LogOutput.open()` now creates the folder; B4
`test_b4_missing_output_folder_is_created`; checked live with the station.
Not committed yet.

### Q16 – Switch between DSA and DSL at runtime (potential)

**Potential item, not decided (2026-11-27; kept as potential 2026-11-28).** Today the type of a beacon is
its advertised name, fixed at build time (`CONFIG_BT_DEVICE_NAME`; `DSL`
only through an extra conf file). Turning a tag into a location beacon, or
back, needs a reflash. With per-type parameter sets (Q10) the type would
better be a setting:

- The type stored in the parameter storage, default from
  `CONFIG_BT_DEVICE_NAME`; the advertising data built from it at start and
  after a change.
- Set by a command for one ID (not by a type's parameter set: the type
  chooses which set a beacon takes). Needs the single-ID command that Q10
  leaves out (own marker, same key and MAC), or a button sequence on the
  tag (as Q13).
- On a change the beacon drops its parameter version to 0 and returns to
  the firmware defaults; the new type's set reaches it like any set.
- The station logs the change (new type in `Last_Beacon_State.log` and a
  line in the readout log); the evaluation must date which type a beacon
  had when (the contact code of the receivers uses the type for the RSSI
  threshold, `network_evaluate_contact(…, is_location)`).
- Tests: C (stored type, defaults after a change), G on DK A (DSA → DSL →
  DSA, other beacons count its contacts with the location threshold), B7.

### Q17 – Parameter sets over a connection

Planned and implemented 2026-11-30. Replaces the transport of the Q10
Control part (the station advertises the set, the beacon picks it up in its
scan) by a short connection per beacon. Content, versions and the fleet key
stay as in Q10. **Broadcasting is removed** (decided 2026-11-30): the
beacon's scan path for sets, the station's WinRT publisher and its "Share
across devices" check. Decision record: `DECISIONS.md` 2026-11-30.

*Why.*

- Runs on every operating system the station runs on: the advertising
  carrier exists on Windows only (macOS cannot send manufacturer data,
  6.6); the "Share across devices" condition on the laptop goes away.
- Direct confirmation per beacon: applied, or rejected with the reason.
- Larger sets: one write carries up to 74 parameters with ATT MTU 247
  instead of 6 in an advertisement.
- No replay: the MAC covers a one-time challenge from the beacon; the
  accepted risk of Q10 (a recorded set applied late) disappears.
- Eco mode no longer delays a set: eco slows the beacon's scanning (one
  burst every 300 s), not its advertising.

*Rules.*

- A connection is either a readout or a command connection, never both.
  The station opens a command connection only for a beacon that is not in
  a readout and starts no readout on a beacon in a command connection. The
  beacon enforces it: the first command of a connection (`st` or `pn`)
  fixes its kind; `st` in a command connection is ignored (log line),
  `pn` / `ps` in a readout connection are answered with `busy`.
- Which beacons need a set: as in Q10, a beacon whose advertised set
  version (4th manufacturer byte) is not the active version of its type
  and that is not marked deactivated.
- Versions as in Q10 (per type, 1–255, the beacon accepts only a higher
  one); a set is still complete (all parameters back to the defaults, then
  the set).
- S16 (time sync) is not part of Q17; it stays as planned and is taken up
  later.

*Protocol* (NUS; station → beacon on RX, write with response; beacon →
station as notifications with the new flag `DSA_NUS_FLAG_PARAM` 0x09):

| Step | Direction | Bytes |
|---|---|---|
| 1. Challenge request | station → beacon | `pn` |
| 2. Challenge | beacon → station | `09 'N'` + 8 random bytes (`bt_rand`), valid once and only in this connection |
| 3. Set | station → beacon | `ps` + format 0x02 + type (`'A'` / `'L'` / `'T'`) + version + count + triples (parameter + 16-bit value, as today) × count + MAC 16 bytes |
| 4. Result | beacon → station | `09 'R'` + result code + version now running + detail (parameter code for a value error, else 0) |

- MAC: the first 16 bytes of HMAC-SHA256(fleet key, `"DSA-PS"` + challenge
  + bytes from the format byte to the last triple).
- Count at most 32 (more than the 14 parameters defined); a parameter twice
  in one set is malformed.
- Result codes: 0 applied (saved and advertised), 1 already running this
  version, 2 lower version, 3 MAC wrong, 4 no or used challenge, 5 other
  beacon type, 6 malformed, 7 unknown parameter, 8 value out of range,
  9 busy (readout connection), 10 storage error.
- All or nothing: every value is checked before anything is applied
  (today an invalid value is skipped and the rest of the set applies). A
  rejected set changes nothing.
- The result is sent after the version is saved: `applied` means the set
  survives a reset.
- A lost result is harmless: the station connects again and gets
  `already running` (code 1).

*Timing* (bench 2026-11-30, laptop → DK A with v1.0.0, 12 cycles, none
failed): connect 0.10 s (once 3.1 s), subscribe 1.35 s, one write with its
answer 0.12 s, disconnect 0.11 s. A command connection to a beacon the
station already sees: about 1.8 s (connect, subscribe, challenge, set,
disconnect); 150 beacons in range about 4.5 min on one link, about 1.5 min
on three. Compared with advertising: a single beacon is faster (today
≤ 7 s in normal mode, ≤ 300 s in eco mode), the whole fleet slower (today
all at once).

*Implementation.*

1. Format and contract.
   - `shared/common_include.h`: `DSA_NUS_FLAG_PARAM`, `PARAM_SET_*` for
     format 2, result codes.
   - `dsa_command.py`: `encode_v2(key, type, version, values, challenge)`,
     `decode_result()`; `check_size()` to 32 parameters.
   - D4 adapted: the station's encoding against the beacon's decoder (host
     build), MAC test vectors.
2. Beacon: all-or-nothing check.
   - `led_command_valid()`, `network_command_valid()`,
     `radio_command_valid()`, `motion_command_valid()`: the checks that are
     in the `*_apply_command()` functions today, without applying.
   - `radio_apply_parameter_set()` returns 0 or the first invalid or
     unknown parameter, and then applies nothing.
   - C3, C8, C9, C10 extended (each check function; a set with one bad
     value changes nothing).
3. Beacon: command connection.
   - `nus.c`: `pn` and `ps` in `nus_received()`; kind of the connection
     (none / readout / command); challenge per connection, cleared after
     use and at disconnect; idle timeout as for readouts.
   - `param_set.c`: `param_set_submit(conn, data, len)` instead of
     `param_set_offer()`; the storage work queue checks the MAC and the
     version, applies and saves; the result goes out on the transfer work
     queue (not from the BT RX thread).
   - The scan path for sets is removed (`param_set_offer()` in
     `scan_cb`).
   - C12 rewritten: every result code, a challenge used twice, a challenge
     of an earlier connection, `st` in a command connection, `pn` in a
     readout connection, 32 and 33 parameters.
4. Station: command links.
   - `dsa_command.py`: `send_set(client, key, version, values)` over one
     connected link (subscribe, `pn`, `ps`, result within 5 s).
   - `CommandController`: per beacon the state (pending, confirmed with
     version, rejected with reason, last attempt); Send activates the
     versions and starts the rollout, Stop pauses it.
   - `StationController` (scheduler): command connections take the free
     links first (they are short), readouts the rest; one beacon is never
     in two connections; after a failed attempt the beacon waits 30 s;
     after a rejection other than `busy` it is not tried again until the
     set changes.
   - `Commands.log`: a line per result,
     `<time>;result;<id>;<type>;<version>;<code>`.
   - GUI Control page: per beacon pending / confirmed / rejected (reason)
     next to the advertised version.
   - Removed: `WinRtPublisher`, the publisher rotation, the "Share across
     devices" check.
   - B7 extended with a fake link: rollout, confirmation, each rejection,
     retry after a lost result, never a readout and a command connection
     to one beacon at the same time.
5. Bench (HIL).
   - G19 rewritten: set confirmed with `applied`, kept after a reset,
     advertised version; a second send gives `already running`.
   - G20 rewritten: MAC, used challenge, lower version, wrong type, one
     invalid value (nothing applied), `st` in a command connection, `ps`
     during a readout.
   - New G21: duration of one command connection (median of 20, kept as
     the reference).
   - H: DK A and DK B as beacons with readouts running: both confirmed,
     never in two connections.
   - I: tag 153, set confirmed, kept after removing the battery.
6. Docs: DECISIONS.md (transport, challenge, all or nothing),
   Kurzanleitung, station README, specifications B7, C12, D4, G19–G21,
   TRACEABILITY.

*Results 2026-11-30.*

- Host: 1 461 passed (A–D, C 289), 58 hardware skips, 6 known xfails;
  E builds green; F on DK A green.
- DK A: G (non-slow) 23 passed incl. G19, G20 (both), G21; H (non-slow) 16
  passed incl. H1 (every invalid value rejected as a whole set) and H2.
- G21: a command connection to a beacon Windows has already discovered
  takes 0.25 s median (0.23–0.77 s); a first connection about 1.9 s
  (service discovery). Windows aborts some connection setups right after
  the previous link: the station tries again after 2 s (twice), then 30 s.
- Found on DK A and fixed in the same change: a set that changes the radio
  mode is applied while the station is connected, when the beacon cannot
  start connectable advertising. Before the fix an eco set left the
  beacon without advertising until a reset (H2). Now
  `radio_apply_mode_locked()` only sets the intervals while connected,
  and `radio_recycled()` applies the whole mode after the link (advertising
  first, then scanning; a bare restart failed with err -13 after a
  continuous scan had been started during the link). C9 covers both. The
  motion eco override during a readout had the same latent problem.
- The challenge is made on the transfer work queue, not in the BT RX
  thread (`bt_rand()` may wait for the controller).

Depends on the Q10 Control part (content, versions, key, GUI). Prio 2 like
the Control part of Q10. Effect on 6.6: a station on macOS or Linux needs
no publisher; the condition "Share across devices off" goes away.

---

## 4. Protocol and log format changes

Items marked ✔ must be released **together** in Beacon, Base and logger:

| Change | Beacon | Base | Logger | Old logs |
|---|---|---|---|---|
| Framing v2 (S1) | – | ✔ | ✔ (v1 kept) | unchanged |
| Header v2 (S6, Q5, S13; station only) | ✔ | – (stays on v1) | ✔ (station decodes v1 and v2) | unchanged |
| Time stamp format (S5) | – | – | ✔ | unchanged |
| New lines (Q1 done 2026-12-04, Q3, Q6, S8, B8) | – | ✔ | ✔ | unchanged |
| Parameter-set version in header v2 (Q8, changed 2026-12-04) | ✔ | – | ✔ (station decodes it) | unchanged |
| Authenticated commands over a command connection (Q10, Q17) | ✔ | – (Control: laptop) | ✔ (station sends) | – |
| Parameter-set version as the 4th advertised byte (Q10) | ✔ | ✔ (accepts ≥ 3 bytes) | ✔ (accepts ≥ 3 bytes, `param_version`) | – |
| Self-report pending bit (S12, done 2026-12-05) | ✔ (radio status bit 7) | – | ✔ (station reads regardless of the level) | – |
| Self-report v2 with cancel records (Q13, done 2026-12-08) | ✔ (flag 0x0B, 4-byte entries, storage version 5) | – | ✔ (`Self-report cancelled: T`, count `self-report cancels: M`) | unchanged (0x06 still decoded) |
| Logger clock lines (S14) | – | – | ✔ | unchanged |
| Logger ready message to the Base (S17) | – | ✔ | ✔ | unchanged |
| ~~Time sync (S16)~~ dropped 2026-12-04 | – | – | – | – |

Record each change in `DECISIONS.md` with a test (Release gate rule) and
bump `NETWORK_STORAGE_VERSION` only if the flash layout changes (it does
not for the items above). Beacons with firmware 1.x must be reflashed; a
mixed fleet is not supported.

## 5. Follow-ups outside this repository

- Postprocessing parser for log format v2 (time stamps, new lines,
  framing-v2 discard lines) in `SocialEnergy`; the 2026 pipeline stays as
  it is. New since 2026-12-04: header v2 lines incl. `Parameter Set` (Q8),
  the counts after `Transfer complete` (Q1), and station lines with
  `ID: Station` (Q6 start / settings / stop, S14 clock offset), which
  must be skipped or read, not taken as a beacon ID. New 2026-12-05: bit 7
  of the radio status in `Status:` lines is `self-report pending` (S12).
  New 2026-12-08 (Q13): `Self-report cancelled: T` lines withdraw the
  self-report with time T of the same beacon (also one from an earlier
  readout), and `Transfer complete` has the field `self-report cancels: M`
  between `self-reports` and `eco sessions`.
  New 2026-12-15 (S8): `Station: alive, <state>, readouts N, contacts N,
  connection failures N` every 60 s and `Station: resumed, no heartbeat
  for N s` after a gap; a station outage is a gap of more than about
  2 min between `alive` lines.
  New 2026-12-15 (Q3): the station writes a new file at local midnight; a
  session is all its files in name order. Each file starts with
  `Station: file, log format 2, station <version>, host <name>, time zone
  <name> UTC+01:00, <settings>[, continued from <file>]`, a day's file ends
  with `Station: continued in <file>`.
- Once B5 is fixed, the drift correction of the dating becomes a check
  rather than a correction for new data.

## 6. Status and suggested order

### 6.1 Done (2026-12-16)

| ID | State |
|---|---|
| B1, B2, B3, B4, B12 (beacon), B13, B17, B18 | fixed and committed; tests green on DK A (see the table in chapter 1) |
| B5 | fixed by NCS v3.4.2 (drift +28 … +31 ppm on three tags); early-watchdog follow-up parked 2026-12-15, decided by the power cycles (6.2, 6.7) |
| B7 | explained 2026-12-02 (a read-out block of the 1.0.0 NVS store came back); what remains is Q14 |
| B8, Q10 | laptop station (option D) instead of the DK Base and the Control DK: Base part committed 2026-11-25, Control part 2026-11-28 (d8099a2), replaced by Q17 |
| S2, S6, S13, Q5 | watchdog, readout header v2 (boot count, reset cause, discards, version, Bluetooth address), `VERSION`; committed 2026-12-01 (dfcfc7b) |
| S5 | log format v2: millisecond time stamps with UTC offset, on arrival; 2026-11-30 (3cf0b82) |
| S8, Q2 | station heartbeat every 60 s, verdict `OK` / `CHECK` per readout; 2026-12-15 (fb73efd) |
| Q3 | daily station log files with a `Station: file, …` header; 2026-12-15 (979bdd3) |
| S12 | self-report pending bit, the station reads regardless of the level; 2026-12-05 (068ed42) |
| S14 | laptop clock check against NTP; 2026-12-04 |
| S20, S22 | every full block to flash; flash store as a ring of RRAM slots without NVS; 2026-11-25 (55bdc73) |
| S23 | ATT MTU 498 (b0fcf7f), parallel readouts in the station (4127178); parallel link checks before the release (6.7) |
| Q1, Q6, Q8 | counts in `Transfer complete`, `Station:` lines for start, settings and stop, parameter-set version in the header; 2026-12-04 (Q8: 51ae5d5) |
| Q12 | forced device ID for tests; 2026-12-03 (d733fbb) |
| Q13 | cancel a self-report by three presses; 2026-12-08 (320c581) |
| Q15 | station GUI and `Last_Beacon_State.log` (1e2fe82), "mark a beacon deactivated" (d8099a2) |
| Q17 | parameter sets over a connection, broadcast removed; 2026-11-30 (3923981) |
| Q11 | Base autostart (test only) with E3 guard |
| B15 | fixed by S22; rechecked 2026-12-18 on DK A (LBS, then the beacon without erase: all contacts) |

Not done but closed: B6 parked 2026-12-02 (not reproducible); S16 and Q7
dropped; B9, B11, B16, B19, S1, S3, S4, S7 (candidate), S9, S11, S17, S19,
Q4 irrelevant since the Base and the UART logger were retired (6.6).

### 6.2 Open checks of done items

- **B5:** what the firmware does if the LFXO does not start: analysed
  2026-12-03 (B5, *Analysis 2026-12-03*): the boot waits in `mpsl_init()`
  without a timeout, before the watchdog starts. **Parked 2026-12-15:** no
  failed start seen (bench, field), the DK runs the same crystal at the
  same 17 pF, a tag that does not start is visible (it does not advertise)
  and loses no recorded data. Decided by the B5 power cycles (6.7): one
  failed start → implement the early watchdog (planned 2026-12-15: started
  through its registers in PRE_KERNEL_1 before `mpsl_init()`, same channel
  RR0, timeout and behaviour as S2, only fed after a warm reset; test-only
  hang before MPSL, E3 guard, F test); none → close as not needed.
- **B19 (irrelevant since 2026-12-03, 6.6):** H13 done 2026-11-24 (DK A and tag 153, the Base connecting the
  next beacon within 2 s): 0 of 740 readouts without `Transfer complete` in
  all three combinations, including the field firmware; the field loss is
  not reproduced on the bench (Findings 12). Left: the next field logs.

Postponed to the release preparation (6.7): the range test (Q10 / B8), the
sleep current (B5, I9), the parallel link checks (S23) and the B5 power
cycles.

### 6.3 Suggested priorities of the open items

In this order; within a group as listed. The reason for each group follows
it. Each group ends with the tests named in its items passing; a fixed
finding removes its `@finding` marks in the same commit (Testsuite README).

1. **Small, already analysed (days).** B12 and B4 done 2026-11-24. Left:
   Q12 (forced ID; enables H5 with ID 48 and G23; done 2026-12-03), first
   step of Q5 (`VERSION`,
   version at boot; enables the E3 version check and F2). Low risk, closes
   open tests. Acceptance: F2, H5.
2. **Decision Q10 (Base on the laptop) with its bench test** (throughput,
   range), in parallel with group 3. Decided 2026-11-25: option D, Base
   part implemented; S23 (MTU 498, parallel readouts) done 2026-11-26.
   Q15 (GUI, state file) done 2026-11-26. **Next: the range test over real
   distance (postponed) and the Control part. It decides S1, S3, S9, S11
   and B16 and the form of S17, so it must come before group 4.
3. **Logger (P1 data integrity).** *Irrelevant since 2026-12-03 (6.6),
   except B10 (shared decoder) and S5 (done).* B8 done 2026-11-25 by the laptop
   station (option D, Q10). Left for the UART logger (fallback): S4
   reader thread, then S5, S7, S14, B10, B11; B10 and S5 apply to the
   station as well (same decoder).
   B9 moved to group 4 (S17). The logger is the only place
   where data is still lost or corrupted without the beacon noticing.
   Acceptance: B1, B3, D1.
4. **Transport beacon → Base → logger (P1).** *Irrelevant since
   2026-12-03 (6.6): S17, S3, S1, B16 and B9 drop out with the Base.* The laptop Base is chosen
   (2026-11-25): it has S17 and the PC ack (S3) built in, and B16 does not
   occur there. Left: the range test over real distance. S17, S3 and S1
   only if the DK Base (fallback) stays in operation after the release
   gate; then S17 first (a Base that reads while no logger runs deletes
   data on the beacons; it also solves B9). B16 and the analysis
   of B7 (an export interleaved with a flush) go with it. Acceptance: B6
   and a capture with the port unplugged (no readout while no logger runs).
5. **Hangs and resets (P1).** B6 bench test (same setup as B5), S20
   (every full block to flash) with S22 (store without NVS, found with
   S20's G7 run; S20 needs it), then S2 watchdog. The bench test can start any time (it
   needs only the B5 setup); S20 comes before S2, because without it every
   watchdog reset loses everything since the last readout. The watchdog's
   cause record goes into the readout header with S6 (group 6), the
   watchdog itself does not wait for it. B6 bench test: DK and tag, 24 h
   against the PC clock, LFCLK source and LFXO status. Acceptance: F4.
6. **Protocol v2 as one coordinated change** (chapter 4): S6, S13, rest of
   Q5, S8, Q1, S12, Q8, S16 (Prio 2; dropped 2026-12-04), Q6. Beacon, Base and logger are
   released together; one format change instead of several. With the
   station only (6.6): header v2 (S6 slimmed, S13, Q5) is a beacon +
   station change, best together with S2 and the B6 stop detector.
7. **Remaining**, in this order (2026-12-16):
   1. Q14 (prio 2): block sequence and boot number in the export; beacon
      and station log; the last open item that changes the recorded data.
   2. B10: voltage flag decoded; small, shared decoder (station too).
      **Done 2026-12-22** (host tests; Finding 5 closed).
   3. S15: hourly log backup and disk-full warning in the station.
   4. S10, S24: checkpoint per domain, full batches across a block end.
      S21 (periodic flush of partial blocks) **done 2026-12-22**, made
      runtime-configurable (`P_NETWORK_FLUSH_INTERVAL_S`, default 12 h;
      host tests only, DK A recheck still open) - see its own section.
   5. S18: devicetree partitions (no effect on 2.0).
   6. B14: Scan_New_Tags scripts (no new tags to register for now).
      **Done 2026-12-22** (host tests; Finding 8 closed).
   7. Q9 last: quick guide and how-to, once the features are settled.

   Only if needed: S25 (if S23 is not enough), Q16 (potential). S7 is a
   candidate to drop (6.6). Done meanwhile: Q13 (2026-12-08), Q2, S8, Q3
   (2026-12-15), B15 (rechecked 2026-12-18); S11, S19 irrelevant (6.6), Q7 dropped.
8. **Release gate** (`Testsuite/1_Specification/Release_Gate.md`): A–H
   including `--slow` (incl. H9, H12, H13), G10 against 1.x (format
   change S22: no fault, old data not kept; beacons read out before the update), E3 on the
   release build, class I on the deployment tags.

Priority changes proposed: none for the existing items. B19 stays at 2 (no
contact is lost, but the dating loses the real-time bound of a fifth of the
readouts), with its verification required before the release gate. S19 is
new at 3, S20 new at 1 (a reset loses data in operation), Q13 new at 2,
S21 new at 3 (split from S20 on 2026-11-25), S22 new at 1 (2026-11-25:
without it S20 makes the flash stall near full, readouts break off),
Q14 new at 2 (split from S22).
Q10 split: Base part raised from 2 to 1 (2026-11-25: it is the fix of B8),
Control part stays at 2.
S4 lowered from 1 to 2 (2026-11-25: its cause, the internal postprocessing,
is gone since 2026-08-29; residual risk only, see S4).
New 2026-11-26: S23 at 1 (with many beacons in range one link loses data
through full stores), Q15 at 2, S24 and S25 at 3. The contact volume (one record per neighbour
and scan window) is not taken up: the encounter summaries of chapter 7
cover it (decided 2026-11-26).

### 6.4 Open bugs and risks in the order of work

Merged from the former bugfix plan on 2026-11-26 (`retired/Bugfix Plan.md`).
The rank is the order of 6.3, not the priority alone: small fixes with a
ready analysis first, P1 items that wait for a decision or a bench test
later. *Cause*: *known* = located in the code and reproduced by a test;
*suspected* = hypothesis, needs a bench test first.

| Rank | ID | Comp. | Bug | Effect | Cause | Planned fix | Prio |
|---|---|---|---|---|---|---|---|
| – (1) | S4 **irrelevant: Base / logger retired 2026-12-03 (6.6)** | Logger | Logger stalls block the serial reading | Receive buffer overflow, truncated messages (cause of B8, BI 3.2.3); internal postprocessing removed 2026-08-29, the structure remains; no trace since then (32 readouts, checked 2026-11-25); H14 2026-11-25: a stall of 1 s or more loses contacts with the default buffer (816 of 5 000 after 1 s), none with 1 MB up to 5 s | *known*: reading, parsing and writing in one thread | 1 MB receive buffer **done 2026-11-25** (commit ebbf81c; H14, B6, F14); left: reader thread with a queue (with S5), `flush()` per message and `fsync` once per second in the writer thread | 2 |
| 2 | B10 (F5) | Logger | `DSA_NUS_FLAG_VOLTAGE` not decoded | Voltage packets missing in the log (voltage is in the header) | *known*: flag 0x03 not handled | Decode as `Voltage: <mV>` | 3 |
| – (3) | B11 (F6) **irrelevant: Base / logger retired 2026-12-03 (6.6)** | Logger | `--exclude` / `--omit-*` have no effect | None on the data | *known*: options parsed but not applied | Apply them to decoded lines, or remove them | 3 |
| – (4) | S17 **irrelevant: Base / logger retired 2026-12-03 (6.6)** | Base, Logger | Base reads out while no logger runs | Everything read out while the logger is stopped, crashed or the PC sleeps is lost (BI 3.2.4) | *known*: Base acts on buttons only, no link to the logger | Base connects only while the logger's `ready` (every 10 s) is fresh; stops acking when it lapses | 1 |
| – (5) | B9 (F7) **irrelevant: Base / logger retired 2026-12-03 (6.6)** | Logger | Traceback and end of capture when the COM port disappears | None by itself: the port usually disappears because the DK with the Base is switched off, which stops the readout. Data is lost only if the Base reads out again while the logger is not restarted (DK switched on again and button pressed; a port glitch or PC sleep with the DK still powered) | *known*: only `RuntimeError` caught | No logger fix (decided 2026-11-25): solved with S17, later; the Base then reads out only while the logger's `ready` is fresh, so a stopped logger stops the readout | 1 |
| – (6) | S3 **irrelevant: Base / logger retired 2026-12-03 (6.6)** | Base | Base acknowledges before the PC has the data | Batches lost when the PC does not read in time (BI 3.2.3) | *known*: ack once the batch is queued for the UART | RTS/CTS flow control, or a PC → Base ack per batch | 1 |
| – (7) | B16 **irrelevant: Base / logger retired 2026-12-03 (6.6)** | Base | Message in transit at the switch to the next beacon discarded after its ack | Rare loss of one batch (BI 3.3.2) | *known*: discard on switch since the fix of 2026-08-15; the ack was already sent | Write it out under its own connection's ID, or ack only after the UART sent it (S3); count first | 3 |
| 8 | B7 | Beacon | Contacts out of order within a readout | One case (105, 2026-08-23); a gap behind such a block can be missed | *explained* (2026-12-02): the first block of 105's boot of 2026-08-13, read out on 2026-08-14, came back after reboots in the NVS store of 1.0.0 | Nothing in the firmware (S22 replaced the store); Q14 for blocks resent across a boot; postprocessing: the 804 records are duplicates | 2 |
| 9 | B6 **parked 2026-12-02** | Beacon | Uptime stops without reboot (15 p2, 2026-08-14) | Beacon silent, clock frozen for about 1 h twice; records after it dated wrong (repaired in the postprocessing) | *suspected*: 32 kHz crystal oscillator stopped while asleep; less likely a race in the MPSL / GRTC sleep path | Bench test with B5 (LFCLK source and LFXO status at runtime, repeated eco commands); stop detector against an independent time base, record of the stop; watchdog running in sleep (S2) | 1 |
| – (10) | S2 **done: committed 2026-12-01 (dfcfc7b)** | Beacon | No recovery from a hang | A hung beacon stays silent until its battery is removed (BI 3.4.1) | *known*: no watchdog | WDT running in sleep (about 60 s), fed by a work item that checks scanning and advertising; cause recorded (S6); test F4 | 1 |
| 11 | B14 (F8) | Tools | Scan_New_Tags: `read_tags.py` → `generate_ids.py` breaks; HowTo outdated | New tags cannot be registered without manual edits | *known*: no `physical_id` column; HowTo documents a non-existent `--start-id` | Write the column, fix the HowTo; tests A3 | 3 |
| – (12) | B15 **fixed by S22, rechecked 2026-12-18** | Beacon | Foreign data in the storage partitions: 0 contacts | Only when a tag is flashed over another application without erase | *suspected*: mount-erase-retry or clear path of `flash_ring_store_init()` (same code as B1) | Reproduce on the DK with an RTT log, fix with B1; production flashing with `--erase` | 3 |
| 13 | S10 | Beacon | Self-reports and eco sessions sent twice after a reset | Duplicates (removed in the postprocessing) | *known*: readout progress written to flash only once at the end | Checkpoint after each domain | 3 |
| 14 | S18 | Beacon, Base, Control, Tools | Flash layout still from the deprecated Partition Manager | None in 2.0 (enabled explicitly on NCS v3.4); blocks moving past the v3.4 LTS branch | *known*: NCS v3.4 deprecates it, removed from NCS main end of 2026 | Same layout as devicetree partitions, same addresses; check against the v3.3 `partitions.yml`, G10, I6 | 3 |

### 6.5 Fixed bugs: effect, cause and fix

Fixed, checks open (6.2):

| ID | Comp. | Bug | Effect | Cause | Fix | Prio |
|---|---|---|---|---|---|---|
| S23 | Station | One readout at a time cannot keep up with many beacons in range | With 150 beacons within −80 dBm of each other 1 900–3 500 contacts/s are recorded, one link read about 1 500 (MTU 247): stores fill in hours and discard their oldest contacts | *known* (estimate and bench, 2026-11-26): stop-and-wait per link | ATT MTU 498 (b0fcf7f, 2 700/s per link) and parallel readouts in the station (`--parallel`, default 3; two DKs 3 460–4 690/s, no data lost); **implemented 2026-11-26**, committed (4127178); open: the slower second link, a readout with more beacons than links | 1 |
| B8 | Logger | Truncated data messages become fake records | Wrong contacts (bytes of following messages) in the logs | *known*: `_parse_data_message` only checks the `CR LF` after count × 5 bytes; the serial line between Base and logger can lose bytes | Solved by reworking the transfer instead of patching the parser (decided 2026-11-25, option D of `Release 2.0.md` Q10): the laptop reads the beacons itself, `Network_Logger+BT_PC/dsa_station.py`; each notification is one complete message, the ID comes from the advertisement, a batch is acked only after fsync. Beacon and DK Base request 1M PHY (more range, same rate). **Implemented 2026-11-25**: B7, A1, G16, G17 green, G and H on DK A/B green (H9 with tag 153, after a fix of the test's reset order); committed 2026-11-25. Bench: 217 491 of 217 491 contacts in every finished laptop run, 1M reached −20 dBm beacon TX power, 2M only up to −12 dBm. Open: range test over real distance (tag on a power bank); the UART path (fallback) keeps the parser as it is | 1 |
| B19 (F12) | Base, Logger | `Transfer complete` missing in 22 % of the field readouts with all contacts | The Postprocessing pipeline treats these readouts as incomplete (uptime model loses their real-time bound) | *unknown*: not B17 (H12); transfer ending after the contacts, Base output queue, or UART/logger path | Base ends the link after `finished` with the raw output too (**implemented 2026-11-24**, H12: Base ends 100 of 100); committed 2026-11-25 (cfd5bef); H13 (two beacons with data, tag 153): 0 of 740 readouts without `Transfer complete`, the field loss not reproduced; next check: the next field logs | 2 |
| B5 | Beacon | Clock about 240 ppm fast on all tags | Time error of about 21 s/day; dating needs a drift correction | *found on the bench 2026-11-23*: the LFXO runs, but the tag board's internal 9 pF load does not load the crystal as intended (+220 ppm on tags 153, 70 and 26, same curve); TF-M candidate ruled out | Move to NCS v3.4.2, whose tag board file Nordic corrected (LFXO 17 pF, HFXO 15 pF; +29 ppm at 17 pF on tag 153). **Implemented 2026-11-23**: E1/E2 green, partition layout identical to v3.3.0 (Partition Manager enabled explicitly, S18); drift with the v3.4.2 image +28 … +31 ppm on tags 153, 70, 26 (target met); F, G (incl. G10), H green on DK A/B; open: start-up / sleep-current checks; target < 50 ppm | 1 |
| B2 (F3) | Beacon | Storage-full bit never set | Loss through full storage invisible in `Status` | *known*: `flash_ring_store_append()` discards the oldest block silently, never `-ENOSPC` | Set `STORAGE_FULL_CONTACT` on discard, clear after a complete export; same for self-reports and eco sessions; discard counter in the header (S6). **Implemented 2026-11-23**: host, E1/E2, F1 (bit on the real flash), G1–G10, G12 green; G11 shows the bit on DK A since the B18 fix (2026-11-24) | 1 |

Fixed:

| ID | Comp. | Bug | Effect | Cause | Fix | Prio |
|---|---|---|---|---|---|---|
| B1 (F1) | Beacon | Contact flash wiped at every boot | Every reset loses all contacts in flash; network settings (RSSI thresholds, tracking) fall back to defaults until the next command. Confirmed on the DK (G7, G8, G10) | *known*: metadata check `pending_entries > pending_blocks × flush_batch` with `flush_batch = 0` rejects every non-empty store; `nvs_clear()` leaves NVS unmounted (`-EACCES`); `network_init()` returns before `network_params_load()` | Skip the bound for `flush_batch == 0` (check against `block_entry_capacity`), remount after `nvs_clear()`, load the parameters before and independent of the contact store, rebuild implausible metadata instead of clearing. Test fix: paced synthetic fill (G7, G8, G11 expected the wrong counts). **Implemented 2026-11-21**; F1, G7, G8, G10 green on DK A, I6 on tag 153 passed 2026-11-22 | 1 |
| B3 (F4) | Beacon | Manual eco mode stops scanning for good | A beacon set to eco by command records no contacts and receives no commands; only reflashing helps (not used in 2026) | *known*: `eco_scan_handler()` runs bursts only when `eco_override_active` | One place for everything eco does (log, LED, eco bit, bursts) in `radio_apply_mode_locked()`, bursts check the applied mode, scan error bit for bursts, LED stays off during eco. **Implemented 2026-11-22**; host tests, E1/E2 and H11 green on DK A, leaving by command checked once, automatic eco checked on tag 153, H2 waits for Q7 | 1 |
| B13 | Base | Name allow-list accepts only `DSL` | A Base built from `main` reads out only location tags | *known*: `"DSA"` commented out in `dsa_allowed_adv_names` | `"DSA"` uncommented (**done 2026-11-22**); Kconfig name filter, logged at start, later with the readout selection | 1 |
| B17 (F10) | Beacon | `finished` sometimes lost at the end of a readout | A central may treat a complete readout as incomplete; seen 1–3 in 40 readouts with a Windows central (2026-11-22) | *confirmed* for the Windows central; the Base gets `finished` in 100 of 100 readouts (H12, 2026-11-24) | After `finished`, wait for the central to disconnect (timeout 1 s). **Implemented 2026-11-24**: G9, G13 (100 readouts), G14, H12 green on DK A; with the production Base (raw output) the beacon's timeout ended the link until the Base part of B19 | 2 |
| B18 (F11) | Beacon | Contact flush slows to tens of seconds as the flash fills | From about two thirds full each flush takes seconds (39.7 s at 238 of 239 blocks): energy, storage work queue blocked, contacts dropped while RAM is full; G11 cannot reach the discard | *confirmed* (F5, 2026-11-24): metadata written after every block, so two NVS sectors per append; from block 120 the NVS garbage collection copies valid blocks | Metadata written only by an export; init rebuilds the ring from the blocks; an export deletes before it writes the metadata. **Implemented 2026-11-24**: host, F1/F5 on DK A (appends ≤ 54 ms up to full and with reboots), G green (G11 now only B4); one compaction per partial export remains (11 s for 139 unread blocks) | 1 |
| B12 (F9) | Beacon, Base | `printk` and boot banner in the release build | Beacon: power and flash. Base: text on the same UART as the binary data | *known*: `CONFIG_NCS_BOOT_BANNER=y` selects `PRINTK` | `CONFIG_NCS_BOOT_BANNER=n` and `CONFIG_BOOT_BANNER=n` in `prj.conf` (analysed 2026-11-23: one alone selects `PRINTK` again; image 14.5 KB smaller), banner on in the test `hil.conf`, E3 checks the release `.config`; Base console off the data UART (S9) **Beacon fixed 2026-11-24**: E1/E2/E3 green, tag release image without `PRINTK` (14.5 KB less); Base part with S9 | 2 |
| B4 (F2) | Beacon | Data levels 5–7 never advertised | None for readouts with minimum level ≤ 3; a Base threshold of 5–7 never triggers | *known*: count clamped to `UINT16_MAX`, `contact_status_from_count(uint16_t)` | `uint32_t` end to end; then G11 passes completely (B2) **Implemented 2026-11-24**: C3 (levels 5–7), G11 green on DK A | 2 |
| S22 | Beacon | Flash stalls for seconds near full; readouts break off (G7 with S20) | A flush or the retirement of a block blocks for 15 s and more once torn writes (resets) leave NVS full before the store counts as full; the readout ends on the idle timeout; with S20 the flash is nearly full most of the time | *known* (DK A, RTT log 2026-11-25): one block per 4 KiB NVS sector, torn sectors take space, NVS garbage collection copies valid blocks (B18) | Implemented 2026-11-25, committed (55bdc73; host, E, F and G on DK A green): no NVS, a ring of slots directly on the RRAM (block + CRC + retired marker, no metadata, progress within a block in RAM only: at most one block resent after a reset); 242 contact slots; no migration, beacons read out before the update to 2.0 (`Release 2.0.md` S22; Q14 later) | 1 |
| S20 | Beacon | Contacts stay in RAM until 23 700 are held | A reset (battery, brown-out, crash, watchdog) loses everything since the last readout (BI 3.4.1) | *known*: flush only at `CONFIG_DSA_NETWORK_FLUSH_THRESHOLD`; self-reports at 254, eco sessions at 63 | Implemented 2026-11-25, committed (55bdc73; host, E green; with S22 F and G on DK A green, G7 included): a full block (804 contacts, 64 self-reports, 16 eco sessions) goes to flash at once; flash full: new records stay in RAM; RAM at the threshold too: one block overwrites the oldest flash block, and so on; not during a readout. RRAM wear no limit (busiest field beacon about 40 years). Periodic flush of partial blocks split off as S21, not now (`Release 2.0.md` S20, S21) | 1 |

**Known, deliberately not fixed in 2.0:** readout without authentication
(any device can read out and delete a tag's data, test G12; chapter 7).

### 6.6 Station only (proposed 2026-11-30, decided 2026-12-03)

Proposal: retire the DK Base (`Network_Base_nrf54`), the UART logger
(`Network_Logger/dsa_logger.py`) in operation and the Control DK (retired
2026-11-28 already); the laptop station (`Network_Logger+BT_PC`, Q10, Q15)
is the only PC side. The UART logger's parser stays for the old logs and
the postprocessing; only its operation ends. Item states in the tables are
changed once this is decided.

**Items that disappear.**

| ID | Why |
|---|---|
| B9 | no COM port |
| B11 | options of the UART logger only |
| B12 (Base part) | no Base firmware |
| B16 | each station link writes and acks its own batches; there is no shared output queue |
| B19 (Base / logger part) | fault of the Base → UART path; the old field logs stay an analysis question (6.2) |
| S1, S3, S4, S9, S11, S19 | UART framing, flow control, logger reader thread, Base console, Base drain, Base advert log |
| S17 | built into the station (the logger is the reader) |
| Q4, Q6 (Base part), Q11 | port handling, Base buttons / UART commands, Base autostart; Q7 dropped already |

**Items that shrink or move to the station.**

| ID | What is left |
|---|---|
| S12 | beacon bit; the station reads a beacon with the bit regardless of the level |
| S16 | dropped 2026-12-04: the readout pairs (header uptime, S5 arrival stamp) suffice with the B5 fix |
| S25 | beacon and station; no Base part |
| S18 | beacon and Scan_New_Tags only; Base and Control need no migration |
| S8 | no Base heartbeat; a `Station: alive` line every 60 s (done 2026-12-15) |
| S7 | little need: each notification is a complete message, the B8 parser fault cannot occur; candidate to drop |
| Q2 | done 2026-12-15: verdict per readout on the console and in the GUI |
| Q1, Q3, Q14 | station log only (Q1, Q3 done) |
| Q9 | no Base, Control or UART logger instructions |

Unchanged: B10 (shared decoder), S14, S15. Not affected: all beacon items
and B14.

**Costs.**

- No fallback: the range test over real distance (6.2) becomes a release
  gate item. On the bench the laptop lost the link from −12 dBm beacon TX
  power on 2M PHY; on 1M it read at −20 dBm (B8).
- Q10 Control part and the Q15 follow-up (mark a beacon deactivated) must
  be committed; the station is the only sender of commands.
- Laptop advertising becomes critical for S16 and the commands ("Share
  across devices" off on the station laptop).
- Testsuite (done 2026-12-03): G24 replaces H9, G25 replaces H12, H13 is
  dropped; `Release_Gate.md` names them. G25 found Findings 15 (watchdog,
  fixed) and 16 (station readout limit, fixed). Before:
  the DK Base and UART logger tests retire (H-class with the
  Base, G16–G18 parts with the Base, B4 / B6 for the logger in operation;
  the parser tests stay for the old logs). The release gate items H9, H12,
  H13 need station equivalents.

**Gaps in operation with the station only** (what the DK Base, the UART
logger and the Control DK do today and the station does not):

1. **Settings and start / stop in the log.** The station writes only the
   beacons' messages; level, beacon types, parallel links, start and stop
   are not in the log (today: Base log line per button and the experiment
   log). Station form of Q6: a `Station: ...` line at start, at every
   settings change and at stop.
2. **Placement.** The DK Base sits on a USB cable where the beacons are,
   with the DK antenna and +8 dBm. The station reads with the laptop's
   built-in adapter at the laptop's position. Range unknown over real
   distance (see costs). A second adapter (USB dongle) is not supported by
   Windows next to the built-in one.
3. **Tags with firmware 1.x:** no gap. None holds data any more (user,
   2026-11-30), so no 1.x readout before the update is needed; commands to
   1.x tags (`DSZ` from the Control DK only) are not needed either.
4. **Link diagnostics.** The Base's RTT log shows PHY, connection interval,
   MTU and data length per link. Windows reports none of these to the
   station; the station logs the readout result only. Diagnosis of a
   range or throughput problem then needs the beacon side (RTT on a DK) or
   a sniffer.
5. **Platform.** The station needs Windows with a Bluetooth LE adapter
   (WinRT advertising for the commands); the DK Base and the UART logger
   run on any PC with a serial port.
6. **DKs remain as tools, not in operation:** Scan_New_Tags needs a DK
   with its scanner firmware and the serial `read_tags.py`; flashing tags
   needs a J-Link (DK debug out).

**Decision (2026-12-03):** the DK Base and the UART logger are retired
for now: not in operation, no further work on them. The code stays where
it is: the station imports its decoder from `dsa_logger.py`, the parser
reads the old logs, and the DK Base stays buildable for the remaining Base
tests and as a fallback should the range test fail. The items of the two
lists above are marked in the tables of chapters 1–3 (*irrelevant* or
*station only*). Costs above: the Q10 Control part and the Q15 follow-up
are committed (d8099a2); laptop advertising is no longer needed since Q17.

**Station on other operating systems (checked 2026-11-30).** Readout
(scan, connect, NUS, acks) uses bleak and runs on Windows, macOS and Linux;
only the advertising (Q10 commands, S16 time) depends on the OS.

| Advertisement content | Windows (station laptop, on air checked with DK B) | macOS (documentation and reports, not tested) |
|---|---|---|
| Manufacturer data (Q10 format, up to 27 bytes after the company ID) | sent | not supported (only name and service UUIDs) |
| Service data 16 / 32 / 128-bit UUID (0x16, 0x20, 0x21) | sent (Microsoft lists them as reserved, the stack sends them) | not supported |
| Name (0x08, 0x09) | refused | supported; since macOS 12 a name longer than about 8 bytes is dropped (developer reports, macOS 12, 15, 26) |
| Service UUID lists (0x02–0x07) | refused (only the Eddystone UUID 0xFEAA accepted) | supported; one 128-bit UUID (16 freely chosen bytes) fits in the main advertisement |
| Flags, TX power, appearance | refused | set by the system |
| Other types (URI 0x24, unlisted types) | sent | not supported |
| Extended advertising | not supported by this adapter | – |
| Interval, address | not settable (about 100 ms, rotating address) | not settable |

- There is no content both systems can send: a common carrier does not
  exist. A Mac could send one 128-bit UUID plus a name of at most 8 bytes:
  about 22 bytes of payload, enough for version, type, 6-byte MAC and 2
  parameters; untested, and the beacon would need a second decoder.
- Linux (BlueZ) can send manufacturer data; a BlueZ publisher is needed
  (not built, not tested).
- Consequence: a station on macOS reads out but cannot send commands or the
  S16 time by advertising. Commands and time over the readout connection
  work on every OS (beacon change); planned as Q17.

### 6.7 Before release (postponed 2026-12-03, not during development)

Listed when a release is prepared; not worked on during development.

- **Q10 / B8: range test over real distance** (postponed 2026-11-26). A
  release gate item since 2026-12-03 (6.6): there is no fallback in
  operation. On the bench 1M PHY read a full store at −20 dBm beacon TX
  power (B8).
- **B5: sleep current** at 9 and 17 pF with the power profiler (I9).
- **B5: oscillator start-up margin:** about 100 power cycles (coin cell,
  no debugger) with the v3.4.2 image, ideally also cold; each start
  checked over Bluetooth (advertising, header v2: reset cause power-on,
  boot count + 1). Postponed 2026-12-03: only a manual power setup exists
  (an automated one, e.g. the PPK2 as switched supply, would make it a
  script).
- **S23: parallel links:** one of two parallel links sometimes at about
  1 850 contacts/s instead of 2 700 (cause unknown, interval 15 ms); a
  readout with more beacons in range than links (tags with data).

## 7. Out of scope for 2.0

Reviewed and deliberately not planned for this release.

| Item | Why it matters | Why not in 2.0 |
|---|---|---|
| Readout authentication | Any phone (e.g. nRF Connect) can connect, send `st`, read the full history, and delete it by writing the ack. Fix: LE Secure Connections with a fleet key, or a challenge-response before `st`. | Decided out of scope; to be taken up in a later release. |
| Encounter summaries on the tag | One record per encounter (partner, start, end, number of sightings, min/mean/max RSSI) instead of one per 7-s scan: roughly 10–50× less data, faster readouts, longer battery life. With many beacons in range it also removes the readout overload (estimate 2026-11-26: 150 beacons within −80 dBm record 1 900–3 500 contacts/s, every advertisement in a scan window is a contact; S23). | Loses the raw records; would be an optional mode. Out of scope for 2.0. |

Also reviewed, no item: participant tracking through the fixed address is
covered by the data protection assessment; eco tags missing short command
broadcasts are covered by Q8; location beacons keep scanning as redundancy;
the RSSI threshold is already below the intended value; archiving release
builds is an operations task, not a firmware change.
