"""Transparent, non-LLM-calibrated field confidence assessment.

Computes an estimated extraction reliability score (0-100%) using:
1. Document / OCR quality score.
2. Exact or normalized evidence match inside extracted document text.
3. Format & domain validation (dates, currency, email, numbers).
4. Schema validity & ambiguity flags.

NOTE: Confidence scores represent estimated extraction reliability ONLY and
must NEVER be treated as payment authorization.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from src.extraction.deterministic_extractor import normalize_date_str
from src.extraction.schemas import ExtractedFieldEvidence, StructuredInvoicePayload


@dataclass
class FieldConfidenceAssessment:
    score: float
    label: str  # "High Confidence" | "Medium Confidence" | "Low Confidence"
    verification_state: str  # "High Confidence" | "Needs Review"
    rationale: str


def classify_confidence(
    score: float,
    high_threshold: int = 90,
    medium_threshold: int = 70,
) -> tuple[str, str]:
    """Map numeric score to label and initial field verification state."""
    if score >= high_threshold:
        return "High Confidence", "High Confidence"
    if score >= medium_threshold:
        return "Medium Confidence", "Needs Review"
    return "Low Confidence", "Needs Review"


def _evidence_match_factor(
    value_str: str | None,
    evidence: str | None,
    raw_text: str,
) -> tuple[float, str]:
    if not value_str:
        return 0.0, "Field value is missing"
    if not raw_text:
        return 0.2, "Source document text unavailable"

    raw_lower = raw_text.lower()
    ev_clean = (evidence or "").strip()

    if ev_clean and ev_clean in raw_text:
        if value_str in ev_clean or value_str.lower() in ev_clean.lower():
            return 1.0, "Exact verbatim evidence & value matched in document"
        return 0.85, "Verbatim evidence snippet matched in document"

    if ev_clean and ev_clean.lower() in raw_lower:
        return 0.90, "Case-insensitive evidence matched in document"

    if value_str.lower() in raw_lower:
        return 0.82, "Extracted value found directly in document text"

    # Numeric normalization check (e.g. 1200.0 vs 1,200.00)
    compact_val = re.sub(r"[,\s£$€]", "", value_str)
    compact_raw = re.sub(r"[,\s£$€]", "", raw_text)
    if compact_val and compact_val in compact_raw:
        return 0.85, "Normalized numeric value matched in document"

    return 0.40, "Evidence snippet could not be verified verbatim in document text"


def _format_validity_factor(field_name: str, value_str: str | None) -> tuple[float, str]:
    if not value_str:
        return 0.0, "Missing"
    if field_name in {"invoice_date", "due_date"}:
        if re.match(r"^\d{4}-\d{2}-\d{2}$", value_str) or normalize_date_str(value_str):
            return 1.0, "Valid date format"
        return 0.45, "Unusual or unparsed date format"
    if field_name == "vendor_email":
        if re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", value_str):
            return 1.0, "Valid email format"
        return 0.50, "Questionable email format"
    if field_name == "currency":
        if value_str.upper() in {"GBP", "USD", "EUR", "CAD", "AUD"}:
            return 1.0, "Valid ISO currency code"
        return 0.60, "Uncommon currency code"
    if field_name in {"subtotal", "tax_amount", "discount", "additional_charges", "grand_total", "amount_due"}:
        try:
            float(value_str.replace(",", ""))
            return 1.0, "Valid numeric amount"
        except ValueError:
            return 0.35, "Non-numeric financial value"
    if field_name == "invoice_number":
        if len(value_str) >= 3 and re.search(r"\d", value_str):
            return 1.0, "Valid invoice number pattern"
        return 0.65, "Short or unusual invoice number"
    return 0.95, "Valid text format"


def assess_field_confidence(
    field_name: str,
    field_ev: ExtractedFieldEvidence,
    raw_text: str,
    extraction_status: str,
    ocr_quality_score: float,
    schema_valid: bool = True,
    high_threshold: int = 90,
    medium_threshold: int = 70,
) -> FieldConfidenceAssessment:
    """Compute transparent field-level extraction reliability score (0-100)."""
    val_str = None if field_ev.value is None else str(field_ev.value).strip()
    if not val_str:
        return FieldConfidenceAssessment(
            score=0.0,
            label="Low Confidence",
            verification_state="Needs Review",
            rationale="Field not present or could not be extracted.",
        )

    # 1. OCR / text extraction quality component (weight: 35%)
    if extraction_status == "text_extracted":
        doc_factor = 1.0
    elif extraction_status == "ocr_success":
        doc_factor = max(0.65, min(0.98, ocr_quality_score / 100.0))
    elif extraction_status == "ocr_partial":
        doc_factor = max(0.35, min(0.75, ocr_quality_score / 100.0))
    else:
        doc_factor = 0.15

    # 2. Evidence grounding component (weight: 35%)
    ev_factor, ev_reason = _evidence_match_factor(val_str, field_ev.evidence, raw_text)

    # 3. Format & schema validation component (weight: 30%)
    fmt_factor, fmt_reason = _format_validity_factor(field_name, val_str)
    schema_factor = 1.0 if schema_valid else 0.70

    raw_score = 100.0 * (0.35 * doc_factor + 0.35 * ev_factor + 0.30 * (fmt_factor * schema_factor))

    if field_ev.ambiguous:
        raw_score -= 22.0

    score = round(max(0.0, min(100.0, raw_score)), 1)
    label, state = classify_confidence(score, high_threshold, medium_threshold)
    rationale = f"{ev_reason}; {fmt_reason}; source={extraction_status} ({ocr_quality_score:.0f}%)"
    return FieldConfidenceAssessment(
        score=score,
        label=label,
        verification_state=state,
        rationale=rationale,
    )


def compute_overall_confidence(
    payload: StructuredInvoicePayload,
    field_scores: dict[str, float],
) -> float:
    """Weighted average over critical invoice fields."""
    weights = {
        "vendor_name": 2.0,
        "invoice_number": 2.0,
        "invoice_date": 1.5,
        "grand_total": 2.5,
        "subtotal": 1.0,
        "tax_amount": 1.0,
        "currency": 0.5,
    }
    total_w = 0.0
    weighted_sum = 0.0
    for name, w in weights.items():
        if name in field_scores:
            weighted_sum += field_scores[name] * w
            total_w += w
    if total_w == 0:
        return 0.0
    return round(weighted_sum / total_w, 1)
