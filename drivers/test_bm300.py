#!/usr/bin/env python3
"""Offline tests for bm300 (ANCEL BM300 Pro / Leagend BM7). No hardware.

Run: python3 test_bm300.py
Vectors: the BM7 D15507 ciphertext is cross-verified three ways —
OpenSSL aes-128-cbc (zero IV, -nopad), slydiman/bm7-battery-monitor's
ESPHome config (hardcoded encrypted command), and the BS400 protocol
doc (the BM7 key is byte-identical to the BS400 app key). The BM2
fallback ciphertext is OpenSSL-verified the same way.
"""
import bm300
from aes128 import encrypt_block

KEYS = dict(bm300.KEYS)

# Candidate keys are exactly the documented 16 bytes, in order
assert [label for label, _ in bm300.KEYS] == ["bm7", "bm2"]
assert KEYS["bm7"] == bytes([108, 101, 97, 103, 101, 110, 100, 255, 254,
                             48, 49, 48, 48, 48, 48, 64])
assert KEYS["bm2"] == bytes([108, 101, 97, 103, 101, 110, 100, 255, 254,
                             49, 56, 56, 50, 52, 54, 54])

# D15507 command encryption matches the OpenSSL-verified ciphertexts
assert bm300.encrypt_command(bm300.CMD_REAL, KEYS["bm7"]).hex() == \
    "586d7b2377c6924dcd750acb29f5bf8d"
assert bm300.encrypt_command(bm300.CMD_REAL, KEYS["bm2"]).hex() == \
    "cef46d15964bdb9777d4995124be60b0"

def frame(temp_sign=0, temp=9, status=0, soc=92, volts=1271, rise=3, drop=1):
    f = bytearray(16)
    f[0:3] = bm300.CMD_REAL
    f[3] = temp_sign
    f[4] = temp
    f[5] = status
    f[6] = soc
    f[7:9] = volts.to_bytes(2, "big")
    f[9:11] = rise.to_bytes(2, "big")
    f[11:13] = drop.to_bytes(2, "big")
    return bytes(f)

# BM7: synthetic frame round-trips through encrypt -> decode_stream
frames = bm300.decode_stream(encrypt_block(KEYS["bm7"], frame()) * 7,
                             KEYS["bm7"])
assert len(frames) == 7
d = frames[-1]
assert d["volts"] == 12.71 and d["soc_pct"] == 92
assert d["temp_c"] == 9 and d["temp_f"] == 48.2
assert d["status"] == 0 and d["charging"] is False
assert d["rise_count"] == 3 and d["drop_count"] == 1

# BM7: negative temperature and charging status
d = bm300.parse_bm7(frame(temp_sign=1, temp=5, status=2))
assert d["temp_c"] == -5 and d["temp_f"] == 23.0 and d["charging"] is True

# BM2 fallback: a frame encrypted under BM2 decodes under BM2 only
raw_bm2 = encrypt_block(KEYS["bm2"], frame())
assert len(bm300.decode_stream(raw_bm2, KEYS["bm2"])) == 1
assert bm300.decode_stream(raw_bm2, KEYS["bm7"]) == []
assert bm300.decode_stream(encrypt_block(KEYS["bm7"], frame()),
                           KEYS["bm2"]) == []

# Non-frames are rejected
assert bm300.parse_bm7(b"\x00" * 16) is None
assert bm300.parse_bm7(frame()[:15]) is None

# Gate: FFF3 + FFF4 + CCCD required, checked before any write
class D:
    def __init__(self, uuid): self.uuid = uuid
class C:
    def __init__(self, uuid, descs=()):
        self.uuid = uuid
        self.descriptors = [D(u) for u in descs]
class S:
    def __init__(self, chars, uuid=None):
        self.characteristics = chars
        self.uuid = uuid

good = [S([C(bm300.CHAR_WRITE), C(bm300.CHAR_NOTIFY, [bm300.CCCD])], uuid=bm300.SERVICE)]
no_cccd = [S([C(bm300.CHAR_WRITE), C(bm300.CHAR_NOTIFY)], uuid=bm300.SERVICE)]
no_write = [S([C(bm300.CHAR_NOTIFY, [bm300.CCCD])], uuid=bm300.SERVICE)]
assert bm300.gate_ok(good) is True
assert bm300.gate_ok(no_cccd) is False
assert bm300.gate_ok(no_write) is False

# Gate is scoped to the FFF0 service: FFF3/FFF4 + CCCD living on an
# unrelated service must not pass (regression test, Dec 26 gate fix)
other_svc = [S([C(bm300.CHAR_WRITE), C(bm300.CHAR_NOTIFY, [bm300.CCCD])],
               uuid="00001234-0000-1000-8000-00805f9b34fb")]
assert bm300.gate_ok(other_svc) is False
fff0_svc = [S([C(bm300.CHAR_WRITE), C(bm300.CHAR_NOTIFY, [bm300.CCCD])],
              uuid=bm300.SERVICE)]
assert bm300.gate_ok(fff0_svc) is True

# Split across two FFF0 services must not pool into a pass
split = [S([C(bm300.CHAR_WRITE)], uuid=bm300.SERVICE),
         S([C(bm300.CHAR_NOTIFY, [bm300.CCCD])], uuid=bm300.SERVICE)]
assert bm300.gate_ok(split) is False

print("all bm300 tests OK")
