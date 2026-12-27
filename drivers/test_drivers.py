#!/usr/bin/env python3
"""Offline tests for aes128 / bs400 / bm200. No hardware needed.

Run: python3 test_drivers.py
Fixtures: the BS400 frame below is a real capture (live poll from an
Host Mac mini, Nov 29, 2026); the BM6 frame is synthetic.
"""
import aes128
import bm200
import bs400
from aes128 import encrypt_block

# AES-128 FIPS-197 vector
k = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
p = bytes.fromhex("00112233445566778899aabbccddeeff")
assert aes128.encrypt_block(k, p).hex() == "69c4e0d86a7b0430d8cdb78070b4c55a"
assert aes128.decrypt_block(k, aes128.encrypt_block(k, p)) == p

# BS400: command encryption matches the OpenSSL-verified ciphertext
assert bs400.encrypt_command(bs400.CMD_REAL).hex() == "586d7b2377c6924dcd750acb29f5bf8d"

# BS400: the captured live frame parses to the readings reported live
seg = bytes.fromhex(
    "d15507000000630507000f006205c7040001000a0a00000100055e00000005dc"
    "00000000000000000000000000000000"
)
d = bs400.parse_real(seg)
assert d["battery_volts"] == 12.87 and d["battery_soc_pct"] == 99
assert d["assist_volts"] == 14.79 and d["assist_soc_pct"] == 98
assert d["assist_temp_c"] == 15

# BM6: synthetic frame round-trips through encrypt -> decode_stream
f = bytearray(16)
f[0:3] = bytes.fromhex("D15507")
f[3] = 0
f[4] = 9  # +9 C
f[5] = 0  # status: not charging
f[6] = 92  # SoC %
f[7:9] = (1271).to_bytes(2, "big")  # 12.71 V
f[9:11] = (3).to_bytes(2, "big")  # rise count
f[11:13] = (1).to_bytes(2, "big")  # drop count
frames = bm200.decode_stream(encrypt_block(bm200.KEY, bytes(f)) * 7)
assert len(frames) == 7
d = frames[-1]
assert d["volts"] == 12.71 and d["soc_pct"] == 92 and d["temp_c"] == 9
assert d["rise_count"] == 3 and d["drop_count"] == 1

# BM6: handshake shape (6 frames; #2 carries the battery type)
hs = bm200.handshake_frames(1)
assert len(hs) == 6
assert hs[0][2] == 0x01 and hs[1][2] == 0x08 and hs[1][3] == 1 and hs[5][2] == 0x07

print("all driver tests OK")
