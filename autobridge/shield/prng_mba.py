"""
Mixed Boolean-Arithmetic (MBA) Opaque Predicates & PRNG Stream String Masking.

Math foundation (over ring Z_{2^32}):
  1. Bitwise addition identities:
       a + b  ==  (a ^ b) + 2 * (a & b)        (mod 2^32)
       a + b  ==  (a | b) + (a & b)            (mod 2^32)
       a ^ b  ==  (a | b) - (a & b)            (mod 2^32)
  2. Affine obfuscation layer:
     Pick any odd 32-bit multiplier `m`, compute its unique modular inverse `m_inv`
     such that `(m * m_inv) mod 2^32 == 1` via Extended Euclidean algorithm, and
     a random additive constant `c` with canceling offset `d = -(m_inv * c) mod 2^32`.
     Then for any true ring identity `LHS == RHS`:
       `(m_inv * (m * term1 + m * term2 + c) + d) & 0xFFFFFFFF == RHS & 0xFFFFFFFF`
     holds for ALL 32-bit values of the state variable, executing in O(1) while
     resisting static constant folding, grep patterns, and LLM simplification.
"""

import hashlib
from typing import Tuple

MASK32 = 0xFFFFFFFF


class SeededPrng:
    """Deterministic SplitMix64 PRNG keyed by a string seed or integer."""

    def __init__(self, seed: str | int):
        if isinstance(seed, str):
            digest = hashlib.sha256(seed.encode("utf-8")).digest()
            self._state = int.from_bytes(digest[:8], "big")
        else:
            self._state = int(seed) & 0xFFFFFFFFFFFFFFFF

    def derive(self, label: str) -> "SeededPrng":
        h = hashlib.sha256(f"{self._state}:{label}".encode("utf-8")).digest()
        return SeededPrng(int.from_bytes(h[:8], "big"))

    def next_u64(self) -> int:
        self._state = (self._state + 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF
        z = self._state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
        return z ^ (z >> 31)

    def next_u32(self) -> int:
        return self.next_u64() & MASK32

    def next_int(self, lo: int, hi: int) -> int:
        if lo >= hi:
            return lo
        span = hi - lo + 1
        return lo + (self.next_u32() % span)

    def pick(self, items):
        seq = list(items)
        return seq[self.next_u32() % len(seq)]

    def hex(self, n_bytes: int = 4) -> str:
        out = []
        while len(out) < n_bytes * 2:
            out.append(f"{self.next_u32():08x}")
        return "".join(out)[: n_bytes * 2]


def mod_inverse_u32(m: int) -> int:
    """Extended Euclidean Algorithm for m^{-1} mod 2^32 (m must be odd)."""
    a = m & MASK32
    if a % 2 == 0:
        raise ValueError("m must be odd to invert modulo 2^32")
    mod = 1 << 32
    t, new_t = 0, 1
    r, new_r = mod, a
    while new_r != 0:
        q = r // new_r
        t, new_t = new_t, t - q * new_t
        r, new_r = new_r, r - q * new_r
    return t & MASK32


def _affine_tuple(prng: SeededPrng) -> Tuple[int, int, int, int, int]:
    """Generates (m, 2*m, m_inv, c, d) mod 2^32 with m*m_inv == 1 and m_inv*c + d == 0."""
    m = (prng.next_u32() | 1) & MASK32
    if m == 1:
        m = 0x85EBCA6B
    m2 = (m * 2) & MASK32
    m_inv = mod_inverse_u32(m)
    c = (prng.next_u32() | 0x01010101) & MASK32
    d = (-m_inv * c) & MASK32
    return m, m2, m_inv, c, d


def mba_opaque_false_py(prng: SeededPrng, var: str = "_ab_state") -> str:
    """Returns a Python O(1) expression that evaluates to False for any integer `var`."""
    k = prng.next_int(7, 251)
    m, m2, m_inv, c, d = _affine_tuple(prng)
    variant = prng.next_int(0, 3)
    if variant == 0:
        # Affine XOR + 2*AND == ADD
        return (
            f"((({m_inv} * (({m} * (({var} & 0xFFFFFFFF) ^ {k})) "
            f"+ ({m2} * (({var} & 0xFFFFFFFF) & {k})) + {c}) + {d}) & 0xFFFFFFFF) "
            f"!= ((({var} & 0xFFFFFFFF) + {k}) & 0xFFFFFFFF))"
        )
    if variant == 1:
        # Affine OR + AND == ADD
        return (
            f"((({m_inv} * (({m} * (({var} & 0xFFFFFFFF) | {k})) "
            f"+ ({m} * (({var} & 0xFFFFFFFF) & {k})) + {c}) + {d}) & 0xFFFFFFFF) "
            f"!= ((({var} & 0xFFFFFFFF) + {k}) & 0xFFFFFFFF))"
        )
    if variant == 2:
        # Affine OR - AND == XOR
        return (
            f"((({m_inv} * (({m} * (({var} & 0xFFFFFFFF) | {k})) "
            f"- ({m} * (({var} & 0xFFFFFFFF) & {k})) + {c}) + {d}) & 0xFFFFFFFF) "
            f"!= ((({var} & 0xFFFFFFFF) ^ {k}) & 0xFFFFFFFF))"
        )
    # Unsigned dominance: (u | (u - 1)) >= (u ^ (u - 1)) over 32-bit unsigned ints
    salt = prng.next_u32() | 1
    u = f"(({var} ^ 0x{salt:08x}) & 0xFFFFFFFF)"
    u1 = f"(({u} - 1) & 0xFFFFFFFF)"
    return f"(({u} | {u1}) < ({u} ^ {u1}))"


def mba_opaque_true_py(prng: SeededPrng, var: str = "_ab_state") -> str:
    """Returns a Python O(1) expression that evaluates to True for any integer `var`."""
    expr_false = mba_opaque_false_py(prng, var=var)
    if " != " in expr_false:
        return expr_false.replace(" != ", " == ", 1)
    return expr_false.replace(" < ", " >= ", 1)


def mba_opaque_false_js(prng: SeededPrng, var: str = "_abState") -> str:
    """Returns a JS O(1) 32-bit MBA expression that evaluates to false for any integer `var`."""
    k = prng.next_int(7, 251)
    m, m2, m_inv, c, d = _affine_tuple(prng)
    variant = prng.next_int(0, 2)
    if variant == 0:
        return (
            f"(((Math.imul({m_inv}, (Math.imul({m}, ({var} ^ {k})) "
            f"+ Math.imul({m2}, ({var} & {k})) + {c}) | 0) + {d}) | 0) !== (({var} + {k}) | 0))"
        )
    if variant == 1:
        return (
            f"(((Math.imul({m_inv}, (Math.imul({m}, ({var} | {k})) "
            f"+ Math.imul({m}, ({var} & {k})) + {c}) | 0) + {d}) | 0) !== (({var} + {k}) | 0))"
        )
    salt = prng.next_u32() | 1
    u = f"((({var} ^ {salt}) >>> 0))"
    u1 = f"((({u} - 1) >>> 0))"
    return f"((({u} | {u1}) >>> 0) < (({u} ^ {u1}) >>> 0))"


def mba_opaque_true_js(prng: SeededPrng, var: str = "_abState") -> str:
    """Returns a JS O(1) 32-bit MBA expression that evaluates to true."""
    expr_false = mba_opaque_false_js(prng, var=var)
    if " !== " in expr_false:
        return expr_false.replace(" !== ", " === ", 1)
    return expr_false.replace(" < ", " >= ", 1)


def encode_py_string_xor(plaintext: str, prng: SeededPrng) -> str:
    """
    Replaces a plaintext Python string literal with a PRNG XOR-keystream decoder expression.
    Uses a pure stateless SplitMix step per byte index (works cleanly on Python 3.8+ with
    zero local variable bindings, so it is safe inside closures and class/def scopes).
    """
    raw = plaintext.encode("utf-8")
    iv = prng.next_u32()
    mask_bytes = []
    for idx, b in enumerate(raw):
        z = (((iv ^ (idx * 0x9E3779B9)) & MASK32) * 0x85EBCA6B) & MASK32
        k = ((z ^ (z >> 13)) >> 16) & 0xFF
        mask_bytes.append(b ^ k)
    lit = ", ".join(str(x) for x in mask_bytes)
    return (
        "(lambda _d, _iv: bytes("
        "b ^ ((lambda _z: ((_z ^ (_z >> 13)) >> 16) & 0xFF)"
        "((((_iv ^ (i * 0x9E3779B9)) & 0xFFFFFFFF) * 0x85EBCA6B) & 0xFFFFFFFF)) "
        f"for i, b in enumerate(_d)).decode('utf-8'))([{lit}], 0x{iv:08x})"
    )


def encode_js_string_xor(plaintext: str, prng: SeededPrng) -> str:
    """Replaces a plaintext JS string literal with an inline PRNG LCG XOR decoder IIFE."""
    raw = list(plaintext.encode("utf-8"))
    iv = prng.next_u32()
    acc = iv
    out = []
    for idx, b in enumerate(raw):
        acc = ((acc * 1664525) + 1013904223 + idx) & MASK32
        out.append(b ^ ((acc >> 16) & 0xFF))
    lit = ",".join(str(x) for x in out)
    return (
        f"((d,s)=>new TextDecoder().decode(Uint8Array.from(d,(b,i)=>"
        f"{{s=(Math.imul(s,1664525)+1013904223+i)>>>0;return b^((s>>>16)&255);}})))([{lit}],{iv})"
    )
