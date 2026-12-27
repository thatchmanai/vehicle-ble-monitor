# BS400 stored history — pulled and decoded Dec 6, 2026

Pull route: NanoC6 ESPHome proxy from the Host (`bs400_history_nano.py`,
homeassistant-venv; the Host-direct probe `bs400_history_probe.py` failed
on discovery that day — the Host radio wasn't hearing the BS400 while the
Nano heard it at −70 dBm). Read-only command sequence from j1/n.java:
VERSION (D1550101), COUNT (D15504), CRANK (D15503), history sync
(D15505), crank history (D1550A). No time sync, no config writes.

## Replies (blockwise AES decrypt, same as real-time path)
- VERSION: `d15501 08 01 00 0a 01 6b 07 28 7b …` (firmware bytes, unparsed)
- COUNT: `d15504 0000 001f …` — 0x001F = **31** (matches the crank-history
  record count streamed by D1550A)
- CRANK (latest): `d15503 ff …` — 0xFF = no pending/latest crank record
- HISTORY: header block `d15505 00 <count:3B> 01 …` (count echoes the
  request; 3600 requested, 3520 records delivered), then records, then a
  terminator block `d15505 fffefe …`

## History record format (empirically decoded, validated)
- Stream of 4-byte records, **newest first**.
- Bytes 0–1 (uint16 BE) >> 4 = **battery volts × 100**. (Equivalently the
  uint16 is V×1600 plus a low nibble that belongs to the packed tail
  field.) Resolution 0.01 V after the shift.
- Bits 8–19 (12-bit field spanning bytes 1–2): **battery SoC × 16**
  (SoC in 1/16-percent units). Decoded Dec 6, 2026: matches the poll
  SoC at every anchor (1312 = 82.0% on Dec 2; 1280 = 80.0% through the
  Dec 6 dip; 1248 = 78.0% after it — the 15:18 poll read 78%). It
  climbs ~1% per slot while the alternator charges and ratchets DOWN
  ~1% per slot for a few slots after each sag event — i.e., it is the
  device's voltage-derived estimate re-anchoring, not measured charge.
  The history carries NO assist/supercap channel, so it cannot confirm
  or rule out the supercap-recharge theory for the dips.
- Low byte (bits 0–7): only its top nibble varies (0–15); undecoded
  (status/sub-field).
- One record per **2-minute slot**; slot 0 (newest) maps to the sync
  anchor (V()'s even-2-minute rule: floor to the minute, step back one
  minute if even), each older record −120 s.
- Validation: reconstructed values at 11 known poll times (Dec 2–6)
  matched the poll readings within 0.01–0.07 V (10 of 11 within 0.04).

## What it showed (Dec 6, 2026)
- The 12.13 V poll alarm (7:11 AM) was a **single-slot sag**: the log
  holds 12.56 V flat all night, dips to 12.21 in the 07:11 slot only,
  back to 12.48 by 07:15 and 12.56 within ~10 min, flat 12.56–12.57 all
  day after. A momentary load event at ~7:10 AM, self-recovered — not
  an overnight drain.
- Similar one-slot dips: Dec 2 05:37 (12.30), Dec 4 21:03 (12.18),
  Dec 5 15:31 (12.26). Rises to ~14.5 V on Dec 2–3 = engine-running
  (alternator) periods.

## Captured, not yet decoded
- Crank history: 28,480 B raw (31 records, D1550A01/D1550A02 pairs;
  `crankhist-plain.bin`). The app parser (j1/n.o) resisted jadx;
  decoding it is the remaining piece if crank timestamps are wanted.
- Raw capture: `bs400hist-nano-out.json`; plaintext: `history-plain.bin`.

## Files
- `bs400_history_nano.py` (working puller), `bs400_history_probe.py`
  (direct-lane variant), this note. Gist update: pending (needs the
  full review stack before publishing).
