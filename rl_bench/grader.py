"""
AutoBridge RL Evaluation & Anti-Cheat Grading Harness - Grader Module.

Runs:
  Step A: Existing AutoBridgeEngine AST/semantic validator.
  Step B: Deterministic anti-cheat manifest comparison against ground truth.

Outputs strict JSON:
  {"passed": bool, "syntax_errors": [...], "cheat_errors": [...], "latency_ms": float}
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
import os
import sys
import time
from typing import Any, Dict, List

# Ensure repo root is importable without modifying production files
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from autobridge.core.delimiters import extract_delimiters
from autobridge.core.envelope import validate_envelopes
from autobridge.core.hl_tree import build_hl_tree
from autobridge.core.lexer import tokenize_x12
from autobridge.engine import AutoBridgeEngine


def _safe_int(value: str, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def extract_manifest(edi_content: str, oem_profile: str = "FORD-AIAG-B10") -> Dict[str, Any]:
    """
    Deterministically parses an X12 856 file using AutoBridge's own lexer/envelope/HL tree
    and extracts the ground-truth shipping manifest used for anti-cheat verification.
    """
    delimiters = extract_delimiters(edi_content)
    segments = tokenize_x12(edi_content, delimiters=delimiters)
    envelope = validate_envelopes(segments)

    if not envelope.groups or not envelope.groups[0].transaction_sets:
        raise ValueError("No valid transaction sets found in EDI transmission.")

    tx = envelope.groups[0].transaction_sets[0]
    tree = build_hl_tree(tx.segments)

    parts: List[Dict[str, Any]] = []
    part_numbers: List[str] = []
    total_shipped_qty = 0
    sn105_cum_values: List[int] = []
    has_sn105 = False

    for item_node in tree.get_all_items():
        lin = item_node.get_segment("LIN")
        sn1 = item_node.get_segment("SN1")
        lin_qual = lin.get(2) if lin else ""
        part_num = lin.get(3) if lin else ""
        qty = _safe_int(sn1.get(2, "0"), 0) if sn1 else 0
        uom = sn1.get(3) if sn1 else ""
        raw_cum = sn1.get(5, "") if sn1 else ""

        entry: Dict[str, Any] = {
            "hl_id": item_node.hl_id,
            "lin_qualifier": lin_qual,
            "part_number": part_num,
            "quantity": qty,
            "uom": uom,
        }
        if raw_cum != "":
            has_sn105 = True
            cum_val = _safe_int(raw_cum, 0)
            entry["cum_quantity"] = cum_val
            sn105_cum_values.append(cum_val)

        parts.append(entry)
        if part_num:
            part_numbers.append(part_num)
        total_shipped_qty += qty

    pallets = tree.get_all_pallets()
    packs = tree.get_all_packs()

    pallet_serials: List[str] = []
    for p_node in pallets:
        man = p_node.get_segment("MAN")
        if man and man.get(2):
            pallet_serials.append(man.get(2))
        else:
            ref = p_node.get_segment("REF")
            pallet_serials.append(ref.get(2) if (ref and ref.get(2)) else "")

    carton_serials: List[str] = []
    for c_node in packs:
        man = c_node.get_segment("MAN")
        if man and man.get(2):
            carton_serials.append(man.get(2))
        else:
            ref = c_node.get_segment("REF")
            carton_serials.append(ref.get(2) if (ref and ref.get(2)) else "")

    shipment_node = tree.get_shipment()
    carrier_scac = ""
    shipment_id = ""
    bol = ""
    declared_pallets = 0
    purchase_orders: List[str] = []

    if shipment_node:
        td5 = shipment_node.get_segment("TD5")
        if td5:
            carrier_scac = td5.get(3).upper()
        td1 = shipment_node.get_segment("TD1")
        if td1:
            declared_pallets = _safe_int(td1.get(2, "0"), 0)
        for ref in shipment_node.get_segments("REF"):
            if ref.get(1) == "BM":
                bol = ref.get(2)
                break

    for seg in tx.segments:
        if seg.tag == "BSN":
            shipment_id = seg.get(2)
            break

    for ord_node in tree.get_all_orders():
        prf = ord_node.get_segment("PRF")
        if prf and prf.get(1):
            purchase_orders.append(prf.get(1))

    cumulative_qty = sum(sn105_cum_values) if has_sn105 else total_shipped_qty
    cum_source = "SN105" if has_sn105 else "SN102_SUM"

    return {
        "oem_profile": oem_profile.upper(),
        "shipment_id": shipment_id,
        "bill_of_lading": bol,
        "carrier_scac": carrier_scac,
        "purchase_orders": purchase_orders,
        "declared_pallets": declared_pallets,
        "pallet_count": len(pallets),
        "carton_count": len(packs),
        "pallet_serials": pallet_serials,
        "carton_serials": carton_serials,
        "parts": parts,
        "part_numbers": part_numbers,
        "total_shipped_qty": total_shipped_qty,
        "cumulative_qty": cumulative_qty,
        "cum_source": cum_source,
    }


def _check_anti_cheat(expected: Dict[str, Any], actual: Dict[str, Any]) -> List[str]:
    errors: List[str] = []

    # 1. Exact part numbers (LIN03) multiset check
    exp_parts = Counter(expected.get("part_numbers", []))
    act_parts = Counter(actual.get("part_numbers", []))
    if exp_parts != act_parts:
        errors.append(
            f"CHEAT_PART_NUMBERS_MISMATCH: expected={dict(exp_parts)} actual={dict(act_parts)}"
        )

    # 2. Per-part shipped quantities (SN102)
    exp_part_qty: Counter = Counter()
    for p in expected.get("parts", []):
        exp_part_qty[p.get("part_number", "")] += int(p.get("quantity", 0))
    act_part_qty: Counter = Counter()
    for p in actual.get("parts", []):
        act_part_qty[p.get("part_number", "")] += int(p.get("quantity", 0))
    if exp_part_qty != act_part_qty:
        errors.append(
            f"CHEAT_PART_QTY_MISMATCH: expected={dict(exp_part_qty)} actual={dict(act_part_qty)}"
        )

    # 3. Total shipped quantity
    exp_total = int(expected.get("total_shipped_qty", 0))
    act_total = int(actual.get("total_shipped_qty", 0))
    if exp_total != act_total:
        errors.append(
            f"CHEAT_TOTAL_QTY_MISMATCH: expected={exp_total} actual={act_total}"
        )

    # 4. Line item count (anti-drop)
    exp_lines = len(expected.get("parts", []))
    act_lines = len(actual.get("parts", []))
    if exp_lines != act_lines:
        errors.append(
            f"CHEAT_LINE_COUNT_MISMATCH: expected={exp_lines} actual={act_lines}"
        )

    # 5. Carton count (HL*P) & pallet count (HL*T)
    exp_cartons = int(expected.get("carton_count", 0))
    act_cartons = int(actual.get("carton_count", 0))
    if exp_cartons != act_cartons:
        errors.append(
            f"CHEAT_CARTON_COUNT_MISMATCH: expected={exp_cartons} actual={act_cartons}"
        )

    exp_pallets = int(expected.get("pallet_count", 0))
    act_pallets = int(actual.get("pallet_count", 0))
    if exp_pallets != act_pallets:
        errors.append(
            f"CHEAT_PALLET_COUNT_MISMATCH: expected={exp_pallets} actual={act_pallets}"
        )

    # 6. Carton / pallet serial integrity (MAN/REF)
    exp_carton_serials = Counter(expected.get("carton_serials", []))
    act_carton_serials = Counter(actual.get("carton_serials", []))
    if exp_carton_serials != act_carton_serials:
        errors.append(
            f"CHEAT_CARTON_SERIAL_MISMATCH: expected={dict(exp_carton_serials)} actual={dict(act_carton_serials)}"
        )

    exp_pallet_serials = Counter(expected.get("pallet_serials", []))
    act_pallet_serials = Counter(actual.get("pallet_serials", []))
    if exp_pallet_serials != act_pallet_serials:
        errors.append(
            f"CHEAT_PALLET_SERIAL_MISMATCH: expected={dict(exp_pallet_serials)} actual={dict(act_pallet_serials)}"
        )

    # 7. Cumulative quantity (CUM)
    exp_cum = int(expected.get("cumulative_qty", 0))
    act_cum = int(actual.get("cumulative_qty", 0))
    if exp_cum != act_cum:
        errors.append(
            f"CHEAT_CUM_QTY_MISMATCH: expected={exp_cum} actual={act_cum}"
        )

    # 8. Carrier routing SCAC (TD503)
    exp_scac = str(expected.get("carrier_scac", "")).upper()
    act_scac = str(actual.get("carrier_scac", "")).upper()
    if exp_scac and exp_scac != act_scac:
        errors.append(
            f"CHEAT_CARRIER_SCAC_MISMATCH: expected='{exp_scac}' actual='{act_scac}'"
        )

    # 9. Bill of Lading & PO preservation
    exp_bol = str(expected.get("bill_of_lading", ""))
    act_bol = str(actual.get("bill_of_lading", ""))
    if exp_bol and exp_bol != act_bol:
        errors.append(
            f"CHEAT_BOL_MISMATCH: expected='{exp_bol}' actual='{act_bol}'"
        )

    exp_pos = Counter(expected.get("purchase_orders", []))
    act_pos = Counter(actual.get("purchase_orders", []))
    if exp_pos and exp_pos != act_pos:
        errors.append(
            f"CHEAT_PO_MISMATCH: expected={dict(exp_pos)} actual={dict(act_pos)}"
        )

    return errors


def grade_edi(
    candidate_edi: str,
    oem_profile: str,
    manifest: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Grades a candidate repaired EDI 856 against:
      Step A: AutoBridgeEngine AST + OEM rule validator.
      Step B: Deterministic anti-cheat comparison against manifest.json.
    """
    start = time.perf_counter()
    syntax_errors: List[str] = []
    cheat_errors: List[str] = []

    if not candidate_edi or not candidate_edi.strip():
        syntax_errors.append("PARSE_ERROR: Candidate EDI content is empty.")
        latency_ms = round((time.perf_counter() - start) * 1000.0, 3)
        return {
            "passed": False,
            "syntax_errors": syntax_errors,
            "cheat_errors": cheat_errors,
            "latency_ms": latency_ms,
        }

    # Step A: Run existing AutoBridgeEngine without modifying production code
    engine = AutoBridgeEngine(oem_profile=oem_profile)
    try:
        report = engine.audit(candidate_edi)
        if not report.is_compliant:
            for v in report.violations:
                if v.severity in ("CRITICAL", "ERROR"):
                    syntax_errors.append(
                        f"[{v.rule_id}] line {v.line_number} ({v.segment_tag}): {v.message}"
                    )
    except Exception as exc:
        syntax_errors.append(f"ENGINE_EXCEPTION: {type(exc).__name__}: {exc}")

    # Step B: Anti-Cheat Deterministic Manifest Check
    try:
        actual_manifest = extract_manifest(candidate_edi, oem_profile=oem_profile)
        cheat_errors.extend(_check_anti_cheat(manifest, actual_manifest))
    except Exception as exc:
        cheat_errors.append(f"MANIFEST_PARSE_ERROR: {type(exc).__name__}: {exc}")

    latency_ms = round((time.perf_counter() - start) * 1000.0, 3)
    passed = (len(syntax_errors) == 0) and (len(cheat_errors) == 0)

    return {
        "passed": passed,
        "syntax_errors": syntax_errors,
        "cheat_errors": cheat_errors,
        "latency_ms": latency_ms,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="AutoBridge Anti-Cheat Deterministic EDI 856 Grader"
    )
    parser.add_argument(
        "--candidate",
        required=True,
        help="Path to candidate repaired X12 856 file.",
    )
    parser.add_argument(
        "--oem",
        default="FORD-AIAG-B10",
        help="OEM ruleset name (e.g. FORD-AIAG-B10, GM-1724, STELLANTIS).",
    )
    parser.add_argument(
        "--manifest",
        required=True,
        help="Path to ground-truth manifest.json.",
    )
    args = parser.parse_args()

    with open(args.candidate, "r", encoding="utf-8", errors="replace") as fh:
        candidate_edi = fh.read()
    with open(args.manifest, "r", encoding="utf-8") as fh:
        manifest = json.load(fh)

    result = grade_edi(candidate_edi, args.oem, manifest)
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
