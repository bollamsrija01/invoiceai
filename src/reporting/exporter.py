"""CSV and JSON report exporter backed strictly by database records."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

import pandas as pd

from src.database.db import DatabaseManager


def build_summary_report(db: DatabaseManager) -> dict[str, Any]:
    """Generate a live summary report directly from SQLite/PostgreSQL records."""
    invoices = db.list_invoices()
    total = len(invoices)
    extracted_ok = sum(
        1 for i in invoices if i.extraction_status in {"text_extracted", "ocr_success"}
    )
    needs_review = sum(1 for i in invoices if i.verification_status in {"NEEDS REVIEW", "PENDING"})
    verified = sum(1 for i in invoices if i.verification_status == "VERIFIED")
    flagged = sum(1 for i in invoices if i.verification_status == "FLAGGED")
    potential_dups = sum(
        1 for i in invoices if i.duplicate_risk in {"High Risk", "Medium Risk", "Low Risk"}
    )

    fin_failures = 0
    for inv in invoices:
        if any(
            (not v.passed) and ("Financial" in v.rule_name or "Line Item" in v.rule_name)
            for v in inv.validation_results
        ):
            fin_failures += 1

    total_val = round(sum(float(i.grand_total or 0.0) for i in invoices), 2)

    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "total_invoices_processed": total,
        "successfully_extracted_invoices": extracted_ok,
        "verified_invoices": verified,
        "invoices_requiring_review": needs_review,
        "flagged_invoices": flagged,
        "potential_duplicate_invoices": potential_dups,
        "financial_validation_failures": fin_failures,
        "total_invoice_value": total_val,
        "notice": (
            "Report reflects InvoiceGuard AI verification records only. "
            "Verification status does not authorize payment."
        ),
    }


def build_invoices_dataframe(db: DatabaseManager) -> pd.DataFrame:
    """Build a sanitized DataFrame of all invoices for display and CSV export."""
    invoices = db.list_invoices()
    rows: list[dict[str, Any]] = []
    for inv in invoices:
        failed_rules = [v.rule_name for v in inv.validation_results if not v.passed]
        rows.append(
            {
                "invoice_id": inv.id,
                "original_filename": inv.original_filename,
                "file_type": inv.file_type,
                "processing_mode": inv.processing_mode,
                "extraction_status": inv.extraction_status,
                "ocr_quality_score": inv.ocr_quality_score,
                "vendor_name": inv.vendor_name,
                "vendor_tax_id": inv.vendor_tax_id,
                "invoice_number": inv.invoice_number,
                "invoice_date": inv.invoice_date,
                "due_date": inv.due_date,
                "po_number": inv.po_number,
                "currency": inv.currency,
                "subtotal": inv.subtotal,
                "tax_amount": inv.tax_amount,
                "discount": inv.discount,
                "additional_charges": inv.additional_charges,
                "grand_total": inv.grand_total,
                "amount_due": inv.amount_due,
                "overall_confidence": inv.overall_confidence,
                "duplicate_risk": inv.duplicate_risk,
                "verification_status": inv.verification_status,
                "verified_by": inv.verified_by,
                "failed_validation_rules": "; ".join(failed_rules),
                "created_at": inv.created_at.isoformat() if inv.created_at else None,
                "updated_at": inv.updated_at.isoformat() if inv.updated_at else None,
            }
        )
    return pd.DataFrame(rows)


def export_report_csv(db: DatabaseManager) -> str:
    """Export invoice records to CSV string."""
    df = build_invoices_dataframe(db)
    if df.empty:
        return "invoice_id,original_filename,vendor_name,invoice_number,grand_total,verification_status\n"
    return df.to_csv(index=False)


def export_report_json(db: DatabaseManager) -> str:
    """Export summary statistics and sanitized invoice records as formatted JSON."""
    summary = build_summary_report(db)
    df = build_invoices_dataframe(db)
    records = df.where(pd.notnull(df), None).to_dict(orient="records") if not df.empty else []
    payload = {
        "summary": summary,
        "invoices": records,
    }
    return json.dumps(payload, indent=2, default=str)
