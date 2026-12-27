# Vehicle BLE Monitor

Continuous, read-only monitoring of 12-volt vehicle batteries over
Bluetooth Low Energy — built by reverse-engineering the undocumented
BLE protocol of a family of inexpensive battery monitors, then
building a small fleet of listeners and a polling system that keeps
working when any single radio path fails.

This repository is the complete system: the device drivers, the
production poller, the BLE presence loggers, the ESPHome listener
firmware, an Android probe app, and the notes written while the
protocol was being figured out.

> **Start with the story, if you like:** an earlier, shorter write-up
> of the protocol work was published as a gist —
> [Reading Leagend vehicle BLE monitors from a Mac](https://gist.github.com/thatchmanai/f29d40175eebf762ba49363474eb73ef) —
> and is also kept here as
> [`docs/original-gist-writeup.md`](docs/original-gist-writeup.md).
> This repo goes further: it adds the stored-history decode, the
> unified multi-vehicle poller, and the presence watch.

---

## What the system does

- **Vehicle watch.** Every 4 hours, a poller on an always-on Mac
  reads the battery voltage and state of charge (SoC) of three
  vehicles, appends one record per vehicle to a JSONL log, and a
  collector publishes new readings to a Google Sheet ("Vehicle
  Monitor Readings"). Alert rules watch Vehicle 1 (see
  [Data pipeline](#data-pipeline)).
- **BLE presence watch.** Two collectors log, once a minute, every
  BLE device heard around the house — by which listener, at what
  signal strength — building a long-running record of comings and
  goings. The per-minute rollups are merged hourly into one central
  repository.
- **History recovery (BS400).** The BS400 logs a sample every
  2 minutes on-device. Pull tools download and decode that log, so a
  stretch where no listener could reach the car can still be read
  afterwards — including whether a dip was a real drain or a
  single-slot sag. History pulls are a BS400-only capability here;
  see the withheld BM200 experiment under
  [Safety posture](#safety-posture).

Everything the running system does is a *poll*: it never writes
configuration to a vehicle device, starts an engine, or commands a
jump start. (One opt-in exception exists in a standalone driver and
is disclosed under [Safety posture](#safety-posture).)

## The in-car devices

All four devices are made by Leagend and sold under the ANCEL brand.
They share one GATT layout: service **FFF0**, write characteristic
**FFF3**, notify characteristic **FFF4**.

| Device | Vehicle | Notes |
|---|---|---|
| ANCEL **BS400** "Super Starter" | Vehicle 1 | A supercapacitor jump starter that also monitors the car battery. Advertises as **"Engine Booster"**. Reports two channels: the car battery and its own supercapacitor ("assist") pack, including assist temperature. |
| ANCEL **BM200** | Vehicle 2 | 12 V battery monitor. Internally a Leagend **BM6** — and it advertises as **"BM6"**, not "BM200". Its serial number is its BLE MAC. |
| ANCEL **BM200** | Vehicle 3 | A second unit of the same device. |
| ANCEL **BM300 Pro** | the mower | Leagend **BM7** family. Driver written and offline-tested; the mower is usually out of range of the house listeners, so it has no standing registry entry yet. |

The BS400 is why this project exists: Vehicle 1 has an
intermittent charging fault, and a continuous voltage record —
rather than spot checks — is what separates "the battery is dying"
from "the car sometimes decides not to charge."

## The reverse-engineered protocol

Full detail is in [`docs/bs400-protocol.md`](docs/bs400-protocol.md)
and [`docs/bm200-findings.md`](docs/bm200-findings.md). The short
version:

- **Crypto.** Every frame is AES-128/CBC/NoPadding with an all-zero
  IV. The key is a manufacturer key built from the ASCII string
  `"leagend"` + bytes `FF FE` + an ASCII suffix. The BS400/BM7 key
  ends in `"010000@"` (last byte `0x40`); the BM6 key ends in
  `"0100009"` (last byte `0x39`) — the two families differ by exactly
  one byte. Replies are decrypted **each 16-byte block
  independently** (the IV resets per block), which matters as soon
  as a reply is longer than one block.
- **Frames.** Plaintext frames start with `D1 55` and a command
  byte. `D15507` is the real-time poll: send it (encrypted, zero-
  padded to 16 bytes) and the device streams its current readings.
  On the BS400, other commands answer version (`D1550101`) and
  crank/start count queries (`D15504`, `D15503`), and the stored
  history is fetched with `D15505…` and `D1550A…`.
- **BS400 real-time frame.** A 48-byte frame at ~1 Hz after one
  poll: battery SoC %, battery volts (uint16 BE ÷ 100), assist SoC
  %, assist volts, assist temperature, and status bytes. (The
  frame the device streams is 48 bytes; the parser's minimum is
  25 bytes because the app's parser defines fields only through
  byte 24 and zero-pads shorter input.)
- **BM200/BM6 frame.** A single 16-byte block: temperature (sign
  byte + °C), status byte (2 = charging), SoC %, volts ×100, and
  rapid-rise / rapid-drop counters. The first ~5 frames after a
  start can be bogus: when more than five frames arrive, the
  first five are dropped; when five or fewer arrive, none can
  be dropped and still leave data, so those frames are used
  only after the plausibility filter (5-20 V, SoC <= 100).
- **Stored history (BS400).** One sample per 2-minute slot, newest
  first, about 3.7 days of them. Each 4-byte record packs a 24-bit
  big-endian word: **volts ×100 = word >> 12**, **SoC ×16 =
  word & 0xFFF**, plus one undecoded byte. The format was decoded
  empirically and validated against live polls; see
  [`docs/bs400-history-format.md`](docs/bs400-history-format.md).
  Two lessons live there: the newest ~3 slots at the sync boundary
  can be garbage, and the SoC field is a voltage-derived estimate
  that *ratchets down* for a few slots after a sag — it re-anchors,
  it doesn't measure charge.
- **How it was reverse-engineered.** The official Android app
  (`com.dc.bs200`, "Ancel Super Starter") was decompiled with jadx;
  the command builders were readable even where the reply parsers
  resisted, so the reply formats above were finished empirically
  against live devices. The AES implementation in `drivers/aes128.py`
  is dependency-free and verified against the FIPS-197 test vector.

## The listener fleet

A battery monitor is no use if nothing can hear it. Cars move
between a garage and outdoor spots; radios differ in what they can
target (macOS CoreBluetooth hides BLE MAC addresses behind rotating
UUIDs, so a Mac can only poll devices it can find by advertised
name). The system therefore has several *lanes* to each car:

| Lane | Hardware | How it works |
|---|---|---|
| **Direct** | Mac mini (the "Host"), always on in the garage | bleak/CoreBluetooth scan-then-connect in one process — the reliable macOS pattern for these intermittent advertisers. The Python interpreter that runs it holds the machine's macOS Bluetooth grant; the same code launched over SSH is denied by TCC, so polls run under a LaunchAgent in the GUI session. |
| **Garage NanoC6** | M5Stack NanoC6 (ESP32-C6) running ESPHome `bluetooth_proxy` | A script on the Mac talks to the proxy's API (`aioesphomeapi`), which connects over BLE on its behalf. Real-MAC targeting, 3 connection slots. This board's ESPHome API is unencrypted (a deliberate LAN-only tradeoff); its config is `listeners/esphome/nanoc6-ble-proxy-noenc.yaml`. |
| **Pavilion NanoC6** | Second NanoC6, outdoors | Same proxy design, but its API is **encrypted** (ESPHome noise PSK). The key lives only in a `0600` file next to the poller; the vehicle registry names the file, never the key. Config: `listeners/esphome/pavilion-nanoc6-ble-proxy.yaml`. |
| **Portal Mini probe** | Facebook Portal Mini (Android 10) | A purpose-built Android app (`ble-probe-android/`) that scans, pins FFF0 / "Engine Booster" / Leagend-manufacturer matches, and can GATT-connect and run the encrypted BS400 poll itself. It runs as a foreground service and starts on boot, so it can work while something else is on screen. Design notes: [`docs/mini-lane-design.md`](docs/mini-lane-design.md). |

A first-generation Portal was ruled out as a listener: its Android
build doesn't declare the `android.hardware.bluetooth_le` feature
at all, so every BLE scan fails immediately regardless of app or
settings.

### Sticky lanes

Each vehicle has an ordered lane list, but the order is not static.
The poller keeps a per-vehicle lane-state file: it tries the lane
that worked last time first, then the remaining lanes in registry
order. The first success wins and becomes the sticky lane. When the
sticky lane fails, the next run sweeps all lanes again and sticks
to whichever answers. Cars that move (garage ↔ outdoors) therefore
migrate between radios on their own.

The same rule applies to manual polls: try every existing lane in
sequence before inventing a new one.

## Data pipeline

```
in-car device ──BLE──▶ lane (direct / NanoC6 / Mini)
                          │  one JSON record per vehicle per run
                          ▼
              readings.jsonl on the polling Mac (every 4 h)
                          │  collector fetch
                          ▼
        Google Sheet "Vehicle Monitor Readings" + per-vehicle state
                          │
                          ▼
              alert rules (Vehicle 1 only)
```

- The poller (`unifiedwatch/poll_all.py`, LaunchAgent
  `com.vehiclewatch.vehiclewatch`, StartInterval 14400 s) appends exactly
  one record per vehicle per run — success or failure — so gaps are
  data, not silence.
- The collector keeps a per-vehicle watermark and state (last
  voltage/SoC, consecutive failures, last good reading) and appends
  only new successes to the sheet.
- **Alert rules** (Vehicle 1 only): SoC < 85%, voltage < 12.45 V,
  an 8+ point SoC drop versus the previous good reading, 2+
  consecutive failed polls, or no good reading in 9+ hours.
- **Presence watch:** collectors write one JSONL rollup per minute
  per listener (`ble-watch/`). `pull.sh` copies only today's and
  yesterday's day files from the polling Mac (the full-history copy
  grew to ~400 MB and kept stalling the hourly pull), and
  `merge.py` rebuilds a deduplicated, sorted `combined.jsonl`.
  Temperatures are stored in Fahrenheit throughout the vehicle
  data; the devices report °C on the wire and conversion happens
  at recording time.

## Hard-won lessons

- **The CCCD trap.** Through an ESPHome proxy,
  `bluetooth_gatt_start_notify` can return success while the
  device's CCCD (descriptor 2902) still reads `0000` — notifications
  were never actually enabled, and polls return zero bytes forever.
  The fix, now in every via-proxy poller here: after starting
  notifications, **write `01 00` to the CCCD directly and read it
  back**. Signal strength was blamed for days; it was never the
  blocker. See `docs/bm200-findings.md`.
- **The device's name is not the product's name.** The BM200
  advertises as "BM6". Weeks of "macOS can't see it" were a
  wrong-name hunt.
- **Verify identity before trusting a poll.** In the direct lane's
  BM6 path, the GATT System ID (characteristic 2A23) is checked
  against the registered MAC (in EUI-64 form) when readable —
  two same-model monitors in range will otherwise happily answer
  each other's polls. The BS400 name-scan fallback does not read
  the System ID; it relies on the FFF0/FFF3/FFF4 GATT gate plus
  a key-decoded plausible frame.
- **Scan-then-connect in one process.** These devices advertise
  intermittently; a scan in one process and a connect in another
  loses them.
- **A half-open stream looks exactly like silence.** The Nano
  presence collector has a liveness watchdog: no advertisement for
  180 s while "connected" means force a reconnect.
- **Estimates are not measurements.** Both devices' SoC is derived
  from voltage and re-anchors after sags and after charging; it
  snaps to 100% whenever charging voltage is present. Voltage is
  the number to trust; SoC is a hint.
- **Placement beats power.** A proxy a few feet from a car but on
  the wrong side of a metal garage wall hears nothing; per-minute
  RSSI logs are the placement tool.

## Safety posture

- **Read-only polls only.** The poller and the drivers' default
  paths implement the real-time poll; the BS400 history tools add
  the read-only history/count queries. No other command is written
  to a vehicle device in normal operation. ("Read-only" describes
  the command set, not a promise of zero BLE writes: receiving
  notifications at all requires writing 01 00 to the FFF4 CCCD —
  the standard BLE notification-configuration write — and that,
  plus the encrypted real-time poll command and the BS400 history
  tools' read-only queries (VERSION, COUNT, CRANK, the D15505
  history sync, and the D1550A crank history), is the full extent
  of what the automated and default paths write. No battery- or
  device-configuration command is ever sent by an automated
  path.)
- **The config-writing handshake is opt-in only, and never used.**
  The BM200's full 6-write start sequence includes a `D15508`
  frame that *sets the battery type*. Every driver here defaults
  to the minimal single `D15507` write. `bm200.py` additionally
  carries a `--handshake` flag that runs the full sequence —
  including that config write — against a live device; it is off
  by default, the poller never passes it, and it is kept only so
  the sequence's shape stays documented and offline-testable.
  Do not pass it unless you mean to change the battery-type
  setting.
- **A BM200 history-pull experiment exists but is withheld from
  this repo.** It reuses the BS400 history command sequence
  against a BM200/BM6, but the BM6 history command set has never
  been confirmed the way the BS400's was — and on the BM6, opcode
  `0x05` is a configuration-frame shape (the handshake sequence
  above carries config values in `0x05` frames), so a history-sync
  frame in that shape cannot honestly be called read-only: it may
  write configuration to the device. The experiment will be added
  only if the BM6 history protocol is confirmed read-only.
  Nothing in this repo claims BM200 history pulls are confirmed
  read-only.
- **Force Start is not implemented** in the BS400 driver, even
  though the command family is known.
- **Time sync is never sent** — it is a device-state write, and the
  history tools anchor timestamps on the reader's clock instead.
- **GATT gate before any write:** a poll proceeds only after the
  FFF0 service with FFF3/FFF4 characteristics (and the FFF4 CCCD)
  is verified on the connected device.
- **One listener is unauthenticated by design.** The garage
  NanoC6's ESPHome API is unencrypted and unauthenticated (a
  deliberate LAN-only tradeoff), and an active Bluetooth proxy
  can carry arbitrary BLE writes — so anyone who can reach that
  API on the LAN could command devices in its range. Keep it on
  a trusted LAN only; the pavilion proxy's API is encrypted for
  exactly this reason.

## Component map

| Directory | What's in it |
|---|---|
| [`drivers/`](drivers/) | Standalone per-device drivers (`bs400.py`, `bm200.py`, `bm300.py`), the dependency-free `aes128.py`, the stored-history pull tools for both NanoC6 lanes, and offline tests (`test_drivers.py`, `test_bm300.py`). |
| [`unifiedwatch/`](unifiedwatch/) | The production poller: orchestrator, per-lane pollers, shared frame parsers, the vehicle registry, LaunchAgent plist, tests, and its own README. Start there to run the system. |
| [`ble-watch/`](ble-watch/) | The BLE presence watch: local-radio and Nano-proxy collectors, the central pull/merge scripts, LaunchAgent plists, installer, and its own README. |
| [`listeners/esphome/`](listeners/esphome/) | ESPHome configs for the two NanoC6 Bluetooth proxies (garage: unencrypted API variant; pavilion: encrypted) plus a `secrets.example.yaml`. All real credentials are ESPHome `!secret` references — no key material is in this repo. |
| [`ble-probe-android/`](ble-probe-android/) | The Portal Mini BLE Probe Android app: framework-only build (Makefile + `aapt`/`d8` toolchain, no Gradle), foreground service + boot receiver, BS400 connect-and-read. |
| [`docs/`](docs/) | The written record: protocol spec, per-device findings, the history-format decode, the Mini-lane design, and the original gist write-up. |

## Running the offline tests

No hardware needed:

```sh
cd drivers && python3 test_drivers.py && python3 test_bm300.py
cd ../unifiedwatch && python3 test_unified.py
```

The tests cover the AES FIPS-197 vector, the OpenSSL-verified
command ciphertext, parsing of a captured live BS400 frame, BM6/BM7
frame round-trips, and registry validation.

## Deployment notes

- `unifiedwatch/vehicles.json` in this repo is an **example
  registry**: MACs, UUIDs, and LAN addresses are placeholders.
  Fill in your own devices' values (a BM200's serial *is* its MAC).
- macOS Bluetooth permission is per-process-identity: run the
  direct lane under an interpreter your OS has granted Bluetooth
  to, inside the GUI session (a LaunchAgent), not over SSH.
- The ESPHome proxies expect a `secrets.yaml` next to the config
  (see `secrets.example.yaml`); it is git-ignored and must never
  be committed. The pavilion proxy's API key file (`.pavilion_psk`)
  is likewise git-ignored.

## License

MIT — see [`LICENSE`](LICENSE).

---

*Research you can trust.*

*Co-Researched & Co-Created With Muse*

*I set the direction, strategy, and approach for this work and worked iteratively with Muse (Henry) on the research, building, and drafting. The reviewer stack — mechanical scanners, the Copilot CLI gate, and an adversarial pass — challenged and reviewed it before this republication. I reviewed the findings, ruled on the changes, and revised the final version to match my judgment.*

*We collaborated, argued and iterated across the protocol, listener, and poller work of late 2026 — including the BS400 history decoder published on December 12, 2026 — through the original publication on December 25, 2026, the owner's same-night catch and takedown, the de-identified rewrite, and this December 26, 2026 republication, in which the machine names were replaced with neutral labels and the full reviewer stack, Copilot CLI included, ran on the final tree; the vehicle names and years were generalized to the Vehicle 1, Vehicle 2, and Vehicle 3 labels the same day, through the same reviewer stack.*
