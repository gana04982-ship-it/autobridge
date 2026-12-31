"""Compatibility API for a single, explicit SE01 preview. Never infer freight facts."""
from autobridge.engine import AutoBridgeEngine, PROFILE
from autobridge.core.delimiters import extract_delimiters


class AutoRepairEngine:
    def __init__(self, oem_profile: str = PROFILE):
        self.engine = AutoBridgeEngine(oem_profile)

    def repair(self, edi_content: str) -> dict:
        before = self.engine.audit(edi_content)
        proposal, changes = edi_content, []
        segments = []
        if before.status != "unable_to_verify":
            d = extract_delimiters(edi_content)
            sep, term = d.element_separator, d.segment_terminator
            parts = edi_content.split(term)
            segments = [s.strip() for s in parts[:-1]]
            if [v.rule_id for v in before.violations] == ["ENV_SE01_COUNT_MISMATCH"]:
                idx = len(segments) - 3
                count = idx - 2 + 1
                fields = parts[idx].split(sep)
                if fields[1].isascii() and fields[1].isdigit():
                    old = fields[1]
                    fields[1] = str(count)
                    parts[idx] = sep.join(fields)
                    candidate = term.join(parts)
                    if self.engine.audit(candidate).status == "checks_passed":
                        proposal = candidate
                        segments[idx] = parts[idx].strip()
                        changes.append({"line": idx + 1, "tag": "SE", "rule": "SE01",
                                        "action": f"Preview SE01 from {old} to {count}"})
        return {"repaired_edi": proposal, "repaired_segments": segments, "changes": changes,
                "changed_lines": [c["line"] for c in changes], "total_fixes": len(changes),
                "status": before.status, "requires_review": bool(before.violations),
                "preview_only": True, "violations": before.to_dict()["violations"]}
