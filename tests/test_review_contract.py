"""Run with python -m unittest tests.test_review_contract -v. Node 18+ for JS parity."""
from pathlib import Path
import json
import shutil
import subprocess
import unittest

from autobridge.engine import AutoBridgeEngine
from autobridge.repair import AutoRepairEngine

ROOT = Path(__file__).resolve().parents[1]
CLEAN = (ROOT / "samples/ford_clean_shipment.edi").read_text(encoding="utf-8")
TRAP = (ROOT / "samples/ford_dock_rejection_trap.edi").read_text(encoding="utf-8")


def drop(segment):
    assert segment in CLEAN
    return CLEAN.replace(segment + "\n", "").replace("SE*20*", "SE*19*")


def batch(a, b):
    return "\n".join(a.splitlines()[:-2] + b.replace("0001~", "0002~").splitlines()[2:-2] +
                     ["GE*2*1~", CLEAN.splitlines()[-1]])


BOL = drop("REF*BM*BOL-987654~").replace("SHIP12345", "TEST90123")
DATES = CLEAN.replace("20261119", "20261231").replace("HL*1", "DTM*017*20261230~\nHL*1").replace("SE*20*", "SE*21*")
SE = CLEAN.replace("SE*20*", "SE*19*")
# These are expected sample findings, not trading-partner acceptance decisions.
CASES = [
    (CLEAN, []),
    (TRAP, ["FORD-003-MISSING-BOL", "FORD-008-PALLET-COUNT-MISMATCH", "FORD-018-INVALID-PART-QUALIFIER"]),
    (CLEAN.replace("PLT90*1", "PLT90*2"), ["FORD-008-PALLET-COUNT-MISMATCH"]),
    (BOL, ["FORD-003-MISSING-BOL"]),
    (SE, ["ENV_SE01_COUNT_MISMATCH"]),
    (drop("MAN*GM*1J000123456789012345~"), ["FORD-013-MISSING-PALLET-SERIAL"]),
    (CLEAN.replace("SN1**100", "SN1**0"), ["FORD-021-ZERO-QUANTITY"]),
    (CLEAN.replace("02*FXFW", "02*"), ["FORD-006-INVALID-SCAC"]),
    (CLEAN.replace("**BP*W", "**ZZ*W"), ["FORD-018-INVALID-PART-QUALIFIER"]),
    (CLEAN.replace("HL*4*3", "HL*4*9"), ["HL_ORPHAN_PARENT"]),
    (DATES, ["INVERTED_DATE"]),
    (batch(CLEAN, BOL), ["UNSUPPORTED_INPUT"]),
    (batch(BOL, CLEAN), ["UNSUPPORTED_INPUT"]),
    (drop("MAN*GM*3S000123456789012345~"), ["MISSING_CARTON_SERIAL"]),
    (CLEAN.replace("SN1**100", "SN1**80"), []),  # reference required for quantity comparison
    (CLEAN.replace("DTM*011*20261119", "DTM*011*20260229"), ["INVALID_DATE"]),
    (CLEAN.replace("ST*856", "ST*850"), ["UNSUPPORTED_INPUT"]),
    (CLEAN.replace("BSN*00", "BSN*01"), ["UNSUPPORTED_INPUT"]),
    (CLEAN.replace("GE*1*1", "GE*1*2"), ["ENV_GE_CONTROL_MISMATCH"]),
    (CLEAN.replace("SE*20*0001", "SE*20*9999"), ["ENV_SE02_CONTROL_MISMATCH"]),
    (CLEAN.replace("PLT90*1", "PLT90*0"), ["FORD-008-PALLET-COUNT-MISMATCH"]),
    (CLEAN.replace("PLT90*1", "PLT90*2").replace("\n", ""), ["FORD-008-PALLET-COUNT-MISMATCH"]),
    ("broken", ["INVALID_X12"]),
    (CLEAN.replace("IEA*1*000000001~", "IEA*1*000000001"), ["UNSUPPORTED_INPUT"]),
    (CLEAN.replace("004010~","005010~"), ["UNSUPPORTED_INPUT"]),
    (CLEAN.replace("~", "^").replace("*", "|"), []),
    (CLEAN.replace("~\n","\r\n").replace("~","\r\n"), []),
]


class ReviewContract(unittest.TestCase):
    def test_expected_rules_and_unchanged_input(self):
        for i, (edi, expected) in enumerate(CASES, start=1):
            with self.subTest(case=i):
                report = AutoBridgeEngine().audit(edi)
                self.assertEqual([v.rule_id for v in report.violations], expected)
                self.assertEqual(report.is_compliant, not expected)
                result = AutoRepairEngine().repair(edi)
                self.assertEqual(result["repaired_edi"], CLEAN if edi == SE else edi)
                self.assertEqual(result["status"], report.status)

    def test_preserve_whitespace_in_preview(self):
        for s in [SE.replace("\n", "\r\n"), SE.replace("\n",""), SE.replace("*","|"), "\ufeff"+SE]:
            self.assertEqual(AutoRepairEngine().repair(s)["repaired_edi"], s.replace("SE*19*","SE*20*").replace("SE|19|","SE|20|"))

    def test_unsupported_profiles_cannot_fall_back(self):
        for profile in ["GM-1724", "STELLANTIS-DESADV", "RETAIL_3PL", "FORD-UNKNOWN", ""]:
            r = AutoBridgeEngine(profile).audit(CLEAN)
            self.assertFalse(r.is_compliant)
            self.assertEqual(r.status, "unable_to_verify")
            self.assertEqual(r.oem_profile, profile)
            self.assertEqual(AutoRepairEngine(profile).repair(SE)["repaired_edi"], SE)

    @unittest.skipUnless(shutil.which("node"), "Install Node for cross-runtime parity testing")
    def test_studio_xray_and_python(self):
        for page in ["inspector", "xray"]:
            html = (ROOT / "ui" / (page + ".html")).read_text(encoding="utf-8")
            self.assertIn('src="xray_engine.js"', html)
            self.assertIn('src="check.js"', html)
        javascript = """
        const engine = require('./ui/xray_engine.js');
        const tests = JSON.parse(require('fs').readFileSync(0, 'utf8'));
        const results = tests.map(([text, profile]) => {
          const r = engine.analyzeAndRepair(text,profile);
          return [r.status,r.violations.map(v=>[v.rule_id,v.line]),r.repairedEdi];
        });
        process.stdout.write(JSON.stringify(results));"""
        tests = [(f, "FORD") for f, _ in CASES] + [(CLEAN, p) for p in ["GM", "STELLANTIS","RETAIL_3PL"]]
        observed = subprocess.run(["node","-e",javascript], cwd=ROOT, check=True, timeout=30,
                                  input=json.dumps(tests).encode(), stdout=subprocess.PIPE)
        for i, ((edi, key), js) in enumerate(zip(tests, json.loads(observed.stdout), strict=True), 1):
            with self.subTest(case=i):
                r = AutoBridgeEngine(key).audit(edi)
                self.assertEqual(js, [r.status, [[v.rule_id, v.line_number] for v in r.violations],
                                      AutoRepairEngine(key).repair(edi)["repaired_edi"]])
