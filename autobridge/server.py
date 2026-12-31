"""
AutoBridge - Enterprise Zero-Dependency HTTP & API Server
Serves static UI assets and exposes sub-millisecond AST audit, repair,
forensic batch analysis, offline licensing, and driver certificate endpoints.
"""

import sys
import os
import json
import time
import hashlib
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from urllib.parse import urlparse

# Ensure local autobridge package is on path
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

RESOURCE_ROOT = getattr(sys, "_MEIPASS", BASE_DIR)

from autobridge.engine import AutoBridgeEngine
from autobridge.repair import AutoRepairEngine
from autobridge.forensic import ForensicAuditor
from autobridge.core.integrity import verify_runtime_integrity
from autobridge.core.licensing import (
    OfflineLicenseGuard,
    PROD_ED25519_PUBLIC_KEY_HEX,
    activate_one_time_key,
    get_machine_fingerprint,
)


UI_DIR = os.path.join(RESOURCE_ROOT, "ui")
_OFFLINE_BLOCKED_PAGES = {
    "/pricing.html",
    "/activate.html",
    "/download.html",
    "/comparisons.html",
}


class AutoBridgeRequestHandler(SimpleHTTPRequestHandler):
    """
    HTTP Handler serving offline UI assets and enforcing home-locked licensing.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=UI_DIR, **kwargs)

    @staticmethod
    def _guard() -> OfflineLicenseGuard:
        return OfflineLicenseGuard(strict_home_lock=True)

    def _send_json(self, status: int, data: dict):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(json.dumps(data, indent=2).encode("utf-8"))

    def _require_license(self) -> bool:
        ok_int, int_msg = verify_runtime_integrity(
            public_key_hex=PROD_ED25519_PUBLIC_KEY_HEX,
            targets={
                "_require_license": AutoBridgeRequestHandler._require_license,
                "_guard": AutoBridgeRequestHandler._guard,
                "verify_payload": OfflineLicenseGuard.verify_payload,
                "verify_license": OfflineLicenseGuard.verify_license,
            },
        )
        if not ok_int:
            self._send_json(403, {"error": "INTEGRITY_VIOLATION", "message": int_msg})
            return False
        valid, msg, _ = self._guard().verify_license()
        if not valid:
            self._send_json(403, {"error": "LICENSE_REQUIRED", "message": msg})
            return False
        return True

    def _send_cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")

    def do_OPTIONS(self):
        self.send_response(204)
        self._send_cors_headers()
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)

        if parsed.path == "/api/health":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self._send_cors_headers()
            self.end_headers()
            resp = {
                "status": "healthy",
                "engine": "AutoBridge Core v1.0",
                "rulesets": ["FORD-AIAG-B10"],
                "ast_nodes_operational": True,
                "server_time_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            }
            self.wfile.write(json.dumps(resp).encode("utf-8"))
            return

        if parsed.path == "/api/status":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self._send_cors_headers()
            self.end_headers()
            
            guard = self._guard()
            valid, lic_msg, lic_data = guard.verify_license()
            
            resp = {
                "status": "OPERATIONAL" if valid else "LOCKED",
                "version": "2.0.0-industrial-airgap",
                "machine_fingerprint": get_machine_fingerprint(),
                "license": {
                    "active": valid,
                    "status": lic_msg,
                    "customer_id": lic_data.get("customer_id") if lic_data else "LOCKED",
                    "plant_code": lic_data.get("plant_code") if lic_data else "UNREGISTERED",
                    "valid_until": lic_data.get("valid_until_iso") if lic_data else None,
                    "allowed_docks": lic_data.get("allowed_docks", 0) if lic_data else 0
                },
                "oem_catalogs": ["FORD-AIAG-B10"]
            }
            self.wfile.write(json.dumps(resp, indent=2).encode("utf-8"))
            return

        if parsed.path == "/api/license":
            guard = self._guard()
            valid, msg, lic = guard.verify_license()
            self._send_json(200, {
                "valid": valid,
                "status": msg,
                "license_payload": lic,
                "machine_fingerprint": get_machine_fingerprint(),
            })
            return

        if parsed.path == "/api/diagnose":
            if not self._require_license():
                return
            diagnostics = {
                "system": "AutoBridge Core Brain",
                "version": "2.0.0-industrial",
                "status": "OPERATIONAL",
                "architecture": "Zero-Dependency ANSI X12 AST Parser & Graph Validator",
                "machine_fingerprint": get_machine_fingerprint()
            }
            self._send_json(200, diagnostics)
            return

        # Offline builds never serve web billing or download pages
        if parsed.path in _OFFLINE_BLOCKED_PAGES:
            self.send_error(404, "Billing pages are hosted online only.")
            return

        # Enforce hard Activation Gate on studio HTML routes before a home license exists
        if parsed.path in ("/", "/index.html", "/inspector.html", "/certificate.html"):
            valid, _, _ = self._guard().verify_license()
            target = None
            if not valid:
                target = "/locked.html"
            elif parsed.path in ("/", "/index.html"):
                target = "/inspector.html"
            if target:
                self.send_response(302)
                self.send_header("Location", target)
                self.end_headers()
                return

        # Default static file serving
        return super().do_GET()

    def do_POST(self):
        parsed = urlparse(self.path)

        if parsed.path == "/api/activate":
            self._handle_activate_key()
        elif parsed.path == "/api/license":
            self._handle_save_license()
        elif parsed.path == "/api/audit":
            if self._require_license():
                self._handle_audit()
        elif parsed.path == "/api/repair":
            if self._require_license():
                self._handle_repair()
        elif parsed.path == "/api/forensic":
            if self._require_license():
                self._handle_forensic()
        elif parsed.path == "/api/certificate":
            if self._require_license():
                self._handle_certificate()
        else:
            self.send_response(404)
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(b'{"error": "Not found"}')

    def _read_json_or_text_body(self):
        content_length = int(self.headers.get("Content-Length", 0))
        body_bytes = self.rfile.read(content_length)
        content_type = self.headers.get("Content-Type", "")

        edi_text = ""
        oem = "FORD"
        raw_json = None

        if "application/json" in content_type:
            try:
                raw_json = json.loads(body_bytes.decode("utf-8"))
                edi_text = raw_json.get("edi") or raw_json.get("payload") or raw_json.get("text") or ""
                oem = raw_json.get("oem", "FORD")
            except Exception:
                edi_text = body_bytes.decode("utf-8", errors="replace")
        else:
            edi_text = body_bytes.decode("utf-8", errors="replace")

        return edi_text, oem, raw_json

    def _handle_audit(self):
        start = time.perf_counter_ns()
        edi, profile, _ = self._read_json_or_text_body()
        if not isinstance(edi, str) or not edi.strip():
            return self._send_json(400, {"error": "Provide an X12 file."})
        report = AutoBridgeEngine(profile).audit(edi)
        result = report.to_dict()
        preview = AutoRepairEngine(profile).repair(edi)
        result.update(repaired_edi=preview["repaired_edi"], changes=preview["changes"],
                      changed_lines=preview["changed_lines"], preview_only=True,
                      elapsed_ms=(time.perf_counter_ns() - start) / 1_000_000)
        self._send_json(200, result)

    def _handle_repair(self):
        edi, profile, _ = self._read_json_or_text_body()
        if not isinstance(edi, str) or not edi.strip():
            return self._send_json(400, {"error": "Provide an X12 file."})
        self._send_json(200, AutoRepairEngine(profile).repair(edi))

    def _handle_forensic(self):
        """
        Executes batch forensic chargeback audit across multiple historical manifests.
        """
        _, _, raw_json = self._read_json_or_text_body()
        if not raw_json or "files" not in raw_json:
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(b'{"error": "Missing files array in payload"}')
            return

        import tempfile
        tmp_dir = tempfile.mkdtemp()
        written_files = []
        try:
            for item in raw_json["files"]:
                name = f"manifest_{len(written_files) + 1}.856"
                content = item.get("content", "")
                fp = os.path.join(tmp_dir, name)
                with open(fp, "w", encoding="utf-8") as f:
                    f.write(content)
                written_files.append(fp)

            company = raw_json.get("company", "Prospective Tier-1 Supplier")
            oem = raw_json.get("oem", "FORD-AIAG-B10")

            auditor = ForensicAuditor(oem_profile=oem)
            batch_res = auditor.audit_batch(written_files)
            md_report = auditor.generate_executive_markdown_report(batch_res, company_name=company)

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(json.dumps({
                "status": "success",
                "batch_result": batch_res,
                "markdown_report": md_report
            }, indent=2).encode("utf-8"))

        finally:
            import shutil
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def _handle_activate_key(self):
        """
        Exchanges a pasted 1-time billing key once to lock this device as its home.
        """
        _, _, raw_json = self._read_json_or_text_body()
        claim_key = (raw_json or {}).get("key", "") if isinstance(raw_json, dict) else ""
        ok, msg, lic_data = activate_one_time_key(claim_key, guard=self._guard())
        status = 200 if ok else 403
        self._send_json(status, {
            "valid": ok,
            "status": msg,
            "error": None if ok else msg,
            "license": lic_data,
            "machine_fingerprint": get_machine_fingerprint(),
        })

    def _handle_save_license(self):
        """
        Validates an uploaded home-locked license payload before storing it locally.
        """
        _, _, raw_json = self._read_json_or_text_body()
        if not isinstance(raw_json, dict):
            self._send_json(400, {"error": "Missing JSON license payload"})
            return

        valid, msg = self._guard().save_license(raw_json)
        self._send_json(200 if valid else 403, {
            "saved": valid,
            "valid": valid,
            "status": msg,
            "license": raw_json if valid else None,
        })

    def _handle_certificate(self):
        edi, profile, _ = self._read_json_or_text_body()
        if not isinstance(edi, str) or not edi.strip():
            return self._send_json(400, {"error": "A checked shipment is required."})
        report = AutoBridgeEngine(profile).audit(edi)
        if report.status != "checks_passed":
            return self._send_json(422, report.to_dict())
        summary = report.shipment_summary
        self._send_json(200, {
            "status": "checks_passed", "scope": "Internal file review only",
            "sha256": hashlib.sha256(edi.encode("utf-8")).hexdigest().upper(),
            "bol": summary.bill_of_lading, "carrier": summary.carrier_scac,
            "ship_to": summary.ship_to_code,
            "issued_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        })


def bind_server(port: int = 8085, host: str = "127.0.0.1") -> ThreadingHTTPServer:
    """Bind the offline AutoBridge HTTP server, falling back to an ephemeral port if taken."""
    try:
        return ThreadingHTTPServer((host, port), AutoBridgeRequestHandler)
    except OSError:
        return ThreadingHTTPServer((host, 0), AutoBridgeRequestHandler)


def run_server(port: int = 8085, host: str = "127.0.0.1"):
    server = bind_server(port=port, host=host)
    actual_port = server.server_address[1]
    print(f"AutoBridge Offline Server listening on http://{host}:{actual_port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down server.")
        server.shutdown()


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8085
    run_server(port)
