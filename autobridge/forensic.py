"""Report observed checks on historical copies, without estimating penalties."""
from collections import Counter
from pathlib import Path

from autobridge.engine import AutoBridgeEngine, PROFILE


class ForensicAuditor:
    def __init__(self, oem_profile=PROFILE):
        self.engine = AutoBridgeEngine(oem_profile)

    def audit_batch(self, file_paths):
        rows = []
        for path in file_paths:
            try:
                report = self.engine.audit(Path(path).read_bytes().decode("utf-8"))
                status = report.status
                rules = [v.rule_id for v in report.violations]
            except (OSError, ValueError):
                status, rules = "unable_to_verify", ["UNREADABLE_INPUT"]
            rows.append({"filename": Path(path).name, "status": status, "rule_ids": rules})
        counts = Counter(row["status"] for row in rows)
        return {"total_files_audited": len(rows), "oem_profile": self.engine.oem_profile,
                "checks_passed": counts["checks_passed"], "needs_review": counts["needs_review"],
                "unable_to_verify": counts["unable_to_verify"], "files": rows}

    @staticmethod
    def generate_executive_markdown_report(result, company_name="Shipment review"):
        def label(text):
            return "".join(ch if ch.isalnum() or ch in " _.-" else " " for ch in str(text))

        lines = [f"# 856 review · {label(company_name)}", "",
                 f"Profile · {label(result['oem_profile'])}",
                 f"Files · {result['total_files_audited']}",
                 f"Selected checks passed · {result['checks_passed']}",
                 f"Needs review · {result['needs_review']}",
                 f"Unable to verify · {result['unable_to_verify']}", "",
                 "The receiving partner decides acceptance. Financial impact requires actual debit records.",
                 "", "| File | Result | Findings |", "|---|---|---|"]
        for row in result["files"]:
            codes = ", ".join(row["rule_ids"]) or "—"
            lines.append(f"| {label(row['filename'])} | {row['status']} | {codes} |")
        return "\n".join(lines)
