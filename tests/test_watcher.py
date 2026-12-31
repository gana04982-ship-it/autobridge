"""
Integration tests for AutoBridge Folder-Watcher Sidecar Daemon.
"""

import os
import shutil
import tempfile
import unittest

from autobridge.watcher import FolderWatcherDaemon


SAMPLE_DEFECTIVE = """ISA*00*          *00*          *ZZ*SUPPLIER       *ZZ*FORD           *261122*0915*U*00401*000000001*0*T*:~
GS*SH*SUPPLIER*FORD*20261122*0915*1*X*004010~
ST*856*0001~
BSN*00*ADV-10492*20261122*0915~
HL*1**S~
TD1*PLT90*2****G*1200*LB~
HL*2*1*O~
PRF*PO-1001~
HL*3*2*T~
HL*4*3*I~
LIN*1*BP*9L3Z-100-A~
SN1**50*EA~
SE*12*0001~
GE*1*1~
IEA*1*000000001~"""


class TestWatcherDaemon(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.in_dir = os.path.join(self.test_dir, "incoming")
        self.out_dir = os.path.join(self.test_dir, "ready")
        self.archive_dir = os.path.join(self.test_dir, "archive")
        self.quarantine_dir = os.path.join(self.test_dir, "quarantine")

        self.daemon = FolderWatcherDaemon(
            in_dir=self.in_dir,
            out_dir=self.out_dir,
            archive_dir=self.archive_dir,
            quarantine_dir=self.quarantine_dir,
            oem_profile="FORD-AIAG-B10"
        )

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_review_keeps_original_and_never_dispatches(self):
        from pathlib import Path
        import json
        source = Path(self.in_dir, "shipment_01.856")
        source.write_bytes(SAMPLE_DEFECTIVE.encode())
        self.assertEqual(self.daemon.run_once(), 1)
        self.assertEqual(self.daemon.run_once(), 0)
        self.assertEqual(source.read_bytes(), SAMPLE_DEFECTIVE.encode())
        self.assertFalse(Path(self.out_dir, source.name).exists())
        records = list(Path(self.archive_dir, "reviews").glob("*.json"))
        self.assertEqual(len(records), 1)
        review = json.loads(records[0].read_text())
        self.assertFalse(review["dispatched"])
        self.assertNotEqual(review["status"], "checks_passed")

    def test_garbage_and_clean_files_stay_in_place(self):
        from pathlib import Path
        clean = Path(__file__).parents[1] / "samples" / "ford_clean_shipment.edi"
        for data in [b"not a file", b"", b"\xff", clean.read_bytes()]:
            file = Path(self.in_dir, "input.856")
            file.write_bytes(data)
            self.assertEqual(self.daemon.run_once(), 1)
            self.assertEqual(data, file.read_bytes())
            self.assertFalse(Path(self.out_dir, file.name).exists())

    def test_bad_destination_rejected(self):
        with self.assertRaises(ValueError):
            FolderWatcherDaemon(self.in_dir, self.out_dir, archive_dir=self.out_dir)
