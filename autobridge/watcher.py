"""Read-only monitoring. The input and outbound folders never receive writes."""
import hashlib
import json
import logging
from pathlib import Path
import time

from autobridge.core.safety import atomic_write_file
from autobridge.engine import AutoBridgeEngine, PROFILE

logger = logging.getLogger("AutoBridgeWatcher")


class FolderWatcherDaemon:
    """Review copies and write local JSON findings only. Never relay a shipment."""

    def __init__(self, in_dir, out_dir, archive_dir=None, quarantine_dir=None,
                 oem_profile=PROFILE, poll_interval_sec=0.5):
        self.in_dir = Path(in_dir).resolve()
        self.out_dir = Path(out_dir).resolve()  # legacy parameter, never a destination
        self.reviews = (Path(archive_dir or self.in_dir.parent / "archive") / "reviews").resolve()
        for folder in [self.in_dir, self.out_dir]:
            if folder == self.reviews or folder in self.reviews.parents:
                raise ValueError("Keep the review archive outside input and outbound folders.")
        self.in_dir.mkdir(parents=True, exist_ok=True)
        self.reviews.mkdir(parents=True, exist_ok=True)
        self.engine = AutoBridgeEngine(oem_profile)
        self.poll_interval = poll_interval_sec
        self._running = False
        self._seen = {}

    def process_file(self, file_path):
        source = Path(file_path)
        if source.is_symlink() or source.parent.resolve() != self.in_dir:
            return False
        try:
            info = source.stat()
            token = info.st_size, info.st_mtime_ns, info.st_ino
            if self._seen.get(source) == token:
                return False
            data = source.read_bytes()
            if len(data) != info.st_size or source.stat().st_mtime_ns != info.st_mtime_ns:
                return False
            try:
                result = self.engine.audit(data.decode("utf-8")).to_dict()
                codes = [v["rule_id"] for v in result["violations"]]
                status = result["status"]
            except (ValueError, UnicodeError):
                codes, status = ["UNREADABLE_INPUT"], "unable_to_verify"
            digest = hashlib.sha256(data).hexdigest()
            record = {"status": status, "rule_ids": codes, "source_sha256": digest,
                      "profile": self.engine.oem_profile, "dispatched": False}
            name = f"{source.name}.{digest[:16]}.json"
            atomic_write_file(str(self.reviews / name), json.dumps(record, indent=2))
            self._seen[source] = token
            return True
        except Exception:
            logger.exception("Review failed. Source retained, nothing dispatched.")
            return False

    def run_once(self):
        sources = {p for p in self.in_dir.iterdir()
                   if p.is_file() and p.suffix.lower() in {".856", ".edi", ".x12", ".txt"}}
        self._seen = {p: v for p, v in self._seen.items() if p in sources}
        return sum(self.process_file(p) for p in sorted(sources))

    def start(self, max_iterations=None):
        self._running = True
        logger.info("Read-only review active. No outbound dispatch.")
        try:
            iteration = 0
            while self._running:
                self.run_once()
                iteration += 1
                if max_iterations and iteration >= max_iterations:
                    break
                time.sleep(self.poll_interval)
        except KeyboardInterrupt:
            pass
        finally:
            self.stop()

    def stop(self):
        self._running = False
