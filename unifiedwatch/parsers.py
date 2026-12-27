"""Shared Leagend frame parsing for the unified vehicle watch.

Pure functions only (no BLE, no network) so offline tests can import
this module anywhere. Keys differ per device family only in the last
byte: BS400 0x40, BM6/BM200 0x39 (see vehicles.json key_last_byte).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from aes128 import cbc_decrypt, cbc_encrypt

CMD_REAL = bytes.fromhex("D15507")
_BASE_KEY = [108, 101, 97, 103, 101, 110, 100, 0xFF, 0xFE,
             48, 49, 48, 48, 48, 48]


def key_for(last_byte: int) -> bytes:
    return bytes(_BASE_KEY + [last_byte])


def encrypt_command(key: bytes, plain: bytes = CMD_REAL) -> bytes:
    if len(plain) < 16:
        plain = plain + b"\x00" * (16 - len(plain))
    return cbc_encrypt(key, plain)


def decrypt_blocks(key: bytes, data: bytes) -> bytes:
    out = b""
    for i in range(0, len(data) - len(data) % 16, 16):
        out += cbc_decrypt(key, data[i:i + 16])
    return out


def _u16(b, off):
    return int.from_bytes(b[off:off + 2], "big")


def parse_bs400_frame(frame: bytes) -> dict:
    if len(frame) < 25:
        frame = frame + b"\x00" * (25 - len(frame))
    d = {
        "battery_soc_status": frame[5],
        "battery_soc_pct": frame[6],
        "battery_volts": _u16(frame, 7) / 100.0,
        "assist_temp_c": -frame[10] if frame[9] == 1 else frame[10],
        "assist_soc_status": frame[11],
        "assist_soc_pct": frame[12],
        "assist_volts": _u16(frame, 13) / 100.0,
        "assist_status_bits": format(frame[15], "08b"),
        "code_bits": format(frame[21], "08b"),
    }
    if d["battery_soc_status"] != 0xFF and frame[24] == 1:
        # Mirrors bs400.py parse_real: byte 24 == 0x01 flags the
        # SoC status (the unified parser used to omit this).
        d["battery_soc_status_flagged3"] = True
    return d


def decode_bs400_stream(key: bytes, raw: bytes):
    """Decrypt a BS400 notify stream; return latest plausible frame."""
    if not raw:
        return None
    plain = decrypt_blocks(key, raw)
    frames = []
    offs = [i for i in range(len(plain) - 2) if plain[i:i + 3] == CMD_REAL]
    for j, o in enumerate(offs):
        end = offs[j + 1] if j + 1 < len(offs) else len(plain)
        seg = plain[o:end]
        if len(seg) < 25:
            continue
        d = parse_bs400_frame(seg)
        if 5.0 <= d["battery_volts"] <= 20.0 and d["battery_soc_pct"] <= 100:
            frames.append(d)
    return frames[-1] if frames else None


def parse_bm6_block(block: bytes):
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


def decode_bm6_stream(key: bytes, raw: bytes):
    """Try every block alignment (proxy chunking need not align);
    return latest plausible frame from the best alignment. Startup
    frames can be bogus: when >5 frames arrive the first 5 are
    dropped; with 5 or fewer, frames are used ONLY after the
    plausibility filter below (5-20 V, SoC <= 100), which is applied
    to every frame either way — so a reading is never drawn from
    unfiltered startup-window frames (same rule as bm200.py)."""
    best = []
    for off in range(16):
        frames = []
        body = raw[off:]
        for i in range(0, len(body) - len(body) % 16, 16):
            d = parse_bm6_block(cbc_decrypt(key, body[i:i + 16]))
            if d is not None:
                frames.append(d)
        if len(frames) > len(best):
            best = frames
    good = best[5:] if len(best) > 5 else best
    good = [f for f in good if 5.0 <= f["volts"] <= 20.0 and f["soc_pct"] <= 100]
    return good[-1] if good else None


def normalize(device_type: str, latest: dict) -> dict:
    """Map a parsed frame to readings.jsonl success fields."""
    if device_type == "bs400":
        tc = latest.get("assist_temp_c")
        return {
            "battery_v": latest.get("battery_volts"),
            "battery_soc": latest.get("battery_soc_pct"),
            "battery_soc_status": latest.get("battery_soc_status"),
            "assist_v": latest.get("assist_volts"),
            "assist_soc": latest.get("assist_soc_pct"),
            "assist_temp_f": round(tc * 9 / 5 + 32)
            if isinstance(tc, (int, float)) else None,
            "assist_status_bits": latest.get("assist_status_bits"),
            "code_bits": latest.get("code_bits"),
        }
    tc = latest.get("temp_c")
    return {
        "battery_v": latest.get("volts"),
        "battery_soc": latest.get("soc_pct"),
        "battery_status": latest.get("status"),
        "charging": latest.get("charging"),
        "battery_temp_f": round(tc * 9 / 5 + 32)
        if isinstance(tc, (int, float)) else None,
        "rise_count": latest.get("rise_count"),
        "drop_count": latest.get("drop_count"),
    }
