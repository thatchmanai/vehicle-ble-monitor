#!/usr/bin/env python3
"""bm200 — direct BLE monitor for the ANCEL BM200 (BM6-family) battery monitor.

The ANCEL BM200 is a rebadged Leagend BM6 (same hardware as intAct
Battery Guard, Sealey BT2020, Quicklynks BM6). Protocol is public
(Waldmensch1/BatteryGuard, tarball.ca, artosalminen/esp32-battery-guard)
and is a close sibling of the BS400 protocol in bs400.py:

  - Service FFF0, write FFF3, notify FFF4.
  - AES-128/CBC/NoPadding, zero IV, static key:
    "leagend" FF FE "0100009"  (differs from the BS400 app key only in
    the last byte: 0x39 here, 0x40 there).
  - Data frames are single 16-byte blocks, header D1 55 07:
      byte 3 temp sign (01 = negative), byte 4 temperature C,
      byte 5 status (02 = charging), byte 6 SoC %,
      bytes 7-8 voltage x100 BE, bytes 9-10 rapid-rise count,
      bytes 11-12 rapid-drop count.
  - Streaming starts after writes to FFF3. tarball.ca got readings
    with the final write alone (D15507); BatteryGuard uses a 6-write
    handshake whose write #2 also sets the battery type (a config
    write). This driver defaults to the minimal D15507-only start;
    --handshake runs the full sequence (lead-acid TT=01 default).
  - The first ~5 frames after start can be bogus. When more than 5
    data frames arrive, the driver drops the first 5 like
    BatteryGuard does. With 5 or fewer it cannot drop any and still
    have data, so those frames are used ONLY after the plausibility
    filter (5-20 V, SoC <= 100) that is applied to every frame —
    and a poll yielding no plausible frame reports no_frames rather
    than a reading. A reading is therefore never drawn from
    unfiltered startup-window frames.

Usage: bm200.py --name <advertised-name> [--seconds 25]
              [--wait 6] [--handshake] [--battery-type 1] poll
(--name is required: a BM6/BM200 advertises as "BM6" — the name
every unit of the family uses, not its serial number. The serial
number, shown in the vendor app and printed on the shell, is the
device's BLE MAC and is used for identity checks. There is no
default —
an earlier draft defaulted to a serial that a GATT check proved was a
different, GE-branded device.)
"""
import argparse
import asyncio
import json
import sys

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from aes128 import cbc_decrypt, cbc_encrypt

KEY = bytes([108, 101, 97, 103, 101, 110, 100, 0xFF, 0xFE, 48, 49, 48, 48, 48, 48, 0x39])
SERVICE = "0000fff0-0000-1000-8000-00805f9b34fb"
CHAR_WRITE = "0000fff3-0000-1000-8000-00805f9b34fb"
CHAR_NOTIFY = "0000fff4-0000-1000-8000-00805f9b34fb"
CCCD_UUID = "00002902-0000-1000-8000-00805f9b34fb"
CMD_REAL = bytes.fromhex("D15507")

def encrypt_command(plain: bytes) -> bytes:
    if len(plain) < 16:
        plain = plain + b"\x00" * (16 - len(plain))
    return cbc_encrypt(KEY, plain)

def handshake_frames(battery_type: int) -> list:
    def frame(cmd: int, extra: dict | None = None) -> bytes:
        b = bytearray(16)
        b[0], b[1], b[2] = 0xD1, 0x55, cmd
        for k, v in (extra or {}).items():
            b[k] = v
        return bytes(b)
    return [
        frame(0x01),                          # session init
        frame(0x08, {3: battery_type}),      # battery type (config write)
        frame(0x05, {8: 0x1E}),               # config
        frame(0x05, {7: 0xCA, 8: 0x94}),      # config
        frame(0x03),                          # pre-finalize
        frame(0x07),                          # start data stream
    ]

def parse_bm6(block: bytes) -> dict | None:
    """Parse one decrypted 16-byte BM6 data frame; None if not a frame."""
    if len(block) != 16 or block[0:3] != CMD_REAL:
        return None
    return {
        "temp_c": -block[4] if block[3] == 1 else block[4],
        "status": block[5],
        "charging": block[5] == 2,
        "soc_pct": block[6],
        "volts": int.from_bytes(block[7:9], "big") / 100.0,
        "rise_count": int.from_bytes(block[9:11], "big"),
        "drop_count": int.from_bytes(block[11:13], "big"),
    }

def decode_stream(raw: bytes) -> list:
    """Decrypt a notify stream blockwise (16-byte blocks, zero IV each)
    and parse every BM6 data frame."""
    out = []
    for i in range(0, len(raw) - len(raw) % 16, 16):
        d = parse_bm6(cbc_decrypt(KEY, raw[i:i + 16]))
        if d is not None:
            out.append(d)
    return out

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

async def poll(name: str, seconds: float, wait: float,
               handshake: bool, battery_type: int) -> dict:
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
            return {"ok": False, "error": "not_a_bm6_device",
                    "name": dev.name, "address": dev.address}
        write_char, notify_char = gate
        def cb(_ch, data: bytearray):
            raw.extend(data)
        await client.start_notify(notify_char, cb)
        await asyncio.sleep(0.3)
        if handshake:
            for f in handshake_frames(battery_type):
                await client.write_gatt_char(write_char, encrypt_command(f), response=True)
                await asyncio.sleep(0.15)
        else:
            await client.write_gatt_char(write_char, encrypt_command(CMD_REAL), response=True)
        await asyncio.sleep(wait)
        try:
            await client.stop_notify(notify_char)
        except Exception:  # noqa: BLE001, S110 - frames already collected
            pass
    frames = decode_stream(bytes(raw))
    result = {"ok": False, "name": dev.name, "address": dev.address,
              "raw_notify_hex": bytes(raw).hex(), "raw_len": len(raw),
              "frames_total": len(frames)}
    # Startup-window rule (see module docstring): drop the first 5
    # frames when more than 5 arrive; with 5 or fewer, frames are
    # used ONLY after the plausibility filter below, which is
    # applied to every frame either way — a reading is never
    # reported from unfiltered startup frames.
    good = frames[5:] if len(frames) > 5 else frames
    good = [f for f in good if 5.0 <= f["volts"] <= 20.0 and f["soc_pct"] <= 100]
    result["frames"] = good
    if not good:
        # No plausible frame arrived: a failed poll, not a reading.
        result["error"] = "no_frames"
        return result
    result["ok"] = True
    result["latest"] = good[-1]
    return result

def main() -> int:
    p = argparse.ArgumentParser(prog="bm200")
    p.add_argument("--name", required=True,
                   help="advertised name of YOUR BM6-family device (a BM200 advertises as 'BM6')")
    p.add_argument("--seconds", type=float, default=25.0)
    p.add_argument("--wait", type=float, default=6.0)
    p.add_argument("--handshake", action="store_true")
    p.add_argument("--battery-type", type=int, default=1, choices=(1, 2, 5),
                   help="handshake only: 1 lead acid, 2 AGM, 5 lithium")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("poll")
    a = p.parse_args()
    if a.command == "poll":
        try:
            out = asyncio.run(poll(a.name, a.seconds, a.wait, a.handshake, a.battery_type))
        except Exception as e:
            out = {"ok": False, "error": "session_failed", "detail": str(e)}
        print(json.dumps(out, indent=1))
        return 0 if out.get("ok") else 3
    return 2

if __name__ == "__main__":
    raise SystemExit(main())
