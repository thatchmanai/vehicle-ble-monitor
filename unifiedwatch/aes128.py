"""Minimal pure-Python AES-128 (encrypt + decrypt, single/multi block, CBC).

No dependencies — the Host's bleak venv has no crypto library.
Verified against the FIPS-197 test vector and OpenSSL in tests.
State is column-major per FIPS-197.
"""
SBOX = []
INV_SBOX = []
def _init():
    sbox = [0] * 256
    # compute the S-box with GF arithmetic directly
    def gf_mul(a, b):
        r = 0
        while b:
            if b & 1:
                r ^= a
            a = ((a << 1) ^ (0x1B if a & 0x80 else 0)) & 0xFF
            b >>= 1
        return r
    def gf_pow(a, e):
        r = 1
        while e:
            if e & 1:
                r = gf_mul(r, a)
            a = gf_mul(a, a)
            e >>= 1
        return r
    for i in range(256):
        inv = 0 if i == 0 else gf_pow(i, 254)
        s = inv
        s ^= ((inv << 1) | (inv >> 7)) & 0xFF
        s ^= ((inv << 2) | (inv >> 6)) & 0xFF
        s ^= ((inv << 3) | (inv >> 5)) & 0xFF
        s ^= ((inv << 4) | (inv >> 4)) & 0xFF
        s = (s ^ 0x63) & 0xFF
        sbox[i] = s
    inv_sbox = [0] * 256
    for i, v in enumerate(sbox):
        inv_sbox[v] = i
    return sbox, inv_sbox
SBOX, INV_SBOX = _init()

RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36]

def _expand_key(key: bytes):
    assert len(key) == 16
    w = list(key)
    for i in range(4, 44):
        t = w[(i - 1) * 4:(i - 1) * 4 + 4]
        if i % 4 == 0:
            t = [SBOX[t[1]] ^ RCON[i // 4 - 1], SBOX[t[2]], SBOX[t[3]], SBOX[t[0]]]
        w += [w[(i - 4) * 4 + j] ^ t[j] for j in range(4)]
    return [bytes(w[r * 16:(r + 1) * 16]) for r in range(11)]

def _xor(a, b):
    return bytes(x ^ y for x, y in zip(a, b))

def _shift_rows(s):
    # s is list of 16, index = row + 4*col
    out = [0] * 16
    for r in range(4):
        for c in range(4):
            out[r + 4 * c] = s[r + 4 * ((c + r) % 4)]
    return out

def _inv_shift_rows(s):
    out = [0] * 16
    for r in range(4):
        for c in range(4):
            out[r + 4 * c] = s[r + 4 * ((c - r) % 4)]
    return out

def _gf_mul(a, b):
    r = 0
    while b:
        if b & 1:
            r ^= a
        a = ((a << 1) ^ (0x1B if a & 0x80 else 0)) & 0xFF
        b >>= 1
    return r

def _mix_columns(s):
    out = [0] * 16
    for c in range(4):
        col = s[4 * c:4 * c + 4]
        out[4 * c + 0] = _gf_mul(col[0], 2) ^ _gf_mul(col[1], 3) ^ col[2] ^ col[3]
        out[4 * c + 1] = col[0] ^ _gf_mul(col[1], 2) ^ _gf_mul(col[2], 3) ^ col[3]
        out[4 * c + 2] = col[0] ^ col[1] ^ _gf_mul(col[2], 2) ^ _gf_mul(col[3], 3)
        out[4 * c + 3] = _gf_mul(col[0], 3) ^ col[1] ^ col[2] ^ _gf_mul(col[3], 2)
    return out

def _inv_mix_columns(s):
    out = [0] * 16
    for c in range(4):
        col = s[4 * c:4 * c + 4]
        out[4 * c + 0] = _gf_mul(col[0], 14) ^ _gf_mul(col[1], 11) ^ _gf_mul(col[2], 13) ^ _gf_mul(col[3], 9)
        out[4 * c + 1] = _gf_mul(col[0], 9) ^ _gf_mul(col[1], 14) ^ _gf_mul(col[2], 11) ^ _gf_mul(col[3], 13)
        out[4 * c + 2] = _gf_mul(col[0], 13) ^ _gf_mul(col[1], 9) ^ _gf_mul(col[2], 14) ^ _gf_mul(col[3], 11)
        out[4 * c + 3] = _gf_mul(col[0], 11) ^ _gf_mul(col[1], 13) ^ _gf_mul(col[2], 9) ^ _gf_mul(col[3], 14)
    return out

def encrypt_block(key: bytes, block: bytes) -> bytes:
    rk = _expand_key(key)
    s = list(_xor(block, rk[0]))
    for rnd in range(1, 10):
        s = [SBOX[b] for b in s]
        s = _shift_rows(s)
        s = _mix_columns(s)
        s = list(_xor(bytes(s), rk[rnd]))
    s = [SBOX[b] for b in s]
    s = _shift_rows(s)
    return _xor(bytes(s), rk[10])

def decrypt_block(key: bytes, block: bytes) -> bytes:
    rk = _expand_key(key)
    s = list(_xor(block, rk[10]))
    for rnd in range(9, 0, -1):
        s = _inv_shift_rows(s)
        s = [INV_SBOX[b] for b in s]
        s = list(_xor(bytes(s), rk[rnd]))
        s = _inv_mix_columns(s)
    s = _inv_shift_rows(s)
    s = [INV_SBOX[b] for b in s]
    return _xor(bytes(s), rk[0])

def cbc_encrypt(key: bytes, data: bytes, iv: bytes = b"\x00" * 16) -> bytes:
    assert len(data) % 16 == 0
    out, prev = b"", iv
    for i in range(0, len(data), 16):
        enc = encrypt_block(key, _xor(data[i:i + 16], prev))
        out += enc
        prev = enc
    return out

def cbc_decrypt(key: bytes, data: bytes, iv: bytes = b"\x00" * 16) -> bytes:
    assert len(data) % 16 == 0
    out, prev = b"", iv
    for i in range(0, len(data), 16):
        blk = data[i:i + 16]
        out += _xor(decrypt_block(key, blk), prev)
        prev = blk
    return out

if __name__ == "__main__":
    # FIPS-197 vector
    k = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
    p = bytes.fromhex("00112233445566778899aabbccddeeff")
    c = encrypt_block(k, p)
    assert c.hex() == "69c4e0d86a7b0430d8cdb78070b4c55a", c.hex()
    assert decrypt_block(k, c) == p
    print("AES-128 FIPS-197 vector OK")
