# Network_Logger+BT_PC – Base and logger on the laptop

`dsa_station.py` reads out the beacons over the laptop's own Bluetooth
adapter and writes the log. It takes the place of the Base development kit
and of `Network_Logger/dsa_logger.py` on the serial line (Release 2.0, Q10;
fixes B8).

- Each batch is written to the log file and forced to the disk (fsync)
  before it is acknowledged to the beacon. A batch without an ack stays on
  the beacon and comes with its next readout.
- Log file and line format are those of `dsa_logger.py`
  (`dsa_YYYYmmdd_HHMM.log`, `<time stamp>,ID: <id>,<line>`). The station
  imports the decoder and the log writer from `../Network_Logger`, so keep
  both folders next to each other.
- **Log format v2 (Release 2.0, S5):** the time stamp is the local time
  with milliseconds and its UTC offset, e.g.
  `2026-11-17T14:03:25.123+01:00,ID: 48,ID2: 5, Timer: 9, RSSI: -70`
  (ISO 8601). It is taken when the data arrives: the station stamps each
  notification in the Bluetooth callback, `dsa_logger.py` each read from
  the serial line, so a slow write cannot shift it. The offset keeps the
  repeated hour at the end of summer time unambiguous. Logs of 1.x have
  `2026-08-15 22:00:01` (seconds, no offset): postprocessing has to read
  both.
- Up to `--parallel` beacons (default 3) are read out at the same time
  (Release 2.0, S23): with many beacons in range one link cannot keep up.
  They write into the same log file; every line carries its beacon ID, and
  a beacon is never read on two links at once.
- `Last_Beacon_State.log` (next to the log) keeps one line per beacon: the
  last readout (time, result, self-reports, eco sessions, voltage, uptime)
  and the last advertisement (battery, status, RSSI, data level, the
  version of the parameter set it runs), and whether the operator marked
  it deactivated (time of the mark). It is read at start and rewritten
  after every readout (Release 2.0, Q15).
- **Readout header v2 (Release 2.0, S6):** beacons from 2.0 send, right
  after `Current Timer` / `Contact Count` / `Voltage`, the lines
  `Boot Count`, `Reset Cause` (e.g. `3 (watchdog)`), `Contacts Discarded`
  (lost to a full store since the last complete readout), `Firmware` and
  `Address` (the chip's Bluetooth identity address) and `Parameter Set`
  (the running parameter-set version, 0 = never set; Q8). The last values go
  into `Last_Beacon_State.log` (`firmware`, `boot_count`, `reset_cause`,
  `discarded`, `address`; the set version into `param_version`); the GUI marks a reset other than power-on or pin
  and any discarded contacts. Beacons of 1.x leave them empty.
- A finished readout ends with `Transfer complete. Disconnecting. Received
  contacts: N, self-reports: N, eco sessions: N`, the counts of that
  readout (Release 2.0, Q1).
- **Station lines (Release 2.0, Q6, S14)** in the same log, with `Station`
  as the ID: `<time>,ID: Station,Station: <text>`. Readers of the log must
  skip or use them.
  - `start, version <git commit>, level 3, target any, types DSA,DSL,
    parallel 3, readouts unlimited` (command line); the GUI writes `open,
    …` when the program starts, `start, <settings>` at Start, `settings,
    <settings>` at every change and `end` when the program ends.
    Settings: `level 3, types DSA,DSL, beacons all | IDs 3,7 | oldest
    first, parallel 3`.
  - `stop (<reason>)`: `readout limit reached`, `no beacon to read out`,
    `Ctrl+C`, `error: …` (command line); `after the current readouts`,
    `now` (GUI).
  - `ID 44 deactivated` / `ID 44 activated` (GUI, beacon states page).
  - `clock -0.019 s against pool.ntp.org (round trip 0.027 s)`: the laptop
    clock minus the time server's, at start and every hour (S14); every
    time stamp in the log rests on this clock. `clock not checked (no
    answer from pool.ntp.org)` when there is no answer, so an unchecked
    period is visible. Above 1 s, or without an answer, the console and
    the GUI warn. `--ntp-server` chooses another server; the request is
    one UDP packet to port 123.
  - `alive, running, links 1/3, readouts 2, contacts 9624, connection
    failures 0`: the heartbeat (S8), every 60 s, always; the counts are
    those since the previous heartbeat. The GUI writes `stopped |
    running | stopping, links 1/3, in range 42` and, if any, `, scanner
    error: …`, also while stopped. A gap of more than about 2 min between
    heartbeats is a station outage (program not running, laptop asleep).
  - `resumed, no heartbeat for 3412 s`: before the next heartbeat after
    more than two intervals of wall-clock time without one.
  - `file, log format 2, station <git commit>, host <name>, time zone
    <name> UTC+01:00, <settings>[, continued from <file>]`: the first line
    of every file (Q3). The station starts a new file
    `dsa_YYYYMMDD_HHMM.log` at local midnight, between two messages; the
    old file ends with `continued in <file>`. A session is all its files
    in name order.

## Setup

Python 3.10 or newer, then:

```
pip install -r requirements.txt
```

## GUI

```
python station_gui.py                 # opens http://127.0.0.1:8154 in the browser
python station_gui.py --port 8200 --output-dir D:\logs --no-browser
```

The page starts and stops the readout (stop after the current readouts, or
stop now) and sets the minimum data level, the parallel readouts, the types
DSA / DSL and which beacons: every one, only listed IDs (`48, 52, 130-135`),
or the one read out longest ago first (reads until stopped). It shows the
running readouts, every beacon in range with the reason why it is or is not
read, the finished readouts, and `Last_Beacon_State.log` as a sortable,
filterable table (tab *Beacon states*). There each beacon can be marked
*deactivated* (lost or retired; asks for confirmation) and activated again;
deactivated beacons are hidden by default (filter *Hide deactivated*), and
one heard again is shown as *deactivated, heard again*. The mark does not
change the readout: a deactivated beacon that is heard is still read out.
Settings apply from the next pick.
The page is served on 127.0.0.1 only and needs no extra package. Ctrl+C in
the console ends the station.

### Control: parameter sets for the beacons (Release 2.0: Q10, Q17)

The tab *Control* sends settings to the beacons over the laptop's own
Bluetooth (`dsa_command.py`). A **parameter set** is the complete
configuration of one beacon type (DSA or DSL): every parameter not in it
has its firmware default. Each set gets a version per type (1-255); a beacon
takes only a higher version, checks every value, resets to its defaults,
applies the set and advertises the version it runs.

Each beacon gets its set over a short **command connection** of its own
(never inside a readout): the station asks for a one-time challenge (`pn`),
sends the set signed over it (`ps`), and the beacon answers *applied* (after
the version is saved), *already running*, or *rejected* with the reason
(MAC, older version, value out of range, ...). A rejected set changes
nothing on the beacon. About 2 s per beacon; command connections take free
links before readouts, and run whether the readout is started or not.

- The editor lists every parameter, grouped (Main, Network, Radio, Motion),
  with its default, its value in the active set and a field for the new
  value. *All types* (on by default) puts a change into the set of every
  type. Parameters without effect on a type are greyed out.
- Every parameter fits into one set (the beacon takes up to 32).
- *Send* gives a changed set the next version; the same set sent again
  keeps its version. Sending runs until *Stop sending*: every beacon in
  range whose advertised version is not the active one of its type gets a
  command connection (beacons marked deactivated are skipped). A beacon
  that did not answer is tried again after 30 s; one that rejected the set
  is not tried again until the next version. Nothing is sent by itself,
  and a restart does not resume sending.
- *Beacons* lists every recorded beacon with the version it advertises, its
  RSSI now and the answer to the last set; *History* every version with its
  changes. `Commands.log` (next to the readout log) keeps the versions and
  one `result` line per command connection.

The sets are signed with the fleet key (32 hex digits, the same as in the
beacons' `fleet_key.conf`): `--key-file`, default
`%APPDATA%\DSA\fleet_key.hex`. The page shows its fingerprint; the beacon
prints the same at boot. Without the key file only the history and the
beacons are shown.

The station does not advertise; "Share across devices" and other
Windows settings do not matter for sending sets.

## Command line

```
python dsa_station.py                 # read every beacon at data level 3 or higher
python dsa_station.py --level 1       # level 1 or higher (as Base button 3)
python dsa_station.py --target 48     # only beacon 48
python dsa_station.py --parallel 1    # one beacon at a time (as the Base)
python dsa_station.py --output-dir D:\logs
python dsa_station.py --ntp-server ptbtime1.ptb.de   # another time server for the clock check
```

Stop with Ctrl+C at any time; every acknowledged batch is already on the
disk. The console prints one summary line per readout, with the time,
for example
`14:03:25 ID 48: 4812 contacts, of 4812 reported, 3 self-reports, 0 cancelled, 0 eco sessions, 4.1 s, finished, OK`.
The line ends with a verdict (Release 2.0, Q2): `OK`, or `CHECK:
<reasons>` with `not finished (<end>)`, `N contacts fewer than reported`
(a finished readout; more than reported is normal), `N invalid
notifications`, `N batches without ack`, `N contacts discarded`, or
`reset <cause>` for a reset other than power-on or pin, on the first
readout of a new boot only (boot count from `Last_Beacon_State.log`). The
GUI marks such readouts in its list and counts them for the last 10 min.

## Laptop settings

- No sleep and no Bluetooth power saving while the station runs.
- If the built-in adapter does not reach far enough, use a USB
  Bluetooth 5 adapter with an external antenna.

## Tests

`Testsuite`: B7 (without hardware; station, state file, GUI controller, Control part and HTTP API), D4 (parameter
sets against the beacon), A1 (constants against the Base firmware), G16 and G17 (with DK A).
