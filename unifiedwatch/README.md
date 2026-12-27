# Unified Vehicle Watch

> Repository note (added when this repo was assembled): this README
> began as the original Dec 1, 2026 document. It has since been
> corrected where the system outgrew it — the BM200 direct lane was
> proven on Dec 2, 2026 (the BM200 advertises as "BM6";
> `poll_direct.py` finds it by that name and verifies the System
> ID), and a third lane, the encrypted pavilion NanoC6 (`nano141`),
> was added on Dec 17, 2026.

Dual-lane poller for every registered vehicle. Built Dec 1, 2026,
superseding the Vehicle 1-only direct watch for scheduled runs (the old
watch files remain in place as the restore path).

## Layout

- `vehicles.json` — registry. One entry per vehicle: sheet name,
  device, BLE MAC, Host CoreBluetooth UUID (direct lane), key variant,
  parser type, lane priority. Adding a vehicle = adding an entry
  (once its device setup is complete). Vehicle 3 was added
  Dec 10, 2026 (ANCEL BM200, serial AABBCCDDEE03, garage near the
  Host, direct-primary). No entry exists for the mower's BM300 Pro
  yet; its setup is not done.
- `parsers.py` — pure Leagend frame parsing (BS400 + BM6), shared by
  both lanes and the offline tests.
- `poll_direct.py` — Host-direct BLE lane. Run ONLY with
  `~/scentctl/.venv314/bin/python` (that interpreter's identity holds
  the Host Bluetooth grant). BS400 vehicles poll by CoreBluetooth UUID
  (name-scan fallback). BM200/BM6 vehicles poll by advertised name
  ("BM6" — proven Dec 2, 2026; the earlier "direct unsupported"
  verdict was a wrong-name hunt), with the Device Information
  System ID (2A23) verified against the registered MAC when
  readable.
- `poll_nano.py` — NanoC6 ESPHome proxy lane (proxy address and
  port come from the registry's `proxies` section).
  Run with `~/homeassistant-venv/bin/python` (aioesphomeapi, network
  only). Contains the Nov 30, 2026 CCCD fix: after
  `bluetooth_gatt_start_notify`, write 01 00 directly to the FFF4
  CCCD descriptor and read it back — without it every via-Nano poll
  silently returns 0 bytes, and a read-back other than 0100 aborts
  the poll. Do not remove.
- `poll_all.py` — orchestrator (stdlib only). Per vehicle, tries its
  lanes in registry order as subprocesses with the interpreters
  above, and appends EXACTLY ONE JSON record per vehicle per run to
  `readings.jsonl` in this directory. Success records carry the real
  `method` ("Host direct BLE" or "ESPHome proxy (NanoC6)"); BM200
  records carry `battery_temp_f` / `battery_status` / `charging`
  instead of the BS400 assist fields.
- `poll-all.sh` — LaunchAgent entry point. Runs the orchestrator
  under the venv314 interpreter on purpose: an SSH-launched or
  system-python parent gets Bluetooth denied by TCC (verified live
  Dec 1, 2026 — the first SSH-context test failed direct with
  "Bluetooth is not authorized", while the same code via a GUI
  LaunchAgent decoded Vehicle 1 fine).
- `com.vehiclewatch.vehiclewatch.plist` — unified LaunchAgent,
  StartInterval 14400 (4 h), RunAtLoad.
- `test_unified.py` — offline parser/registry tests (no hardware).

## Safety

Read-only polls only: a single encrypted D15507 (CMD_REAL) write per
round (second round only if the first yields no frames), only after
the FFF0/FFF3/FFF4 GATT gate passes. The only other BLE writes are
01 00 to the FFF4 CCCD — the standard notification-configuration
write, without which no notifications arrive — and, in the BS400
history tools, the read-only history/count queries (VERSION, COUNT,
CRANK, the D15505 history sync, and the D1550A crank history); no
device-configuration commands are ever sent. The BM200 6-write
handshake is never used (its D15508 frame is a battery-type config
write). No BM200 history tool is included in this repo: the BM6
history command set is unconfirmed and its history-sync frame
shares the BM6 configuration-frame shape (see the main README's
Safety posture).

## Scheduled state (Dec 1, 2026)

- Host: `com.vehiclewatch.vehiclewatch` ENABLED (this package, every 4 h —
  Vehicle 2 gets 6 poll attempts/day, Vehicle 1 stays 4-hourly).
  `com.vehiclewatch.vehiclewatch-vehicle-1` (old direct-only) DISABLED via
  launchctl, files untouched.
- VM: cron `vehicle-1-battery-watch-collect` generalized — reads both
  `~/vehiclewatch/readings.jsonl` and this directory's
  `readings.jsonl`, publishes any registered vehicle with its real
  vehicle/device/method, per-vehicle state in
  `~/workspace/bs400-probe/vehiclewatch-state.json`, Vehicle 1 alert
  rules unchanged. Cadence unchanged: every 4 h at :58 ET.

## Restore (back to Vehicle 1-only direct watch)

On the Host:
```
launchctl bootout gui/501/com.vehiclewatch.vehiclewatch
launchctl disable gui/501/com.vehiclewatch.vehiclewatch
launchctl enable gui/501/com.vehiclewatch.vehiclewatch-vehicle-1
launchctl bootstrap gui/501 ~/Library/LaunchAgents/com.vehiclewatch.vehiclewatch-vehicle-1.plist
```
The old `~/vehiclewatch/poll_vehicle_1.py` / `poll-vehicle-1.sh` were never
modified. The collector keeps working either way (it reads both
readings files and keys state per vehicle).

## Live verification (Dec 1, 2026)

- Vehicle 2 via Nano (SSH-context cycle, 10:46 AM ET): 12.53 V /
  83%, battery temp 41 °F, not charging — decoded live.
- Vehicle 1 via Host-direct (GUI LaunchAgent cycle, 10:47 AM ET):
  12.74 V / 91%, assist 15.01 V / 100%, 59 °F — decoded live
  (name-scan lane detail).
- Both rows appended to the Vehicle Monitor Readings sheet
  (Readings!A10:K11) and verified by read-back.
- One Vehicle 2 Nano attempt at 10:48 AM failed with a connect
  timeout (the Nano link is occasionally flaky); the failure was
  recorded as a normal ok:false record.
