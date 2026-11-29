import json
import os
import subprocess
import sys
import tempfile
import unittest

from autobridge.core.integrity import verify_runtime_integrity
from autobridge.shield.harden import harden_project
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
from autobridge.shield.self_seal import (
    SELF_DIGEST_PLACEHOLDER,
    finalize_self_seal_bytes,
    verify_self_sealed_bytes,
)


class TestAutoBridgeShield(unittest.TestCase):
    def test_mba_identities_and_xor_strings(self):
        rng = SeededPrng("shield-unit-test")
        for m in (3, 17, 0x85EBCA6B, 0xFFFFFFFF):
            inv = mod_inverse_u32(m)
            self.assertEqual((m * inv) & 0xFFFFFFFF, 1)

        for _ in range(30):
            f_py = mba_opaque_false_py(rng, "k")
            t_py = mba_opaque_true_py(rng, "k")
            for val in (0, 1, 42, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFF, -9):
                self.assertFalse(eval(f_py, {"k": val}))
                self.assertTrue(eval(t_py, {"k": val}))

        sample = "PROD_SECRET_URL_https://edge.workers.dev"
        self.assertEqual(eval(encode_py_string_xor(sample, rng)), sample)

        # Validate JS MBA + XOR expressions under Node if installed
        jf = mba_opaque_false_js(rng, "k")
        jt = mba_opaque_true_js(rng, "k")
        jx = encode_js_string_xor(sample, rng)
        try:
            proc = subprocess.run(
                [
                    "node",
                    "-e",
                    (
                        f"for (const k of [0,1,42,0x7fffffff,0x80000000,-9]) "
                        f"{{ if ({jf} !== false || {jt} !== true) process.exit(2); }} "
                        f"if ({jx} !== {json.dumps(sample)}) process.exit(3);"
                    ),
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
        except FileNotFoundError:
            pass

    def test_canonical_self_seal_detects_one_byte_tamper(self):
        template = (
            f'header = "autobridge"\n'
            f'_SELF_DIGEST_EXPECTED = "{SELF_DIGEST_PLACEHOLDER}"\n'
            f'tail = "ok"\n'
        ).encode("utf-8")
        sealed, applied, digest = finalize_self_seal_bytes(template)
        self.assertTrue(applied)
        self.assertIsNotNone(digest)
        self.assertTrue(verify_self_sealed_bytes(sealed, digest))

        tampered = sealed.replace(b'"ok"', b'"no"')
        self.assertFalse(verify_self_sealed_bytes(tampered, digest))

    def test_unsealed_dev_tree_soft_passes(self):
        ok, status = verify_runtime_integrity()
        self.assertTrue(ok)
        self.assertEqual(status, "DEV_UNSEALED")

    def test_harden_project_masks_strings_weaves_ast_and_blocks_cloning_tamper(self):
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = os.path.join(tmpdir, "shielded")
            report = harden_project(repo_root, out_dir, seed="e2e-shield-seed", offline_ui=True)
            self.assertGreater(report["python_files_hardened"], 10)
            self.assertGreater(report["total_strings_masked"], 5)
            self.assertGreater(report["total_defs_woven"], 40)

            # 1. Billing pages stripped in offline UI build
            self.assertFalse(os.path.exists(os.path.join(out_dir, "ui", "pricing.html")))
            self.assertTrue(os.path.exists(os.path.join(out_dir, "ui", "locked.html")))

            # 2. Sensitive static strings are NOT plaintext in hardened licensing.py / edge_trial.js
            with open(os.path.join(out_dir, "autobridge", "core", "licensing.py"), "r", encoding="utf-8") as fh:
                lic_text = fh.read()
            self.assertNotIn("3e9075d8547ff928f9ff9a84fd83a2fcf5b824912fffdf44d118c2f5205661ce", lic_text)
            self.assertNotIn("LICENSE_ACTIVE", lic_text)
            with open(os.path.join(out_dir, "ui", "edge_trial.js"), "r", encoding="utf-8") as fh:
                js_text = fh.read()
            self.assertNotIn("workers.dev", js_text)

            # 3. Shielded build runs EDI engine & verifies integrity cleanly
            ok_script = (
                "import json; "
                "from autobridge.core.integrity import verify_runtime_integrity; "
                "from autobridge.core.licensing import OfflineLicenseGuard, PROD_ED25519_PUBLIC_KEY_HEX; "
                "from autobridge.server import AutoBridgeRequestHandler; "
                "from autobridge.engine import AutoBridgeEngine; "
                "ok, msg = verify_runtime_integrity(PROD_ED25519_PUBLIC_KEY_HEX, {"
                "'verify_payload': OfflineLicenseGuard.verify_payload, "
                "'verify_license': OfflineLicenseGuard.verify_license, "
                "'_require_license': AutoBridgeRequestHandler._require_license, "
                "'_guard': AutoBridgeRequestHandler._guard}); "
                "eng = AutoBridgeEngine('FORD-AIAG-B10'); "
                "edi = 'ISA*00*          *00*          *ZZ*SUPPLIER       *01*FORDMOTOR      *261119*1400*U*00401*000000001*0*P*>~\\n"
                "GS*SH*SUPPLIER*FORDMOTOR*20261119*1400*1*X*004010~\\nST*856*0001~\\nBSN*00*SHIP1*20261119*1400~\\nSE*3*0001~\\nGE*1*1~\\nIEA*1*000000001~'; "
                "rep = eng.audit(edi); "
                "print(json.dumps({'ok': ok, 'msg': msg, 'critical': rep.critical_errors}))"
            )
            ok_proc = subprocess.run(
                [sys.executable, "-c", ok_script],
                cwd=out_dir,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(ok_proc.returncode, 0, ok_proc.stderr)
            res = json.loads(ok_proc.stdout.strip())
            self.assertTrue(res["ok"])
            self.assertEqual(res["msg"], "INTEGRITY_VERIFIED")

            # 4. Cloning/patching tamper check: modify 1 byte in shielded server.py -> fail closed
            srv_path = os.path.join(out_dir, "autobridge", "server.py")
            with open(srv_path, "a", encoding="utf-8") as fh:
                fh.write("\n# cloned-bypass-attempt\n")

            tamper_script = (
                "from autobridge.core.integrity import verify_runtime_integrity; "
                "from autobridge.core.licensing import PROD_ED25519_PUBLIC_KEY_HEX; "
                "ok, msg = verify_runtime_integrity(PROD_ED25519_PUBLIC_KEY_HEX); "
                "print(ok, msg)"
            )
            bad_proc = subprocess.run(
                [sys.executable, "-c", tamper_script],
                cwd=out_dir,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(bad_proc.returncode, 0, bad_proc.stderr)
            self.assertTrue(bad_proc.stdout.startswith("False TAMPER_DETECTED:"))
