"""
Unit tests for AutoBridge Asymmetric Ed25519 Offline Home Licensing Engine.
"""

import json
import os
import shutil
import tempfile
import unittest

from autobridge.core.ed25519 import derive_public_key, sign, verify
from autobridge.core.licensing import (
    OfflineLicenseGuard,
    PROD_ED25519_PUBLIC_KEY_HEX,
    generate_license_payload,
    get_machine_fingerprint,
    test_public_key_hex,
)


class TestLicensing(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.license_path = os.path.join(self.test_dir, "autobridge.license")
        self.state_dir = os.path.join(self.test_dir, "state")
        self.test_pub = test_public_key_hex()

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_machine_fingerprint(self):
        fp = get_machine_fingerprint()
        self.assertIsInstance(fp, str)
        self.assertEqual(len(fp), 16)

    def test_rfc8032_ed25519_roundtrip_and_tamper(self):
        seed = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
        pub = derive_public_key(seed)
        # RFC 8032 TV1 public key check
        self.assertEqual(pub.hex(), "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
        msg = b"autobridge-home-license-test"
        sig = sign(seed, msg)
        self.assertTrue(verify(pub, msg, sig))
        self.assertFalse(verify(pub, msg + b"x", sig))

    def test_valid_license_generation_and_verification(self):
        fp = get_machine_fingerprint()
        payload = generate_license_payload(
            customer_id="henniges-dearborn-04",
            plant_code="US-MI-48126",
            valid_days=30,
            machine_fingerprint=fp,
            allowed_docks=6,
        )
        with open(self.license_path, "w", encoding="utf-8") as f:
            json.dump(payload, f)

        guard = OfflineLicenseGuard(
            self.license_path,
            self.state_dir,
            public_key_hex=self.test_pub,
            strict_home_lock=True,
        )
        valid, msg, lic_data = guard.verify_license()
        self.assertTrue(valid, msg)
        self.assertEqual(msg, "LICENSE_ACTIVE")
        self.assertEqual(lic_data["customer_id"], "henniges-dearborn-04")

    def test_test_seed_rejected_by_production_public_key(self):
        payload = generate_license_payload("forged", "US-MI-48126", machine_fingerprint=get_machine_fingerprint())
        with open(self.license_path, "w", encoding="utf-8") as f:
            json.dump(payload, f)

        prod_guard = OfflineLicenseGuard(
            self.license_path,
            self.state_dir,
            public_key_hex=PROD_ED25519_PUBLIC_KEY_HEX,
            strict_home_lock=True,
        )
        valid, msg, _ = prod_guard.verify_license()
        self.assertFalse(valid)
        self.assertIn("signature validation failed", msg)

    def test_other_device_fingerprint_and_any_device_rejected_in_strict_home_mode(self):
        for bad_fp in ["DEADBEEF12345678", "ANY_DEVICE"]:
            payload = generate_license_payload("magna-troy", "US-MI-48083", machine_fingerprint=bad_fp)
            with open(self.license_path, "w", encoding="utf-8") as f:
                json.dump(payload, f)
            guard = OfflineLicenseGuard(
                self.license_path,
                self.state_dir,
                public_key_hex=self.test_pub,
                strict_home_lock=True,
            )
            valid, _, _ = guard.verify_license()
            self.assertFalse(valid, bad_fp)

    def test_tampered_signature_fails(self):
        payload = generate_license_payload("magna-troy", "US-MI-48083", machine_fingerprint=get_machine_fingerprint())
        payload["allowed_docks"] = 999
        with open(self.license_path, "w", encoding="utf-8") as f:
            json.dump(payload, f)

        guard = OfflineLicenseGuard(self.license_path, self.state_dir, public_key_hex=self.test_pub)
        valid, msg, _ = guard.verify_license()
        self.assertFalse(valid)
        self.assertIn("signature validation failed", msg)

    def test_expired_license_fails(self):
        payload = generate_license_payload("visteon", "US-MI-48111", valid_days=-10, machine_fingerprint=get_machine_fingerprint())
        with open(self.license_path, "w", encoding="utf-8") as f:
            json.dump(payload, f)

        guard = OfflineLicenseGuard(self.license_path, self.state_dir, public_key_hex=self.test_pub)
        valid, msg, _ = guard.verify_license()
        self.assertFalse(valid)
        self.assertIn("License expired", msg)


if __name__ == "__main__":
    unittest.main()
