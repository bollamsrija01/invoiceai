"""Multi-signal duplicate invoice detection engine.

Implements 5 independent signals:
1. Exact normalized invoice number + normalized vendor name (High Risk).
2. Same normalized vendor name + same grand total (Medium Risk - requires human review,
   because two legitimate invoices can share identical amounts).
3. Same vendor + same invoice date + invoice number differing only in formatting (High Risk).
4. Similar invoice numbers via fuzzy string similarity (Medium / Low Risk).
5. Identical SHA-256 document hash (High Risk).

IMPORTANT LIMITATION:
Matching against InvoiceGuard AI's database cannot prove an invoice has never been
paid in an external council ERP or legacy payment system.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from rapidfuzz import fuzz

from src.database.db import normalize_invoice_number, normalize_vendor_name
from src.database.models import Invoice


@dataclass
class DetectedDuplicateCandidate:
    matched_invoice_id: str
    matched_invoice_number: str | None
    matched_vendor_name: str | None
    matched_amount: float | None
    matched_date: str | None
    risk_level: str  # "High Risk" | "Medium Risk" | "Low Risk"
    match_score: float
    matching_reasons: list[str]

    def to_db_dict(self) -> dict[str, Any]:
        return {
            "matched_invoice_id": self.matched_invoice_id,
            "risk_level": self.risk_level,
            "match_score": round(self.match_score, 1),
            "matching_reasons": json.dumps(self.matching_reasons),
            "resolution_status": "Unresolved",
        }


def detect_duplicate_candidates(
    *,
    document_hash: str,
    vendor_name: str | None,
    invoice_number: str | None,
    invoice_date: str | None,
    grand_total: float | None,
    existing_invoices: list[Invoice],
) -> tuple[str, list[DetectedDuplicateCandidate]]:
    """Compare a candidate invoice against existing database invoices.

    Returns (overall_risk_level, list_of_candidates).
    """
    norm_vendor = normalize_vendor_name(vendor_name)
    norm_inv_no = normalize_invoice_number(invoice_number)
    raw_inv_upper = (invoice_number or "").strip().upper()

    candidates: list[DetectedDuplicateCandidate] = []

    for prev in existing_invoices:
        reasons: list[str] = []
        risk_rank = 0  # 0=None, 1=Low, 2=Medium, 3=High
        score = 0.0

        prev_norm_vendor = prev.vendor_name_normalized or normalize_vendor_name(prev.vendor_name)
        prev_norm_inv = prev.invoice_number_normalized or normalize_invoice_number(prev.invoice_number)
        prev_raw_inv_upper = (prev.invoice_number or "").strip().upper()

        same_vendor = bool(norm_vendor and prev_norm_vendor and (
            norm_vendor == prev_norm_vendor or fuzz.token_sort_ratio(norm_vendor, prev_norm_vendor) >= 90
        ))

        # Signal 5: Same document uploaded more than once (SHA-256 hash)
        if document_hash and prev.document_hash == document_hash:
            reasons.append("Signal 5: Identical document file hash (SHA-256) already exists in database.")
            risk_rank = max(risk_rank, 3)
            score = max(score, 100.0)

        # Signal 1: Exact normalized invoice number and normalized vendor name
        if same_vendor and norm_inv_no and prev_norm_inv and norm_inv_no == prev_norm_inv:
            if raw_inv_upper == prev_raw_inv_upper:
                reasons.append(
                    f"Signal 1: Exact invoice number ('{invoice_number}') and normalized vendor ('{vendor_name}') match."
                )
            else:
                # Signal 3: Formatting differences
                reasons.append(
                    f"Signal 3: Same vendor and invoice number differing only in formatting "
                    f"('{invoice_number}' vs '{prev.invoice_number}')."
                )
            risk_rank = max(risk_rank, 3)
            score = max(score, 96.0)

        # Signal 3 (additional): Same vendor + same invoice date + high similarity invoice number
        if (
            same_vendor
            and invoice_date
            and prev.invoice_date
            and invoice_date == prev.invoice_date
            and norm_inv_no
            and prev_norm_inv
            and norm_inv_no != prev_norm_inv
        ):
            inv_sim = fuzz.ratio(norm_inv_no, prev_norm_inv)
            if inv_sim >= 78:
                reasons.append(
                    f"Signal 3: Same vendor, same invoice date ({invoice_date}), and closely matching "
                    f"invoice numbers ('{invoice_number}' vs '{prev.invoice_number}', {inv_sim:.0f}%)."
                )
                risk_rank = max(risk_rank, 3)
                score = max(score, 90.0)

        # Signal 2: Same vendor and same invoice amount
        if (
            same_vendor
            and grand_total is not None
            and prev.grand_total is not None
            and abs(float(grand_total) - float(prev.grand_total)) <= 0.01
        ):
            reasons.append(
                f"Signal 2: Same vendor and identical total amount ({grand_total:.2f}). "
                "Note: Two legitimate invoices (e.g. recurring fees) can share identical amounts; verify invoice number & period."
            )
            # Only Medium Risk on its own — never auto-reject!
            if risk_rank < 2:
                risk_rank = 2
            score = max(score, 72.0)

        # Signal 4: Similar invoice numbers (fuzzy match, different from exact normalized match)
        if norm_inv_no and prev_norm_inv and norm_inv_no != prev_norm_inv:
            sim = fuzz.ratio(norm_inv_no, prev_norm_inv)
            if same_vendor and sim >= 80:
                reasons.append(
                    f"Signal 4: Similar invoice numbers for same vendor "
                    f"('{invoice_number}' vs '{prev.invoice_number}', {sim:.0f}% similarity)."
                )
                risk_rank = max(risk_rank, 2 if sim >= 88 else 1)
                score = max(score, float(sim) * 0.85)
            elif not same_vendor and sim >= 92 and len(norm_inv_no) >= 5:
                reasons.append(
                    f"Signal 4: Highly similar invoice number across different vendor labels "
                    f"('{invoice_number}' vs '{prev.invoice_number}', {sim:.0f}% similarity)."
                )
                risk_rank = max(risk_rank, 1)
                score = max(score, 62.0)

        if risk_rank > 0:
            risk_label = {3: "High Risk", 2: "Medium Risk", 1: "Low Risk"}[risk_rank]
            candidates.append(
                DetectedDuplicateCandidate(
                    matched_invoice_id=prev.id,
                    matched_invoice_number=prev.invoice_number,
                    matched_vendor_name=prev.vendor_name,
                    matched_amount=prev.grand_total,
                    matched_date=prev.invoice_date,
                    risk_level=risk_label,
                    match_score=score,
                    matching_reasons=reasons,
                )
            )

    candidates.sort(key=lambda c: c.match_score, reverse=True)
    if any(c.risk_level == "High Risk" for c in candidates):
        overall = "High Risk"
    elif any(c.risk_level == "Medium Risk" for c in candidates):
        overall = "Medium Risk"
    elif any(c.risk_level == "Low Risk" for c in candidates):
        overall = "Low Risk"
    else:
        overall = "No Match Found"

    return overall, candidates
