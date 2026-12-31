"""Check one 004010 shipment with the limited AutoBridge sample profile."""
from datetime import datetime
import re

from autobridge.core.delimiters import extract_delimiters
from autobridge.core.lexer import tokenize_x12
from autobridge.core.envelope import validate_envelopes
from autobridge.core.hl_tree import build_hl_tree
from autobridge.rules.ford_aiag import audit_ford_aiag
from autobridge.models.report import AuditReport, RuleViolation, ShipmentSummary

PROFILE = "FORD-AIAG-B10"


def unavailable(profile, code, message):
    finding = RuleViolation(code, "CRITICAL", 1, "ISA", message, "",
                            "Single X12 004010 856 · sample rules",
                            "Confirm the file and partner guide with your EDI owner.")
    return AuditReport(False, profile, 1, 1, 0, [finding], ShipmentSummary(),
                       status="unable_to_verify")


def check_scope(segments, text, delimiters):
    # Refuse unsupported structures before any rules can inspect only a subset.
    envelope = [s.tag for s in segments if s.tag in {"ISA","GS","ST","SE","GE","IEA"}]
    if envelope != ["ISA","GS","ST","SE","GE","IEA"] or len(segments) < 6:
        return "One complete interchange, group and transaction is required. Split batches first."
    if ([s.tag for s in segments[:3]] != ["ISA","GS","ST"] or
            [s.tag for s in segments[-3:]] != ["SE","GE","IEA"]):
        return "Unexpected segments outside the transaction."
    term = delimiters.segment_terminator
    if (term == delimiters.component_separator or
            text.lstrip('\ufeff \t\r\n').split(term)[-1].strip() or
            any(not part.strip() for part in text.lstrip('\ufeff \t\r\n').split(term)[:-1])):
        return "Check segment delimiters and the final terminator."
    isa, gs, st = segments[:3]
    if gs.get(1) != "SH" or gs.get(8) != "004010" or st.get(1) != "856":
        return "Only the sample 004010 SH / 856 format is supported."
    if not all(s.get(i).strip() for s, i in [(isa,13),(gs,6),(st,2),
                                               (segments[-3],2),(segments[-2],2),(segments[-1],2)]):
        return "A required envelope control number is missing."
    for s in segments:
        if s.tag == "BSN" and s.get(1) != "00":
            return "Only original notices are covered. Compare cancellations separately."
    if sum(s.tag == "BSN" for s in segments) > 1:
        return "Multiple shipment headers require separate review."
    if any(s.tag == "TD1" and not s.get(1).startswith("PLT") for s in segments):
        return "This sample profile only compares pallet declarations."
    return None


class AutoBridgeEngine:
    def __init__(self, oem_profile: str = PROFILE):
        key = str(oem_profile).strip().upper()
        self.oem_profile = PROFILE if key == "FORD" else key

    def audit(self, edi_content: str) -> AuditReport:
        if self.oem_profile != PROFILE:
            return unavailable(self.oem_profile, "UNSUPPORTED_PROFILE",
                               "No verified checks are available for this profile.")
        try:
            delimiters = extract_delimiters(edi_content)
            segments = tokenize_x12(edi_content, delimiters)
        except ValueError:
            return unavailable(PROFILE, "INVALID_X12", "Cannot read the ISA header or segments.")
        reason = check_scope(segments, edi_content, delimiters)
        if reason:
            return unavailable(PROFILE, "UNSUPPORTED_INPUT", reason)
        # Report segment positions rather than editor lines, even for compact X12.
        for position, segment in enumerate(segments, 1):
            segment.line_number = position
        envelope = validate_envelopes(segments)
        tx = envelope.groups[0].transaction_sets[0]
        tree = build_hl_tree(tx.segments)
        report = audit_ford_aiag(envelope, tree)

        def flag(code, s, message):
            report.violations.append(RuleViolation(
                code, "ERROR", s.line_number, s.tag, message, "", "AutoBridge sample profile",
                "Compare the original shipment record and trading partner guide."))

        # Dates are evidence, never a calendar arithmetic repair.
        dates = {}
        for s in segments:
            if s.tag == "DTM" and s.get(1) in ("011", "017"):
                value = s.get(2)
                try:
                    if not re.fullmatch("[0-9]{8}", value):
                        raise ValueError
                    date = datetime.strptime(value, "%Y%m%d").date()
                except ValueError:
                    flag("INVALID_DATE", s, "Expected a valid calendar date, YYYYMMDD.")
                else:
                    if s.get(1) in dates:
                        flag("AMBIGUOUS_DATE", s, "More than one date for this qualifier.")
                    dates[s.get(1)] = date, s
            if s.tag == "CTT" and s.get(1) != str(len(tree.nodes)):
                flag("CTT_HL_COUNT", s, "Check CTT01 against the number of HL loops.")
        if "011" in dates and "017" in dates and dates["017"][0] < dates["011"][0]:
            flag("INVERTED_DATE", dates["017"][1], "Arrival precedes departure.")
        serials = set()
        for pack in tree.get_all_packs():
            man = pack.get_segment("MAN")
            serial = man.get(2).strip() if man else ""
            if not serial:
                flag("MISSING_CARTON_SERIAL", man or pack.hl_segment, "Check the carton label serial.")
            elif serial in serials:
                flag("DUPLICATE_CARTON_SERIAL", man, "Two cartons use the same serial.")
            serials.add(serial)
        report.violations.sort(key=lambda v: (v.line_number, v.rule_id))
        report.total_violations = len(report.violations)
        report.is_compliant = not report.violations
        report.status = "needs_review" if report.violations else "checks_passed"
        return report
