# BLE Presence Watch

Continuous Bluetooth Low Energy presence logging around the
operator's house: which BLE devices are reachable, from which vantage point,
and how their comings and goings pattern over time. Built Nov 29,
2026. Tracked item: **BLE presence watch**.

## How it works

Each **listener** runs a collector that writes one JSONL rollup
line per minute — every device heard that minute, with its best
RSSI and advertisement count. Raw packets are never stored; a
minute with nothing heard writes nothing. Every record carries its
`listener` tag: the same device heard by two listeners is two
vantage points on one device, and analysis keys on that.

Collectors:

- `blewatch_scan.py` — local-radio scan via bleak. On macOS the
  device key is the CoreBluetooth UUID (stable per device per host
  for most IoT gear; phones rotate, so phone identities churn by
  design). The log header records the identity scheme.
- `blewatch_nano.py` — subscribes to the NanoC6 ESPHome Bluetooth
  proxy's **raw** advertisement stream and parses AD structures
  itself (the parsed subscription never starts this firmware's
  on-demand scanner). Keys are real MAC addresses. Listen-only:
  consumes none of the proxy's 3 connection slots. Includes a
  **liveness watchdog**: if no advertisement arrives for 180 s
  while connected, the stream is presumed dead (a half-open API
  connection raises no exception — this bit us Nov 29, 2026, when
  a BM200 poll session displaced the watcher's stream and it sat
  silent for ~30 minutes) and the collector forces a reconnect.
  Otherwise it reconnects forever — the proxy is deliberately
  mobile, and its absence is data, not an error.

## Listeners

| Listener | Host | Collector | Identity | Status |
|---|---|---|---|---|
| `host` | Host (garage) | blewatch_scan.py, LaunchAgent `com.vehiclewatch.blewatch-host`, under `~/scentctl/.venv314` python (holds the Host's Bluetooth grant) | CoreBluetooth UUID | LIVE since Nov 29, 2026, 9:17 PM ET |
| `nano-c6` | Host (collector) → NanoC6 proxy (address via the NANO_HOST environment variable) | blewatch_nano.py, LaunchAgent `com.vehiclewatch.blewatch-nano`, under `~/homeassistant-venv` python | Real MAC | LIVE since Nov 29, 2026 |
| `mac2` | Mac 2 (computer room) | blewatch_scan.py via `install-blewatch.sh` | CoreBluetooth UUID | Kit staged on the Mac 2 (`~/Documents/staging/blewatch/`); the operator runs the installer |
| `mac3` | Mac 3 (loft) | same generic kit | CoreBluetooth UUID | Not yet staged; the Mac 3 sleeps by design, install with the operator present |
| `portal` | Gen 1 Portal | nRF Connect census first (see `~/workspace/portal-sideload-kit/`) | Real MAC | Census round 2 pending (swipe the first-run tutorial, tap SCAN) |

## Who restarts what

- **The Host restarts the Nano listener.** Both Nano-facing pieces
  live on the Host: the `com.vehiclewatch.blewatch-nano` agent (LaunchAgent
  `KeepAlive` restarts the process if it dies) and its connection
  to the proxy (the collector's own reconnect loop + watchdog).
  Manual restart, over the SSH lane:
  `launchctl kickstart -k gui/501/com.vehiclewatch.blewatch-nano`
- **Nothing restarts the Nano board itself remotely.** If the
  board locks up or loses power, it is a physical unplug/replug
  wherever it is plugged in. Its log going quiet is expected
  whenever it is moved or unplugged.
- The `host` local collector likewise self-heals via its LaunchAgent
  on the Host.

## Central repository

Logs land on the Host at `~/blewatch/logs/<listener>-<YYYY-MM-DD>.jsonl`
and are gathered to one central repository on the Muse VM:

- `pull.sh` — copies the Host-hosted logs into `data/<listener>/`.
- `merge.py` — rebuilds `data/combined.jsonl`: all listeners, all
  days, deduplicated by content hash, sorted; prints a
  per-listener summary (minutes, distinct devices, latest record).
- **Hourly cron `blewatch-central-pull`** (owned by the BLE
  presence watch tracked item) runs both and reports to the operator
  only if a previously-live listener has been silent > 2 hours
  or a pull fails.

Mac 2/Mac 3 logs will join the same `data/<listener>/` structure once
those collectors are installed (their pull route is set up at
install time; the Host-hosted listeners are the only ones the hourly
job covers today).

## Operations quick checks

- Are the agents up? On the Host:
  `launchctl list | grep blewatch` (two PIDs expected).
- Is data flowing? `merge.py`'s summary — each live listener's
  latest record should be within the last couple of minutes.
- Agent logs on the Host: `~/blewatch/logs/agent-host.err.log`,
  `agent-nano.err.log`.

## Related

- Host rebuild record: `~/workspace/your_files/host-rebuild-toolkit/08-ble-watch/`
  (TDD Document Control Version 21 added the subsystem; Version 22
  records the watchdog + central repository automation).
- Monitoring of a vehicle fitted with a BM200 rides on the `nano-c6`
  listener — see `~/workspace/bs400-probe/BM200-FINDINGS-2026-11-29.md`.
