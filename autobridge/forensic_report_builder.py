"""Build a local, evidence-only HTML review."""
import argparse
from html import escape
import glob
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from autobridge.forensic import ForensicAuditor


def build_forensic_html_report(batch_res, company_name, out_path):
    rows = "".join(
        f"<tr><td>{escape(row['filename'])}</td><td>{escape(row['status'])}</td>"
        f"<td>{escape(', '.join(row['rule_ids']) or '—')}</td></tr>"
        for row in batch_res["files"])
    html = f"""<!doctype html><html lang="en"><meta charset="utf-8">
    <title>AutoBridge · 856 review</title>
    <style>body{{max-width:60rem;margin:5% auto;padding:1rem;color:#173e35;font:16px/1.6 system-ui}}
    table{{width:100%;border-collapse:collapse}}th,td{{text-align:left;padding:.6rem;border-bottom:1px solid #bbb;overflow-wrap:anywhere}}</style>
    <p>AutoBridge Labs · {escape(batch_res['oem_profile'])} · Sample checks</p>
    <h1>856 review for {escape(company_name)}</h1>
    <p>{batch_res['total_files_audited']} files · {batch_res['checks_passed']} passed selected checks ·
    {batch_res['needs_review']} need review · {batch_res['unable_to_verify']} unable to verify</p>
    <table><thead><tr><th>File</th><th>Result</th><th>Rule IDs</th></tr></thead><tbody>{rows}</tbody></table>
    <p>Confirm the current partner requirements and physical load separately. Financial impact requires actual debit records.</p></html>"""
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as output:
        output.write(html)
    return out_path


def main():
    parser = argparse.ArgumentParser(description="AutoBridge Standalone Executive Forensic Report Builder")
    parser.add_argument("target", help="Directory or single EDI file to audit")
    parser.add_argument("--company", default="Prospective Tier-1 Supplier", help="Target company name")
    parser.add_argument("--oem", default="FORD-AIAG-B10", help="OEM standard")
    parser.add_argument("--out", default=None, help="Output HTML file path")
    args = parser.parse_args()

    file_paths = []
    if os.path.isfile(args.target):
        file_paths = [args.target]
    else:
        for p in ["*.856", "*.edi", "*.txt", "*.x12"]:
            file_paths.extend(glob.glob(os.path.join(args.target, p)))

    if not file_paths:
        print(f"Error: No EDI files found in '{args.target}'", file=sys.stderr)
        sys.exit(1)

    auditor = ForensicAuditor(oem_profile=args.oem)
    batch_res = auditor.audit_batch(file_paths)
    
    clean_company = args.company.replace(" ", "_").replace("/", "_")
    out_file = args.out or os.path.join(os.getcwd(), f"{clean_company}_856_Review.html")
    
    saved_path = build_forensic_html_report(batch_res, args.company, out_file)
    print(f"✅ Executive Forensic Report Created: {saved_path}")


if __name__ == "__main__":
    main()
