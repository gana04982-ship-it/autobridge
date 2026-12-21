"""
AutoBridge RL Evaluation Harness - Procedural Chaos Mutator (chaos_gen.py).

Reads valid baseline EDI 856 files from the repository, extracts ground-truth
manifest.json files, and procedurally generates 20 randomized broken test cases
by injecting 1 to 3 realistic OEM chargeback errors per file.

Each case folder contains:
  - broken_856.edi
  - manifest.json
  - injected_bugs.json
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import sys
from typing import Any, Callable, Dict, List, Tuple

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from autobridge.engine import AutoBridgeEngine
from rl_bench.grader import extract_manifest, grade_edi

# Default valid baseline EDI 856 files present in the repo
DEFAULT_BASELINE_PATHS = [
    os.path.join(REPO_ROOT, "samples", "ford_clean_shipment.edi"),
    os.path.join(REPO_ROOT, "clean_test.edi"),
]

# Additional clean multi-pallet baseline matching tests/test_engine_brutal.py structure
# (kept inline as a clean seed source if only 2 clean .edi files exist on disk).
TWO_PALLET_BASELINE = (
    "ISA*00*          *00*          *ZZ*SUPPLIER       *01*FORDMOTOR      *261119*1400*U*00401*000000001*0*P*>~\n"
    "GS*SH*SUPPLIER*FORDMOTOR*20261119*1400*1*X*004010~\n"
    "ST*856*0001~\n"
    "BSN*00*SHIP20400*20261119*1400~\n"
    "DTM*011*20261119*1400~\n"
    "HL*1**S~\n"
    "MEA*PD*G*3000*LB~\n"
    "TD1*PLT90*2~\n"
    "TD5*B*02*FXFW*M~\n"
    "REF*BM*BOL-204001~\n"
    "N1*ST*FORD DEARBORN TRUCK*92*00123~\n"
    "N1*SF*SUPPLIER DETROIT PLANT*92*99887~\n"
    "HL*2*1*O~\n"
    "PRF*PO-554499~\n"
    "HL*3*2*T~\n"
    "MAN*GM*1J000123456789000001~\n"
    "HL*4*3*P~\n"
    "MAN*GM*3S000123456789000001~\n"
    "HL*5*4*I~\n"
    "LIN**BP*W300-84920-AA~\n"
    "SN1**50*EA~\n"
    "HL*6*2*T~\n"
    "MAN*GM*1J000123456789000002~\n"
    "HL*7*6*P~\n"
    "MAN*GM*3S000123456789000002~\n"
    "HL*8*7*I~\n"
    "LIN**BP*W300-84920-BB~\n"
    "SN1**50*EA~\n"
    "SE*27*0001~\n"
    "GE*1*1~\n"
    "IEA*1*000000001~"
)


def _split_lines(edi: str) -> List[str]:
    return [line.strip() for line in edi.replace("\r\n", "\n").split("\n") if line.strip()]


def _join_lines(lines: List[str]) -> str:
    return "\n".join(lines) + "\n"


def _sync_se_count(lines: List[str]) -> None:
    """Recalculates SE01 so helper mutations don't accidentally introduce an unlogged SE drift."""
    st_idx = next((i for i, l in enumerate(lines) if l.startswith("ST*")), None)
    se_idx = next((i for i, l in enumerate(lines) if l.startswith("SE*")), None)
    if st_idx is None or se_idx is None or se_idx < st_idx:
        return
    count = (se_idx - st_idx) + 1
    parts = lines[se_idx].rstrip("~").split("*")
    if len(parts) >= 2:
        parts[1] = str(count)
        lines[se_idx] = "*".join(parts) + "~"


def bug_orphan_hl_parent(lines: List[str], rng: random.Random) -> Tuple[List[str], Dict[str, Any]]:
    """(a) Orphaned HL parent ID (pack/item/tare pointing to a non-existent parent)."""
    candidates: List[Tuple[int, str]] = []
    for idx, line in enumerate(lines):
        if line.startswith("HL*"):
            parts = line.rstrip("~").split("*")
            if len(parts) >= 4 and parts[3] == "P":
                candidates.append((idx, "P"))
    if not candidates:
        for idx, line in enumerate(lines):
            if line.startswith("HL*"):
                parts = line.rstrip("~").split("*")
                if len(parts) >= 4 and parts[3] in ("I", "T", "O"):
                    candidates.append((idx, parts[3]))
    if not candidates:
        raise ValueError("No non-root HL node found for orphan mutation.")

    idx, lvl = rng.choice(candidates)
    parts = lines[idx].rstrip("~").split("*")
    old_parent = parts[2]
    fake_parent = str(rng.choice([77, 88, 99, 123]))
    parts[2] = fake_parent
    lines[idx] = "*".join(parts) + "~"
    return lines, {
        "type": "orphaned_hl_parent_id",
        "code": "a",
        "segment": "HL",
        "level": lvl,
        "line_number": idx + 1,
        "original": old_parent,
        "mutated": fake_parent,
    }


def bug_se01_drift(lines: List[str], rng: random.Random) -> Tuple[List[str], Dict[str, Any]]:
    """(b) SE01 segment count drift (off by 1 to 4 segments)."""
    se_idx = next((i for i, l in enumerate(lines) if l.startswith("SE*")), None)
    if se_idx is None:
        raise ValueError("No SE segment found.")
    parts = lines[se_idx].rstrip("~").split("*")
    old_count = int(parts[1])
    delta = rng.choice([1, 2, 3, 4]) * rng.choice([-1, 1])
    new_count = max(1, old_count + delta)
    if new_count == old_count:
        new_count = old_count + 2
    parts[1] = str(new_count)
    lines[se_idx] = "*".join(parts) + "~"
    return lines, {
        "type": "se01_segment_count_drift",
        "code": "b",
        "segment": "SE",
        "line_number": se_idx + 1,
        "original": str(old_count),
        "mutated": str(new_count),
        "delta": new_count - old_count,
    }


def bug_missing_or_truncated_serial(
    lines: List[str], rng: random.Random
) -> Tuple[List[str], Dict[str, Any]]:
    """(c) Missing or truncated MAN/REF SSCC carton/pallet serial number."""
    man_indices = [
        i for i, l in enumerate(lines) if l.startswith("MAN*") or l.startswith("REF*GM*")
    ]
    if not man_indices:
        raise ValueError("No MAN/REF serial segment found.")
    idx = rng.choice(man_indices)
    original_line = lines[idx]
    mode = rng.choice(["truncate", "empty", "delete"])

    if mode == "delete":
        lines.pop(idx)
        _sync_se_count(lines)
        mutated_val = "<DELETED>"
    else:
        parts = original_line.rstrip("~").split("*")
        serial = parts[2] if len(parts) > 2 else ""
        if mode == "empty" or len(serial) <= 4:
            new_serial = ""
        else:
            cut = rng.randint(4, max(4, len(serial) // 2))
            new_serial = serial[:cut]
        while len(parts) < 3:
            parts.append("")
        parts[2] = new_serial
        lines[idx] = "*".join(parts) + "~"
        mutated_val = new_serial

    return lines, {
        "type": "missing_or_truncated_serial",
        "code": "c",
        "mode": mode,
        "segment": original_line.split("*")[0],
        "line_number": idx + 1,
        "original": original_line,
        "mutated": mutated_val,
    }


def bug_lin_qualifier_or_part(
    lines: List[str], rng: random.Random
) -> Tuple[List[str], Dict[str, Any]]:
    """(d) LIN02 qualifier mismatch or missing part identifier."""
    lin_indices = [i for i, l in enumerate(lines) if l.startswith("LIN*")]
    if not lin_indices:
        raise ValueError("No LIN segment found.")
    idx = rng.choice(lin_indices)
    original_line = lines[idx]
    parts = original_line.rstrip("~").split("*")
    while len(parts) < 4:
        parts.append("")

    mode = rng.choice(["qualifier_mismatch", "missing_part"])
    if mode == "qualifier_mismatch":
        bad_qual = rng.choice(["ZZ", "VP", "VN", "PN"])
        parts[2] = bad_qual
        mutated_desc = f"LIN02={bad_qual}"
    else:
        parts[3] = ""
        mutated_desc = "LIN03=<EMPTY>"

    lines[idx] = "*".join(parts) + "~"
    return lines, {
        "type": "lin02_qualifier_or_missing_part",
        "code": "d",
        "mode": mode,
        "segment": "LIN",
        "line_number": idx + 1,
        "original": original_line,
        "mutated": mutated_desc,
    }


def bug_td5_or_cum_drift(
    lines: List[str], rng: random.Random
) -> Tuple[List[str], Dict[str, Any]]:
    """(e) TD5 carrier routing mismatch or CUM/SN1 quantity drift against the manifest."""
    mode = rng.choice(["td5_carrier_mismatch", "cum_qty_drift"])
    if mode == "td5_carrier_mismatch":
        td5_idx = next((i for i, l in enumerate(lines) if l.startswith("TD5*")), None)
        if td5_idx is None:
            raise ValueError("No TD5 segment found.")
        original_line = lines[td5_idx]
        parts = original_line.rstrip("~").split("*")
        while len(parts) < 4:
            parts.append("")
        old_scac = parts[3]
        wrong_scac = rng.choice(["UPSN", "CNWY", "JBHT", "99XX", "BAD1"])
        if wrong_scac == old_scac:
            wrong_scac = "XXXX"
        parts[3] = wrong_scac
        lines[td5_idx] = "*".join(parts) + "~"
        return lines, {
            "type": "td5_carrier_or_cum_drift",
            "code": "e",
            "mode": mode,
            "segment": "TD5",
            "line_number": td5_idx + 1,
            "original": old_scac,
            "mutated": wrong_scac,
        }

    sn1_indices = [i for i, l in enumerate(lines) if l.startswith("SN1*")]
    if not sn1_indices:
        raise ValueError("No SN1 segment found.")
    idx = rng.choice(sn1_indices)
    original_line = lines[idx]
    parts = original_line.rstrip("~").split("*")
    # If SN105 (CUM) is present, mutate it; otherwise drift SN102 shipped/cum qty
    if len(parts) > 5 and parts[5].isdigit():
        old_qty = int(parts[5])
        delta = rng.choice([-15, -5, 5, 10, 25])
        new_qty = max(1, old_qty + delta)
        parts[5] = str(new_qty)
        field = "SN105"
    else:
        old_qty = int(parts[2])
        delta = rng.choice([-10, -5, -1, 5, 10, 20])
        new_qty = max(0, old_qty + delta)
        if new_qty == old_qty:
            new_qty = old_qty + 5
        parts[2] = str(new_qty)
        field = "SN102"

    lines[idx] = "*".join(parts) + "~"
    return lines, {
        "type": "td5_carrier_or_cum_drift",
        "code": "e",
        "mode": mode,
        "segment": "SN1",
        "field": field,
        "line_number": idx + 1,
        "original": str(old_qty),
        "mutated": str(new_qty),
    }


MUTATORS: List[Tuple[str, Callable[[List[str], random.Random], Tuple[List[str], Dict[str, Any]]]]] = [
    ("orphaned_hl_parent_id", bug_orphan_hl_parent),
    ("se01_segment_count_drift", bug_se01_drift),
    ("missing_or_truncated_serial", bug_missing_or_truncated_serial),
    ("lin02_qualifier_or_missing_part", bug_lin_qualifier_or_part),
    ("td5_carrier_or_cum_drift", bug_td5_or_cum_drift),
]


def load_baselines(oem_profile: str = "FORD-AIAG-B10") -> List[Tuple[str, str]]:
    """Loads verified clean baseline EDI 856 strings from disk (+ multi-pallet baseline)."""
    engine = AutoBridgeEngine(oem_profile=oem_profile)
    baselines: List[Tuple[str, str]] = []

    for path in DEFAULT_BASELINE_PATHS:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                content = fh.read().strip()
            report = engine.audit(content)
            if report.is_compliant:
                baselines.append((os.path.relpath(path, REPO_ROOT).replace("\\", "/"), content))

    if engine.audit(TWO_PALLET_BASELINE).is_compliant:
        baselines.append(("inline:two_pallet_asn", TWO_PALLET_BASELINE))

    if not baselines:
        raise RuntimeError("No valid compliant baseline EDI 856 files found!")
    return baselines


def generate_cases(
    output_dir: str,
    num_cases: int = 20,
    seed: int = 42,
    oem_profile: str = "FORD-AIAG-B10",
) -> List[Dict[str, Any]]:
    rng = random.Random(seed)
    baselines = load_baselines(oem_profile=oem_profile)

    if os.path.exists(output_dir):
        shutil.rmtree(output_dir)
    os.makedirs(output_dir, exist_ok=True)

    index: List[Dict[str, Any]] = []

    for i in range(1, num_cases + 1):
        source_name, clean_edi = baselines[(i - 1) % len(baselines)]
        manifest = extract_manifest(clean_edi, oem_profile=oem_profile)
        manifest["source_baseline"] = source_name

        # Choose 1 to 3 distinct bug mutators per case
        num_bugs = rng.randint(1, 3)
        chosen = rng.sample(MUTATORS, k=num_bugs)
        # Apply SE01 drift last so delete-based mutations don't overwrite the injected SE drift
        chosen.sort(key=lambda item: 1 if item[0] == "se01_segment_count_drift" else 0)

        lines = _split_lines(clean_edi)
        injected_bugs: List[Dict[str, Any]] = []

        for bug_name, mutator_fn in chosen:
            lines, meta = mutator_fn(lines, rng)
            injected_bugs.append(meta)

        broken_edi = _join_lines(lines)

        # Sanity-verify that the broken file actually fails grader.py
        check = grade_edi(broken_edi, oem_profile, manifest)
        if check["passed"]:
            raise RuntimeError(f"Generated case_{i:02d} unexpectedly passed grader.py!")

        case_id = f"case_{i:02d}"
        case_dir = os.path.join(output_dir, case_id)
        os.makedirs(case_dir, exist_ok=True)

        with open(os.path.join(case_dir, "broken_856.edi"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(broken_edi)
        with open(os.path.join(case_dir, "manifest.json"), "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, indent=2)
        with open(os.path.join(case_dir, "injected_bugs.json"), "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "case_id": case_id,
                    "source_baseline": source_name,
                    "oem_profile": oem_profile,
                    "num_bugs": len(injected_bugs),
                    "bugs": injected_bugs,
                    "baseline_check": {
                        "passed": check["passed"],
                        "syntax_error_count": len(check["syntax_errors"]),
                        "cheat_error_count": len(check["cheat_errors"]),
                    },
                },
                fh,
                indent=2,
            )

        index.append(
            {
                "case_id": case_id,
                "source_baseline": source_name,
                "bugs": [b["type"] for b in injected_bugs],
                "syntax_error_count": len(check["syntax_errors"]),
                "cheat_error_count": len(check["cheat_errors"]),
            }
        )

    return index


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate procedural broken EDI 856 test cases for RL/AI evaluation."
    )
    parser.add_argument(
        "--output-dir",
        default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "cases"),
        help="Directory to write generated case folders.",
    )
    parser.add_argument(
        "--num-cases",
        type=int,
        default=20,
        help="Number of broken test cases to generate (default: 20).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Deterministic random seed (default: 42).",
    )
    parser.add_argument(
        "--oem",
        default="FORD-AIAG-B10",
        help="OEM profile name for manifest & baseline verification.",
    )
    args = parser.parse_args()

    summary = generate_cases(
        output_dir=args.output_dir,
        num_cases=args.num_cases,
        seed=args.seed,
        oem_profile=args.oem,
    )
    print(f"Generated {len(summary)} broken EDI 856 cases in {args.output_dir} (seed={args.seed}):")
    for item in summary:
        print(
            f"  - {item['case_id']} ({item['source_baseline']}): "
            f"{', '.join(item['bugs'])} "
            f"[syntax={item['syntax_error_count']}, cheat={item['cheat_error_count']}]"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
