# BS400 BLE protocol — reverse-engineered Nov 29, 2026

Source: official Android app "Ancel Super Starter" v1.4.5 (versionCode 29),
package **com.dc.bs200** — identified via the QR code in the BS400 manual
(link.quicklynks.com/bs200.html → Play id=com.dc.bs200, iOS id6755947651).
APK fetched with EFF's apkeep (APKPure mirror of the Play listing),
XAPK SHA-256 29b99a443b3807aab3b2468b78ffd6a082bea615806458baf5192f58dd6ccfdc,
base APK 38,654,767 B. Decompiled with jadx 1.5.1 (output in jadx-bs200/).
The app's device-name list (j1/c.java) is JS200/JS300/JS400/JS600/JS301,
"Engine Booster", "Super Starter" — one protocol for the whole family.

## Transport
- Scan filter: service FFF0, names above (b2/e.java).
- Connect → MTU 247 → service FFF0: **FFF4 = notify** (enable first),
  **FFF3 = write** (write type 1 = with response) (j1/a.java, handler msg 5).

## Crypto (b2/a.java, "AESUtil")
- **AES-128 / CBC / NoPadding, IV = all zeros.**
- Key (16 B): `6c 65 61 67 65 6e 64 ff fe 30 31 30 30 30 30 40`
  = ASCII "leagend" + FF FE + "010000" + "@" (Leagend is the ODM).
- Send (b2/a.b): plaintext < 16 B is zero-padded to 16, then CBC-encrypted.
- Receive (j1/n.z): the notification payload is decrypted **each 16-byte
  block independently** (a() re-inits a zero IV per block) and the
  plaintext blocks are concatenated as a hex string.

## Commands (plaintext, hex-string frames "D1 55 <cmd>…", Constants.java)
- `D15507`    CMD_REAL    — real-time data poll (the monitoring request)
- `D1550101`  CMD_VERSION — firmware version (sent on connect, j1/n.L)
- `D15504`    CMD_COUNT   — start-count / history count
- `D15503`    CMD_CRANK   — cranking data
- Others seen in j1/n.java: D15502… (force-start family, j0 — NOT used by
  bs400.py), D15505… (history sync window, V), D15508… (battery type/SOC
  config, S), D15509… (time sync, a0), D1550A… (crank history, Z),
  D15518… (i0), D15520/D15524… (slope/anti-open config).

Verified ciphertext: CMD_REAL (D15507 + 13 zero bytes) encrypts to
`586d7b2377c6924dcd750acb29f5bf8d` — matches OpenSSL
aes-128-cbc with the key above, zero IV, -nopad, byte for byte.

## Real-time reply frame (j1/n.java w(), offsets = hex-string / 2 = bytes)
The frame the device streams is 48 bytes. w() parses the decrypted
hex string and defines fields only through byte 24, zero-padding
shorter input to 50 chars (25 bytes) — so the parser's minimum
accepted length is 25 bytes, while the observed real-time frame is
always the full 48:
- bytes 0–2   header D1 55 07
- bytes 3–4   time (uint16 BE, raw)
- byte  5     battery SoC status
- byte  6     battery SoC %
- bytes 7–8   battery voltage, uint16 BE / 100 (V)
- byte  9     assist temp sign (1 = negative)
- byte  10    assist temperature magnitude (°C)
- byte  11    assist SoC status
- byte  12    assist (supercapacitor) SoC %
- bytes 13–14 assist voltage, uint16 BE / 100 (V)
- byte  15    assist status bits (nibbles → binary strings)
- byte  17, bytes 18–19, byte 20 — parsed by w() but discarded
  (candidates: crank count / currents — unlabelled, kept raw in bs400.py)
- byte  21    code bits
- byte  22    parsed, discarded
- byte  24    if 0x01 and battery connected, SoC status is overridden to 3

## Driver
`bs400.py` (+ dependency-free `aes128.py`, FIPS-197-vector verified)
implements ONLY the CMD_REAL poll: scan-then-connect, subscribe FFF4,
write the encrypted D15507 frame to FFF3, collect notifications,
decrypt blockwise per the app (a whole-CBC decrypt variant is
retained in the file as an unused diagnostic), parse with the
table above. Offline self-test passes (synthetic frame
12.76 V / 78 % battery, 14.51 V / 94 % assist round-trips exactly).
Force Start is deliberately not implemented.

## LIVE VERIFIED — Nov 29, 2026, 11:10 AM ET (operator's go)
One CMD_REAL poll from the Host (staged via the scentctl LaunchAgent lane,
same as the scan test; staging fully removed and wrapper restored
byte-identical afterwards, MD5 a3f47c68…). The device answered with a
16-byte `D15507FF…` header block, then streamed the same 48-byte
real-time frame ~5 times over 5 s (≈1 Hz). Raw capture: live-poll-1.txt.

Decoded readings (identical across all repeats):
- **Battery: 12.87 V, SoC 99 %, status 0**
- **Assist (supercapacitor): 14.79 V, SoC 98 %, temp 15 °C, status byte 0x04**
- time_raw 0; unparsed tail bytes 25–31 carry 0x055E (13.74) and
  0x05DC (15.00) at bytes 25 and 30 — candidates for crank/min-max voltages,
  not decoded by w(); left raw.

Driver updated the same day: bs400.py now splits the decrypted stream
on D15507 headers and parses every data frame. Regression tests live
in test_drivers.py (the captured live frame asserts 12.87/99,
14.79/98, 15 °C; AES FIPS-197 vector; BM6 synthetic round-trip —
all passing, Nov 29, 2026).

## Family note (Nov 29, 2026)
The operator has a few other devices in this family (the app covers JS200 /
JS300 / JS400 / JS600 / JS301 / "Super Starter" on the same protocol)
and would like eventual monitoring/sync from any of them whenever one
is near the Host, Mac 3, or Mac 2. Not built yet — noted as the follow-on
direction; continue with the single Vehicle 1 BS400 for now.
