"""
AutoBridge Build-Time Counter-Clone & Counter-REA Hardening Runner.

Staged pipeline (never mutates readable git source files in-place):
  1. Mirrors `autobridge/` and `ui/` into `--out` (optionally stripping online billing
     assets when building the offline `AutoBridgeLabs.exe`).
  2. Applies `harden_python_source` across app modules and `harden_js_source` to `ui/edge_trial.js`.
  3. Launches an isolated Python subprocess from `--out` to compute the true post-hardening
     public-key hash + critical function bytecode commitments (`_RUNTIME_PIN_JSON`).
  4. Records sealed SHA-256 hashes of critical files into `_SEALED_FILES_JSON`.
  5. Runs canonical zero-slot self-seal (`finalize_self_seal_bytes`) LAST on `integrity.py`.
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from typing import Any, Dict, List

from autobridge.shield.python_shield import harden_js_source, harden_python_source
from autobridge.shield.self_seal import finalize_self_seal_bytes


_OFFLINE_ONLY_REMOVE = (
    "pricing.html",
    "activate.html",
    "download.html",
    "comparisons.html",
    "index.html",
)

_SEALED_REL_PATHS = (
    "autobridge/core/ed25519.py",
    "autobridge/core/licensing.py",
    "autobridge/server.py",
    "autobridge/cli.py",
    "ui/edge_trial.js",
    "ui/locked.html",
    "ui/styles.css",
)


def _compute_shielded_pin(out_dir: str) -> Dict[str, Any]:
    """Computes bytecode + public-key commitment inside an isolated subprocess on `out_dir`."""
    probe = (
        "import json; "
        "from autobridge.core.integrity import compute_runtime_pin; "
        "from autobridge.core.licensing import OfflineLicenseGuard, PROD_ED25519_PUBLIC_KEY_HEX; "
        "from autobridge.server import AutoBridgeRequestHandler; "
        "pin = compute_runtime_pin(PROD_ED25519_PUBLIC_KEY_HEX, {"
        "'verify_payload': OfflineLicenseGuard.verify_payload, "
        "'verify_license': OfflineLicenseGuard.verify_license, "
        "'_require_license': AutoBridgeRequestHandler._require_license, "
        "'_guard': AutoBridgeRequestHandler._guard"
        "}); "
        "print(json.dumps(pin))"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=out_dir,
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    return json.loads(proc.stdout.strip())


def harden_project(
    src_dir: str,
    out_dir: str,
    seed: str = "autobridge-prod-shield-v1",
    offline_ui: bool = True,
) -> Dict[str, Any]:
    """Hardens and seals a clean build copy of AutoBridge into `out_dir`."""
    src_abs = os.path.abspath(src_dir)
    out_abs = os.path.abspath(out_dir)
    if os.path.normcase(src_abs) == os.path.normcase(out_abs):
        raise ValueError("out_dir must differ from src_dir to avoid mutating source tree")

    if os.path.exists(out_abs):
        shutil.rmtree(out_abs)
    os.makedirs(out_abs, exist_ok=True)

    # Copy runtime packages + UI + samples
    shutil.copytree(
        os.path.join(src_abs, "autobridge"),
        os.path.join(out_abs, "autobridge"),
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "shield"),
    )
    shutil.copytree(
        os.path.join(src_abs, "ui"),
        os.path.join(out_abs, "ui"),
    )
    samples_src = os.path.join(src_abs, "samples")
    if os.path.isdir(samples_src):
        shutil.copytree(samples_src, os.path.join(out_abs, "samples"))

    if offline_ui:
        ui_out = os.path.join(out_abs, "ui")
        for fname in _OFFLINE_ONLY_REMOVE:
            fpath = os.path.join(ui_out, fname)
            if os.path.exists(fpath):
                os.remove(fpath)
        errors_dir = os.path.join(ui_out, "errors")
        if os.path.isdir(errors_dir):
            shutil.rmtree(errors_dir)

    py_stats: List[Dict[str, Any]] = []
    ab_out = os.path.join(out_abs, "autobridge")
    for root, _, files in os.walk(ab_out):
        for fname in sorted(files):
            if not fname.endswith(".py"):
                continue
            full_path = os.path.join(root, fname)
            rel = os.path.relpath(full_path, out_abs).replace("\\", "/")
            if rel == "autobridge/core/integrity.py":
                continue
            with open(full_path, "r", encoding="utf-8") as fh:
                raw = fh.read()
            hardened, stats = harden_python_source(raw, seed=seed, module_name=rel)
            with open(full_path, "w", encoding="utf-8", newline="") as fh:
                fh.write(hardened)
            py_stats.append({"file": rel, **stats})

    edge_js_path = os.path.join(out_abs, "ui", "edge_trial.js")
    js_stats = {}
    if os.path.isfile(edge_js_path):
        with open(edge_js_path, "r", encoding="utf-8") as fh:
            js_raw = fh.read()
        js_hardened, js_stats = harden_js_source(js_raw, seed=seed, asset_name="ui/edge_trial.js")
        with open(edge_js_path, "w", encoding="utf-8", newline="") as fh:
            fh.write(js_hardened)

    # Seal hashes of the post-hardened files + runtime pin
    sealed_hashes: Dict[str, str] = {}
    for rel in _SEALED_REL_PATHS:
        target_file = os.path.join(out_abs, rel)
        if os.path.isfile(target_file):
            with open(target_file, "rb") as fh:
                sealed_hashes[rel] = hashlib.sha256(fh.read()).hexdigest()

    pin = _compute_shielded_pin(out_abs)

    integrity_path = os.path.join(out_abs, "autobridge", "core", "integrity.py")
    with open(integrity_path, "r", encoding="utf-8") as fh:
        int_src = fh.read()

    int_src = int_src.replace(
        '_SEALED_FILES_JSON = "{}"',
        f"_SEALED_FILES_JSON = {json.dumps(json.dumps(sealed_hashes, sort_keys=True))}",
        1,
    ).replace(
        '_RUNTIME_PIN_JSON = "{}"',
        f"_RUNTIME_PIN_JSON = {json.dumps(json.dumps(pin, sort_keys=True))}",
        1,
    )

    sealed_bytes, applied, self_digest = finalize_self_seal_bytes(int_src.encode("utf-8"))
    if not applied or not self_digest:
        raise RuntimeError("Failed to finalize canonical self-seal on integrity.py")
    with open(integrity_path, "wb") as fh:
        fh.write(sealed_bytes)

    return {
        "out_dir": out_abs,
        "python_files_hardened": len(py_stats),
        "total_strings_masked": sum(s["strings_masked"] for s in py_stats),
        "total_defs_woven": sum(s["defs_woven"] for s in py_stats),
        "js_stats": js_stats,
        "sealed_files": list(sealed_hashes.keys()),
        "self_digest": self_digest,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="AutoBridge Shield Build Hardener")
    parser.add_argument("--src", default=".")
    parser.add_argument("--out", required=True)
    parser.add_argument("--seed", default="autobridge-prod-shield-v1")
    parser.add_argument("--keep-web-ui", action="store_true")
    args = parser.parse_args()

    summary = harden_project(
        src_dir=args.src,
        out_dir=args.out,
        seed=args.seed,
        offline_ui=not args.keep_web_ui,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
