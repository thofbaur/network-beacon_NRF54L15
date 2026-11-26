# Network_Logger+BT_PC – Base and logger on the laptop

`dsa_station.py` reads out the beacons over the laptop's own Bluetooth
adapter and writes the log. It takes the place of the Base development kit
and of `Network_Logger/dsa_logger.py` on the serial line (Release 2.0, Q10;
fixes B8).

- Each batch is written to the log file and forced to the disk (fsync)
  before it is acknowledged to the beacon. A batch without an ack stays on
  the beacon and comes with its next readout.
- Log file and line format are those of `dsa_logger.py`
  (`dsa_YYYYmmdd_HHMM.log`, `<date time>,ID: <id>,<line>`). The station
  imports the decoder and the log writer from `../Network_Logger`, so keep
  both folders next to each other.
- Up to `--parallel` beacons (default 3) are read out at the same time
  (Release 2.0, S23): with many beacons in range one link cannot keep up.
  They write into the same log file; every line carries its beacon ID, and
  a beacon is never read on two links at once.
- `Last_Beacon_State.log` (next to the log) keeps one line per beacon: the
  last readout (time, result, self-reports, eco sessions, voltage, uptime)
  and the last advertisement (battery, status, RSSI, data level). It is
  read at start and rewritten after every readout (Release 2.0, Q15).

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
filterable table (tab *Beacon states*). Settings apply from the next pick.
The page is served on 127.0.0.1 only and needs no extra package. Ctrl+C in
the console ends the station.

## Command line

```
python dsa_station.py                 # read every beacon at data level 3 or higher
python dsa_station.py --level 1       # level 1 or higher (as Base button 3)
python dsa_station.py --target 48     # only beacon 48
python dsa_station.py --parallel 1    # one beacon at a time (as the Base)
python dsa_station.py --output-dir D:\logs
```

Stop with Ctrl+C at any time; every acknowledged batch is already on the
disk. The console prints one summary line per readout, for example
`ID 48: 4 812 contacts, of 4 812 reported, 3 self-reports, 0 eco sessions, 4.1 s, finished`.

## Laptop settings

- No sleep and no Bluetooth power saving while the station runs.
- If the built-in adapter does not reach far enough, use a USB
  Bluetooth 5 adapter with an external antenna.

## Tests

`Testsuite`: B7 (without hardware; station, state file, GUI controller and HTTP API), A1 (constants against the Base
firmware), G16 and G17 (with DK A).
