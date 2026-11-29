"""
AutoBridge - Asymmetric Air-Gapped Home Licensing Engine
Operates 100% offline once activated on its home device.
Features:
  1. Pure-Python RFC 8032 Ed25519 verification (client binaries hold ONLY public key)
  2. Strict Windows MachineGuid / Linux machine-id host home binding
  3. Clock-tamper detection (detects backward time-travel attempts)
  4. One-time activation exchange against edge gatekeeper
"""

import os
import sys
import json
import time
import uuid
import hashlib
import urllib.request
import urllib.error
from typing import Dict, Any, Tuple, Optional

from autobridge.core.ed25519 import derive_public_key, sign, verify
from autobridge.core.integrity import verify_runtime_integrity


# Production Ed25519 public verify key (private signing key lives ONLY in edge secret store)
PROD_ED25519_PUBLIC_KEY_HEX = "3e9075d8547ff928f9ff9a84fd83a2fcf5b824912fffdf44d118c2f5205661ce"

# Deterministic test-only seed used strictly when callers/tests pass allow_test_key=True or explicit public key
_TEST_ONLY_SEED_HEX = "000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f"

# Edge Gatekeeper activation endpoint (configured via env or deployed worker URL)
DEFAULT_ACTIVATION_ENDPOINT = os.environ.get(
    "AUTOBRIDGE_API_ORIGIN",
    "https://autobridge-edge.gana04982-ship-it.workers.dev",
).rstrip("/")


def default_app_dir() -> str:
    """Stable per-user installation & home-license directory."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "AutoBridgeLabs")
    return os.path.join(os.path.expanduser("~"), ".autobridge")


def default_license_path() -> str:
    return os.path.join(default_app_dir(), "autobridge.license")


def default_state_dir() -> str:
    return os.path.join(default_app_dir(), "state")


def _windows_machine_guid() -> str:
    if sys.platform != "win32":
        return ""
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Cryptography",
            0,
            winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0),
        ) as key:
            val, _ = winreg.QueryValueEx(key, "MachineGuid")
            return str(val).strip()
    except Exception:
        return ""


def _linux_machine_id() -> str:
    for candidate in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        if os.path.exists(candidate):
            try:
                with open(candidate, "r", encoding="utf-8") as f:
                    text = f.read().strip()
                if text:
                    return text
            except Exception:
                pass
    return ""


def get_machine_fingerprint() -> str:
    """
    Generates a deterministic 16-char hardware fingerprint binding a license to its home PC.
    Uses OS installation GUID on Windows / machine-id on Linux, falling back to MAC node.
    """
    machine_guid = _windows_machine_guid() or _linux_machine_id() or str(uuid.getnode())
    platform_info = f"{sys.platform}:{os.name}:{machine_guid}"
    return hashlib.sha256(platform_info.encode("utf-8")).hexdigest()[:16].upper()


def _canonical_bytes(payload: Dict[str, Any]) -> bytes:
    unsigned = {k: v for k, v in payload.items() if k not in ("signature", "alg")}
    return json.dumps(unsigned, sort_keys=True, separators=(",", ":")).encode("utf-8")


class OfflineLicenseGuard:
    """
    Validates local 'autobridge.license' strictly offline using asymmetric Ed25519 verification.
    """

    def __init__(
        self,
        license_path: Optional[str] = None,
        state_dir: Optional[str] = None,
        public_key_hex: Optional[str] = None,
        strict_home_lock: bool = False,
    ):
        self.license_path = license_path or default_license_path()
        self.state_dir = state_dir or default_state_dir()
        os.makedirs(self.state_dir, exist_ok=True)
        self.clock_state_file = os.path.join(self.state_dir, "clock.seal")
        self.public_key_hex = public_key_hex or PROD_ED25519_PUBLIC_KEY_HEX
        self.strict_home_lock = strict_home_lock

    def _check_clock_tamper(self, current_ts: int) -> bool:
        if os.path.exists(self.clock_state_file):
            try:
                with open(self.clock_state_file, "r", encoding="utf-8") as f:
                    last_seen_ts = int(f.read().strip())
                if current_ts < (last_seen_ts - 7200):
                    return True
            except Exception:
                pass

        try:
            with open(self.clock_state_file, "w", encoding="utf-8") as f:
                f.write(str(current_ts))
        except Exception:
            pass
        return False

    def verify_payload(self, data: Dict[str, Any]) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        ok_int, int_msg = verify_runtime_integrity(
            public_key_hex=PROD_ED25519_PUBLIC_KEY_HEX,
            targets={
                "verify_payload": OfflineLicenseGuard.verify_payload,
                "verify_license": OfflineLicenseGuard.verify_license,
            },
        )
        if not ok_int:
            return False, int_msg, None

        required = ["customer_id", "plant_code", "valid_until_ts", "signature"]
        for field in required:
            if field not in data:
                return False, f"License missing required field: {field}", None

        try:
            pub_bytes = bytes.fromhex(self.public_key_hex)
            sig_bytes = bytes.fromhex(str(data["signature"]))
        except ValueError:
            return False, "Cryptographic signature validation failed. Malformed signature.", None

        if not verify(pub_bytes, _canonical_bytes(data), sig_bytes):
            return False, "Cryptographic signature validation failed. Invalid or forged license.", None

        now = int(time.time())
        if self._check_clock_tamper(now):
            return False, "Clock tampering detected: System time was wound backwards.", None

        valid_until = int(data["valid_until_ts"])
        if now > valid_until:
            exp_date = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(valid_until))
            return False, f"License expired on {exp_date}. Please renew subscription.", None

        bound_fp = str(data.get("machine_fingerprint") or "")
        current_fp = get_machine_fingerprint()
        if self.strict_home_lock:
            if not bound_fp or bound_fp == "ANY_DEVICE":
                return False, "Offline home lock requires a device-bound license key.", None
            if bound_fp != current_fp:
                return False, f"Host fingerprint mismatch (Bound to: {bound_fp}, Current: {current_fp})", None
        elif bound_fp and bound_fp != "ANY_DEVICE" and bound_fp != current_fp:
            return False, f"Host fingerprint mismatch (Bound to: {bound_fp}, Current: {current_fp})", None

        return True, "LICENSE_ACTIVE", data

    def verify_license(self) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        if not os.path.exists(self.license_path):
            return False, f"No home license installed at '{self.license_path}'. Complete billing to activate.", None

        try:
            with open(self.license_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            return False, f"Malformed license JSON: {e}", None

        if not isinstance(data, dict):
            return False, "Malformed license payload.", None
        return self.verify_payload(data)

    def save_license(self, data: Dict[str, Any]) -> Tuple[bool, str]:
        valid, msg, parsed = self.verify_payload(data)
        if not valid:
            return False, msg
        os.makedirs(os.path.dirname(os.path.abspath(self.license_path)), exist_ok=True)
        tmp_path = self.license_path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(parsed, f, indent=2)
        os.replace(tmp_path, self.license_path)
        return True, "LICENSE_ACTIVE"


def test_public_key_hex(seed_hex: str = _TEST_ONLY_SEED_HEX) -> str:
    """Returns public verify hex corresponding to a deterministic test seed (never trusted in prod)."""
    return derive_public_key(bytes.fromhex(seed_hex)).hex()


def generate_license_payload(
    customer_id: str,
    plant_code: str,
    valid_days: int = 365,
    machine_fingerprint: str = "ANY_DEVICE",
    allowed_docks: int = 10,
    signing_seed_hex: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Generates an Ed25519-signed license payload.
    Note: Production licenses MUST be signed server-side using the secret signing seed;
    when signing_seed_hex is omitted, the test-only seed is used for unit tests only.
    """
    now = int(time.time())
    valid_until = now + (valid_days * 86400)

    payload: Dict[str, Any] = {
        "version": 2,
        "customer_id": customer_id,
        "plant_code": plant_code,
        "issued_at_ts": now,
        "valid_until_ts": valid_until,
        "valid_until_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(valid_until)),
        "allowed_docks": allowed_docks,
        "machine_fingerprint": machine_fingerprint,
        "product": "AutoBridge Enterprise Air-Gapped License",
    }

    seed_bytes = bytes.fromhex(signing_seed_hex or _TEST_ONLY_SEED_HEX)
    sig_hex = sign(seed_bytes, _canonical_bytes(payload)).hex()
    payload["alg"] = "Ed25519"
    payload["signature"] = sig_hex
    return payload


def activate_one_time_key(
    claim_key: str,
    endpoint_base: Optional[str] = None,
    guard: Optional[OfflineLicenseGuard] = None,
) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """
    Exchanges a billing-issued 1-time Claim Key once against the edge gatekeeper,
    binds it permanently to this machine's hardware fingerprint, verifies the returned
    Ed25519 home license, and saves it locally so the app runs offline thereafter.
    """
    cleaned = claim_key.strip()
    if not cleaned:
        return False, "Please paste your one-time license key.", None

    active_guard = guard or OfflineLicenseGuard(strict_home_lock=True)

    # Allow raw JSON home license paste ONLY if cryptographically signed by production key for this home PC
    if cleaned.startswith("{"):
        try:
            raw_lic = json.loads(cleaned)
        except json.JSONDecodeError:
            return False, "Malformed license key.", None
        ok, msg = active_guard.save_license(raw_lic)
        return (True, msg, raw_lic) if ok else (False, msg, None)

    base = (endpoint_base or DEFAULT_ACTIVATION_ENDPOINT).rstrip("/")
    url = f"{base}/api/license/activate"
    body = json.dumps({
        "key": cleaned,
        "machine_fingerprint": get_machine_fingerprint(),
    }).encode("utf-8")

    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "AutoBridgeLabs-Offline/2.0",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            resp_data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        try:
            detail = json.loads(err.read().decode("utf-8")).get("error")
        except Exception:
            detail = None
        return False, detail or f"Activation server refused key (HTTP {err.code}).", None
    except Exception as err:
        return False, f"Could not reach activation server ({base}): {err}. Connect briefly for 1-time activation.", None

    license_obj = resp_data.get("license")
    if not isinstance(license_obj, dict):
        return False, "Activation response did not return a signed home license.", None

    ok, msg = active_guard.save_license(license_obj)
    return (True, msg, license_obj) if ok else (False, msg, None)
