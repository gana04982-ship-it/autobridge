"""
AutoBridge RL Evaluation Harness - Manual Web-UI Grader (grade_manual.py).

Lets you benchmark frontier web models (ChatGPT, Claude, etc.) on the 10 public
Ford AIAG B-10 cases with zero API cost:
  1. Copy the exact prompt for a case:
       python rl_bench/grade_manual.py --case 1 --copy-prompt
  2. Paste the model's response (from clipboard, file, or stdin) to grade & merge:
       python rl_bench/grade_manual.py --model chatgpt-web --case 1 --clipboard
       python rl_bench/grade_manual.py --model claude-web  --case 1 --file reply.edi
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from typing import Any, Dict, List

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from rl_bench.grader import grade_edi
from rl_bench.run_local_eval import (
    PRIVATE_CASE_IDS,
    SYSTEM_PROMPT,
    _build_user_prompt,
    _load_existing_results,
    _print_markdown_leaderboard,
    _strip_code_fences,
)

DEFAULT_CASES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cases")
DEFAULT_RESULTS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results.json")


def _normalize_case_id(raw: str) -> str:
    cleaned = raw.strip().lower()
    if cleaned.startswith("case_"):
        cleaned = cleaned[5:]
    if cleaned.isdigit():
        return f"case_{int(cleaned):02d}"
    return raw.strip()


def _read_clipboard() -> str:
    if sys.platform == "win32":
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
            capture_output=True,
            text=True,
            check=True,
        )
        return proc.stdout
    raise RuntimeError("--clipboard is currently implemented for Windows; use --file or stdin.")


def _write_clipboard(text: str) -> None:
    if sys.platform == "win32":
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value $input"],
            input=text,
            text=True,
            check=True,
        )
        return
    raise RuntimeError("--copy-prompt is currently implemented for Windows; use --print-prompt.")


def _merge_manual_result(
    results_path: str,
    model: str,
    provider: str,
    case_id: str,
    oem_profile: str,
    grade: Dict[str, Any],
    candidate_edi: str,
    injected_bugs: List[Dict[str, Any]],
    cases_dir: str,
) -> List[Dict[str, Any]]:
    existing_runs = _load_existing_results(results_path)
    target_run = None
    for run in existing_runs:
        s = run.get("summary", {})
        if s.get("provider") == provider and s.get("model") == model:
            target_run = run
            break

    case_entry = {
        "case_id": case_id,
        "passed": grade["passed"],
        "syntax_errors": grade["syntax_errors"],
        "cheat_errors": grade["cheat_errors"],
        "grader_latency_ms": grade["latency_ms"],
        "inference_latency_ms": 0.0,
        "injected_bugs": injected_bugs,
        "candidate_edi": candidate_edi,
        "error": None,
    }

    if target_run is None:
        target_run = {
            "summary": {
                "provider": provider,
                "model": model,
                "split": "public",
            },
            "cases": [case_entry],
        }
        existing_runs.append(target_run)
    else:
        cases = target_run.setdefault("cases", [])
        replaced = False
        for i, existing_case in enumerate(cases):
            if existing_case.get("case_id") == case_id:
                cases[i] = case_entry
                replaced = True
                break
        if not replaced:
            cases.append(case_entry)
        cases.sort(key=lambda c: c.get("case_id", ""))

    # Recompute summary for this model
    cases = target_run["cases"]
    total = len(cases)
    passed_count = sum(1 for c in cases if c.get("passed"))
    syntax_fail_count = sum(1 for c in cases if not c.get("passed") and c.get("syntax_errors"))
    cheat_fail_count = sum(1 for c in cases if not c.get("passed") and c.get("cheat_errors"))
    avg_grd = round(sum(float(c.get("grader_latency_ms", 0.0)) for c in cases) / total, 3) if total else 0.0
    split_label = (
        "public"
        if all(c.get("case_id", "") not in PRIVATE_CASE_IDS for c in cases)
        else "mixed"
    )

    target_run["summary"] = {
        "provider": provider,
        "model": model,
        "split": split_label,
        "total_cases": total,
        "passed_count": passed_count,
        "pass_rate_pct": round((passed_count / total) * 100.0, 2) if total else 0.0,
        "syntax_fail_count": syntax_fail_count,
        "cheat_fail_count": cheat_fail_count,
        "avg_inference_latency_ms": 0.0,
        "avg_grader_latency_ms": avg_grd,
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }

    all_summaries = [r["summary"] for r in existing_runs]
    payload = {
        "oem_profile": oem_profile,
        "cases_dir": cases_dir,
        "updated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "summaries": all_summaries,
        "runs": existing_runs,
    }
    with open(results_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)
    return all_summaries


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Grade a manually pasted EDI 856 repair and merge into results.json."
    )
    parser.add_argument("--case", required=True, help="Case number or ID (e.g. 1, 01, case_01).")
    parser.add_argument("--model", help="Model label to record (e.g. chatgpt-web, claude-web).")
    parser.add_argument("--provider", default="manual", help="Provider label (default: manual).")
    parser.add_argument("--file", help="Path to a text file containing the model's EDI output.")
    parser.add_argument(
        "--clipboard",
        action="store_true",
        help="Read the model's EDI output directly from the clipboard.",
    )
    parser.add_argument(
        "--print-prompt",
        action="store_true",
        help="Print the exact evaluation prompt for this case and exit.",
    )
    parser.add_argument(
        "--copy-prompt",
        action="store_true",
        help="Copy the exact evaluation prompt for this case to the clipboard and exit.",
    )
    parser.add_argument("--cases-dir", default=DEFAULT_CASES_DIR)
    parser.add_argument("--results", default=DEFAULT_RESULTS_PATH)
    parser.add_argument("--oem", default="FORD-AIAG-B10")
    args = parser.parse_args()

    case_id = _normalize_case_id(args.case)
    case_dir = os.path.join(args.cases_dir, case_id)
    edi_path = os.path.join(case_dir, "broken_856.edi")
    man_path = os.path.join(case_dir, "manifest.json")
    bugs_path = os.path.join(case_dir, "injected_bugs.json")

    if not (os.path.exists(edi_path) and os.path.exists(man_path)):
        print(f"Error: Case '{case_id}' not found under {args.cases_dir}", file=sys.stderr)
        return 1

    with open(edi_path, "r", encoding="utf-8") as fh:
        broken_edi = fh.read()
    with open(man_path, "r", encoding="utf-8") as fh:
        manifest = json.load(fh)

    if args.print_prompt or args.copy_prompt:
        full_prompt = f"{SYSTEM_PROMPT}\n\n{_build_user_prompt(broken_edi, manifest)}"
        if args.copy_prompt:
            _write_clipboard(full_prompt)
            print(f"Copied exact prompt for {case_id} to clipboard.")
        else:
            print(full_prompt)
        return 0

    if not args.model:
        print("Error: --model is required when grading (e.g. --model chatgpt-web).", file=sys.stderr)
        return 1

    if case_id in PRIVATE_CASE_IDS:
        print(
            f"Warning: {case_id} is in the PRIVATE holdout split (case_11..case_20). "
            "Do not paste private cases into public web UIs.",
            file=sys.stderr,
        )

    if args.file:
        with open(args.file, "r", encoding="utf-8", errors="replace") as fh:
            raw_text = fh.read()
    elif args.clipboard:
        raw_text = _read_clipboard()
    else:
        print(
            f"Paste the model's repaired EDI 856 for {case_id} (press Ctrl+Z then Enter on Windows when done):"
        )
        raw_text = sys.stdin.read()

    candidate_edi = _strip_code_fences(raw_text)
    grade = grade_edi(candidate_edi, args.oem, manifest)

    injected_bugs: List[Dict[str, Any]] = []
    if os.path.exists(bugs_path):
        with open(bugs_path, "r", encoding="utf-8") as fh:
            injected_bugs = json.load(fh).get("bugs", [])

    print("\n" + json.dumps(grade, indent=2))

    summaries = _merge_manual_result(
        results_path=args.results,
        model=args.model,
        provider=args.provider,
        case_id=case_id,
        oem_profile=args.oem,
        grade=grade,
        candidate_edi=candidate_edi,
        injected_bugs=injected_bugs,
        cases_dir=args.cases_dir,
    )
    _print_markdown_leaderboard(summaries)
    print(f"Merged [{args.provider}] '{args.model}' {case_id} into {args.results}")
    return 0 if grade["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
