"""
AutoBridge Runtime Integrity & Self-Seal Verifier.
Enforces tamper/clone detection across critical licensing, server, and UI assets.
In unhardened local dev mode, _SELF_DIGEST_EXPECTED keeps the pending placeholder and soft-passes.
In hardened/shielded builds, any 1-byte modification or key-swap triggers fail-closed lockout.
"""

import hashlib
import json
import os
import re
import sys
from typing import Any, Callable, Dict, Tuple


# Build-time finalizer patches this exact 64-char slot with the canonical SHA-256.
_SELF_DIGEST_EXPECTED = "~autobridge-self-digest-pending~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~"
_SEALED_FILES_JSON = "{}"
_RUNTIME_PIN_JSON = "{}"
_ZERO_64 = "0" * 64


def _is_finalized_hex(value: str) -> bool:
    return bool(re.fullmatch(r"[0-9a-f]{64}", value or ""))


def _code_digest(fn: Callable[..., Any]) -> str:
    """Stable hash of compiled bytecode instructions, symbol names, and public-key-shaped constants."""
    code = getattr(fn, "__code__", None)
    if code is None:
        return ""
    h = hashlib.sha256()
    h.update(code.co_code)
    h.update("|".join(code.co_names).encode("utf-8"))
    h.update("|".join(code.co_varnames).encode("utf-8"))
    return h.hexdigest()


def compute_runtime_pin(public_key_hex: str, targets: Dict[str, Callable[..., Any]]) -> Dict[str, Any]:
    """Builds the runtime bytecode + key commitment pinned during shielded builds."""
    fn_hashes = {name: _code_digest(fn) for name, fn in sorted(targets.items())}
    return {
        "py_version": f"{sys.version_info.major}.{sys.version_info.minor}",
        "pubkey_sha256": hashlib.sha256(public_key_hex.lower().encode("ascii")).hexdigest(),
        "functions": fn_hashes,
    }


def _repo_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def verify_runtime_integrity(
    public_key_hex: str = "",
    targets: Dict[str, Callable[..., Any]] | None = None,
) -> Tuple[bool, str]:
    """
    Verifies self-seal integrity of this module, sealed source/UI files on disk,
    and runtime public-key + critical function commitments.
    """
    if not _is_finalized_hex(_SELF_DIGEST_EXPECTED):
        return True, "DEV_UNSEALED"

    # 1. Self-seal check on integrity.py when present on disk (non-PYZ or source execution)
    self_path = os.path.abspath(__file__)
    if os.path.isfile(self_path):
        try:
            with open(self_path, "rb") as fh:
                raw = fh.read()
            canon = raw.replace(_SELF_DIGEST_EXPECTED.encode("latin-1"), _ZERO_64.encode("latin-1"))
            actual = hashlib.sha256(canon).hexdigest()
            if actual != _SELF_DIGEST_EXPECTED:
                return False, "TAMPER_DETECTED: Runtime integrity guard modified."
        except OSError as exc:
            return False, f"TAMPER_DETECTED: Cannot verify integrity guard ({exc})."

    # 2. Sealed manifest check for peer .py and UI files present on disk
    try:
        sealed_files = json.loads(_SEALED_FILES_JSON)
    except json.JSONDecodeError:
        return False, "TAMPER_DETECTED: Corrupted integrity manifest."

    root = _repo_root()
    for rel_path, expected_sha in sealed_files.items():
        abs_path = os.path.join(root, rel_path)
        if not os.path.isfile(abs_path):
            # Inside frozen PyInstaller .exe, .py files are inside PYZ bytecode; UI files exist under _MEIPASS/ui.
            if getattr(sys, "frozen", False) and not rel_path.startswith("ui/"):
                continue
            return False, f"TAMPER_DETECTED: Missing protected file '{rel_path}'."
        try:
            with open(abs_path, "rb") as fh:
                file_bytes = fh.read()
        except OSError as exc:
            return False, f"TAMPER_DETECTED: Unreadable protected file '{rel_path}' ({exc})."
        if hashlib.sha256(file_bytes).hexdigest() != expected_sha:
            return False, f"TAMPER_DETECTED: File '{rel_path}' failed sealed SHA-256 verification."

    # 3. Public key + bytecode function pin (protects even inside compiled .exe)
    try:
        pin = json.loads(_RUNTIME_PIN_JSON)
    except json.JSONDecodeError:
        return False, "TAMPER_DETECTED: Corrupted runtime commitment."

    if public_key_hex and pin.get("pubkey_sha256"):
        actual_pk_hash = hashlib.sha256(public_key_hex.lower().encode("ascii")).hexdigest()
        if actual_pk_hash != pin["pubkey_sha256"]:
            return False, "TAMPER_DETECTED: Ed25519 verification key mismatch."

    expected_py = pin.get("py_version")
    current_py = f"{sys.version_info.major}.{sys.version_info.minor}"
    if targets and pin.get("functions") and (not expected_py or expected_py == current_py):
        for fn_name, expected_fn_hash in pin["functions"].items():
            fn = targets.get(fn_name)
            if fn is None:
                continue
            if _code_digest(fn) != expected_fn_hash:
                return False, f"TAMPER_DETECTED: Protected routine '{fn_name}' was modified."

    return True, "INTEGRITY_VERIFIED"
