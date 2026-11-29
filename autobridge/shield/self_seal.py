"""
AutoBridge Canonical Self-Seal Engine (zero-slot SHA-256 + bytecode/key commitment).

Why zero-slot canonicalization works:
  A file cannot naively store its own SHA-256 hash inside itself because writing the hash
  changes the bytes, which changes the hash. Instead, build and runtime agree on a fixed
  64-character slot (`SELF_DIGEST_PLACEHOLDER` -> `"0" * 64` during hashing).
  1. Unhardened dev files contain the non-hex placeholder, so dev/unit tests soft-skip cleanly.
  2. `harden.py` runs all obfuscation transforms FIRST, then hashes the buffer with the slot
     zeroed to `"0" * 64` and patches that real 64-hex digest into the slot.
  3. At runtime, `autobridge.core.integrity.verify_runtime_integrity()` reads its own bytes (and
     peer sealed files + critical bytecode/public-key commitments) and rejects tampering.
"""

import hashlib
import re
from typing import Optional, Tuple

SELF_DIGEST_PLACEHOLDER = "~autobridge-self-digest-pending~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~"
assert len(SELF_DIGEST_PLACEHOLDER) == 64

_SELF_DIGEST_ZERO = "0" * 64
_HEX64_RE = re.compile(r"(?:_SELF_DIGEST_EXPECTED|selfExpected)\s*=\s*['\"]([0-9a-f]{64})['\"]")


def canonical_self_digest(data: bytes, current_literal: str) -> str:
    """Hashes `data` after normalizing every `current_literal` occurrence to 64 zero chars."""
    if len(current_literal) != 64:
        raise ValueError("Digest literal must be exactly 64 characters")
    canon = data.replace(current_literal.encode("latin-1"), _SELF_DIGEST_ZERO.encode("latin-1"))
    return hashlib.sha256(canon).hexdigest()


def finalize_self_seal_bytes(content: bytes) -> Tuple[bytes, bool, Optional[str]]:
    """
    Replaces `SELF_DIGEST_PLACEHOLDER` (or re-seals an already finalized 64-hex digest)
    with the canonical SHA-256 of the file. Must run LAST after all transforms.
    """
    needle = SELF_DIGEST_PLACEHOLDER.encode("latin-1")
    working = content
    if needle not in working:
        text = working.decode("utf-8", errors="ignore")
        match = _HEX64_RE.search(text)
        if not match:
            return content, False, None
        working = working.replace(match.group(1).encode("latin-1"), needle)

    digest = canonical_self_digest(working, SELF_DIGEST_PLACEHOLDER)
    finalized = working.replace(needle, digest.encode("latin-1"))
    return finalized, True, digest


def verify_self_sealed_bytes(content: bytes, expected_hex: str) -> bool:
    """Verifies a finalized self-sealed file buffer against its embedded 64-hex digest."""
    if not re.fullmatch(r"[0-9a-f]{64}", expected_hex or ""):
        return False
    return canonical_self_digest(content, expected_hex) == expected_hex
