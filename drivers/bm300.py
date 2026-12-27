#!/usr/bin/env python3
"""bm300 — direct BLE monitor for the ANCEL BM300 Pro (Leagend BM7 family).

The BM300 Pro is a rebadged Leagend BM7 (Twelve Volt supported-sensors
page: BM7 "also sold as BM300 Pro"). Protocol is public, primarily from
slydiman/bm7-battery-monitor (working Python + ESPHome code, Sep 2025),
cross-checked against marcomc/BMGateway's live-verified protocol
handoff and the BM6 pattern in bm200.py:

  - Service FFF0, write FFF3, notify FFF4 (CCCD 2902 on FFF4).
  - AES-128/CBC/NoPadding, zero IV. Reply frames are single 16-byte
    blocks decrypted per block (zero IV each), header D1 55 07:
      byte 3 temp sign (01 = negative), byte 4 temperature C,
      byte 5 status (0 normal, 1 low, 2 charging), byte 6 SoC %,
      bytes 7-8 voltage x100 BE, bytes 9-10 rapid-rise count,
      bytes 11-12 rapid-drop count.
    (Same layout as BM6; slydiman's parser and BMGateway's byte table
    agree on every offset.)
  - Candidate keys, tried in this order, labelled in the output:
      1. "bm7" — "leagend" FF FE "010000" 0x40. The documented BM7 /
         BM300 Pro key (slydiman repo, BMGateway handoff, stevelea/
         xpcardata). Note it is byte-identical to the BS400 app key in
         bs400.py — the Dec 2 FINDINGS note that the BM300 key "differs
         from BS400" was wrong; it differs from BM6 only in the last
         byte (0x40 here, 0x39 there). slydiman's ESPHome config even
         hardcodes this key's encrypted D15507 ciphertext, and it
         matches the OpenSSL-verified BS400 vector exactly.
      2. "bm2" — "leagend" FF FE "1882466". Fallback only: the
         esp32-battery-guard docs lump "BM2 / Ancel BM300" under a
         different key, and BM2's key is that documented one (haxrob,
         KrystianD/bm2-battery-monitor). Tried second in case this
         unit's firmware is BM2-classed.
  - D15507-only minimal poll, like bm200.py's default: NO handshake,
    NO config writes, nothing else is ever written. Before any write,
    the FFF3-present + FFF4-present + FFF4-CCCD gate must pass.
  - Temperature is reported in C (as decoded) and F (temp_f; the
    standing rule is to store temperatures in Fahrenheit).
  - The first frames after start can be bogus; when more than 5 data
    frames arrive under the winning key, the first 5 are dropped,
    same as bm200.py.

Usage: bm300.py --name <advertised-name> [--seconds 60] [--wait 6] poll
(--name is required: there is no default — never bake a serial or a
neighbour's device name into a driver. The BM300 Pro advertises as
"BM300 Pro"; pass exactly the name your device advertises.)
Live status: built Dec 2, 2026, offline-tested only — NOT yet
live-tested (the mower was out of Host range when this was written).
"""
import argparse
import asyncio
import json
import sys

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from aes128 import cbc_decrypt, cbc_encrypt


def _key(tail: bytes) -> bytes:
    return b"leagend\xff\xfe" + tail

# Ordered (label, key) candidates — see module docstring for sources.
KEYS = [
    ("bm7", _key(b"010000\x40")),
    ("bm2", _key(b"1882466")),
]
SERVICE = "0000fff0-0000-1000-8000-00805f9b34fb"
CHAR_WRITE = "0000fff3-0000-1000-8000-00805f9b34fb"
CHAR_NOTIFY = "0000fff4-0000-1000-8000-00805f9b34fb"
CCCD = "00002902-0000-1000-8000-00805f9b34fb"
CMD_REAL = bytes.fromhex("D15507")

def encrypt_command(plain: bytes, key: bytes) -> bytes:
    if len(plain) < 16:
        plain = plain + b"\x00" * (16 - len(plain))
    return cbc_encrypt(key, plain)

def parse_bm7(block: bytes) -> dict | None:
    """Parse one decrypted 16-byte BM7 data frame; None if not a frame."""
    if len(block) != 16 or block[0:3] != CMD_REAL:
        return None
    temp_c = -block[4] if block[3] == 1 else block[4]
    return {
        "temp_c": temp_c,
        "temp_f": round(temp_c * 9.0 / 5.0 + 32.0, 1),
        "status": block[5],
        "charging": block[5] == 2,
        "soc_pct": block[6],
        "volts": int.from_bytes(block[7:9], "big") / 100.0,
        "rise_count": int.from_bytes(block[9:11], "big"),
        "drop_count": int.from_bytes(block[11:13], "big"),
    }

def decode_stream(raw: bytes, key: bytes) -> list:
    """Decrypt a notify stream blockwise (16-byte blocks, zero IV each)
    with one candidate key and parse every BM7 data frame."""
    out = []
    for i in range(0, len(raw) - len(raw) % 16, 16):
        d = parse_bm7(cbc_decrypt(key, raw[i:i + 16]))
        if d is not None:
            out.append(d)
    return out

def gate_ok(services) -> bool:
    """True only if ONE FFF0 service holds FFF3 and FFF4 with a CCCD.

    Checked before any write: a same-named neighbour must not receive
    the frame, and notifications cannot be enabled without the CCCD.
    Scoped per service, like bs400.find_leagend_chars: characteristics
    pooled across services never pass, and a service whose UUID is not
    FFF0 (or is not exposed) never passes.
    """
    for s in services:
        if str(getattr(s, "uuid", "")).lower() != SERVICE:
            continue
        has_write = False
        notify_cccd = False
        for c in s.characteristics:
            cu = str(c.uuid).lower()
            if cu == CHAR_WRITE:
                has_write = True
            elif cu == CHAR_NOTIFY:
                # Any FFF4 with a CCCD passes; duplicate FFF4s are
                # judged together, never last-one-wins.
                if any(str(d.uuid).lower() == CCCD
                       for d in c.descriptors):
                    notify_cccd = True
        if has_write and notify_cccd:
            return True
    return False


async def poll(name: str, seconds: float, wait: float) -> dict:
    from bleak import BleakClient, BleakScanner
    dev = await BleakScanner.find_device_by_name(name, timeout=seconds)
    if dev is None:
        return {"ok": False, "error": "not_found_in_scan", "name": name}
    attempts = []
    async with BleakClient(dev, timeout=20.0) as client:
        # Safety gate: FFF3 + FFF4 + FFF4 CCCD, before writing anything.
        if not gate_ok(client.services):
            return {"ok": False, "error": "not_a_bm7_device",
                    "name": dev.name, "address": dev.address}
        raw = bytearray()
        def cb(_ch, data: bytearray):
            raw.extend(data)
        await client.start_notify(CHAR_NOTIFY, cb)
        await asyncio.sleep(0.3)
        for label, key in KEYS:
            raw.clear()
            await client.write_gatt_char(
                CHAR_WRITE, encrypt_command(CMD_REAL, key), response=True)
            await asyncio.sleep(wait)
            frames = decode_stream(bytes(raw), key)
            good = frames[5:] if len(frames) > 5 else frames
            good = [f for f in good
                    if 3.0 <= f["volts"] <= 35.0 and f["soc_pct"] <= 100]
            attempts.append({"key": label, "raw_len": len(raw),
                             "frames_total": len(frames),
                             "frames": len(good)})
            if good:
                try:
                    await client.stop_notify(CHAR_NOTIFY)
                except Exception:  # noqa: BLE001, S110 - frames decoded
                    pass
                return {"ok": True, "name": dev.name, "address": dev.address,
                        "key_used": label, "attempts": attempts,
                        "raw_notify_hex": bytes(raw).hex(),
                        "frames": good, "latest": good[-1]}
        try:
            await client.stop_notify(CHAR_NOTIFY)
        except Exception:  # noqa: BLE001, S110 - teardown
            pass
    return {"ok": False, "error": "no_decodable_frames", "name": dev.name,
            "address": dev.address, "attempts": attempts}

def main() -> int:
    p = argparse.ArgumentParser(prog="bm300")
    p.add_argument("--name", required=True,
                   help="advertised name of YOUR BM300 Pro / BM7 device")
    p.add_argument("--seconds", type=float, default=60.0,
                   help="scan window (advertising is intermittent; "
                        "the Dec 2 first contact needed 60 s)")
    p.add_argument("--wait", type=float, default=6.0,
                   help="seconds to collect notifications per key attempt")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("poll")
    a = p.parse_args()
    if a.command == "poll":
        try:
            out = asyncio.run(poll(a.name, a.seconds, a.wait))
        except Exception as e:
            out = {"ok": False, "error": "session_failed", "detail": str(e)}
        print(json.dumps(out, indent=1))
        return 0 if out.get("ok") else 3
    return 2

if __name__ == "__main__":
    raise SystemExit(main())
