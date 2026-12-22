# Scan New Tags — HowTo

## What it does

This tool finds the BLE addresses of new/unlabeled DSA tags and turns them
into ready-to-paste entries for
`Network_Beacon_nrf54/src/radio_ids.c`. It has three parts:

- **Firmware** (`src/main.c`): runs on an nRF54L15 DK. It continuously
  scans for BLE advertisements (never connects), checks the advertised
  device name against a configured list (`target_names`, default
  `"Nordic_LBS"`), and for every match prints `Device,<name>,<address>\r\n`
  over the DK's on-board UART. Console/log output is routed to RTT instead,
  so the UART line carries nothing but address reports.
- **Logger** (`read_tags.py`): runs on the PC, reads those lines from the
  serial port, and for each newly seen device asks you (on the console) for
  the tag's physical ID - whatever is labelled on the tag itself, e.g. a
  sticker - before appending it to a timestamped CSV file
  (`tag_adresses_<timestamp>.csv`) with columns
  `name, addr1..addr6, physical_id`. Duplicate addresses seen again in the
  same session are ignored. The physical ID can be left blank and filled in
  by hand later if you don't have it on hand while scanning.
- **ID generator** (`generate_ids.py`): reads every `tag_adresses_*.csv`
  file in this directory (so it can combine multiple logging sessions) and
  writes `ids.c` containing one `known_device_table`-style block per row
  that has a `physical_id`, with address bytes reversed and `.id` set to
  that `physical_id` - not consecutive numbering. A row with no
  `physical_id` is skipped (reported on the console); duplicate
  `physical_id`s or addresses are also reported but do not stop the script.

## Install

Firmware (needs the Nordic nRF Connect SDK/Zephyr toolchain and `west`,
already required for the other firmware in this repo):

```powershell
cd Scan_New_Tags
west build -p -b nrf54l15dk/nrf54l15/cpuapp/ns
west flash
```

Logger (needs Python 3):

```powershell
cd Scan_New_Tags
python -m pip install pyserial
```

## Use

1. Edit `target_names` in `src/main.c` to the advertised name(s) of the tags
   you want to discover, then rebuild and reflash (see above).
2. Connect the DK to the PC via USB.
3. Run the logger, passing the DK's VCOM port with `-p`/`--port` (check
   Device Manager or VS Code/nRF Connect for the actual port; defaults to
   `COM11` if omitted):

   ```powershell
   python read_tags.py -p COM11
   ```

4. Power on / bring the target tags into range. For each new match, the
   console prints the detected name/address and then prompts for the tag's
   physical ID (e.g. read off a sticker on the tag); type it and press
   Enter, or just press Enter to leave it blank and fill it in later by
   editing the CSV. Pick IDs that don't collide with ones already used in
   `radio_ids.c`. Stop logging with Ctrl+C.
5. Once you're done logging (across one or more sessions/CSV files), generate
   the `ids.c` blocks:

   ```powershell
   python generate_ids.py
   ```

6. Copy the generated blocks from `ids.c` into the `known_device_table`
   array in `Network_Beacon_nrf54/src/radio_ids.c`, per
   `Production_HowTo.md`. The `// Tag` comments are a placeholder; replace
   them with something identifying the physical tag if useful.

Optionally, open an RTT console to the DK to see log messages
(`Bluetooth initialized`, `Scanning for advertisements`, `Match: ...`).
