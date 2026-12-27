# BS400 BLE probe — findings, Nov 29, 2026

Test approved by the operator Nov 29, 2026 ("Go ahead — run the Host BLE scan test").
Route: Host (garage) → existing com.vehiclewatch.scentctl LaunchAgent (GUI-session,
python3.14 with Bluetooth grant, bleak 3.1.0 in ~/scentctl/.venv314) →
temporary dispatch wrapper + scripts, run via ~/scentctl/cmd.txt.
All staged scripts were removed after the test and the scentctl wrapper
was restored byte-identical (MD5 a3f47c68c5b32fdc1e5718a03a68670c);
a normal `scentctl --seconds 5 scan` afterwards returned ok.
Canonical copies of the probe scripts stay in this folder:
blescan.py, blegatt.py, blenotify.py, scentctl-wrapper-dispatch.sh.

## 1. Advertisement scan (20 s, from Host)
37 BLE advertisers seen. The BS400 is:

- **Name: "Engine Booster"**
- CoreBluetooth UUID (on the Host): 00000000-0000-0000-0000-000000000001
- **RSSI -70 dBm** from the Host in the garage
- Advertised service: **0000fff0-0000-1000-8000-00805f9b34fb**
- Manufacturer data: company 9784, payload 7d5e… (15 bytes; the full capture is in the working notes)

Advertising is **intermittent**: of 5 find/connect attempts, 2 missed it
in a 20 s window (a UUID-only connect attempt also failed "not found" —
on macOS, scan-then-connect in one process is the reliable pattern).

## 2. GATT dump (read-only connect, scan-then-connect — succeeded)
- 180A Device Information: placeholder strings only ("Model Number",
  "Serial Number", etc. read back literally). System ID:
  01eedd0000ccbbaa. PnP ID: 01d70700001001.
- **FFF0 vendor service:**
  - **FFF3 — write only** (command in)
  - **FFF4 — notify only** (state out; CCCD 2902 + 2901)
- FEE0/FEE1: unrelated module service, reads empty.

This is the same shape as the Scentiment protocol (write char + notify
char): the app writes a request frame to FFF3, the device answers on FFF4.

## 3. Subscribe-only test (no writes)
Connected, subscribed to FFF4, waited 15 s: **0 frames**.
The BS400 does NOT push state spontaneously on connect — monitoring
requires knowing the request frame the app writes to FFF3.

## Next phase (not yet done, needs the operator's go)
Reverse-engineer the FFF3 request / FFF4 reply frame format, safest first:
1. Decompile / inspect the Android "Ancel Super Starter" APK for the
   BLE protocol constants (frame header, command IDs, checksum).
2. Or capture a real app session (nRF Connect log / HCI snoop) while the
   phone app connects, then replay the read-only request from the Host.
No writes to FFF3 until the frame format is understood; Force Start is a
write command and stays out of scope for the read-only monitoring goal.

## 4. Via-Nano identification + poll (Nov 30, 2026, ~7:50 AM ET)

NanoC6 moved by the operator ~7:40 AM ET to a spot a few feet from the
Vehicle 2 (outside; garage has metal walls inside). Post-move
blewatch (nano-c6 listener):
- BM200 (AA:BB:CC:DD:EE:02): heard every minute at -96 dBm up to
  7:39 AM, then ZERO ads from 7:43 AM on. The new spot hears the
  Vehicle 2 worse, not better — metal shielding is the leading
  explanation (few feet through steel < farther with a clear path).
- A NEW strong FFF0 advertiser appeared from 7:43 AM on, every
  minute: AA:BB:CC:DD:EE:01 at -59/-60 dBm, 10-18 ads/min.
  Device count in the Nano's earshot dropped ~90 -> ~40-47/min.

GATT check through the Nano (bs400_via_nano.py, run on the Host;
raw log bs400-nano-attempt-1.txt), the operator's go:
- Connected attempt 1, MTU 247. Services: 1800/1801/180A (full
  Device Information), FFF0 with FFF3 (handle 35) + FFF4 (handle
  38), FEE0/FEE1 — the BS400 shape recorded Nov 29.
- System ID (2A23) read live: 01eedd0000ccbbaa — IDENTICAL to the
  BS400's System ID from its Nov 29 direct-Host GATT dump.
  VERDICT: AA:BB:CC:DD:EE:01 IS Vehicle 1's BS400 "Engine
  Booster". Its real MAC was never visible to macOS (UUID only);
  the Nano sees it directly. (Note: the System ID bytes, read
  in reverse pairs, spell the MAC.)
- Poll: two encrypted D15507 writes (BS400 key, last byte 0x40)
  accepted with response, but ZERO notify bytes in 25 s + 35 s.
  Same silent-notify symptom as the BM200 via-Nano attempt
  (Nov 29) — at -59 dBm signal is not the explanation. Suspect
  the via-Nano notify path (proxy subscription/CCCD through
  ESPHome) rather than the devices. Direct-Host BS400 polls DID
  stream on Nov 29, so the device side works.
