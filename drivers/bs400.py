#!/usr/bin/env python3
"""bs400 — direct BLE monitor for the ANCEL Super Starter BS400.

Protocol reverse-engineered Nov 29, 2026 from the official Android app
"Ancel Super Starter" v1.4.5 (package com.dc.bs200), jadx decompile:
  - b2/a.java    AESUtil: AES-128/CBC/NoPadding, IV = 0, key below.
  - j1/a.java    send path N(): plaintext zero-padded to 16, AES-encrypted,
                 written to FFF3; replies arrive as notifications on FFF4.
  - j1/n.java    reply path: z() decrypts each 16-byte block independently
                 (zero IV per block); w() parses the D15507 real-time frame;
                 X() sends CMD_REAL; K() dispatches replies.
  - Constants:   CMD_REAL=D15507, CMD_VERSION=D1550101,
                 CMD_COUNT=D15504, CMD_CRANK=D15503.

Commands are hex-string frames starting D1 55 <cmd>. This driver only
implements the real-time poll (CMD_REAL). "Read-only" describes the
command set, not a promise of zero BLE writes: the poll writes the
01 00 notification-configuration value to the FFF4 CCCD (without
which no notifications arrive) and the encrypted poll command itself
— nothing else. Force Start and all other write commands, including
every battery/device-configuration command, are deliberately NOT
implemented.

Usage: bs400.py [--name 'Engine Booster'] [--seconds 25] [--wait 4] poll
(Options come before the 'poll' subcommand — they are registered on
the top-level parser.)
"""
import argparse
import asyncio
import json
import sys

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from aes128 import cbc_decrypt, cbc_encrypt

KEY = bytes([108, 101, 97, 103, 101, 110, 100, 0xFF, 0xFE, 48, 49, 48, 48, 48, 48, 64])
SERVICE = "0000fff0-0000-1000-8000-00805f9b34fb"
CHAR_WRITE = "0000fff3-0000-1000-8000-00805f9b34fb"
CHAR_NOTIFY = "0000fff4-0000-1000-8000-00805f9b34fb"
CCCD_UUID = "00002902-0000-1000-8000-00805f9b34fb"
CMD_REAL = bytes.fromhex("D15507")

def encrypt_command(plain: bytes) -> bytes:
    """App's b(): zero-pad to 16 if shorter, AES-CBC zero-IV NoPadding."""
    if len(plain) < 16:
        plain = plain + b"\x00" * (16 - len(plain))
    return cbc_encrypt(KEY, plain)

def decrypt_reply(data: bytes) -> bytes:
    """App's z(): decrypt each 16-byte block independently (zero IV)."""
    out = b""
    for i in range(0, len(data) - len(data) % 16, 16):
        out += cbc_decrypt(KEY, data[i:i + 16])
    return out

def decrypt_reply_cbc(data: bytes) -> bytes:
    """Fallback: whole-message CBC (in case a firmware chains blocks)."""
    n = len(data) - len(data) % 16
    return cbc_decrypt(KEY, data[:n]) if n else b""

def _u16(b, off):
    return int.from_bytes(b[off:off + 2], "big")

def parse_real(frame: bytes) -> dict:
    """Parse a decrypted D15507 real-time frame, mirroring j1/n.java w().

    w() works on the hex string; offsets below are byte equivalents.
    Fields w() parses but discards are named unknown_*.
    """
    if len(frame) < 25:
        frame = frame + b"\x00" * (25 - len(frame))
    d = {
        "header": frame[0:3].hex(),
        "time_raw": _u16(frame, 3),
        "battery_soc_status": frame[5],
        "battery_soc_pct": frame[6],
        "battery_volts": _u16(frame, 7) / 100.0,
        "assist_temp_c": -frame[10] if frame[9] == 1 else frame[10],
        "assist_soc_status": frame[11],
        "assist_soc_pct": frame[12],
        "assist_volts": _u16(frame, 13) / 100.0,
        "assist_status_bits": format(frame[15], "08b"),
        "unknown_17": frame[17],
        "unknown_18": _u16(frame, 18),
        "unknown_20": frame[20],
        "code_bits": format(frame[21], "08b"),
        "unknown_22": frame[22],
        "flag_24": frame[24],
    }
    if d["battery_soc_status"] != 0xFF and frame[24] == 1:
        # w(): substring(48,50)=="01" -> socStatus overridden to 3.
        # (isBatteryConnect()/status mapping lives in RealBean; raw kept.)
        d["battery_soc_status_flagged3"] = True
    return d

def find_leagend_chars(client):
    """GATT gate: locate service FFF0 specifically and return its
    (write, notify) characteristics, requiring FFF3 and FFF4 to
    belong to THAT service and FFF4 to expose its CCCD (2902)
    descriptor. Returns None if any element is missing — callers
    must abort without writing anything."""
    for svc in client.services:
        if str(svc.uuid).lower() != SERVICE.lower():
            continue
        chars = {str(c.uuid).lower(): c for c in svc.characteristics}
        write_char = chars.get(CHAR_WRITE.lower())
        notify_char = chars.get(CHAR_NOTIFY.lower())
        if write_char is None or notify_char is None:
            return None
        if not any(str(d.uuid).lower() == CCCD_UUID.lower()
                   for d in notify_char.descriptors):
            return None
        return write_char, notify_char
    return None

async def poll(name: str, seconds: float, wait: float) -> dict:
    from bleak import BleakClient, BleakScanner
    dev = await BleakScanner.find_device_by_name(name, timeout=seconds)
    if dev is None:
        return {"ok": False, "error": "not_found_in_scan", "name": name}
    raw = bytearray()
    async with BleakClient(dev, timeout=20.0) as client:
        # Safety gate: FFF3/FFF4 must belong to the FFF0 service and
        # FFF4 must expose its CCCD before anything is written (a
        # same-named neighbour must not receive the frame).
        gate = find_leagend_chars(client)
        if gate is None:
            return {"ok": False, "error": "not_a_leagend_device",
                    "name": dev.name, "address": dev.address}
        write_char, notify_char = gate
        def cb(_ch, data: bytearray):
            raw.extend(data)
        await client.start_notify(notify_char, cb)
        await asyncio.sleep(0.3)
        await client.write_gatt_char(write_char, encrypt_command(CMD_REAL), response=True)
        await asyncio.sleep(wait)
        try:
            await client.stop_notify(notify_char)
        except Exception:  # noqa: BLE001, S110 - frames already collected
            pass
    result = {"ok": False, "name": dev.name, "address": dev.address,
              "raw_notify_hex": bytes(raw).hex(), "raw_len": len(raw)}
    frames = []
    if raw:
        # The device streams the 48-byte real-time frame repeatedly (~1 Hz)
        # after one poll, preceded by a 16-byte D15507FF… header block.
        # Verified live Nov 29, 2026. Parse every D15507-headed segment in
        # the blockwise decryption and keep the plausible data frames.
        plain = decrypt_reply(bytes(raw))
        result["plain_hex"] = plain.hex()
        offs = [i for i in range(len(plain) - 2) if plain[i:i + 3] == CMD_REAL]
        for j, o in enumerate(offs):
            end = offs[j + 1] if j + 1 < len(offs) else len(plain)
            seg = plain[o:end]
            if len(seg) < 25:
                continue
            d = parse_real(seg)
            if 5.0 <= d["battery_volts"] <= 20.0 and d["battery_soc_pct"] <= 100:
                frames.append(d)
    result["frames"] = frames
    if not frames:
        # Connected and polled, but no plausible frame came back:
        # that is a failed poll (no_frames), not a reading.
        result["error"] = "no_frames"
        return result
    result["ok"] = True
    result["latest"] = frames[-1]
    return result

def main() -> int:
    p = argparse.ArgumentParser(prog="bs400")
    p.add_argument("--name", default="Engine Booster")
    p.add_argument("--seconds", type=float, default=25.0)
    p.add_argument("--wait", type=float, default=4.0)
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
