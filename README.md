<p align="center">
  <img src="ui/logo_brand_transparent.png" width="340" alt="AutoBridge Labs Logo" />
</p>

# AutoBridge (`autobridge`)

[![CI](https://github.com/gana04982-ship-it/autobridge/actions/workflows/ci.yml/badge.svg)](https://github.com/gana04982-ship-it/autobridge/actions/workflows/ci.yml)
[![Pages Deployment](https://github.com/gana04982-ship-it/autobridge/actions/workflows/deploy-pages.yml/badge.svg)](https://github.com/gana04982-ship-it/autobridge/actions/workflows/deploy-pages.yml)

Investigate a recurring advance ship notice (ASN) problem with your EDI team. Run a
[fictional example](https://autobridge.sarkaargroups.com/ui/xray.html#ford-count)
or [compare an original and a cancellation](https://autobridge.sarkaargroups.com/ui/review.html#example).

**For review of authorized copies only.** This source revision stops automatic forwarding and automatic
edits to shipment facts. Do not replace an active dispatch process with the watcher.
Previously packaged Windows releases may still have the old behavior.

## What the checks mean

The Python and browser engines check a single original X12 004010 856 in one SH group
and one interchange. The sample expects pallet declarations and uses the legacy
profile key `FORD-AIAG-B10` (alias `FORD`). This is a limited set of examples.
It cannot certify Ford, GM, Stellantis or any other partner's acceptance.

| Result | Interpretation |
| --- | --- |
| `needs_review` | Inspect the reported segment positions, counted from ISA. Check the source records before editing a mapping. |
| `unable_to_verify` | Unsupported input, profile or format. Split batches outside this tool and confirm the applicable partner guide. |
| `checks_passed` | No finding in selected checks. Still reconcile the manifest, partner responses, labels and physical shipment. |

The sample checks include envelope references and counts, HL relationships, pallet counts,
selected references, part and quantity fields, label serials and calendar dates.
A positive quantity of 80 can pass even if the order required 100. The separate local
comparison page surfaces literal differences for one item in each notice (BSN01 00 and 01).
Missing or ambiguous values stay unverified. It cannot establish acceptance or cancellation eligibility.

## Run with a sample

From the repository root, with Python 3.9 or later, run the following example.

```python
from pathlib import Path
from autobridge.engine import AutoBridgeEngine
from autobridge.repair import AutoRepairEngine

text = Path("samples/ford_dock_rejection_trap.edi").read_text(encoding="utf-8")
report = AutoBridgeEngine().audit(text)
print(report.status, [(v.line_number, v.rule_id) for v in report.violations])
assert AutoRepairEngine().repair(text)["repaired_edi"] == text
```

Use `python -m unittest discover tests -v` for the suite or
`python -m unittest tests.test_review_contract -v` for regression cases.
Install Node.js 18+ for the browser engine comparison tests. Python alone skips these.
The cases are synthetic. A passing suite says nothing about real partner acceptance rates.

## Integration changes

* Only an isolated ST-through-SE segment count error can produce a proposed copy.
  The engine rechecks it and leaves the original result flagged. The licensed CLI
  command `repair FILE --out NEWFILE` creates a new file only when this preview is available.
  It returns 2 while the original requires review. Audit returns 0 for selected checks
  passed, 2 for findings or unsupported inputs and 3 when licensing blocks execution.
* Watch mode leaves sources in place and writes JSON under `ARCHIVE/reviews`.
  The default archive sits alongside the input folder. The legacy outbound argument
  is required but unused. Use separate directories and protect records and filenames.
* X-Ray and the comparison tool work on input in browser memory. Studio may request
  a trial allowance and uses session storage for an optional internal review record.
  The desktop app also uses the local workstation service. Treat saved reports, printouts
  and proposed copies as sensitive.
* For a recurring exception, see the [review scope](https://autobridge.sarkaargroups.com/ui/review.html).
  Start with a description only and agree on data handling before sharing any examples.

## Attribution and license

AutoBridge Labs · [Sarkaar Groups](https://sarkaargroups.com).
The project designates the source as MIT. The desktop and CLI contain activation checks.
See [pricing](ui/pricing.html), [privacy](ui/privacy.html) and [terms](ui/terms.html).
