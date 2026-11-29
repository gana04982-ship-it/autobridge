"""
AutoBridge Shield — Own Counter-Clone & Counter-REA Protection Pipeline.
Inspired by architectural concepts from Blind LLM Agents (BLA) — built 100% from scratch
in zero-dependency Python specifically for AutoBridgeLabs.exe and web UI assets.
"""

from autobridge.shield.prng_mba import (
    SeededPrng,
    encode_js_string_xor,
    encode_py_string_xor,
    mba_opaque_false_js,
    mba_opaque_false_py,
    mba_opaque_true_js,
    mba_opaque_true_py,
    mod_inverse_u32,
)

__all__ = [
    "SeededPrng",
    "mod_inverse_u32",
    "mba_opaque_false_py",
    "mba_opaque_true_py",
    "mba_opaque_false_js",
    "mba_opaque_true_js",
    "encode_py_string_xor",
    "encode_js_string_xor",
]
