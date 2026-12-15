# Decisions

Short records of design intent. Add entries when the reason for a choice would not be obvious from the code.

## 2026-06-20: Keep Startup Thin

`main.c` should only initialize and start the system. Domain behavior belongs in owner modules.

## 2026-06-20: Route Commands Through Radio, Execute In Owner Domains

Commands arrive through BLE scanning, so radio owns transport and routing. The affected domain owns validation, behavior, and persistence.

## 2026-06-20: Keep Persistence Domain-Owned

Each domain owns its defaults and parameter meaning. The storage layer remains a generic load/save wrapper.

## 2026-06-20: Keep Advertised Status Compact

Advertisements expose only compact identity and status information so nearby devices can inspect state without a connection.

## 2026-06-20: Treat Contact Export Format As Protocol

The contact export shape is part of the external protocol. Changes require an explicit compatibility decision.

## 2026-06-20: Known Device Identity Is Centralized

Device identity mappings are kept in one place so scan filtering and local ID lookup stay aligned.

## 2026-06-20: NUS Export Drains Stored Contacts

The current export model treats a successful readout as consuming stored contact data.

## 2026-07-11: Self-Report Uptime Uses 24 Bits

Self-report timestamps are stored and exported as three big-endian bytes containing
the low 24 bits of uptime seconds. Values above `0x00ffffff` therefore wrap modulo
`0x01000000`. NUS receivers must parse flag `0x06` payloads as a sequence of
three-byte entries instead of the previous four-byte entries.

## 2026-07-29: NUS Contact Count Uses 24 Bits

The `DSA_NUS_FLAG_TIME_CONTACTS_VOLTAGE` packet contains the contact count as
an unsigned three-byte big-endian value. The packet layout is flag (1 byte),
uptime (4 bytes), contact count (3 bytes), and battery voltage (2 bytes).
Internal contact counting remains 32-bit; values above `0x00ffffff` saturate
on the wire.

## 2026-08-03: Export Drop Checkpoints Minimize Flash Writes

Contact and self-report exports defer metadata checkpoints for partial flash
block drops and sync once after the export loop. A reset before that sync can
therefore resend already acknowledged entries. This is intentional to reduce
flash writes; full-block retirement still persists the new queue head before
deleting the retired block.

## 2026-08-04: Contact Data Packets Carry Per-Packet Count

Each `DSA_NUS_FLAG_DATA` packet now carries a one-byte contact count directly
after the flag byte, followed by that many five-byte contact records. The count
is per packet, not the total remaining contact count.

## 2026-08-05: Battery Status Shares Network Status Byte

Battery voltage is sampled periodically and cached. NUS status responses report
the cached voltage instead of reading ADC during transfer. The advertised
network status byte keeps contact data level in bits 3..0 and carries battery
status in bits 7..4.

## 2026-08-05: Energy Conservation Bit Narrows Battery Status To 3 Bits

`BATTERY_LEVEL_MASK` moves from bits 7..4 to bits 6..4. Battery status only
ever takes values 0-3, so the narrower field loses no range. Bit 7 becomes
`ECO_MODE_MASK`, reporting whether the device is in inactivity-triggered
energy conservation mode. This is a protocol/advertised-data compatibility
change: any receiver that masked the network status byte with the old
`0xF0` for battery status must update to `0x70`.

## 2026-08-05: Inactivity Detection Overrides Radio/LED Without Persisting

A new `motion` domain (`src/motion.c`) watches the onboard ADXL367
accelerometer and, after a configurable period with no activity interrupt,
forces the tag into energy conservation mode: `radio_set_eco_override()`
temporarily forces `LOW_ACTIVITY` radio behavior and `led_suspend_blinking()`
stops the status LED. Both are non-persisted overrides layered on top of the
user's stored radio/LED preferences (`params_radio.mode`, `params_led`) —
they never call `radio_params_save()`/`led_params_save()`. Motion resuming
reverts to whatever the user had stored, not necessarily to `HIGH_ACTIVITY`.
The inactivity timeout itself is implemented as a software timer reset by
the accelerometer's hardware activity interrupt, rather than the ADXL367's
own inactivity register, so the configurable timeout isn't bounded by the
sensor's sample-count register width. Energy conservation state is not
persisted across reset; every boot starts active and re-evaluates from
there.

## 2026-08-07: Energy Conservation Keeps Normal Advertising, Duty-Cycles Scanning

Energy conservation mode no longer reuses `LOW_ACTIVITY` radio parameters.
Advertising keeps the normal (high-activity) interval throughout; only
scanning is reduced, on a much longer period (`CONFIG_DSA_ECO_SCAN_INTERVAL_MS`,
default 300 s) than the BLE scan-interval field can express (max ~10.24 s
per the Core spec). This is implemented as periodic application-triggered
scan bursts — `bt_le_scan_start`/`stop` toggled by a delayable work item in
`radio.c` — rather than a single `bt_le_scan_param`, since scanning is the
dominant power cost at any duty cycle above roughly 0.01%: a scan window
holds the receiver active for its full duration, while an advertising
event is a sub-millisecond burst regardless of interval. The
manually-selectable `LOW_ACTIVITY` radio command mode is unchanged by this;
only the automatic inactivity-triggered override behaves differently now.

## 2026-08-07: Development LED Indicator For Energy Conservation Mode

`CONFIG_DSA_DEV_ECO_LED_INDICATOR` (default `y`) makes `led_suspend_blinking()`
light the onboard blue LED solid instead of turning the status LED off while
in energy conservation mode, so the mode is visible on the bench. This works
against the point of energy conservation (an LED left on draws more power
than one that's off) and must be disabled before release; it's grouped with
the other `DSA_DEV_*` flags for that reason. The indicator LED
(`led1_blue`) degrades gracefully when a board doesn't provide it, unlike
the status/self-report LEDs which are required.

## 2026-08-07: Low-Activity Radio Mode Fully Replaced By Eco Mode

`LOW_ACTIVITY` is retired; `ECO_ACTIVITY` is now the only reduced-power
radio mode, for both triggers:

- **Manual and persisted**: `P_SET_RAD_ACTIVE` still exists and still
  persists via `radio_params_save()`, but now selects `HIGH_ACTIVITY` or
  `ECO_ACTIVITY` directly — a user can permanently put the tag in eco mode
  over BLE, independent of motion detection.
- **Automatic and temporary**: `motion.c`'s `radio_set_eco_override()` still
  layers a non-persisted override on top of whichever mode is stored,
  exactly as before, just renamed.

Both paths now funnel through one function, `radio_apply_mode_locked()` in
`radio.c`, which knows how to start/stop the eco scan-burst cycle
(`eco_scan_handler`) as well as the advertising restart — the two
mechanisms can no longer diverge in how "eco" is actually implemented,
unlike the old design where `set_ble_params()`/`update_ble_params()`
handled the persisted-mode path and a separate bespoke block in
`radio_set_eco_override()` handled the motion-triggered path.

**Protocol renames** in `shared/common_include.h`:

- `P_ADV_INTERVAL_LOWACTIVITY_MS` → `P_ADV_INTERVAL_ECO_MS` (same ID, same
  ms/BLE-unit semantics — kept runtime-adjustable and independent from the
  normal advertising interval per explicit request, even though its
  default now equals the normal interval rather than a slow ~10s rate).
- `P_SCAN_WINDOW_LOWACTIVITY_MS` → `P_ECO_SCAN_WINDOW_MS` (same ID, same
  semantics: the burst duration).
- `P_SCAN_INTERVAL_LOWACTIVITY_MS` is **retired, not renamed** — replaced by
  a new `P_ECO_SCAN_PERIOD_S` (a different ID, `P_BASE_RADIO + 7`). The old
  parameter was a millisecond BLE scan-interval value (max ~10.24 s); the
  new one is a plain-seconds burst period with no such ceiling, so reusing
  the old ID with new semantics would silently misinterpret any external
  tooling still sending the old format. Do not reuse `P_BASE_RADIO + 4`.

**Storage**: `radio_params` persists under a new key, `"dsa/radio2"`
(was `"dsa/radio"`), because the struct's field semantics changed at the
same byte length — reusing the old key would silently misinterpret
previously-stored bytes rather than falling back to defaults. Any
device already flashed with the old firmware starts fresh on radio
parameters after this update.

**Kconfig renames**: `DSA_LOW_ACTIVITY_ADV_INTERVAL_MIN/MAX_MS` →
`DSA_ECO_ADV_INTERVAL_MIN/MAX_MS` (defaults changed from ~10s to match the
high-activity defaults, 90/120 ms, per explicit request — advertising is
not reduced in eco mode by default, but remains independently
configurable). `DSA_LOW_ACTIVITY_SCAN_WINDOW_MS` → `DSA_ECO_SCAN_WINDOW_MS`
(default unchanged, 100 ms). `DSA_LOW_ACTIVITY_SCAN_INTERVAL_MS` is
removed with no replacement Kconfig default of its own; the equivalent
concept is `DSA_ECO_SCAN_INTERVAL_MS` (already introduced 2026-08-07,
default 300 s), which seeds `params_radio.eco_scan_period_s` in
`set_radio_params_init()`.

## 2026-08-07: Eco Session History Logged As Paired Enter/Leave Records

A new `eco_log` domain (`src/eco_log.c`, `src/eco_log_storage.c`) records
when the tag enters and leaves eco mode, structurally identical to
`self_report.c`/`self_report_storage.c` (RAM ring, own flash partition,
NUS export) but with a 6-byte paired entry — `[enter_time(3B),
leave_time(3B)]`, each the low 24 bits of uptime seconds, matching the
existing self-report/contact timestamp convention — instead of a single
timestamp.

A record is written only when a session **completes** (on leaving eco
mode), once both timestamps are known, rather than as two independent
immediate events. This was an explicit choice over logging enter and leave
as separate momentary events (which would match self-report's pattern
more closely and survive a reset mid-session): a paired record is directly
useful as a session duration without reconstruction, at the cost that a
session still in progress at reset is never recorded.

`radio.c` is the sole writer: `radio_apply_mode_locked()` — the single
function both the manual `P_SET_RAD_ACTIVE` command and motion.c's
override funnel through — tracks the last mode it actually applied and
calls `eco_log_enter()`/`eco_log_leave()` only on a real transition. This
means the log reflects actual radio behavior regardless of which trigger
caused it, not just motion-triggered eco specifically.

New NUS packet flag `DSA_NUS_FLAG_ECO_LOG` (0x07). `nus.c`'s
`send_eco_log()` mirrors `send_self_reports()` exactly and is sent in the
same transfer, after self-reports and before contact data.

New flash partition `eco_log_storage` (0x2000 bytes, matching
`CONFIG_DSA_ECO_LOG_FLASH_SIZE_BYTES`) added to `pm_static.yml`, growing
`nonsecure_storage` accordingly. New storage-fault bits
`STORAGE_FAULT_ECO_LOG_*` (BIT 13-17) added to `device.h`, folded into the
existing `STORAGE_FAULT_CONTACT_MASK`/`STORAGE_STATUS_CONTACT_ERROR` and
`STORAGE_STATUS_META_ERROR` — matching the same (already-deferred)
conflation of contact/self-report storage faults under one status bit,
rather than introducing a third inconsistency in a system already
scheduled for a status-reporting redesign.

## 2026-08-09: Advertised Status Byte Redesigned Around Field Diagnosability

The status-reporting redesign deferred in the eco-log entry above happened
now, driven by a specific framing: in production, a tag is worn/deployed in
the field and the advertised status byte (`ADV_POS_RADIO_STATUS`) — readable
by a passive BLE scan, no connection required — is the *only* diagnostic
channel available. That reframes which bits are worth the 8 available:
distinctions that don't change what a field technician would do (a scan
runtime failure vs. a scan config failure; a storage record fault vs. a
metadata fault) are worth less than currently-invisible conditions that mean
"this tag needs physical attention."

`STORAGE_FAULT_CONTACT_MASK`/`STORAGE_STATUS_CONTACT_ERROR`/
`STORAGE_STATUS_META_ERROR` (referenced by name in the eco-log entry above)
no longer exist. New layout in `device.h`/`shared/common_include.h`:

- Bit 0 `RADIO_STATUS_SCAN_ERROR` (was two bits, `RADIO_STATUS_SCAN_RUNTIME_ERROR`
  and `RADIO_STATUS_SCAN_CONFIG_ERROR`): both meant "not tracking contacts
  right now" to an outside observer, so `radio.c` now tracks
  `scan_runtime_fault`/`scan_config_fault` independently and ORs them into
  one advertised bit via `radio_update_scan_status()` — kept as two internal
  booleans specifically so one clearing doesn't clobber the other's state.
- Bit 1 `RADIO_STATUS_NUS_ERROR`: unchanged. Ranked most severe of the
  pre-existing bits on reflection — if set, the tag's data can never be
  retrieved over BLE at all.
- Bit 2 `STORAGE_STATUS_STORAGE_FULL` (new): contact/self-report/eco-log
  storage is full and actively discarding its oldest un-exported entries.
  This condition already existed as internal state
  (`contact_nvm_full`/`ram_log_ring`'s `nvm_full`) purely to gate flush
  retries, but was never surfaced — despite being real, ongoing data loss on
  a device whose entire purpose is data collection. `device_set_storage_full()`
  in `device.c` aggregates per-domain `STORAGE_FULL_*` bits the same way
  `device_set_storage_fault()` already aggregated fault bits.
- Bit 3 `STORAGE_STATUS_PARAM_ERROR`: unchanged position; mask now also
  includes `STORAGE_FAULT_MOTION_PARAMS`. `motion.c` was the only one of the
  four persisted-parameter domains (LED/network/radio/motion) that never
  called `device_set_storage_fault()` — an oversight, not a deliberate
  omission, closed here rather than left inconsistent.
- Bit 4 `STORAGE_STATUS_STORAGE_ERROR` (was `STORAGE_STATUS_CONTACT_ERROR` +
  `STORAGE_STATUS_META_ERROR`): merged, via `STORAGE_FAULT_STORAGE_MASK` now
  including the three `*_META` fault bits alongside init/read/write/delete.
  A record fault and a metadata fault both mean "the flash storage subsystem
  is unhealthy" to someone who can only reach the tag over BLE.
- Bit 5 `RADIO_STATUS_MOTION_UNAVAILABLE` (new): set once in `motion_init()`
  from `motion_available`. If the ADXL367 fails `device_is_ready()` or
  trigger setup, inactivity detection silently never runs and the tag is
  permanently stuck in high-activity mode — a battery-life risk with no
  prior visibility.
- Bit 6 `RADIO_STATUS_MOTION_PROBE_TIMEOUT` (new, 2026-08-11): see the entry
  below - only meaningful alongside bit 5.
- Bit 7: reserved.

`self_report.c`/`eco_log.c` share a generic `ram_log_ring.c` module (this
session's RAM-ring counterpart to `flash_ring_store.c`'s earlier dedup of
the flash layer), so the new storage-full bit was wired once, via a
`storage_full_bit` field on `ram_log_ring_config`, and both domains got it
for free.

## 2026-08-11: Motion Bring-Up Failure Splits Into Two Advertised Bits

Tags in the field have no RTT or power-measurement access, so when the
ADXL367 fails to come up after a genuine power-cycle (but works fine after
a debugger flash - a debug reset never drops its VDD rail, so it never hits
whatever race a real power-cycle does), the only diagnostic channel
available is what's already visible over BLE: the advertised status byte,
relayed by `Network_Base_nrf54` and printed by `dsa_logger.py`.

`RADIO_STATUS_MOTION_UNAVAILABLE` alone only says bring-up failed, not
where. `motion_init()` now does a raw I2C liveness read (retryable, unlike
Zephyr's one-shot `device_init()` - see the comment in `motion.c`) before
attempting the real driver probe, so it can tell apart "the chip never
once answered on the bus" from "the chip answered fine but something later
in bring-up failed anyway." Those are different bugs with different fixes,
so they get different bits: `RADIO_STATUS_MOTION_PROBE_TIMEOUT` (bit 6),
meaningful only alongside bit 5. Set means still unexplained - possibly a
power/timing/wiring problem outside what a longer retry window can fix.
Clear means the chip was confirmed alive, ruling that out entirely and
pointing at `adxl367_probe()`/`sensor_trigger_set()` instead.

## 2026-08-11: `param_storage_load()` Now Treats A 0-Byte Read As Not-Found

`STORAGE_STATUS_PARAM_ERROR` (bit 3) was set on every tag observed in the
field, for every one of the four persisted-parameter domains (LED/network/
radio/motion) - not a data-corruption symptom, since it reproduced on
freshly-flashed tags that had never had a parameter saved at all.

`param_storage_load()`/`param_storage_load_legacy()` treated `loaded < 0`
as the only "key not found" signal from `settings_load_one()`, matching
the ZMS backend's `csi_load_one`, which does return a negative errno on a
miss. This project builds with `CONFIG_SETTINGS_NVS` instead, which has no
`csi_load_one` - `settings_load_one()` falls back to the generic
`csi_load()` path in Zephyr's `settings_store.c`, which walks every stored
entry looking for a name match and, finding none, returns 0 (success),
not a negative value. So a genuinely-never-saved key fell through into the
header/CRC validation against a 0-byte read, which fails and returns
`-EBADMSG` - which every caller in led.c/network.c/radio.c/motion.c treats
as a real fault, since only `-ENOENT` was ever handled as "no stored
params, use defaults."

Fixed once in `param_storage.c` (both load functions) rather than in each
of the four callers: a 0-byte `settings_load_one()` result is now mapped
to `-ENOENT` explicitly, since a real saved record is never 0 bytes
(`param_storage_save()` rejects `len == 0`).

## 2026-08-11: Motion Bring-Up Retries `device_init()` Itself, By Forcing It

`RADIO_STATUS_MOTION_PROBE_TIMEOUT` (bit 6) confirmed the liveness-probe fix
works: most field failures now show bit 5 set with bit 6 *clear*, meaning
the ADXL367 answers the raw I2C liveness probe fine but `device_init()`
still fails right after. That's a different bug from the power/timing one
bit 6 was built to rule out.

Root cause: `adxl367_probe()` (out-of-tree Zephyr driver, adi/adxl367)
unconditionally self-tests on every probe - forces a known electrostatic
deflection and checks the delta against a fixed window, no Kconfig to skip
or tune it. That measurement window is vibration-sensitive by design,
and a manual power-cycle test is exactly the scenario most likely to have
someone handling the tag while it happens - a false self-test failure with
a perfectly healthy chip.

The fix retries `device_init()` itself (`MOTION_SENSOR_PROBE_ATTEMPTS`,
`motion.c`) rather than trusting one shot once liveness is confirmed. This
requires reaching past the supported device API: Zephyr latches
`dev->state->initialized` the moment `do_device_init()` runs regardless of
outcome, and the ADXL367 driver registers no `deinit_fn`, so there is no
supported way to make `device_init()` run `adxl367_probe()` a second time.
`motion.c` clears `dev->state->initialized` directly between attempts -
unsupported use of Zephyr device-model internals, done only because
nothing else can get the driver to actually retry. Safe here specifically
because `adxl367_probe()` always soft-resets the chip first, so each
attempt starts clean rather than resuming stale state from the last one.

## 2026-08-12: `CONFIG_DSA_MOTION_DEFAULT_ACTIVE` Moved To `dsa_runtime.conf`

Asked for a runtime-controllable eco-mode enable/disable switch in
`dsa_runtime.conf`. `motion_enter_eco()` (motion.c) already has exactly one
caller, gated by `params_motion.active` - so there is no path into eco mode
that this flag doesn't already cover, even though it reads as "inactivity
detection active" rather than "eco mode enabled." It was already runtime-
controllable (`P_MOTION_ACTIVE`) and already persisted
(`motion_params_save()`/`motion_params_load()`) - its Kconfig default
(`CONFIG_DSA_MOTION_DEFAULT_ACTIVE`) was just sitting in `dsa.conf` instead
of `dsa_runtime.conf`, which is specifically for defaults of parameters
changeable at runtime and persisted. Moved rather than adding a second,
redundant switch.

## 2026-08-12: Exported Batches Now Require A Base Ack Before Commit

Field logs kept showing contacts/self-reports/eco-log missing after a
transfer, even after two throughput fixes (`Network_Base_nrf54`: async
DMA UART TX, more ACL RX buffer headroom) cut the loss rate from
~25-31% down to ~5% on a large backlog. The remaining loss wasn't a
throughput problem: `send_networkdata()`/`send_self_reports()`/
`send_eco_log()` (`nus.c`) each committed (dropped) a batch from storage
the moment `nus_send_confirmed()` succeeded - which only proves the local
BLE stack transmitted it and got a link-layer ack, not that
`Network_Base_nrf54` ever received it. A beacon could - and did -
correctly believe it had sent everything while the base had silently
missed a chunk of it.

Closed by requiring an explicit ack from the base before committing.
`DSA_NUS_ACK_MAGIC` (`shared/common_include.h`) defines a 3-byte
base->beacon message - `{magic, domain, entries_acked}` - sent over the
same write channel already used for the "st" start command
(`bt_nus_client_send()` -> `bt_gatt_write()`, ATT Write Request, so
already protocol-acknowledged, unlike notifications). `domain` reuses the
existing `DSA_NUS_FLAG_DATA`/`SELF_REPORT`/`ECO_LOG` values directly
rather than a new enum, since that's already the flag byte the base just
received.

Each export loop now does arm-ack -> send -> wait-ack -> commit
(`nus_ack_arm()`/`nus_ack_wait()` in `Network_Beacon_nrf54/src/nus.c`),
armed *before* sending specifically to avoid a window where a fast real
ack could arrive before anything was listening for it. On an ack timeout,
the affected export function stops exporting that domain and returns 0
rather than propagating an error - the unacked batch simply stays in
storage for the next connection. This piggybacks on
`transfer_work_handler()`'s existing control flow without needing to
touch it: it already treats a 0 return as "domain done, move on," which
is exactly the desired behavior (previously only `send_eco_log()`'s
*caller* tolerated a failure without aborting the whole transfer; this
generalizes that tolerance to all three domains, at the source instead of
the call site).

Deliberately not chased further: acknowledging all the way back from the
PC-side logger. The base successfully queuing a payload for UART output
is the durability boundary here - going further would add a slow
USB-serial round trip per batch to guard against a failure mode (base
crashes with data still queued) with no evidence behind it, versus the
demonstrated one (BLE-level loss under burst load) this closes.

## 2026-08-13: Firework LED Effect Runs Independent Of Eco Mode

Added `P_MAIN_FIREWORK_ACTIVE`: an explicitly-triggered effect where all
available LEDs (status/self-report/eco) flicker randomly
(`led_firework_handler()`, `led.c`), default off, persisted like every
other LED parameter.

Deliberately does not hook into `led_suspend_blinking()`/
`led_resume_blinking()` (motion.c's eco-mode entry/exit calls) - those
only ever touch `led_blink_work` and the eco indicator LED, never
`led_firework_work`, so firework keeps running through eco transitions
untouched, by omission rather than by an explicit override. This is a
command someone turned on - most likely to visually locate one specific
physical tag - not a normal operating mode, so it shouldn't go dark just
because the tag also happens to be conserving power. Accepted, un-fixed
edge case: if `CONFIG_DSA_DEV_ECO_LED_INDICATOR` (dev-only, off in
production) is also driving the eco LED while firework is active, the two
will visibly fight over that one LED - not worth coordinating, since both
sides of that conflict are non-production novelty behavior.

Persistence extends `led.c`'s existing versioned-migration chain by one
more rung (`LED_PARAMS_STORED_SIZE` 3 -> 4) rather than a new storage key,
since firework is conceptually one more LED behavior toggle alongside
`led_active`/`interval_s`, not an independent feature.

## 2026-11-25: Flash Store Is A Ring Of Slots On The RRAM, Without NVS (S22)

`flash_ring_store.c` no longer uses NVS. With S20 (a block to flash as soon
as RAM holds one) the store is nearly full most of the time, and there NVS
stalled for seconds: a block fills a whole NVS sector, torn sectors from
resets take space, and the garbage collection copies valid blocks (G7 on
DK A, B18). The store only needs a sequence of equal blocks, and the nRF54L
RRAM is written over without an erase. The partition is an array of slots
(block with header and CRC-32, then a 16 B retired marker); init rebuilds
the ring from the slot headers; there is no metadata record; progress
within a block stays in RAM, so a reboot during an export resends at most
the rest of one block. Each block records its sequence and boot number for
a later export (Q14). The format changed without migration: beacons are
read out before the update to 2.0. Settings stay on NVS.

## 2026-11-25: Readout Requests 1M PHY Instead Of 2M (Q10)

The beacon asks for 1M PHY after a connection (`request_connection_params()`,
`nus.c`), and the DK Base asks for the same. The readout rate is set by the
ack round trip per batch (two connection intervals), not by the PHY: a
laptop central read a full store (217 491 contacts) in 149 s on 1M and
150 s on 2M. 1M is about 4-5 dB more sensitive. Bench 2026-11-25 with the
beacon's TX power lowered to simulate distance: with 2M the laptop lost the
link at -12 and -16 dBm and could not connect at -20 dBm; with 1M it read
the full store at all three (at -20 dBm in 225 s). The laptop Base
(`Network_Logger+BT_PC/dsa_station.py`) cannot choose the PHY on Windows, so the
beacon decides it.

## 2026-11-26: ATT MTU 498 For The Readout (Q10, Option A)

The beacon now offers ATT MTU 498 instead of 247: `CONFIG_BT_BUF_ACL_RX_SIZE`
502 instead of 251 (`prj.conf`). The stack offers min(L2CAP RX MTU, TX MTU)
in the MTU exchange and the RX MTU is ACL_RX_SIZE - 4, so the TX MTU of 498
the beacon already had was never used. A contact batch now carries 98
contacts instead of 48. The readout stays stop-and-wait (one notification,
then the ack), so twice the batch is nearly twice the rate: bench
2026-11-26, DK A with 65 535 synthetic contacts, laptop station, 1M PHY,
15 ms interval: 24.1 s (2 720 contacts/s, twice) instead of 44.3 s
(1 479 contacts/s); every contact in the log, 0 rejected, 0 unacked.

The larger RX size grows the whole shared RX pool (ACL and event buffers,
about 3.3 KB), which did not fit (RAM overflow by 2 380 bytes). The beacon
has four ACL TX buffers instead of ten (`CONFIG_BT_BUF_ACL_TX_COUNT`,
`CONFIG_BT_CONN_TX_MAX`): the readout has at most one notification in
flight.

The MTU is negotiated per link, so a central with the smaller MTU keeps
working with 48 contacts per batch. The DK Base stays at 247 on purpose: it
forwards over a UART of 115 200 baud (about 11.5 KB/s), and at 1 500
contacts/s it already sends about 7.8 KB/s; twice the rate would exceed the
UART. Raising the Base needs a faster UART first.

Of the 652 + 81 batches of a full readout, 81 carry only 20 contacts: the
export does not cross the end of a flash block (804 contacts = 8 x 98 + 20).
Filling these batches from the next block would save about one tenth of the
readout time; not done.

## 2026-11-28: Parameter Sets From The Laptop, Signed, Versioned Per Type (Q10)

Transport replaced on 2026-11-30 by command connections (Q17, below):
content, complete sets, versions, types and the fleet key stay; the
advertised format, the scan path and the 6-parameter limit are gone.

The beacon no longer takes `DSZ` commands. Settings come from the laptop
station as **parameter sets**: one legacy advertisement without a name,
manufacturer data `FF FF | C1 | version | type | 0-6 triples | MAC (6)`
(layout in `shared/common_include.h`, `PARAM_SET_*`). Windows can only send
legacy advertisements (31 bytes, no flags), so 6 triples and a 6-byte MAC
fill it exactly; more than 6 parameters different from the defaults are not
supported (decided 2026-11-28, no fragments).

- **Complete sets.** A set lists every parameter that differs from the
  firmware defaults. The beacon resets every domain to its defaults (the
  existing `*_RESET_PARAMS` paths) and applies the triples in the same
  command batch (`radio_apply_parameter_set()`), so each domain validates
  and saves once. A beacon that missed versions still ends with exactly the
  set it advertises. A rejected value leaves that parameter at its default.
- **Versions.** 1 byte, 0 = defaults. The beacon accepts only a higher
  version than the one it runs, stores it (`dsa/paramset`, saved after the
  domains) and advertises it as the 4th manufacturer byte
  (`ADV_POS_PARAM_VERSION`). The same version is skipped silently (the
  station repeats a set every 100 ms); a lower one is logged once.
- **Types.** Byte 4 is the last letter of the advertised name (`A`, `L`,
  `T`); a beacon takes only its own type's sets, each type has its own
  version sequence. The type is fixed at build time (Q16 would change that).
- **MAC.** First 6 bytes of HMAC-SHA256 with the 128-bit fleet key
  (`CONFIG_DSA_FLEET_KEY`, from the git-ignored `fleet_key.conf`; the build
  fails without one; the test suite has a public test key). Software
  SHA-256 in `command_auth.c` instead of PSA Crypto: the build runs under
  TF-M, so PSA would go through the secure partition for one MAC per new
  set; the software code is small and the host tests run the same code
  (C12 checks it against Python's `hashlib`/`hmac`). The fingerprint (first
  4 bytes of SHA-256 of the key) is printed at boot.
- **Cheap checks in the scan callback.** Format, own type, higher version
  and "not the packet queued last" are checked in `param_set_offer()`; only
  what passes reaches the queue (4 deep) and the MAC check in the storage
  work queue.
- **No accept list.** The laptop's address rotates every few minutes, so it
  cannot be in the controller's filter accept list. The scan takes every
  advertiser; `radio.c` counts contacts only from addresses in
  `known_device_table` (as the accept list did) and offers everything else
  to `param_set_offer()`. Costs CPU wake-ups among many foreign devices
  (current check in the I class).
- Receivers accept 3 or more manufacturer bytes (DK Base, laptop station).
  A mixed fleet with 1.x beacons is not supported.

## 2026-11-30: Parameter Sets Over A Command Connection (Q17)

The laptop station sends a set over a short connection of its own instead
of advertising it. Reasons: an advertising carrier exists on Windows only
(macOS cannot advertise manufacturer data, Windows refuses names and
service UUIDs: bench 2026-11-30, `Release 2.0.md` 6.6), the "Share across
devices" condition disappears, every beacon confirms its set, and a set is
no longer limited to one advertisement. The advertised path is removed
(decided 2026-11-30): `param_set_offer()` and the scan path, the station's
WinRT publisher.

- **Separate connections.** A connection is a readout (`st`) or a command
  connection (`pn`, `ps`), fixed by its first command (`nus.c`,
  `link_kind`): `st` in a command connection is ignored with a log line,
  `pn` / `ps` in a readout connection are answered `busy`. The station
  never opens both to one beacon and waits for a new advertisement after
  either.
- **Challenge.** `pn` gives 8 random bytes (`bt_rand()`, the controller's
  generator), valid once and only in this connection (cleared at connect
  and disconnect, used up by any `ps`). The MAC is the first 16 bytes of
  HMAC-SHA256(fleet key, `"DSA-PS"` + challenge + the set): a recorded set
  cannot be replayed, the accepted risk of Q10 is gone.
- **Format.** `ps` + `02 | type | version | count | triples | MAC (16)`,
  at most 32 triples (116 bytes: one write with MTU 247); answers as NUS
  notifications with `DSA_NUS_FLAG_PARAM` 0x09: `'N'` + challenge, `'R'` +
  result + running version + detail (`PARAM_RESULT_*`).
- **All or nothing.** `radio_check_parameter_set()` checks every triple
  against the firmware defaults before anything is applied: a parameter
  twice, an unknown parameter (the `*_RESET_PARAMS` codes included) or an
  invalid value rejects the whole set; radio values are applied to a copy
  of the defaults and checked together (scan window above the interval).
  `led_command_check()`, `network_command_check()`,
  `motion_command_check()` hold the same ranges as the apply functions.
  Before, an invalid value was skipped and the rest applied.
- **Confirmed means saved.** `applied` is sent after the version is
  stored; `storage` if that failed (the set runs, the version is not kept).
  The check runs on the storage work queue, the answer goes out on the
  transfer work queue (`nus_send_confirmed()` waits for the sent callback
  of the BT RX thread). One set at a time; a second while one is checked
  is answered `busy`.
- **Lost answer.** The station connects again later and gets `already
  running`; the version rule makes a repeat harmless.
- **Mode change during the connection.** A set is applied while the
  station is connected; the beacon then cannot start connectable
  advertising (one connection at most). `radio_apply_mode_locked()` only
  sets `adv_params` while connected; `radio_recycled()` starts advertising
  with them after the link (H2 on DK A, 2026-11-30: before this, an eco set
  left the beacon without advertising until a reset). If the mode changed
  during the link, `radio_recycled()` applies the whole mode again
  (advertising first, then scanning, as at boot): a continuous scan started
  during the link made the bare advertising restart fail (err -13). The
  same applies to the motion eco override during a readout.
- Cost: one connection per beacon (bench 2026-11-30: about 1.8 s; G21
  keeps the reference). A whole fleet in range takes minutes instead of
  one broadcast; a single beacon is faster than before (no scan window,
  eco mode does not delay it).

## 2026-12-01: Watchdog And Readout Header V2 (S2, S6, S13, Q5)

Context: a hung beacon stayed silent until its battery was removed (BI
3.4.1), and a readout did not say whether the beacon had reset, how many
contacts it had lost to a full store, which firmware it ran or which chip
it was. The laptop station is the only reader from 2.0 on (6.6), but the
DK Base stays as a fallback.

Decision:

- **Watchdog (S2).** `wdt31`, 60 s, running in sleep, paused only while a
  debugger halts the CPU. `beacon_watchdog.c` feeds it every 15 s from the
  system work queue, and only while the storage queue and the NUS transfer
  queue have run the probe work item of an earlier round and advertising
  runs (`radio_advertising_ok()`: the last start succeeded) or a
  connection is up; advertising must be missing in two rounds in a row. A
  hung queue or advertising that does not come back ends in a reset within
  60–75 s (F4; DK B 2026-12-01: 64 s). A long readout or flash operation
  may miss a round or two without a reset. Fed once at start
  (2026-12-03, Findings 15): the count keeps running through a software
  or debugger reset, and a boot shorter than the feed interval was reset
  by the count of the earlier boot (G25). Test-only `hg` command
  (`CONFIG_DSA_DEV_WATCHDOG_HANG_TRIGGER`, refused by E3).
- **Header v2 (S6, S13, Q5, Q8).** `DSA_NUS_FLAG_HEADER_V2` 0x0A, 25 bytes:
  timer, contacts, voltage (as 0x05), boot count, reset cause, contacts
  discarded since the last complete readout, firmware version (major,
  minor, patch), identity address, running parameter-set version (Q8,
  added 2026-12-04; 0 = never set). A set is always complete (defaults,
  then the set, Q17), so the set version with the firmware version is the
  beacon's whole settings state, logged at every readout; this replaces
  the settings checksum in the advertisement planned as Q8. The beacon sends 0x05 first and 0x0A
  right after it: the DK Base, the UART logger and the postprocessing read
  a readout as before (the Base writes 0x0A as a `DEFAULT` line), the
  station decodes both. No self-report or eco-session counts (the station
  receives every notification complete); no clock-stop field (a stopped
  32 kHz clock cannot be measured by the beacon itself; stops show as the
  uptime falling behind the station's arrival time). The identity address
  instead of FICR `DEVICEID`: it is the key of the ID table, and macOS
  hides it from the station.
- **Boot count and reset cause.** `boot_info.c`, early in `main()`: the
  hwinfo cause (read and cleared; most telling first: watchdog, lockup,
  brownout, software, pin, debugger, wake, power-on) and the count in the
  settings (one write per boot).
- **Discarded contacts.** Counted in RAM: the flash store's discarded
  entries (`flash_ring_store_take_discarded()`) and the RAM ring's
  overwritten or dropped contacts. A readout reports the count; after
  `finished` the reported part is cleared. A reset in between loses the
  count and shows in the boot count.
- **Version.** `Network_Beacon_nrf54/VERSION` (2.0.0-dev until the
  release), version and git hash in the boot output.

Bench check of 2026-12-01 (step 0): stopping the 32 kHz clock with
`TASKS_LFCLKSTOP` (no debugger attached, after a power cycle) does not stop
the nRF54L's uptime, so a failing crystal (B6) cannot be imitated in
software; whether the watchdog counts through a real crystal stop stays
open.

## 2026-12-03: Forced Device ID For Tests (Q12)

Context: the end-to-end regression of 2e1f52d (ID 48 is the ASCII digit
`'0'` and was logged as `0`) needs a beacon that advertises ID 48. The ID
comes from the identity address in `radio_ids.c`, so only the tag with
ID 48 could run it.

Decision:

- `CONFIG_DSA_DEV_FORCE_ID` (int, 0–254, 0 = off; 255 stays "unknown")
  replaces the looked-up ID in `get_device_id()`; boot line `Forced device
  ID <n>`. Only the advertisement carries the ID: the contact filter checks
  other beacons' addresses, header v2 carries the address.
- It depends on `DSA_DEV_VALIDATION` (the test images turn it on through
  their synthetic data). A plain `int` would put `CONFIG_DSA_DEV_FORCE_ID=0`
  into every release `.config`; with the dependency a release build has no
  such symbol, and E3 refuses it in the release conf files and the release
  `.config`.
- Tests: E3 (the test image gets the value), G23 (the laptop station reads
  ID 48), H5 (the DK Base reads ID 48).

## 2026-12-05: Self-Report Pending Bit In The Advertisement (S12)

Context: a beacon is read out only once its data level reaches the
station's level. A self-report made while few contacts are stored can wait
for days.

Decision:

- Bit 7 of the advertised radio status byte (`RADIO_STATUS_SELF_REPORT_PENDING`,
  reserved until now; firmware 1.x sends 0) is set while unread
  self-reports are stored, in RAM or flash. The network status byte has no
  free bit (level, battery, eco).
- `self_report.c` sets it on every stored report and after an export
  commit and at init sets it from the count of unread reports (a partial
  commit leaves it set; reports kept across a reboot set it before the
  first advertisement). The count adds the flash and the RAM count; a flush
  between the two reads could hide reports, so the count is used only where
  no flush runs (init; a commit, while the link blocks flushes, S20).
- The station reads a beacon with the bit regardless of `--level`;
  `--target` and the other filters still apply. The bit clears after the
  confirmed export, so a beacon is read once per self-report.
- Tests: C4 (set, partial and full export, init from flash), D5 (station
  bits and masks against the firmware), B7 (`should_read`, status names),
  G26 (the station at level 3 reads DK A at level 2, bit clear afterwards,
  no second readout).

## 2026-12-07: Cancel A Self-Report, Recorded As Its Own Entry (Q13)

Context: a 3 s press stores a self-report at once; a press by mistake could
not be taken back, and the analysis could not tell it from a real one.

Decision:

- The report is stored at once as before and opens a cancel window of
  `CONFIG_DSA_SELF_REPORT_CANCEL_WINDOW_S` (30 s). In the window a 3 s
  press stores nothing; `CONFIG_DSA_SELF_REPORT_CANCEL_PRESSES` (3) pushes
  within `CONFIG_DSA_SELF_REPORT_CANCEL_SPAN_MS` (2 s) store a cancel
  record, the LED blinks 3 times and the window closes, so a correct
  report can follow at once. Pushes are debounced presses; the press that
  made the report does not count. Outside a window pushes do nothing. A
  reset in the window keeps the report. Synthetic dev reports open no
  window.
- The cancel is its own record, kept and exported like a report, rather
  than a report held back for 30 s: cancelled reports stay visible in the
  data, and a readout during the window cannot lose either one. Entry
  3 → 4 bytes, `[kind][24-bit time]`; a cancel carries the time of the
  report it cancels, so it can be matched when it arrives in a later
  readout. `SELF_REPORT_STORAGE_VERSION` 4 → 5 (old blocks are not read;
  26 instead of 34 slots in 0x2000).
- Export with a new flag `0x0B` (`DSA_NUS_FLAG_SELF_REPORT_V2`), same
  header as `0x06`; `0x06` stays for firmware 1.x, the decoder tells the
  formats apart by the flag. The station logs `Self-report cancelled: T`
  and counts cancels separately in `Transfer complete`. The retired DK
  Base does not know `0x0B`.
- Test only: `CONFIG_DSA_DEV_SELF_REPORT_SCRIPT` plays debounced button
  events at boot (the button cannot be pressed from the PC); it depends on
  the development options, E3 refuses it in release builds.
- Tests: C1 (geometry), C4 (state machine at GPIO level, records), A1
  (flag and layout), B1, B7 (decoding, counts, ack), E3, G16, G27, I2.

## 2026-12-15: Station Heartbeat And Readout Verdict (S8, Q2)

Context: with the Base and UART logger retired, the station is the only
reader and writer of the log. A gap in the log could be a station outage
or simply no beacon ready; a problem in a readout was buried in the middle
of its summary line.

Decision:

- Heartbeat (S8): `Station: alive, <state>, readouts N, contacts N,
  connection failures N` every 60 s, always (not only without data): an
  outage is then simply a missing heartbeat, about 1 440 lines a day. The
  GUI writes it while stopped too, with its mode, so an operator stop is
  told from an outage. More than two intervals of wall-clock time without
  a line first gives `Station: resumed, no heartbeat for N s` (wall clock:
  whether the monotonic clock counts a sleeping laptop is platform
  dependent).
- Verdict (Q2): the readout summary ends with `OK` or `CHECK: <reasons>`
  (not finished, fewer contacts than reported, invalid notifications,
  batches without ack, contacts discarded, a reset other than power-on or
  pin on the first readout of a new boot). Console and GUI only; the log
  is unchanged, its completeness is in the Q1 counts. Resyncs, discarded
  bytes and sequence gaps of the original Q2 belonged to the UART path.
- Tests: B7 (host).

## 2026-12-15: Daily Log Files With A Header (Q3); Early Watchdog Parked (B5)

Context: a station session in the field runs for weeks into one file;
nothing in a file says which station version, host and time zone wrote it.
Separately, a 32 kHz crystal that does not start at power-on hangs the boot
in `mpsl_init()` before the watchdog runs (B5 analysis 2026-12-03).

Decision:

- Q3: the station (`LogOutput(daily=True)`, the UART logger unchanged)
  opens a new file at local midnight, only between two messages, so every
  ack still follows the sync of its batch. Every file starts with
  `Station: file, log format 2, station <version>, host <name>, time zone
  <name> UTC±hh:mm, <settings>[, continued from <file>]`; a day's file
  ends with `Station: continued in <file>`. The host name is in the
  header (decided). Port and baud are UART only; backup is S15.
- B5: the early watchdog is parked. No failed start was seen, the DK runs
  the same crystal at the same 17 pF, a tag that does not start is visible
  and loses no recorded data. The power cycles before the release decide:
  one failed start → start the watchdog through its registers before MPSL
  (the Zephyr driver initialises after it); none → closed.
- Tests: B4, B7.
