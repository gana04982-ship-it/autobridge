"""
Zero-Dependency Pure-Python RFC 8032 Ed25519 Signature Primitives.
Used by AutoBridge to verify asymmetric licenses completely offline with only
an embedded 32-byte public key (zero signing secrets inside client binaries).
"""

import hashlib
from typing import Tuple

_P = 2**255 - 19
_Q = 2**252 + 27742317777372353535851937790883648493
_D = -121665 * pow(121666, _P - 2, _P) % _P
_I = pow(2, (_P - 1) // 4, _P)


def _sha512(data: bytes) -> bytes:
    return hashlib.sha512(data).digest()


def _xrecover(y: int) -> int:
    xx = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P)
    x = pow(xx, (_P + 3) // 8, _P)
    if (x * x - xx) % _P != 0:
        x = (x * _I) % _P
    if x % 2 != 0:
        x = _P - x
    return x


_BY = 4 * pow(5, _P - 2, _P) % _P
_BX = _xrecover(_BY)
_B = (_BX % _P, _BY % _P, 1, (_BX * _BY) % _P)
_IDENT = (0, 1, 1, 0)


def _point_add(p1: Tuple[int, int, int, int], p2: Tuple[int, int, int, int]) -> Tuple[int, int, int, int]:
    x1, y1, z1, t1 = p1
    x2, y2, z2, t2 = p2
    a = (y1 - x1) * (y2 - x2) % _P
    b = (y1 + x1) * (y2 + x2) % _P
    c = 2 * t1 * t2 * _D % _P
    d = 2 * z1 * z2 % _P
    e = b - a
    f = d - c
    g = d + c
    h = b + a
    return (e * f % _P, g * h % _P, f * g % _P, e * h % _P)


def _scalar_mult(pt: Tuple[int, int, int, int], scalar: int) -> Tuple[int, int, int, int]:
    result = _IDENT
    addend = pt
    while scalar > 0:
        if scalar & 1:
            result = _point_add(result, addend)
        addend = _point_add(addend, addend)
        scalar >>= 1
    return result


def _encode_point(pt: Tuple[int, int, int, int]) -> bytes:
    x, y, z, _ = pt
    inv_z = pow(z, _P - 2, _P)
    ax = (x * inv_z) % _P
    ay = (y * inv_z) % _P
    return (ay | ((ax & 1) << 255)).to_bytes(32, "little")


def _decode_point(encoded: bytes) -> Tuple[int, int, int, int]:
    if len(encoded) != 32:
        raise ValueError("Ed25519 point must be 32 bytes")
    y_int = int.from_bytes(encoded, "little")
    sign_bit = (y_int >> 255) & 1
    y = y_int & ((1 << 255) - 1)
    if y >= _P:
        raise ValueError("Point y out of field")
    x2 = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    if x2 == 0:
        if sign_bit:
            raise ValueError("Invalid negative zero x")
        return (0, y, 1, 0)
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P != 0:
        x = (x * _I) % _P
    if (x * x - x2) % _P != 0:
        raise ValueError("Invalid Ed25519 curve point")
    if (x & 1) != sign_bit:
        x = _P - x
    return (x, y, 1, (x * y) % _P)


def _clamp_scalar(seed32: bytes) -> Tuple[int, bytes]:
    h = _sha512(seed32)
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    return a, h[32:]


def derive_public_key(seed32: bytes) -> bytes:
    if len(seed32) != 32:
        raise ValueError("Ed25519 private seed must be 32 bytes")
    a, _ = _clamp_scalar(seed32)
    return _encode_point(_scalar_mult(_B, a))


def sign(seed32: bytes, message: bytes) -> bytes:
    a, prefix = _clamp_scalar(seed32)
    pub = _encode_point(_scalar_mult(_B, a))
    r = int.from_bytes(_sha512(prefix + message), "little") % _Q
    big_r = _encode_point(_scalar_mult(_B, r))
    k = int.from_bytes(_sha512(big_r + pub + message), "little") % _Q
    s = (r + k * a) % _Q
    return big_r + s.to_bytes(32, "little")


def verify(public_key32: bytes, message: bytes, signature64: bytes) -> bool:
    if len(public_key32) != 32 or len(signature64) != 64:
        return False
    try:
        a_pt = _decode_point(public_key32)
        r_bytes = signature64[:32]
        r_pt = _decode_point(r_bytes)
        s = int.from_bytes(signature64[32:], "little")
        if s >= _Q:
            return False
        k = int.from_bytes(_sha512(r_bytes + public_key32 + message), "little") % _Q
        lhs = _scalar_mult(_B, s)
        rhs = _point_add(r_pt, _scalar_mult(a_pt, k))
        return _encode_point(lhs) == _encode_point(rhs)
    except Exception:
        return False
