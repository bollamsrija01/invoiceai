"""Pydantic v2 schemas for structured invoice extraction with field-level evidence."""

from __future__ import annotations

import math
from typing import Any
from pydantic import BaseModel, Field, field_validator, model_validator


def _clean_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    if isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        f = float(val)
        return f if math.isfinite(f) else None
    if isinstance(val, str):
        cleaned = val.strip().replace(",", "")
        neg = cleaned.startswith("(") and cleaned.endswith(")")
        if neg:
            cleaned = cleaned[1:-1].strip()
        for sym in ("£", "$", "€", "GBP", "USD", "EUR", "CAD", "AUD"):
            cleaned = cleaned.replace(sym, "")
        cleaned = cleaned.strip()
        if not cleaned:
            return None
        try:
            f = float(cleaned)
            if not math.isfinite(f):
                return None
            return -abs(f) if neg else f
        except ValueError:
            return None
    return None


class ExtractedFieldEvidence(BaseModel):
    """Single extracted field paired with evidence snippet and page reference."""

    value: str | float | None = None
    evidence: str | None = Field(
        default=None,
        description="Verbatim snippet from the invoice text supporting this value.",
    )
    page: int | None = Field(
        default=1,
        description="1-based page number where the evidence appears.",
    )
    ambiguous: bool = Field(
        default=False,
        description="True if the source document had conflicting or unclear text for this field.",
    )


class ExtractedLineItem(BaseModel):
    """Single extracted invoice line item."""

    description: str | None = None
    quantity: float | None = None
    unit_price: float | None = None
    tax_rate: float | None = None
    tax_amount: float | None = None
    line_total: float | None = None
    evidence: str | None = None
    page: int | None = 1

    @field_validator("quantity", "unit_price", "tax_rate", "tax_amount", "line_total", mode="before")
    @classmethod
    def parse_numeric(cls, v: Any) -> float | None:
        return _clean_float(v)


class StructuredInvoicePayload(BaseModel):
    """Canonical structured invoice output validated for both AI and deterministic modes."""

    # Vendor Information
    vendor_name: ExtractedFieldEvidence = Field(default_factory=ExtractedFieldEvidence)
    vendor_address: ExtractedFieldEvidence = Field(default_factory=ExtractedFieldEvidence)
    vendor_email: ExtractedFieldEvidence = Field(default_factory=ExtractedFieldEvidence)
    vendor_phone: ExtractedFieldEvidence = Field(default_factory=ExtractedFieldEvidence)
    vendor_tax_id: ExtractedFieldEvidence = Field(default_factory=ExtractedFieldEvidence)

    # Invoice Information
    invoice_number: ExtractedFieldEvidence = Field(default_factory=ExtractedFieldEvidence)
    invoice_date: ExtractedFieldEvidence = Field(default_factory=ExtractedFieldEvidence)
    due_date: ExtractedFieldEvidence = Field(default_factory=ExtractedFieldEvidence)
    po_number: ExtractedFieldEvidence = Field(default_factory=ExtractedFieldEvidence)
    currency: ExtractedFieldEvidence = Field(default_factory=ExtractedFieldEvidence)

    # Financial Information
    subtotal: ExtractedFieldEvidence = Field(default_factory=ExtractedFieldEvidence)
    tax_amount: ExtractedFieldEvidence = Field(default_factory=ExtractedFieldEvidence)
    discount: ExtractedFieldEvidence = Field(default_factory=ExtractedFieldEvidence)
    additional_charges: ExtractedFieldEvidence = Field(default_factory=ExtractedFieldEvidence)
    grand_total: ExtractedFieldEvidence = Field(default_factory=ExtractedFieldEvidence)
    amount_due: ExtractedFieldEvidence = Field(default_factory=ExtractedFieldEvidence)

    # Payment Information
    payment_terms: ExtractedFieldEvidence = Field(default_factory=ExtractedFieldEvidence)
    bank_account_details: ExtractedFieldEvidence = Field(default_factory=ExtractedFieldEvidence)

    # Line Items
    line_items: list[ExtractedLineItem] = Field(default_factory=list)
    ambiguities: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def coerce_scalar_fields(cls, raw: Any) -> Any:
        """If an LLM returns a bare scalar instead of an evidence dict, wrap it and mark ambiguous."""
        if not isinstance(raw, dict):
            return raw
        evidence_fields = {
            "vendor_name", "vendor_address", "vendor_email", "vendor_phone", "vendor_tax_id",
            "invoice_number", "invoice_date", "due_date", "po_number", "currency",
            "subtotal", "tax_amount", "discount", "additional_charges", "grand_total", "amount_due",
            "payment_terms", "bank_account_details",
        }
        out = dict(raw)
        for key in evidence_fields:
            if key in out and out[key] is not None and not isinstance(out[key], (dict, ExtractedFieldEvidence)):
                out[key] = {"value": out[key], "evidence": None, "page": 1, "ambiguous": True}
        return out

    def get_numeric_field(self, field_name: str) -> float | None:
        fe: ExtractedFieldEvidence = getattr(self, field_name)
        return _clean_float(fe.value)

    def get_str_field(self, field_name: str) -> str | None:
        fe: ExtractedFieldEvidence = getattr(self, field_name)
        if fe.value is None:
            return None
        s = str(fe.value).strip()
        return s if s else None
