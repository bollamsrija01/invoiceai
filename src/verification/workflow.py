"""Verification decision rules and post-edit re-validation workflow.

IMPORTANT:
Verification status NEVER authorizes payment. Final payment approval must
always be completed by an authorized human clerk through the council's
official payment authorization system.
"""

from __future__ import annotations

from typing import Any

from src.database.db import DatabaseManager
from src.duplicate_detection.detector import detect_duplicate_candidates
from src.validation.field_validator import ValidationIssue, run_field_validations
from src.validation.financial_validator import run_financial_validations


PAYMENT_DISCLAIMER = (
    "Verification status does not authorize payment. Final payment approval must be "
    "completed through the council's authorized payment process."
)


def evaluate_initial_verification_status(
    *,
    extraction_status: str,
    overall_confidence: float,
    duplicate_risk: str,
    validations: list[ValidationIssue],
    medium_threshold: int = 70,
) -> str:
    """Apply deterministic triage rules for initial invoice verification status.

    Returns one of: 'VERIFIED', 'NEEDS REVIEW', 'FLAGGED'.
    """
    if extraction_status == "unreadable":
        return "FLAGGED"

    if duplicate_risk == "High Risk":
        return "FLAGGED"

    # Serious financial inconsistency -> FLAGGED
    for v in validations:
        if not v.passed and v.severity == "Critical" and "Financial" in v.rule_name:
            return "FLAGGED"

    # Unresolved medium/low duplicate, missing critical fields, low confidence, or warnings -> NEEDS REVIEW
    if duplicate_risk in {"Medium Risk", "Low Risk"}:
        return "NEEDS REVIEW"

    if overall_confidence < medium_threshold:
        return "NEEDS REVIEW"

    if any(not v.passed for v in validations):
        return "NEEDS REVIEW"

    return "VERIFIED"


def can_clerk_mark_verified(
    validations: list[Any],
    duplicate_matches: list[Any],
    vendor_name: str | None,
    invoice_number: str | None,
    invoice_date: str | None,
    grand_total: float | None,
) -> tuple[bool, list[str]]:
    """Check whether an invoice meets minimum safety criteria to be marked VERIFIED."""
    blockers: list[str] = []
    if not (vendor_name and invoice_number and invoice_date and grand_total is not None):
        blockers.append("Mandatory fields (Vendor Name, Invoice Number, Invoice Date, Grand Total) must all be populated.")

    for v in validations:
        passed = v.passed if hasattr(v, "passed") else v.get("passed", True)
        severity = v.severity if hasattr(v, "severity") else v.get("severity", "Info")
        rule_name = v.rule_name if hasattr(v, "rule_name") else v.get("rule_name", "")
        if not passed and severity == "Critical":
            blockers.append(f"Critical validation issue unresolved: {rule_name}")

    for m in duplicate_matches:
        risk = m.risk_level if hasattr(m, "risk_level") else m.get("risk_level")
        res = m.resolution_status if hasattr(m, "resolution_status") else m.get("resolution_status")
        if risk == "High Risk" and res == "Unresolved":
            blockers.append("Unresolved High Risk duplicate warning must be investigated and resolved first.")
        if res == "Confirmed Duplicate":
            blockers.append("Invoice has been confirmed as a duplicate and cannot be marked VERIFIED.")

    return len(blockers) == 0, blockers


def revalidate_invoice_in_db(db: DatabaseManager, invoice_id: str, settings: dict[str, Any]) -> list[ValidationIssue]:
    """Re-run field and financial validations after a clerk edits extracted invoice fields."""
    inv = db.get_invoice_detail(invoice_id)
    if inv is None:
        raise ValueError(f"Invoice '{invoice_id}' not found.")

    known_vendors = db.get_known_vendors()
    field_issues = run_field_validations(
        vendor_name=inv.vendor_name,
        invoice_number=inv.invoice_number,
        invoice_date=inv.invoice_date,
        due_date=inv.due_date,
        grand_total=inv.grand_total,
        currency=inv.currency,
        known_vendors=known_vendors,
        default_currency=str(settings.get("default_currency", "GBP")),
    )
    line_items_dicts = [
        {
            "description": li.description,
            "quantity": li.quantity,
            "unit_price": li.unit_price,
            "tax_rate": li.tax_rate,
            "tax_amount": li.tax_amount,
            "line_total": li.line_total,
        }
        for li in inv.line_items
    ]
    fin_issues = run_financial_validations(
        subtotal=inv.subtotal,
        tax_amount=inv.tax_amount,
        discount=inv.discount,
        additional_charges=inv.additional_charges,
        grand_total=inv.grand_total,
        amount_due=inv.amount_due,
        line_items=line_items_dicts,
        rounding_tolerance=float(settings.get("rounding_tolerance", 0.05)),
    )
    all_issues = field_issues + fin_issues
    db.replace_validation_results(invoice_id, [i.to_dict() for i in all_issues])

    # Re-evaluate duplicate detection in case clerk edited vendor, invoice #, date, or amount
    other_invoices = db.get_all_invoices_for_duplicate_check(exclude_invoice_id=invoice_id)
    _, dup_candidates = detect_duplicate_candidates(
        document_hash=inv.document_hash,
        vendor_name=inv.vendor_name,
        invoice_number=inv.invoice_number,
        invoice_date=inv.invoice_date,
        grand_total=inv.grand_total,
        existing_invoices=other_invoices,
    )
    db.sync_duplicate_matches(invoice_id, [d.to_db_dict() for d in dup_candidates])
    return all_issues
