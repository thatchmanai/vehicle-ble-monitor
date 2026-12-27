# Reading Leagend vehicle BLE monitors from a Mac — no phone app

*How to monitor ANCEL Super Starter BS400 and BM200/BM6 battery devices
directly from macOS with Python + bleak: the Mac Bluetooth permission
traps, the AES protocol, and working drivers — plus the ESPHome
Bluetooth-proxy path for vehicles out of the Mac's own range, and
the notification trap that makes proxy polls look like a range
problem when they aren't.*

Leagend makes a family of 12 V vehicle Bluetooth devices sold under
many brands (ANCEL BS400 jump-starter/supercapacitor, ANCEL BM200 =
BM6 battery monitor, intAct Battery Guard, Sealey BT2020, Quicklynks).
Their phone apps work fine, but if you want the readings on your own
schedule — a poll every few hours, a low-voltage alert — you need to
talk BLE yourself. This is the whole path, including the dead ends.

## 1. The Mac side: getting bleak to actually see Bluetooth

Stack: **Python 3.14 (uv-managed) + bleak 3.1.0** in a self-contained
venv. Nothing system-wide, no pairing, no Bluetooth settings changes.
The traps are all in macOS TCC (Privacy & Security → Bluetooth):

* The grant attaches to the **exact executable identity**. A Python
  that already holds a grant (e.g. an interpreter left over from a
  Home Assistant venv) works instantly.
* The stock system Python may have **no grant and fail silently** —
  it never appears in the Bluetooth settings pane to be approved.
* Processes launched over **SSH are denied outright**. Run in the
  user's GUI session: a LaunchAgent watching a command file, or a
  script the user runs in Terminal (the grant then goes to Terminal).
* CoreBluetooth hides real MACs behind rotating UUIDs. Find devices
  by **advertised name / service UUID**, and scan-then-connect in one
  process — connecting later by a saved UUID fails "not found" when
  the device advertises intermittently.

A generic scan (name, RSSI, service UUIDs, manufacturer/service data)
is the always-safe first step: `blescan.py` in the companion files.

## 2. Identify what you're hearing

* **BS400** advertises as **"Engine Booster"**, service `FFF0`,
  manufacturer id 9784. GATT: `FFF3` write-only (commands in),
  `FFF4` notify-only (state out). It does **not** push state on
  connect — subscribe-only listening hears silence.
* **BM200 / BM6** advertises under its **serial number** (which is
  also its MAC, printed on the shell and shown in the app) and
  service `FFF0`. Same `FFF3`/`FFF4` layout.
* Not every serial-named advertiser is your device. A 12-digit
  neighbour turned out to be a GE-branded gadget with a custom
  1910-family GATT — a 30-second read-only GATT dump (services,
  characteristics, Device Information strings) settles identity
  before you write a single byte.

## 3. The protocol (both families)

Frames are **AES-128-CBC, NoPadding, zero IV**, 16-byte blocks.
Replies are decrypted **per 16-byte block independently** (each block
re-inits a zero IV). Commands are plaintext frames starting
`D1 55 <cmd>`, zero-padded to 16 bytes, encrypted, written to `FFF3`.

Keys are static and baked into the apps — and the siblings differ by
one byte:

| Device | Key (hex) | ASCII form |
|---|---|---|
| BS400 (app com.dc.bs200) | `6c656167656e64fffe30313030303040` | "leagend" FF FE "010000@" |
| BM6 / BM200 | `6c656167656e64fffe30313030303039` | "leagend" FF FE "0100009" |

Commands (BS400 app constants): `D15507` real-time poll,
`D1550101` version, `D15504` count, `D15503` crank data.

**BS400 real-time frame** (48 bytes, streamed ~1 Hz after one poll;
preceded by a 16-byte `D15507FF…` header block): header `D15507`,
bytes 3–4 time, byte 5 battery SoC status, byte 6 battery SoC %,
bytes 7–8 battery V ×100 BE, byte 9 assist temp sign, byte 10 assist
temp °C, byte 11 assist SoC status, byte 12 assist SoC %, bytes 13–14
assist V ×100, byte 15 assist status bits. (Layout recovered from the
official Android app's parser; the BS400 key likewise.)

**BM6 frame** (single 16-byte block, public protocol —
Waldmensch1/BatteryGuard, tarball.ca): header `D15507`, byte 3 temp
sign, byte 4 temp °C, byte 5 status (02 = charging), byte 6 SoC %,
bytes 7–8 V ×100 BE, bytes 9–12 rapid rise/drop counters. Streaming
starts with the `D15507` write alone; a longer 6-write handshake
exists but its write #2 also *sets the battery type* — prefer the
minimal start for read-only monitoring. Drop the first few frames;
they can carry bogus values.

## 4. Drivers

`bs400.py` / `bm200.py` (+ dependency-free pure-Python `aes128.py`,
FIPS-197-vector verified, for machines whose venv has no crypto
library): scan-then-connect, subscribe `FFF4`, send the one start
frame, decrypt, parse, print JSON. The default operation of both
drivers is a read-only poll, and Force Start is deliberately not
implemented. One qualification: `bm200.py`'s optional `--handshake`
mode sends the full BM6 handshake, whose battery-type frame *is* a
configuration write — it is off by default; use it only on your own
device, knowing it changes a setting.

Verified live (Nov 29, 2026): one `D15507` poll from a Mac mini in
the garage returned the BS400's stream — **battery 12.87 V / 99 %,
supercapacitor 14.79 V / 98 % / 15 °C**, identical across repeats.
The direct `bm200.py` driver is offline-tested only: no Mac ever
heard the household BM200 (its advertisements are there — a phone
beside the vehicle sees them — but macOS scanning never caught
them). The BM200 was read live through a Bluetooth proxy instead;
see §5.

## 5. Out of Mac range: the ESPHome Bluetooth proxy path

When the vehicle parks out of the Mac's reach, park a small ESP32
running ESPHome's `bluetooth_proxy` (active mode) near the vehicle
and drive it over the LAN from any host with `aioesphomeapi`
(`bm200_via_esphome.py` / `bs400_via_esphome.py` in the companion
files — same safety gate, same minimal poll, target and proxy
passed as arguments). The proxy hears advertisements the Mac never
catches, and connects by real MAC address, which sidesteps the
CoreBluetooth UUID problem entirely.

**The trap that cost a day: silent polls are not necessarily a
range problem.** Through the proxy, connections succeeded, the
GATT layout verified, and encrypted polls were accepted — and zero
notification bytes ever came back, at signal levels from −96 dBm
all the way to a loud −59 dBm on a second device. The cause was
not signal. `bluetooth_gatt_start_notify()` returned success, but
reading the notify characteristic's CCCD (descriptor UUID `2902`)
back from the device showed `0000`: notifications were never
actually enabled, so the device answered every poll into a void.
Writing `0100` to the CCCD directly unlocked the stream instantly
— 48-byte frames at ~1 Hz, exactly as on the direct path.

Two lessons generalize:

* **Verify subscription state on the device, not the API's return
  value.** A "notifications started" call that doesn't move the
  CCCD is a no-op wearing a success message. Read the descriptor
  back; it takes one extra call and settles the question.
* **A control device separates signal from software.** Polling a
  second, known-good device at strong signal through the same path
  produced the identical silence — that, not the RSSI meter, is
  what proved the fault was in the notify path.

Verified live (Nov 30, 2026, all through an ESP32-C6 proxy): the
BS400 decoded 25 frames — **battery 12.79 V / 96 %, assist
14.18 V / 90 % / 15 °C** — and the BM200 gave its first decoded
reading: **12.53 V / 83 % SoC, 6–7 °C, not charging**, consistent
across ~60 frames from two polls. The minimal `D15507`-only start
is confirmed sufficient for the BM6 stream; the battery-type
handshake was never needed.

## 6. Safety notes

* These devices accept **one BLE connection at a time** — close the
  phone app before testing, and keep polls short.
* Treat every write as a command to a device wired to a vehicle
  battery. Start with read-only polls; know exactly what a frame
  does before sending it.
* A monitor that isn't heard is usually **out of range or unpowered**,
  not broken — check with the phone app beside the vehicle before
  blaming the code.
* A monitor that connects but never answers is a different fault
  from one that isn't heard: check the CCCD before blaming range
  (§5). Writing the CCCD is the standard BLE subscription
  mechanism, not a device configuration change — unlike the BM6
  handshake's battery-type frame, it changes no device setting.
