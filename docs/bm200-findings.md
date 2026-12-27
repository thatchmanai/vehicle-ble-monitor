# ANCEL BM200 (Vehicle 2) — BLE probe, Nov 29, 2026

Device: ANCEL BM200 12V battery monitor on the operator's Vehicle 2.
Per its manual (manuals.plus copy): Bluetooth 4.2, **Bluetooth name
"BM200"**, app "ANCEL BM200", input 6–20 V, avg current 1.5 mA,
voltage accuracy ±0.03 V; app adds the device by serial number.

## Host scans — BM200 NOT heard (Nov 29, 2026, ~11:14–11:19 AM ET)
Same staged Host lane as the BS400 work (scentctl LaunchAgent dispatch;
staging removed and wrapper restored byte-identical afterwards,
MD5 a3f47c68…, normal scan re-verified).
- 30 s scan: 42 advertisers — no "BM200".
- 120 s scan: 52 advertisers — no "BM200". (Vehicle 1's "Engine Booster"
  heard fine at −69 dBm in the same scan, so the lane was working.)
- Only unidentified candidate: a device named "112233445566"
  (service 0x1910, manufacturer id 529, RSSI −98/−99 — edge of range,
  two rotating addresses). A read-only GATT connect attempt to it
  failed; identity unconfirmed, and nothing about it matches the
  BM200's documented "BM200" advertising name.

## Interpretation
The BM200 is either out of the Host's range (Vehicle 2 parked farther
from the garage than Vehicle 1) or asleep/not advertising. BLE 4.2
battery monitors normally advertise every few seconds, so range is
the leading explanation.

## Mac 2 scan — candidate found (Nov 29, 2026, ~11:23 AM ET)
Mac 2 BLE lane set up at the operator's direction (uv + Python 3.14 + bleak 3.1.0
in ~/Documents/staging/bleprobe/ on the Mac 2; the operator ran the staged
script and clicked the Bluetooth Allow for Terminal). Scan result
(bm200-scan-mac2-1.json): 51 devices, still nothing named "BM200", but
the serial-named device **"112233445566"** (service 0x1910, mfr id 529)
is much stronger from the Mac 2 (−70 dBm vs −99 from the Host).

## Identification: BM200 = Leagend BM6 (public sources, Nov 29, 2026)
- Twelve Volt's sensor guide: the BM6 "shows up as BM6; sold under
  several brands, e.g. as BM200."
- artosalminen/esp32-battery-guard (MIT): "Internally it's a BM6, the
  same device sold as ANCEL BM200, Sealey BT2020 and others"; "The MAC
  is the 12-character serial printed on it" — matching the candidate's
  12-digit advertising name.
- BM6 protocol (Waldmensch1/BatteryGuard via that repo's
  docs/protocol.md + esphome/bm6.h): service FFF0, write FFF3, notify
  FFF4; AES-128-CBC zero IV, static key "leagend"+FF FE+"0100009" —
  differs from the BS400 app key only in the last byte (0x39 vs 0x40).
  Data frames are single 16-byte blocks: header D15507, byte 3 temp
  sign, byte 4 temp °C, byte 5 status (02 = charging), byte 6 SoC %,
  bytes 7–8 voltage ×100 BE, bytes 9–12 rise/drop counters.
- Streaming start: tarball.ca got readings with the D15507 write
  alone; BatteryGuard's full 6-write handshake also sets the battery
  type (write #2, D15508 TT — a config write). Driver bm200.py
  (built + offline-self-tested Nov 29, 2026) defaults to the minimal
  D15507-only start; --handshake is available if needed.

## Candidate RULED OUT by GATT (Nov 29, 2026, ~11:25 AM ET)
The operator ran the staged GATT dump on the Mac 2 (bm200-gatt-candidate.json).
"112233445566" is **not** a BM6-family device: no FFF0 service at all.
Its Device Information reads Manufacturer "GE", Firmware "V1.1",
Hardware "1.0"; services are a custom 128-bit family
(00010203-…-1910 with chars 1911–1914), a 1920… service with a
2AF0 char reading "204", an A00A/5000 write char, and FEA9.
Identity unknown — some other GE-branded gadget near the house.
Cross-check of all three scans (Host ×2, Mac 2 ×1): the ONLY FFF0
advertiser heard anywhere is the Vehicle 1's "Engine Booster". No
BM6-family advertiser has been heard from either Mac yet.

## The BM200 serial (from the operator's app, Nov 29, 2026)
**AABBCCDDEE02** (MAC-form: AA:BB:CC:DD:EE:02). NOT 112233445566 —
the candidate is definitively a different device, and no advertiser
matching this serial, the name "BM200"/"BM6", or service FFF0 (other
than the Vehicle 1's Engine Booster) has appeared in any scan. The BM200
remains unheard from both Macs: out of range, asleep, or off-power
are the live explanations. A longer targeted Mac 2 scan (FFF0 / serial
name) or a scan with Vehicle 2 by the garage is the next test.

## BM300 Pro (the mower) — noted Nov 29, 2026
The operator also has a **BM300 Pro** on the mower, serial
**AABBCCDDEE04** (from the operator's app). Family is ambiguous in public
sources: Twelve Volt classes the BM300 Pro as BM7-family; the
esp32-battery-guard repo classes Ancel BM300 Pro as BM2-family.
The families' keys differ from each other, not both from BM6/BS400:
the BM7 key is the BS400 key (last byte 0x40); the BM2 key is a
different one again. `bm300.py` tries BM7 first, then BM2. A 60 s Host scan
(Nov 29, 2026, bm300-scan-host-1.txt; 48 advertisers, staging cleaned
after) heard nothing matching: no FFF0 advertiser at all that pass
(even Engine Booster missed that window — its advertising is
intermittent), no BM300/serial name. The operator doubted it was in range;
mower location vs the Host is unverified.

## Long Mac 2 scan (300 s, Nov 29, 2026, ~11:27–11:32 AM ET)
66 advertisers (scan-long.json on the Mac 2; summary here). STILL no
BM200: no FFF0 service, no BM200/BM6/serial name. Notable: the Mac 2
hears the Tuya diffuser **BT-ivyXXXXXX at −71 dBm** (supports moving
diffuser control to the Mac 2), and an unnamed FEF3-service advertiser
at −81 (Scentiment-family, not BM200). The operator's iPhone sees the
Vehicle 2's BM200 from the same chair, so the unit advertises —
macOS CoreBluetooth scanning is simply not catching it (coalescing /
advertising pattern). Conclusion: Mac-side hunting has hit its
limit; the fix is a dedicated always-scanning node (ESP32 proxy or a
Linux/Pi host) placed near the vehicles. The operator's plan (Nov 29,
2026): move diffuser work to the Mac 2, repurpose the NanoC6 as a BLE
repeater, and convert the spare beta Ato (Raspberry Pi inside, his
to keep) into a monitor node.

## Next step (needs the operator)
Where is Vehicle 2 parked relative to the house Macs? If the Mac 3
(loft) or Mac 2 (computer room) is closer, the BLE lane would need to be
set up on that machine (bleak venv + macOS Bluetooth grant — a machine
change, needs the operator's word first). Alternatively, scan again when the
Vehicle 2 is next to the garage.

## Running-engine recheck — Host (Nov 29, 2026, 12:31–12:32 PM ET)
The operator started Vehicle 2 and invited a recheck. Host staged lane
(dispatch wrapper + blescan/bm200/aes128/blegatt) ran a 90 s scan:
61 advertisers, Engine Booster heard at −68 dBm (lane working), but
STILL no BM200: no FFF0 advertiser, no "BM200"/"BM6"/serial
AABBCCDDEE02 name. Raw: bm200-scan-running-host-1.txt in this folder.
Host staging cleaned afterwards, wrapper restored byte-identical
(md5 a3f47c68…).
Mac 2 side: a 90 s run-running-scan.sh was staged in
~/Documents/staging/bleprobe/ on the Mac 2 (plus bm200.py +
aes128.py for an immediate poll if found), awaiting the operator's
Terminal run while the engine is running — Mac 2 Terminal holds the
Bluetooth grant, so it cannot be run remotely.

## First connect attempts through the NanoC6 proxy (Nov 29, 2026, ~9:40 PM ET)

Path: Host script (bm200_via_nano.py, homeassistant-venv/aioesphomeapi) -> Nano API -> BLE -> BM200 at AA:BB:CC:DD:EE:02. Nano at its post-dustbin spot hears the BM200 at a steady -93/-94 dBm (blewatch nano log, 1-4 ads/min).

- Attempt 1: CONNECTED (MTU 247), GATT verified FFF0 with FFF3 handle 41 / FFF4 handle 44 (safety gate passed — this is the BM200), single encrypted D15507 poll written with response. Zero notification bytes in 15 s. Clean disconnect.
- Attempt 2: connection failed at setup (conn-state error 133) before service discovery.
- Attempt 3 (3 internal retries): all failed with error 133 — "Not connected" at GATT services.

Verdict: the full path works when the link holds (attempt 1), but -93/-94 dBm cannot reliably sustain a GATT session; advertisements (one-way) are all the current placement supports. Open question deferred until the link is solid: whether a lone D15507 starts the stream (attempt 1's silent 15 s may itself have been link loss). Fix = placement: move the Nano toward Vehicle 2 (driveway side, line of sight); the blewatch log is a live RSSI meter — retry at roughly -85 dBm or better.

## Host retry (Nov 29, 2026, ~10:05 PM ET, at the operator's ask)

Two checks: (1) mined the Host blewatch log — 47 continuous minutes: the only FFF0 advertiser is Engine Booster (-56 dBm); no BM200. (2) Fresh 120 s full-detail bleak scan via the scentctl lane (probe_host_scan.py; wrapper restored byte-identical afterwards, MD5 a3f47c68..., lane re-verified): 48 devices, FFF0 = Engine Booster only, and ZERO devices not already in the blewatch baseline. The weak tail (<= -88 dBm) is LED strips, the rotating GE gadget, Apple continuity noise, a MELK light, an FEAF unit. Even if a faint unnamed blip were the BM200, macOS offers no way to confirm or target it (no name in its ads, no MAC visibility, rotating UUIDs) — the Host lane for the BM200 stays closed on structure, not just on range. The Nano (real-MAC targeting) + tomorrow's placement move is the path.

## Gist decision (Nov 30, 2026)

The Leagend gist [originally published Nov 29, 2026; since republished fresh as a new gist on Dec 26, 2026 as 04fcc4c5aa8eed6302a7065531f9e670, with no prior revision history; original ID retired] is NOT to be updated with the interim via-Nano result. Hold until a decoded live BM200 reading lands (expected after the Nano placement move), then revise once with the complete story, Copilot before-review per the standing gist rule.

**SUPERSEDED Nov 30, 2026:** the decoded BM200 reading landed (12.53 V / 83% / 6–7 °C via the ESPHome proxy path), the operator gave the publish go in a side chat, and the gist update was PUBLISHED the same day — now 9 files, read-back verified byte-identical, reviewer stack (ruff → Copilot → Antigravity) + outward scan PASS. Record: ~/workspace/bs400-probe/gist/copilot-review-2026-11-30-update.md.

## Nano placement move (Nov 30, 2026, ~7:40 AM ET)

The operator moved the NanoC6 to a few feet from Vehicle 2 (which
parks outside; the garage interior is metal-walled). Result in the
blewatch nano-c6 log: BM200 went from a steady -96 dBm every minute
(all morning, itself down from -93/-94 the night before) to ZERO
advertisements from 7:43 AM on, while a strong FFF0 device
(AA:BB:CC:DD:EE:01, -59/-60 dBm) appeared — GATT-verified the same
morning as the Vehicle 1's BS400 (see FINDINGS-2026-11-29.md §4).
Interpretation: the new spot's path to Vehicle 2 is worse
despite the short distance — metal shielding is the leading
explanation. Next test: Nano on the same side of the metal as the
Vehicle 2, or garage door open, watching the per-minute RSSI.
No BM200 poll attempted from the new spot — there was nothing
to poll.

## Nano placement move #2 (Nov 30, 2026, ~8:02 AM ET)

The operator moved the Nano again ("try another location... standby").
Watcher header at 13:02:59 UTC marks the reconnect. Spot 3, from
8:03 AM ET, stable through at least 8:27 AM:
- BM200 BACK: -89/-90 dBm every minute, 4-14 ads/min (vs -96 in
  spot 1, absent in spot 2). ~6-7 dB better than spot 1, still
  ~4-5 dB short of the ~-85 dBm retry threshold.
- Vehicle 1 BS400 (AA:BB:CC:DD:EE:01): -69 to -79 dBm (vs -59/-60
  in spot 2 — this spot trades Vehicle 1 strength for Vehicle 2).
- Device count ~69-84/min (spot 1 ~90, spot 2 ~40-47): a third
  distinct radio location.
Note: the VM->Host SSH lane was down at check time (proxy broken
pipe, two tries); this data was read live from the Host over the
device channel (files.read on the blewatch log). Host itself online.

## BM200 poll attempt 4 — via Nano at -81/-83 dBm (Nov 30, 2026, ~2:0x PM ET)

The Host SSH/Tailscale lane, down since the morning runtime restart,
recovered by 2:04 PM ET. By then the Nano's spot had improved
further: BM200 at -81/-83 dBm every minute (past the -85 threshold;
Vehicle 1 BS400 now faint/sporadic at -93/-96 — the Nano is evidently
in a spot favouring Vehicle 2). The poll the operator authorized at
-89/-90 was run (bm200-nano-attempt-4.txt, saved both on the Host
and in this folder; verified by read-back in the originating chat):
- CONNECTED attempt 1, MTU 247, GATT verified (FFF3 handle 41 /
  FFF4 handle 44 — safety gate passed).
- Two encrypted D15507 polls written with response; ZERO notify
  bytes across 25 s + 35 s; clean disconnect.
- The BLE watcher kept logging through/after (BM200 present at
  2:05 PM ET).

VERDICT: with the BS400 via-Nano poll at -59 dBm, this makes two
different Leagend devices, at two very different signal strengths,
both connecting and accepting writes through the Nano yet returning
zero notifications — while direct-Host BS400 polls streamed fine on
Nov 29. The defect is in the via-Nano notify path (ESPHome proxy
notify subscription / CCCD handling is the prime suspect), NOT in
signal strength and NOT in the devices. No decoded Vehicle 2
reading yet. Next diagnostic direction: check how the proxy handles
notify start (CCCD write) for a connected device, or test a poll
where the notify subscription is established before the write with
a longer settle, against the BS400 (loud, known-good direct path)
as the test target.

## BREAKTHROUGH — CCCD fix + first decoded BM200 reading (Nov 30, 2026, ~2:12-2:25 PM ET)

Root cause of ALL silent via-Nano polls (BM200 attempts 1-4, BS400 attempt 1):
aioesphomeapi `bluetooth_gatt_start_notify` returns OK through the NanoC6
ESPHome proxy, but the device's CCCD (handle 39 on BS400 / 45 on BM200)
reads back 0000 — notifications were never actually enabled on the device.
Diagnostic diag_notify_via_nano.py (log diag-notify-3.txt) proved it:
CCCD read-back 0000 after start_notify, 6 polls = 0 bytes; then a direct
`bluetooth_gatt_write_descriptor` of 01 00 to the CCCD unlocked the stream
instantly (48-byte frames ~1 Hz).

Fix applied to canonical bm200_via_nano.py + bs400_via_nano.py (and the Host
copies): after start_notify, write 01 00 directly to the FFF4 CCCD.

Control (Vehicle 1 BS400 via Nano, bs400-nano-attempt-2.txt): 1,216 bytes,
25 frames decoded — battery 12.79 V / 96%, assist 14.18 V / 90%, 15 C.

FIRST DECODED VEHICLE 2 BM200 READING (bm200-nano-attempt-5.txt):
992 notify bytes; frames agree: **12.53-12.54 V, 83% SoC, 6-7 C,
not charging, status 0**. Signal at poll time -81/-83 dBm.
Signal strength was never the blocker for the silent polls — the CCCD was.
BLE watcher displaced during the polls, recovered by 2:10 PM ET, BM200
still heard at -82/-84 dBm.

## GIST UPDATE PUBLISHED (Nov 30, 2026, 3:32 PM ET, operator's go)
The Nov 29 gist [since republished fresh on Dec 26, 2026 as 04fcc4c5aa8eed6302a7065531f9e670, with no prior revision history; original ID retired] updated once, per
the operator's hold-until-the-read-lands decision: revised write-up (new §5
ESPHome proxy path + CCCD trap, updated verified-live claims, §6
note, and a corrected BM6 key hex — the original table was truncated
at 30 chars) + two new public files bm200_via_esphome.py /
bs400_via_esphome.py (parameterized, no real MAC/IP). Reviewer stack
ran BEFORE publish: ruff, Copilot round 1 (2 High fixed: bs400 gate
scoped to FFF0; CCCD read-back implemented), Antigravity adversarial
pass (claims 1-2 HOLDS; claims 3-4 refuted and fixed: CCCD abort
cleanup could swallow its own return; parse_target now exactly 12
hex digits; plus the truncated key catch), outward scan PASS
(0 FAIL / 0 WARN). The exact published scripts were live-tested
from the Host first (BM200: CCCD 0100, 62 frames, 12.53 V/83%/7 C;
BS400: 25 frames, 12.79 V/96%). Read-back verified: all 9 gist files
byte-identical to the staged finals. Record:
~/workspace/bs400-probe/gist/copilot-review-2026-11-30-update.md.
