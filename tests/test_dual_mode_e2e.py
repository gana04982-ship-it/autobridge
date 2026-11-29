import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import HTTPServer
from unittest import mock

from autobridge.core.licensing import OfflineLicenseGuard, get_machine_fingerprint
from autobridge.server import AutoBridgeRequestHandler


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _QuietHandler(AutoBridgeRequestHandler):
    def log_message(self, format, *args):
        pass


def _http_call(url: str, method: str = "GET", payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(_NoRedirect())
    try:
        with opener.open(req, timeout=5) as resp:
            return resp.status, dict(resp.headers), resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read().decode("utf-8", errors="replace")
            return exc.code, dict(exc.headers), body
        finally:
            exc.close()


class TestDualModeEndToEnd(unittest.TestCase):
    def test_offline_gate_blocks_unlicensed_and_unlocks_on_home_license(self):
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        edi_text = (
            "ISA*00*          *00*          *ZZ*SUPPLIER       *01*FORDMOTOR      *261119*1400*U*00401*000000001*0*P*>~\n"
            "GS*SH*SUPPLIER*FORDMOTOR*20261119*1400*1*X*004010~\n"
            "ST*856*0001~\n"
            "BSN*00*SHIP99999*20261119*1400~\n"
            "DTM*011*20261119*1400~\n"
            "HL*1**S~\n"
            "MEA*PD*G*1500*LB~\n"
            "TD1*PLT90*2~\n"
            "TD5*B*02*FXFW*M~\n"
            "N1*ST*FORD DEARBORN TRUCK*92*00123~\n"
            "N1*SF*SUPPLIER DETROIT PLANT*92*99887~\n"
            "HL*2*1*O~\n"
            "PRF*PO-887766~\n"
            "HL*3*2*T~\n"
            "MAN*GM*1J000123456789012345~\n"
            "HL*4*3*P~\n"
            "MAN*GM*3S000123456789012345~\n"
            "HL*5*4*I~\n"
            "LIN**ZZ*W300-84920-AA~\n"
            "SN1**100*EA~\n"
            "SE*19*0001~\n"
            "GE*1*1~\n"
            "IEA*1*000000001~"
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            sample_edi = os.path.join(tmpdir, "sample.edi")
            with open(sample_edi, "w", encoding="utf-8") as fh:
                fh.write(edi_text)
            env_patch = {"LOCALAPPDATA": tmpdir, "HOME": tmpdir}
            with mock.patch.dict(os.environ, env_patch, clear=False):
                server = HTTPServer(("127.0.0.1", 0), _QuietHandler)
                port = server.server_address[1]
                t = threading.Thread(target=server.serve_forever, daemon=True)
                t.start()
                try:
                    base = f"http://127.0.0.1:{port}"

                    # 1. Unlicensed UI redirects to /locked.html
                    code, headers, _ = _http_call(f"{base}/")
                    self.assertEqual(code, 302)
                    self.assertEqual(headers.get("Location"), "/locked.html")

                    # 2. Billing & web-only pages are stripped/blocked (404) in offline mode
                    for blocked in ("/pricing.html", "/activate.html", "/download.html", "/comparisons.html"):
                        bcode, _, _ = _http_call(f"{base}{blocked}")
                        self.assertEqual(bcode, 404, f"Expected 404 on {blocked}")

                    # 3. edge_trial.js is served
                    jcode, _, _ = _http_call(f"{base}/edge_trial.js")
                    self.assertEqual(jcode, 200)

                    # 4. Unlicensed API refuses EDI audit
                    acode, _, abody = _http_call(
                        f"{base}/api/audit",
                        method="POST",
                        payload={"edi": edi_text, "oem": "FORD-AIAG-B10"},
                    )
                    self.assertEqual(acode, 403)
                    self.assertIn("LICENSE_REQUIRED", abody)

                    # 5. Simulate Cloudflare Worker + 1-time key -> home-locked Ed25519 license
                    node_bin = shutil.which("node")
                    if node_bin:
                        secrets_path = os.path.join(repo_root, ".edge_secrets.local.json")
                        worker_url = "file:///" + os.path.join(repo_root, "edge_worker", "src", "worker.js").replace("\\", "/")
                        machine_fp = get_machine_fingerprint()
                        node_script = """
import fs from "node:fs";
import crypto from "node:crypto";
import worker from WORKER_URL;

const kv = new Map();
const env = {
  AUTOBRIDGE_KV: {
    async get(k, type) {
      const v = kv.get(k);
      if (v === undefined) return null;
      return type === "json" ? JSON.parse(v) : v;
    },
    async put(k, v) { kv.set(k, v); }
  },
  BILLING_ISSUE_SECRET: "test-billing-secret",
  ED25519_PRIVATE_PKCS8_PEM: "",
};

let pubHex = "";
if (fs.existsSync(SECRETS_PATH)) {
  const s = JSON.parse(fs.readFileSync(SECRETS_PATH, "utf8"));
  env.ED25519_PRIVATE_PKCS8_PEM = s.ed25519_private_pkcs8_pem;
  env.BILLING_ISSUE_SECRET = s.billing_issue_secret;
  pubHex = s.ed25519_public_hex;
} else {
  const { publicKey, privateKey } = crypto.generateKeyPairSync("ed25519");
  env.ED25519_PRIVATE_PKCS8_PEM = privateKey.export({ type: "pkcs8", format: "pem" });
  const spki = publicKey.export({ type: "spki", format: "der" });
  pubHex = spki.subarray(spki.length - 32).toString("hex");
}

async function call(path, method = "GET", body = null, headers = {}) {
  const req = new Request("https://edge.local" + path, {
    method,
    headers: { "CF-Connecting-IP": headers.ip || "203.0.113.10", "Content-Type": "application/json", ...headers },
    body: body ? JSON.stringify(body) : undefined,
  });
  const res = await worker.fetch(req, env);
  return { status: res.status, data: await res.json() };
}

// A. IP Trial 3 files + 4th blocked
const f1 = await call("/api/trial/consume", "POST", { kind: "file" });
const f2 = await call("/api/trial/consume", "POST", { kind: "file" });
const f3 = await call("/api/trial/consume", "POST", { kind: "file" });
const f4 = await call("/api/trial/consume", "POST", { kind: "file" });
// B. IP Trial 3 certs + 4th blocked
const c1 = await call("/api/trial/consume", "POST", { kind: "certificate" });
const c2 = await call("/api/trial/consume", "POST", { kind: "certificate" });
const c3 = await call("/api/trial/consume", "POST", { kind: "certificate" });
const c4 = await call("/api/trial/consume", "POST", { kind: "certificate" });
// C. Billing issue -> 1-time key -> activate PC1 -> reject PC2 reuse
const issued = await call("/api/billing/issue", "POST", { plan: "Production Firewall", valid_days: 365 }, {
  Authorization: "Bearer " + env.BILLING_ISSUE_SECRET,
});
const act1 = await call("/api/license/activate", "POST", {
  key: issued.data.key,
  machine_fingerprint: MACHINE_FP,
});
const act2 = await call("/api/license/activate", "POST", {
  key: issued.data.key,
  machine_fingerprint: "OTHER_DEVICE_FP_02",
});

console.log(JSON.stringify({
  pubHex,
  fileStatuses: [f1.status, f2.status, f3.status, f4.status],
  certStatuses: [c1.status, c2.status, c3.status, c4.status],
  issuedStatus: issued.status,
  act1Status: act1.status,
  act2Status: act2.status,
  license: act1.data.license,
}));
""".replace("WORKER_URL", json.dumps(worker_url)).replace("SECRETS_PATH", json.dumps(secrets_path)).replace("MACHINE_FP", json.dumps(machine_fp))

                        proc = subprocess.run(
                            [node_bin, "--input-type=module", "-e", node_script],
                            capture_output=True,
                            text=True,
                            timeout=15,
                        )
                        self.assertEqual(proc.returncode, 0, proc.stderr)
                        edge_out = json.loads(proc.stdout)

                        self.assertEqual(edge_out["fileStatuses"], [200, 200, 200, 403])
                        self.assertEqual(edge_out["certStatuses"], [200, 200, 200, 403])
                        self.assertEqual(edge_out["issuedStatus"], 200)
                        self.assertEqual(edge_out["act1Status"], 200)
                        self.assertEqual(edge_out["act2Status"], 409)

                        lic = edge_out["license"]
                        # Verify with matching key against local OfflineLicenseGuard
                        guard = OfflineLicenseGuard(
                            public_key_hex=edge_out["pubHex"],
                            strict_home_lock=True,
                        )
                        valid, msg, parsed = guard.verify_payload(lic)
                        self.assertTrue(valid, msg)
                        self.assertEqual(parsed["machine_fingerprint"], machine_fp)

                        # When local prod secrets exist, test unlocking the live server via POST /api/license
                        if os.path.exists(secrets_path):
                            scode, _, sbody = _http_call(
                                f"{base}/api/license",
                                method="POST",
                                payload=lic,
                            )
                            self.assertEqual(scode, 200, sbody)

                            # `/` now unlocks -> `/inspector.html` (`200`), `/api/audit` works (`200`), `/pricing.html` STILL 404
                            gcode, gheaders, _ = _http_call(f"{base}/")
                            self.assertEqual(gcode, 302)
                            self.assertEqual(gheaders.get("Location"), "/inspector.html")
                            icode, _, _ = _http_call(f"{base}/inspector.html")
                            self.assertEqual(icode, 200)
                            okcode, _, _ = _http_call(
                                f"{base}/api/audit",
                                method="POST",
                                payload={"edi": edi_text, "oem": "FORD-AIAG-B10"},
                            )
                            self.assertEqual(okcode, 200)
                            repcode, _, repbody = _http_call(
                                f"{base}/api/repair",
                                method="POST",
                                payload={"edi": edi_text, "oem": "FORD-AIAG-B10"},
                            )
                            self.assertEqual(repcode, 200)
                            self.assertIn("repaired_edi", repbody)
                            csscode, _, _ = _http_call(f"{base}/styles.css")
                            self.assertEqual(csscode, 200)
                            pcode, _, _ = _http_call(f"{base}/pricing.html")
                            self.assertEqual(pcode, 404)
                finally:
                    server.shutdown()
                    server.server_close()

            # 6. CLI fails closed without a license
            with tempfile.TemporaryDirectory() as empty_cli_dir:
                cli_env = dict(os.environ, LOCALAPPDATA=empty_cli_dir, HOME=empty_cli_dir)
                cli_proc = subprocess.run(
                    [sys.executable, "-m", "autobridge.cli", "audit", sample_edi],
                    cwd=repo_root,
                    env=cli_env,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                self.assertEqual(cli_proc.returncode, 3, cli_proc.stderr)
                self.assertIn("LICENSE REQUIRED", cli_proc.stderr)
