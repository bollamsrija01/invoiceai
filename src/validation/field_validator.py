"""Field-level, date, currency, vendor, and invoice number validation rules."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from rapidfuzz import fuzz

from src.database.db import normalize_vendor_name
from src.extraction.deterministic_extractor import normalize_date_str


@dataclass
class ValidationIssue:
    rule_name: str
    passed: bool
    result_label: str  # "Passed" | "Potential Issue" | "Requires Review"
    severity: str  # "Info" | "Warning" | "Critical"
    explanation: str
    recommended_action: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_name": self.rule_name,
            "passed": self.passed,
            "result_label": self.result_label,
            "severity": self.severity,
            "explanation": self.explanation,
            "recommended_action": self.recommended_action,
        }


def _parse_iso_date(val: str | None) -> date | None:
    if not val:
        return None
    norm = normalize_date_str(val) or val.strip()
    try:
        return datetime.strptime(norm, "%Y-%m-%d").date()
    except ValueError:
        return None


def run_field_validations(
    vendor_name: str | None,
    invoice_number: str | None,
    invoice_date: str | None,
    due_date: str | None,
    grand_total: float | None,
    currency: str | None,
    known_vendors: list[str] | None = None,
    default_currency: str = "GBP",
    reference_today: date | None = None,
) -> list[ValidationIssue]:
    """Execute Rules 1, 2, 5, 6, and 7 on extracted invoice attributes."""
    issues: list[ValidationIssue] = []
    today = reference_today or date.today()

    # Rule 1: Required Fields
    missing_req: list[str] = []
    if not (vendor_name and vendor_name.strip()):
        missing_req.append("Vendor Name")
    if not (invoice_number and invoice_number.strip()):
        missing_req.append("Invoice Number")
    if not (invoice_date and invoice_date.strip()):
        missing_req.append("Invoice Date")
    if grand_total is None:
        missing_req.append("Grand Total")

    if missing_req:
        issues.append(
            ValidationIssue(
                rule_name="Rule 1: Required Fields",
                passed=False,
                result_label="Requires Review",
                severity="Critical",
                explanation=f"Missing mandatory field(s): {', '.join(missing_req)}.",
                recommended_action="Inspect the original invoice and enter missing mandatory fields manually.",
            )
        )
    else:
        issues.append(
            ValidationIssue(
                rule_name="Rule 1: Required Fields",
                passed=True,
                result_label="Passed",
                severity="Info",
                explanation="All mandatory fields (Vendor Name, Invoice Number, Invoice Date, Grand Total) are present.",
                recommended_action="No action required.",
            )
        )

    # Rule 2: Date Validation
    inv_dt = _parse_iso_date(invoice_date)
    due_dt = _parse_iso_date(due_date)
    date_problems: list[str] = []
    date_severity = "Info"

    if not invoice_date:
        date_problems.append("Invoice date is missing.")
        date_severity = "Warning"
    elif inv_dt is None:
        date_problems.append(f"Invoice date '{invoice_date}' has an invalid or unrecognized format.")
        date_severity = "Critical"
    else:
        if inv_dt > today + timedelta(days=7):
            date_problems.append(
                f"Invoice date {inv_dt.isoformat()} is unusually far in the future (today: {today.isoformat()})."
            )
            date_severity = "Warning"
        if inv_dt < today - timedelta(days=365 * 5):
            date_problems.append(f"Invoice date {inv_dt.isoformat()} is more than 5 years old.")
            date_severity = "Warning"

    if due_date:
        if due_dt is None:
            date_problems.append(f"Due date '{due_date}' has an invalid or unrecognized format.")
            date_severity = "Warning" if date_severity == "Info" else date_severity
        elif inv_dt is not None and due_dt < inv_dt:
            date_problems.append(
                f"Due date ({due_dt.isoformat()}) is earlier than invoice date ({inv_dt.isoformat()})."
            )
            date_severity = "Critical"

    if date_problems:
        issues.append(
            ValidationIssue(
                rule_name="Rule 2: Date Validation",
                passed=False,
                result_label="Potential Issue",
                severity=date_severity,
                explanation=" ".join(date_problems),
                recommended_action="Verify invoice and payment due dates against the source document.",
            )
        )
    else:
        issues.append(
            ValidationIssue(
                rule_name="Rule 2: Date Validation",
                passed=True,
                result_label="Passed",
                severity="Info",
                explanation="Invoice date and due date (if present) are valid and chronologically consistent.",
                recommended_action="No action required.",
            )
        )

    # Rule 5: Currency Validation
    if not currency or not currency.strip():
        issues.append(
            ValidationIssue(
                rule_name="Rule 5: Currency Validation",
                passed=False,
                result_label="Requires Review",
                severity="Warning",
                explanation="Currency could not be identified on the invoice.",
                recommended_action=f"Confirm invoice currency (council default: {default_currency}).",
            )
        )
    elif currency.strip().upper() != default_currency.upper():
        issues.append(
            ValidationIssue(
                rule_name="Rule 5: Currency Validation",
                passed=False,
                result_label="Requires Review",
                severity="Warning",
                explanation=f"Extracted currency '{currency.upper()}' differs from council default '{default_currency}'.",
                recommended_action="Verify foreign currency handling and exchange rate authorization.",
            )
        )
    else:
        issues.append(
            ValidationIssue(
                rule_name="Rule 5: Currency Validation",
                passed=True,
                result_label="Passed",
                severity="Info",
                explanation=f"Currency '{currency.upper()}' matches council default ({default_currency}).",
                recommended_action="No action required.",
            )
        )

    # Rule 6: Vendor Validation
    if not (vendor_name and vendor_name.strip()):
        issues.append(
            ValidationIssue(
                rule_name="Rule 6: Vendor Validation",
                passed=False,
                result_label="Requires Review",
                severity="Critical",
                explanation="Vendor name is missing.",
                recommended_action="Identify and confirm the supplier against the council's approved vendor register.",
            )
        )
    else:
        norm_v = normalize_vendor_name(vendor_name)
        near_matches: list[tuple[str, float]] = []
        for kv in known_vendors or []:
            norm_kv = normalize_vendor_name(kv)
            if not norm_kv or norm_kv == norm_v:
                continue
            sim = fuzz.token_sort_ratio(norm_v, norm_kv)
            if 78 <= sim < 100:
                near_matches.append((kv, sim))

        if len(vendor_name.strip()) < 3 or re.fullmatch(r"[\d\W]+", vendor_name.strip()):
            issues.append(
                ValidationIssue(
                    rule_name="Rule 6: Vendor Validation",
                    passed=False,
                    result_label="Potential Issue",
                    severity="Warning",
                    explanation=f"Vendor name '{vendor_name}' appears incomplete or non-standard.",
                    recommended_action="Verify full legal supplier name from the invoice header.",
                )
            )
        elif near_matches:
            best_name, best_sim = max(near_matches, key=lambda x: x[1])
            issues.append(
                ValidationIssue(
                    rule_name="Rule 6: Vendor Validation",
                    passed=False,
                    result_label="Requires Review",
                    severity="Warning",
                    explanation=(
                        f"Vendor '{vendor_name}' is similar ({best_sim:.0f}%) to existing supplier "
                        f"record '{best_name}'."
                    ),
                    recommended_action="Confirm whether this is the same supplier (OCR variance) or a distinct entity.",
                )
            )
        else:
            issues.append(
                ValidationIssue(
                    rule_name="Rule 6: Vendor Validation",
                    passed=True,
                    result_label="Passed",
                    severity="Info",
                    explanation=f"Vendor '{vendor_name}' passed structural consistency checks.",
                    recommended_action="Confirm supplier exists in council's external ERP vendor master before payment.",
                )
            )

    # Rule 7: Invoice Number Validation
    suspicious_tokens = {"NA", "N/A", "NONE", "TBD", "UNKNOWN", "NULL", "0000", "INVOICE"}
    if not (invoice_number and invoice_number.strip()):
        issues.append(
            ValidationIssue(
                rule_name="Rule 7: Invoice Number Validation",
                passed=False,
                result_label="Requires Review",
                severity="Critical",
                explanation="Invoice number is missing.",
                recommended_action="Locate the invoice reference number on the original document.",
            )
        )
    else:
        inv_clean = invoice_number.strip()
        if inv_clean.upper() in suspicious_tokens or len(inv_clean) < 3 or not re.search(r"\d", inv_clean):
            issues.append(
                ValidationIssue(
                    rule_name="Rule 7: Invoice Number Validation",
                    passed=False,
                    result_label="Potential Issue",
                    severity="Warning",
                    explanation=f"Invoice number '{inv_clean}' appears incomplete or suspicious (missing digits or placeholder).",
                    recommended_action="Verify the exact invoice reference number on the original document.",
                )
            )
        else:
            issues.append(
                ValidationIssue(
                    rule_name="Rule 7: Invoice Number Validation",
                    passed=True,
                    result_label="Passed",
                    severity="Info",
                    explanation=f"Invoice number '{inv_clean}' is structurally valid.",
                    recommended_action="No action required.",
                )
            )

    return issues
