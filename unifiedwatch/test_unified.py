#!/usr/bin/env python3
"""Offline tests for the unified vehicle watch package. No hardware.

Run: python3 test_unified.py   (from this directory)
Vectors: BS400 frame is the real Nov 29, 2026 capture from
test_drivers.py; BM6 frame is the synthetic vector from the same file.
"""
import json
from pathlib import Path

import parsers
from aes128 import encrypt_block

HERE = Path(__file__).resolve().parent

# --- Registry validation -------------------------------------------------
reg = json.loads((HERE / "vehicles.json").read_text())
slugs = [v["slug"] for v in reg["vehicles"]]
assert len(slugs) == len(set(slugs)) == 3
for v in reg["vehicles"]:
    assert v["vehicle"] and v["device"] and v["ble_mac"]
    assert v["device_type"] in ("bs400", "bm6")
    assert v["lanes"], v["slug"]
    for lane in v["lanes"]:
        assert lane in ("direct", "nano", "nano141")
    if v["device_type"] == "bm6":
        # BM200 direct was proven Dec 2, 2026 (advertises as "BM6";
        # poll_direct verifies the System ID against ble_mac).
        assert v["key_last_byte"] == 57
assert reg["proxy"]["host"] == "192.168.0.184"
assert reg["proxy"]["port"] == 6053
# Pavilion Nano profile (added Dec 17, 2026): encrypted API, key in a
# file on the Host only — the registry names the file, never the key.
assert reg["proxies"]["nano"]["host"] == "192.168.0.184"
assert reg["proxies"]["nano141"]["host"] == "192.168.0.141"
assert reg["proxies"]["nano141"]["psk_file"] == ".pavilion_psk"
v1 = next(v for v in reg["vehicles"] if v["slug"] == "vehicle-1")
assert "nano141" in v1["lanes"]
# Vehicle 2 too (Dec 17, 2026: set up, don't test — the .141
# board can only hear it if the Vehicle 2 parks at Vehicle 1's spot).
v2 = next(v for v in reg["vehicles"] if v["slug"] == "vehicle-2")
assert "nano141" in v2["lanes"]
# And Vehicle 3 (Dec 17, 2026, a follow-up ask).
v3 = next(v for v in reg["vehicles"] if v["slug"] == "vehicle-3")
assert "nano141" in v3["lanes"]

# --- BS400: captured live frame parses to the live-reported readings -----
seg = bytes.fromhex(
    "d15507000000630507000f006205c7040001000a0a00000100055e00000005dc"
    "00000000000000000000000000000000"
)
d = parsers.parse_bs400_frame(seg)
assert d["battery_volts"] == 12.87 and d["battery_soc_pct"] == 99
assert d["assist_volts"] == 14.79 and d["assist_soc_pct"] == 98
assert d["assist_temp_c"] == 15
n = parsers.normalize("bs400", d)
assert n["battery_v"] == 12.87 and n["battery_soc"] == 99
assert n["assist_temp_f"] == 59  # 15 C in F

# BS400 command encryption matches the OpenSSL-verified ciphertext.
key40 = parsers.key_for(0x40)
assert parsers.encrypt_command(key40).hex() == \
    "586d7b2377c6924dcd750acb29f5bf8d"

# --- BM6: synthetic frame round-trips through encrypt -> decode ----------
f = bytearray(16)
f[0:3] = bytes.fromhex("D15507")
f[3] = 0
f[4] = 9  # +9 C
f[5] = 0  # not charging
f[6] = 92
f[7:9] = (1271).to_bytes(2, "big")  # 12.71 V
f[9:11] = (3).to_bytes(2, "big")
f[11:13] = (1).to_bytes(2, "big")
key39 = parsers.key_for(0x39)
raw = encrypt_block(key39, bytes(f)) * 7
latest = parsers.decode_bm6_stream(key39, raw)
assert latest["volts"] == 12.71 and latest["soc_pct"] == 92
assert latest["temp_c"] == 9 and latest["charging"] is False
n = parsers.normalize("bm6", latest)
assert n["battery_v"] == 12.71 and n["battery_soc"] == 92
assert n["battery_temp_f"] == 48  # 9 C in F
assert "assist_v" not in n  # BM200 rows leave Assist blank

# BM6 charging status byte 2 -> charging True
f[5] = 2
latest = parsers.decode_bm6_stream(
    key39, encrypt_block(key39, bytes(f)) * 3)
assert latest["charging"] is True and latest["status"] == 2

# Negative temperature
f[3] = 1
f[4] = 5
f[5] = 0
latest = parsers.decode_bm6_stream(
    key39, encrypt_block(key39, bytes(f)) * 3)
assert latest["temp_c"] == -5

print("all unified-watch tests OK")
