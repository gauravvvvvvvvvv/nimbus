"""E2E channel for the Freefall relay: X25519 + ChaCha20-Poly1305.

Prototype implementation. Pure-Python X25519 (RFC 7748) and
ChaCha20-Poly1305 AEAD (RFC 8439) so it runs anywhere stdlib runs;
if the `cryptography` package is present it is used instead (same wire
format, cross-checked in tests). Pure Python is NOT constant-time and
is slow on big frames: production must use libsodium (browser) /
cryptography or libsodium (agent). See README "E2E encryption".

Wire format after pairing (relay sees only this envelope):
  {"type": "e2e", "seq": N, "ct": "<base64 ciphertext||tag>"}
Nonce = 4-byte direction prefix + 8-byte big-endian seq, never reused
because seq is monotonic per direction and keys are per-session.
AAD binds session id, direction and seq. Receivers reject replayed or
out-of-order seq.
"""
import base64, hashlib, hmac, json, os, secrets, struct

# ---------------------------------------------------------------- X25519
_P = 2 ** 255 - 19
_A24 = 121665


def _decode_u(b):
    return int.from_bytes(b, "little") & ((1 << 255) - 1)


def _decode_scalar(b):
    k = bytearray(b)
    k[0] &= 248
    k[31] &= 127
    k[31] |= 64
    return int.from_bytes(k, "little")


def x25519(scalar_bytes, u_bytes):
    """RFC 7748 X25519. Returns 32-byte shared secret / public key."""
    k = _decode_scalar(scalar_bytes)
    x1 = _decode_u(u_bytes)
    x2, z2, x3, z3, swap = 1, 0, x1, 1, 0
    for t in range(254, -1, -1):
        kt = (k >> t) & 1
        swap ^= kt
        if swap:
            x2, x3 = x3, x2
            z2, z3 = z3, z2
        swap = kt
        a = (x2 + z2) % _P
        aa = a * a % _P
        b = (x2 - z2) % _P
        bb = b * b % _P
        e = (aa - bb) % _P
        c = (x3 + z3) % _P
        d = (x3 - z3) % _P
        da = d * a % _P
        cb = c * b % _P
        x3 = (da + cb) ** 2 % _P
        z3 = x1 * (da - cb) ** 2 % _P
        x2 = aa * bb % _P
        z2 = e * (aa + _A24 * e) % _P
    if swap:
        x2, x3 = x3, x2
        z2, z3 = z3, z2
    result = x2 * pow(z2, _P - 2, _P) % _P
    return result.to_bytes(32, "little")


_BASE = (9).to_bytes(32, "little")


def generate_keypair():
    priv = secrets.token_bytes(32)
    return priv, x25519(priv, _BASE)


def fingerprint(pubkey_bytes):
    """Short human-comparable fingerprint shown at pairing approval."""
    digest = hashlib.sha256(pubkey_bytes).hexdigest()[:32].upper()
    return "-".join(digest[i:i + 4] for i in range(0, 32, 4))


# ------------------------------------------------------- ChaCha20-Poly1305
def _rotl(v, c):
    return ((v << c) | (v >> (32 - c))) & 0xFFFFFFFF


def _quarter(x, a, b, c, d):
    x[a] = (x[a] + x[b]) & 0xFFFFFFFF; x[d] = _rotl(x[d] ^ x[a], 16)
    x[c] = (x[c] + x[d]) & 0xFFFFFFFF; x[b] = _rotl(x[b] ^ x[c], 12)
    x[a] = (x[a] + x[b]) & 0xFFFFFFFF; x[d] = _rotl(x[d] ^ x[a], 8)
    x[c] = (x[c] + x[d]) & 0xFFFFFFFF; x[b] = _rotl(x[b] ^ x[c], 7)


def _chacha_block(key, counter, nonce):
    const = b"expand 32-byte k"
    state = list(struct.unpack("<4I", const) + struct.unpack("<8I", key)
                 + (counter,) + struct.unpack("<3I", nonce))
    work = state[:]
    for _ in range(10):
        _quarter(work, 0, 4, 8, 12); _quarter(work, 1, 5, 9, 13)
        _quarter(work, 2, 6, 10, 14); _quarter(work, 3, 7, 11, 15)
        _quarter(work, 0, 5, 10, 15); _quarter(work, 1, 6, 11, 12)
        _quarter(work, 2, 7, 8, 13); _quarter(work, 3, 4, 9, 14)
    return struct.pack("<16I", *[((w + s) & 0xFFFFFFFF)
                                 for w, s in zip(work, state)])


def _chacha_xor(key, counter, nonce, data):
    out = bytearray()
    for i in range(0, len(data), 64):
        block = _chacha_block(key, counter, nonce)
        counter += 1
        chunk = data[i:i + 64]
        out += bytes(a ^ b for a, b in zip(chunk, block))
    return bytes(out)


def _poly1305_mac(msg, key):
    r = int.from_bytes(key[:16], "little") & 0x0FFFFFFC0FFFFFFC0FFFFFFC0FFFFFFF
    s = int.from_bytes(key[16:], "little")
    p = (1 << 130) - 5
    acc = 0
    for i in range(0, len(msg), 16):
        chunk = msg[i:i + 16]
        n = int.from_bytes(chunk, "little") + (1 << (8 * len(chunk)))
        acc = ((acc + n) * r) % p
    return ((acc + s) % (1 << 128)).to_bytes(16, "little")


def _pad16(data):
    return b"" if len(data) % 16 == 0 else b"\x00" * (16 - len(data) % 16)


def aead_encrypt(key, nonce, plaintext, aad=b""):
    """RFC 8439 ChaCha20-Poly1305. Returns ciphertext || 16-byte tag."""
    otk = _chacha_block(key, 0, nonce)[:32]
    ct = _chacha_xor(key, 1, nonce, plaintext)
    mac_data = (aad + _pad16(aad) + ct + _pad16(ct)
                + struct.pack("<Q", len(aad)) + struct.pack("<Q", len(ct)))
    return ct + _poly1305_mac(mac_data, otk)


def aead_decrypt(key, nonce, ct_and_tag, aad=b""):
    if len(ct_and_tag) < 16:
        raise ValueError("ciphertext too short")
    ct, tag = ct_and_tag[:-16], ct_and_tag[-16:]
    otk = _chacha_block(key, 0, nonce)[:32]
    mac_data = (aad + _pad16(aad) + ct + _pad16(ct)
                + struct.pack("<Q", len(aad)) + struct.pack("<Q", len(ct)))
    if not hmac.compare_digest(_poly1305_mac(mac_data, otk), tag):
        raise ValueError("AEAD tag mismatch")
    return _chacha_xor(key, 1, nonce, ct)


# ------------------------------------------------------------------- HKDF
def hkdf_sha256(ikm, salt, info, length=32):
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    out, block, counter = b"", b"", 1
    while len(out) < length:
        block = hmac.new(prk, block + info + bytes([counter]),
                         hashlib.sha256).digest()
        out += block
        counter += 1
    return out[:length]


# ------------------------------------------------------------- fast path
try:
    if os.environ.get("FREEFALL_E2E_PURE"):
        raise ImportError("pure forced")
    from cryptography.hazmat.primitives.asymmetric.x25519 import (
        X25519PrivateKey, X25519PublicKey)
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
    HAVE_CRYPTOGRAPHY = True
except Exception:
    HAVE_CRYPTOGRAPHY = False


def _shared_secret(priv, peer_pub):
    if HAVE_CRYPTOGRAPHY:
        return X25519PrivateKey.from_private_bytes(priv).exchange(
            X25519PublicKey.from_public_bytes(peer_pub))
    return x25519(priv, peer_pub)


def _seal(key, nonce, plaintext, aad):
    if HAVE_CRYPTOGRAPHY:
        return ChaCha20Poly1305(key).encrypt(nonce, plaintext, aad)
    return aead_encrypt(key, nonce, plaintext, aad)


def _open(key, nonce, ct, aad):
    if HAVE_CRYPTOGRAPHY:
        return ChaCha20Poly1305(key).decrypt(nonce, ct, aad)
    return aead_decrypt(key, nonce, ct, aad)


# ---------------------------------------------------------------- channel
class Channel:
    """One paired session's E2E channel. role is 'agent' or 'console'."""

    def __init__(self, role, my_priv, agent_pub, console_pub, session_id):
        peer_pub = console_pub if role == "agent" else agent_pub
        shared = _shared_secret(my_priv, peer_pub)
        if shared == b"\x00" * 32:
            raise ValueError("invalid peer public key (small order)")
        transcript = hashlib.sha256(
            b"freefall-e2e-v1" + agent_pub + console_pub
            + session_id.encode()).digest()
        key_a2c = hkdf_sha256(shared, transcript,
                              b"freefall-e2e-v1 agent->console")
        key_c2a = hkdf_sha256(shared, transcript,
                              b"freefall-e2e-v1 console->agent")
        if role == "agent":
            self.send_key, self.recv_key = key_a2c, key_c2a
            self.send_dir, self.recv_dir = "agent->console", "console->agent"
            self.send_prefix, self.recv_prefix = b"FFA1", b"FFC1"
        else:
            self.send_key, self.recv_key = key_c2a, key_a2c
            self.send_dir, self.recv_dir = "console->agent", "agent->console"
            self.send_prefix, self.recv_prefix = b"FFC1", b"FFA1"
        self.session_id = session_id
        self.send_seq = 0
        self.recv_seq = -1

    def _aad(self, direction, seq):
        return f"freefall-e2e-v1|{self.session_id}|{direction}|{seq}".encode()

    def encrypt(self, obj):
        seq = self.send_seq
        self.send_seq += 1
        nonce = self.send_prefix + seq.to_bytes(8, "big")
        ct = _seal(self.send_key, nonce,
                   json.dumps(obj).encode(), self._aad(self.send_dir, seq))
        return {"type": "e2e", "seq": seq,
                "ct": base64.b64encode(ct).decode()}

    def decrypt(self, envelope):
        seq = envelope.get("seq")
        if not isinstance(seq, int) or seq <= self.recv_seq:
            raise ValueError("replayed or out-of-order e2e seq")
        nonce = self.recv_prefix + seq.to_bytes(8, "big")
        pt = _open(self.recv_key, nonce,
                   base64.b64decode(envelope["ct"]),
                   self._aad(self.recv_dir, seq))
        self.recv_seq = seq
        return json.loads(pt)


def login_keys(code):
    normalized = "".join(c for c in code.upper() if c.isascii() and c.isalnum())
    seed = normalized.encode()
    # The relay sees only the locator. Bind the separate secret to both
    # fresh ephemeral keys via the existing channel transcript.
    locator = hmac.digest(seed, b"freefall locator v2", "sha256").hex().upper()
    secret = hmac.digest(seed, b"freefall channel v2", "sha256").hex()
    return locator, secret
