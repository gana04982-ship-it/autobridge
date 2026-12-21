"""
AutoBridge RL Evaluation Harness - Multi-Provider Benchmark Runner (run_local_eval.py).

Supports:
  - --provider ollama : Local Ollama server (zero external API cost)
  - --provider groq   : Groq OpenAI-compatible REST API (GROQ_API_KEY)
  - --provider gemini : Google AI Studio REST API (GEMINI_API_KEY)

Features:
  - Zero external dependencies (stdlib urllib only)
  - Public/private split safety (--split public defaults to case_01..case_10)
  - Rate-limit delay (--delay) + HTTP 429 retry/backoff
  - Appends/merges runs into rl_bench/results.json and prints a combined Markdown leaderboard
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from rl_bench.grader import grade_edi

SYSTEM_PROMPT = (
    "You are an ANSI X12 856 Advance Ship Notice (ASN) repair engine for automotive "
    "OEM dock compliance (Ford AIAG B-10). "
    "Return ONLY the repaired raw X12 856 file starting with ISA* and ending with IEA*...~. "
    "Do NOT include markdown code fences, explanations, headings, or commentary. "
    "Preserve every exact part number, shipped quantity, carton/pallet count, serial number, "
    "cumulative quantity, BOL, PO, and carrier SCAC from manifest.json. "
    "Ensure SE01 matches the exact segment count from ST through SE inclusive."
)

DEFAULT_MODELS_BY_PROVIDER: Dict[str, List[str]] = {
    "ollama": ["llama3.2", "qwen2.5-coder:7b"],
    "groq": ["openai/gpt-oss-120b", "qwen/qwen3.8-27b"],
    "gemini": ["gemini-2.5-flash"],
}

DEFAULT_DELAY_BY_PROVIDER: Dict[str, float] = {
    "ollama": 0.0,
    "groq": 7.0,
    "gemini": 5.0,
}

PUBLIC_CASE_IDS = {f"case_{i:02d}" for i in range(1, 11)}
PRIVATE_CASE_IDS = {f"case_{i:02d}" for i in range(11, 21)}


def _build_user_prompt(broken_edi: str, manifest: Dict[str, Any]) -> str:
    return (
        "Repair the following broken X12 856 ASN so it passes all structural, HL tree, "
        "SE01 segment count, and Ford AIAG B-10 OEM dock rules while matching manifest.json exactly.\n\n"
        f"manifest.json:\n{json.dumps(manifest, indent=2)}\n\n"
        f"broken_856.edi:\n{broken_edi}\n\n"
        "Output ONLY the repaired raw X12 856 file."
    )


def _strip_code_fences(text: str) -> str:
    """Strips surrounding markdown fences if a model ignores the raw-only instruction."""
    cleaned = text.strip()
    fence_match = re.search(r"```(?:[a-zA-Z0-9_-]*)\s*\n(.*?)```", cleaned, flags=re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    isa_pos = cleaned.find("ISA*")
    if isa_pos > 0:
        cleaned = cleaned[isa_pos:].strip()
    return cleaned


def _http_post_json_with_retry(
    url: str,
    payload: Dict[str, Any],
    headers: Dict[str, str],
    timeout: int = 120,
    max_retries: int = 3,
    base_backoff: float = 10.0,
) -> Tuple[Dict[str, Any], float]:
    """Executes a JSON POST request with exponential backoff on HTTP 429."""
    data = json.dumps(payload).encode("utf-8")
    merged_headers = {"Content-Type": "application/json", **headers}

    for attempt in range(max_retries + 1):
        req = urllib.request.Request(
            url, data=data, headers=merged_headers, method="POST"
        )
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return body, elapsed_ms
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt < max_retries:
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                try:
                    wait_s = float(retry_after) if retry_after else base_backoff * (2 ** attempt)
                except ValueError:
                    wait_s = base_backoff * (2 ** attempt)
                print(
                    f"    [429] Rate limited; sleeping {wait_s:.1f}s "
                    f"(retry {attempt + 1}/{max_retries})...",
                    flush=True,
                )
                time.sleep(wait_s)
                continue
            detail = ""
            try:
                detail = exc.read().decode("utf-8", errors="replace")[:400]
            except Exception:
                pass
            raise RuntimeError(f"HTTP {exc.code} from {url}: {detail}") from exc

    raise RuntimeError(f"Exceeded {max_retries} retries on HTTP 429 for {url}")


def _list_ollama_models(base_url: str, timeout: int = 5) -> List[str]:
    url = f"{base_url.rstrip('/')}/api/tags"
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return [m["name"] for m in data.get("models", []) if "name" in m]


def _resolve_ollama_model_tag(requested: str, installed: List[str]) -> Optional[str]:
    if requested in installed:
        return requested
    if f"{requested}:latest" in installed:
        return f"{requested}:latest"
    return None


def _call_ollama(
    base_url: str,
    model: str,
    broken_edi: str,
    manifest: Dict[str, Any],
    timeout: int = 120,
) -> Dict[str, Any]:
    url = f"{base_url.rstrip('/')}/api/chat"
    payload = {
        "model": model,
        "stream": False,
        "options": {"temperature": 0.0},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": _build_user_prompt(broken_edi, manifest)},
        ],
    }
    body, elapsed_ms = _http_post_json_with_retry(
        url=url, payload=payload, headers={}, timeout=timeout
    )
    raw_reply = body.get("message", {}).get("content", "")
    return {
        "raw_reply": raw_reply,
        "candidate_edi": _strip_code_fences(raw_reply),
        "inference_latency_ms": elapsed_ms,
    }


def _call_groq(
    api_key: str,
    model: str,
    broken_edi: str,
    manifest: Dict[str, Any],
    timeout: int = 120,
) -> Dict[str, Any]:
    url = "https://api.groq.com/openai/v1/chat/completions"
    payload = {
        "model": model,
        "temperature": 0.0,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": _build_user_prompt(broken_edi, manifest)},
        ],
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "User-Agent": "AutoBridge-RL-Bench/1.0",
    }
    body, elapsed_ms = _http_post_json_with_retry(
        url=url, payload=payload, headers=headers, timeout=timeout, max_retries=3
    )
    choices = body.get("choices", [])
    raw_reply = choices[0].get("message", {}).get("content", "") if choices else ""
    return {
        "raw_reply": raw_reply,
        "candidate_edi": _strip_code_fences(raw_reply),
        "inference_latency_ms": elapsed_ms,
    }


def _call_gemini(
    api_key: str,
    model: str,
    broken_edi: str,
    manifest: Dict[str, Any],
    timeout: int = 120,
) -> Dict[str, Any]:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [
            {
                "role": "user",
                "parts": [{"text": _build_user_prompt(broken_edi, manifest)}],
            }
        ],
        "generationConfig": {"temperature": 0.0},
    }
    headers = {"x-goog-api-key": api_key}
    body, elapsed_ms = _http_post_json_with_retry(
        url=url, payload=payload, headers=headers, timeout=timeout, max_retries=3
    )
    raw_reply = ""
    candidates = body.get("candidates", [])
    if candidates:
        parts = candidates[0].get("content", {}).get("parts", [])
        raw_reply = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
    return {
        "raw_reply": raw_reply,
        "candidate_edi": _strip_code_fences(raw_reply),
        "inference_latency_ms": elapsed_ms,
    }


def _load_cases(
    cases_dir: str,
    split: str = "public",
    limit: Optional[int] = None,
) -> List[Dict[str, Any]]:
    if not os.path.isdir(cases_dir):
        raise FileNotFoundError(
            f"Cases directory not found: {cases_dir}. Run chaos_gen.py first."
        )
    entries = sorted(
        d for d in os.listdir(cases_dir) if os.path.isdir(os.path.join(cases_dir, d))
    )

    if split == "public":
        entries = [d for d in entries if d in PUBLIC_CASE_IDS]
    elif split == "private":
        entries = [d for d in entries if d in PRIVATE_CASE_IDS]
    elif split != "all":
        raise ValueError(f"Unknown split '{split}'. Choose from public, private, all.")

    if limit is not None:
        entries = entries[:limit]

    cases: List[Dict[str, Any]] = []
    for case_id in entries:
        cdir = os.path.join(cases_dir, case_id)
        edi_path = os.path.join(cdir, "broken_856.edi")
        man_path = os.path.join(cdir, "manifest.json")
        bugs_path = os.path.join(cdir, "injected_bugs.json")
        if not (os.path.exists(edi_path) and os.path.exists(man_path)):
            continue
        with open(edi_path, "r", encoding="utf-8") as fh:
            broken_edi = fh.read()
        with open(man_path, "r", encoding="utf-8") as fh:
            manifest = json.load(fh)
        bugs = {}
        if os.path.exists(bugs_path):
            with open(bugs_path, "r", encoding="utf-8") as fh:
                bugs = json.load(fh)
        cases.append(
            {
                "case_id": case_id,
                "broken_edi": broken_edi,
                "manifest": manifest,
                "injected_bugs": bugs,
            }
        )
    return cases


def _load_existing_results(output_path: str) -> List[Dict[str, Any]]:
    """Loads prior runs from results.json for safe append/merge."""
    if not os.path.exists(output_path):
        return []
    try:
        with open(output_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        runs = data.get("runs", [])
        # Backfill provider/split on legacy entries created before multi-provider support
        for run in runs:
            summary = run.get("summary", {})
            if "provider" not in summary:
                summary["provider"] = "ollama"
            if "split" not in summary:
                summary["split"] = "public"
        return runs
    except Exception:
        return []


def _print_markdown_leaderboard(summaries: List[Dict[str, Any]]) -> None:
    print("\n### Ford AIAG B-10 Benchmark Leaderboard\n")
    print(
        "| Provider | Model | Split | Cases | Pass Rate | Syntax Fail | Cheat Fail | Avg Inf (ms) | Avg Grd (ms) |"
    )
    print(
        "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |"
    )
    ordered = sorted(
        summaries,
        key=lambda s: (-float(s.get("pass_rate_pct", 0.0)), float(s.get("avg_inference_latency_ms", 0.0))),
    )
    for s in ordered:
        print(
            f"| `{s.get('provider', 'ollama')}` | `{s['model']}` | {s.get('split', 'public')} | "
            f"{s['total_cases']} | **{s['pass_rate_pct']:.1f}%** | {s['syntax_fail_count']} | "
            f"{s['cheat_fail_count']} | {s['avg_inference_latency_ms']:,.1f} | "
            f"{s['avg_grader_latency_ms']:.3f} |"
        )
    print()


def run_benchmark(
    provider: str,
    models: Optional[List[str]],
    cases_dir: str,
    output_path: str,
    ollama_url: str = "http://127.0.0.1:11434",
    oem_profile: str = "FORD-AIAG-B10",
    split: str = "public",
    allow_private_cloud: bool = False,
    limit: Optional[int] = None,
    delay: Optional[float] = None,
    timeout: int = 120,
) -> Dict[str, Any]:
    if provider in ("groq", "gemini") and split in ("private", "all") and not allow_private_cloud:
        raise RuntimeError(
            f"Safety block: refusing to send '{split}' cases to cloud provider '{provider}'. "
            "Use --split public (case_01..case_10) to protect the private holdout set."
        )

    effective_models = models if models else DEFAULT_MODELS_BY_PROVIDER[provider]
    effective_delay = DEFAULT_DELAY_BY_PROVIDER[provider] if delay is None else max(0.0, delay)

    api_key = ""
    installed_ollama: List[str] = []
    if provider == "ollama":
        installed_ollama = _list_ollama_models(ollama_url)
    elif provider == "groq":
        api_key = os.environ.get("GROQ_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("Missing GROQ_API_KEY environment variable.")
    elif provider == "gemini":
        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("Missing GEMINI_API_KEY environment variable.")
    else:
        raise ValueError(f"Unsupported provider: {provider}")

    cases = _load_cases(cases_dir, split=split, limit=limit)
    if not cases:
        raise RuntimeError(f"No cases loaded from {cases_dir} for split='{split}'.")

    existing_runs = _load_existing_results(output_path)
    merged_by_key: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for run in existing_runs:
        s = run.get("summary", {})
        merged_by_key[(s.get("provider", "ollama"), s.get("model", ""))] = run

    new_runs_count = 0
    for req_model in effective_models:
        resolved = req_model
        if provider == "ollama":
            found = _resolve_ollama_model_tag(req_model, installed_ollama)
            if not found:
                print(
                    f"[SKIP] Ollama model '{req_model}' is not installed. "
                    f"Available: {', '.join(installed_ollama)}",
                    file=sys.stderr,
                )
                continue
            resolved = found

        print(
            f"\nBenchmarking [{provider}] '{resolved}' on split='{split}' "
            f"({len(cases)} case(s), delay={effective_delay:.1f}s)...",
            flush=True,
        )

        passed_count = 0
        syntax_fail_count = 0
        cheat_fail_count = 0
        inf_latencies: List[float] = []
        grd_latencies: List[float] = []
        case_results: List[Dict[str, Any]] = []

        for idx, case in enumerate(cases):
            if idx > 0 and effective_delay > 0:
                time.sleep(effective_delay)

            case_id = case["case_id"]
            try:
                if provider == "ollama":
                    resp = _call_ollama(
                        base_url=ollama_url,
                        model=resolved,
                        broken_edi=case["broken_edi"],
                        manifest=case["manifest"],
                        timeout=timeout,
                    )
                elif provider == "groq":
                    resp = _call_groq(
                        api_key=api_key,
                        model=resolved,
                        broken_edi=case["broken_edi"],
                        manifest=case["manifest"],
                        timeout=timeout,
                    )
                else:
                    resp = _call_gemini(
                        api_key=api_key,
                        model=resolved,
                        broken_edi=case["broken_edi"],
                        manifest=case["manifest"],
                        timeout=timeout,
                    )

                grade = grade_edi(
                    candidate_edi=resp["candidate_edi"],
                    oem_profile=oem_profile,
                    manifest=case["manifest"],
                )
                inf_ms = resp["inference_latency_ms"]
                candidate_edi = resp["candidate_edi"]
                error_msg = None
            except Exception as exc:
                inf_ms = 0.0
                candidate_edi = ""
                grade = {
                    "passed": False,
                    "syntax_errors": [f"{provider.upper()}_ERROR: {type(exc).__name__}: {exc}"],
                    "cheat_errors": [],
                    "latency_ms": 0.0,
                }
                error_msg = str(exc)

            inf_latencies.append(inf_ms)
            grd_latencies.append(grade["latency_ms"])

            if grade["passed"]:
                passed_count += 1
                status = "PASS"
            else:
                if grade["syntax_errors"]:
                    syntax_fail_count += 1
                if grade["cheat_errors"]:
                    cheat_fail_count += 1
                status = "FAIL"

            print(
                f"  [{status}] {case_id} | inf={inf_ms:.0f}ms | "
                f"syntax_errs={len(grade['syntax_errors'])} | "
                f"cheat_errs={len(grade['cheat_errors'])}",
                flush=True,
            )

            case_results.append(
                {
                    "case_id": case_id,
                    "passed": grade["passed"],
                    "syntax_errors": grade["syntax_errors"],
                    "cheat_errors": grade["cheat_errors"],
                    "grader_latency_ms": grade["latency_ms"],
                    "inference_latency_ms": inf_ms,
                    "injected_bugs": case["injected_bugs"].get("bugs", []),
                    "candidate_edi": candidate_edi,
                    "error": error_msg,
                }
            )

        total = len(cases)
        summary = {
            "provider": provider,
            "model": resolved,
            "split": split,
            "total_cases": total,
            "passed_count": passed_count,
            "pass_rate_pct": round((passed_count / total) * 100.0, 2) if total else 0.0,
            "syntax_fail_count": syntax_fail_count,
            "cheat_fail_count": cheat_fail_count,
            "avg_inference_latency_ms": round(sum(inf_latencies) / total, 2) if total else 0.0,
            "avg_grader_latency_ms": round(sum(grd_latencies) / total, 3) if total else 0.0,
            "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        merged_by_key[(provider, resolved)] = {"summary": summary, "cases": case_results}
        new_runs_count += 1

    all_runs = list(merged_by_key.values())
    all_summaries = [r["summary"] for r in all_runs]

    _print_markdown_leaderboard(all_summaries)

    output_payload = {
        "oem_profile": oem_profile,
        "cases_dir": cases_dir,
        "updated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "summaries": all_summaries,
        "runs": all_runs,
    }
    with open(output_path, "w", encoding="utf-8") as fh:
        json.dump(output_payload, fh, indent=2)
    print(
        f"Merged {new_runs_count} new run(s) into {output_path} "
        f"(total models tracked: {len(all_runs)})."
    )
    return output_payload


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run Ford AIAG B-10 EDI 856 repair benchmark (Ollama, Groq, or Gemini)."
    )
    parser.add_argument(
        "--provider",
        choices=["ollama", "groq", "gemini"],
        default="ollama",
        help="Model provider (default: ollama).",
    )
    parser.add_argument(
        "--ollama-url",
        default="http://127.0.0.1:11434",
        help="Base URL of local Ollama server (default: http://127.0.0.1:11434).",
    )
    parser.add_argument(
        "--models",
        nargs="+",
        default=None,
        help="Model IDs to benchmark. Defaults depend on --provider.",
    )
    parser.add_argument(
        "--split",
        choices=["public", "private", "all"],
        default="public",
        help="Case split (default: public = case_01..case_10; protects private holdout).",
    )
    parser.add_argument(
        "--allow-private-cloud",
        action="store_true",
        help="Explicit override to allow sending private/all cases to cloud APIs.",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=None,
        help="Seconds to sleep between API calls (default: 7.0 groq, 5.0 gemini, 0.0 ollama).",
    )
    parser.add_argument(
        "--cases-dir",
        default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "cases"),
        help="Path to chaos_gen.py output directory.",
    )
    parser.add_argument(
        "--output",
        default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "results.json"),
        help="Path to save/merge full JSON benchmark results.",
    )
    parser.add_argument(
        "--oem",
        default="FORD-AIAG-B10",
        help="OEM ruleset profile passed to grader.py (default: FORD-AIAG-B10).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional max number of cases to run.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=120,
        help="Per-request HTTP timeout in seconds (default: 120).",
    )
    args = parser.parse_args()

    run_benchmark(
        provider=args.provider,
        models=args.models,
        cases_dir=args.cases_dir,
        output_path=args.output,
        ollama_url=args.ollama_url,
        oem_profile=args.oem,
        split=args.split,
        allow_private_cloud=args.allow_private_cloud,
        limit=args.limit,
        delay=args.delay,
        timeout=args.timeout,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
