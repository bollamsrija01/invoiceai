"""SQLAlchemy ORM models for InvoiceGuard AI.

Designed for SQLite local development and clean upgrade to PostgreSQL.
Includes all 7 core audit & operational tables plus non-secret app settings.
"""

from __future__ import annotations

from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Invoice(Base):
    """Primary invoice record with normalized attributes and verification state."""

    __tablename__ = "invoices"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_file_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    file_type: Mapped[str] = mapped_column(String(16), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    document_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    processing_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="local_deterministic")
    extraction_status: Mapped[str] = mapped_column(String(32), nullable=False, default="text_extracted")
    ocr_quality_score: Mapped[float] = mapped_column(Float, nullable=False, default=100.0)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    raw_text: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Vendor fields
    vendor_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    vendor_name_normalized: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    vendor_address: Mapped[str | None] = mapped_column(Text, nullable=True)
    vendor_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    vendor_phone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    vendor_tax_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Invoice metadata
    invoice_number: Mapped[str | None] = mapped_column(String(128), nullable=True)
    invoice_number_normalized: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    invoice_date: Mapped[str | None] = mapped_column(String(32), nullable=True)
    due_date: Mapped[str | None] = mapped_column(String(32), nullable=True)
    po_number: Mapped[str | None] = mapped_column(String(128), nullable=True)
    currency: Mapped[str | None] = mapped_column(String(12), nullable=True)

    # Financials
    subtotal: Mapped[float | None] = mapped_column(Float, nullable=True)
    tax_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    discount: Mapped[float | None] = mapped_column(Float, nullable=True)
    additional_charges: Mapped[float | None] = mapped_column(Float, nullable=True)
    grand_total: Mapped[float | None] = mapped_column(Float, nullable=True)
    amount_due: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Payment
    payment_terms: Mapped[str | None] = mapped_column(String(255), nullable=True)
    bank_details_masked: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Reliability, Duplicate & Workflow Status
    overall_confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    duplicate_risk: Mapped[str] = mapped_column(String(32), nullable=False, default="No Match Found")
    verification_status: Mapped[str] = mapped_column(String(32), nullable=False, default="NEEDS REVIEW", index=True)
    verified_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verification_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    fields: Mapped[list["InvoiceField"]] = relationship(
        back_populates="invoice", cascade="all, delete-orphan", order_by="InvoiceField.id"
    )
    line_items: Mapped[list["InvoiceLineItem"]] = relationship(
        back_populates="invoice", cascade="all, delete-orphan", order_by="InvoiceLineItem.line_index"
    )
    validation_results: Mapped[list["ValidationResult"]] = relationship(
        back_populates="invoice", cascade="all, delete-orphan", order_by="ValidationResult.id"
    )
    duplicate_matches: Mapped[list["DuplicateMatch"]] = relationship(
        foreign_keys="DuplicateMatch.invoice_id",
        back_populates="invoice",
        cascade="all, delete-orphan",
        order_by="DuplicateMatch.id",
    )
    history: Mapped[list["VerificationHistory"]] = relationship(
        back_populates="invoice", cascade="all, delete-orphan", order_by="VerificationHistory.created_at"
    )


class InvoiceField(Base):
    """Field-level extracted value, reliability score, evidence snippet, and verification."""

    __tablename__ = "invoice_fields"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invoice_id: Mapped[str] = mapped_column(String(40), ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True)
    field_category: Mapped[str] = mapped_column(String(32), nullable=False)
    field_name: Mapped[str] = mapped_column(String(64), nullable=False)
    extracted_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    verified_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    confidence_label: Mapped[str] = mapped_column(String(32), nullable=False, default="Low Confidence")
    evidence_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    verification_state: Mapped[str] = mapped_column(String(32), nullable=False, default="Needs Review")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    invoice: Mapped["Invoice"] = relationship(back_populates="fields")

    __table_args__ = (Index("ix_invoice_field_unique", "invoice_id", "field_name"),)


class InvoiceLineItem(Base):
    """Extracted line item belonging to an invoice."""

    __tablename__ = "invoice_line_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invoice_id: Mapped[str] = mapped_column(String(40), ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True)
    line_index: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    quantity: Mapped[float | None] = mapped_column(Float, nullable=True)
    unit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    tax_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    tax_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    line_total: Mapped[float | None] = mapped_column(Float, nullable=True)
    confidence_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    evidence_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    invoice: Mapped["Invoice"] = relationship(back_populates="line_items")


class ValidationResult(Base):
    """Independent validation check outcome for an invoice."""

    __tablename__ = "validation_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invoice_id: Mapped[str] = mapped_column(String(40), ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True)
    rule_name: Mapped[str] = mapped_column(String(128), nullable=False)
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    result_label: Mapped[str] = mapped_column(String(32), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    recommended_action: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    invoice: Mapped["Invoice"] = relationship(back_populates="validation_results")


class DuplicateMatch(Base):
    """Potential duplicate match between an invoice and a previously stored invoice."""

    __tablename__ = "duplicate_matches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invoice_id: Mapped[str] = mapped_column(String(40), ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True)
    matched_invoice_id: Mapped[str] = mapped_column(String(40), ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True)
    risk_level: Mapped[str] = mapped_column(String(24), nullable=False)
    match_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    matching_reasons: Mapped[str] = mapped_column(Text, nullable=False)
    resolution_status: Mapped[str] = mapped_column(String(40), nullable=False, default="Unresolved")
    resolved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    invoice: Mapped["Invoice"] = relationship(foreign_keys=[invoice_id], back_populates="duplicate_matches")
    matched_invoice: Mapped["Invoice"] = relationship(foreign_keys=[matched_invoice_id])


class VerificationHistory(Base):
    """Immutable audit log of clerk edits, confirmations, and verification decisions."""

    __tablename__ = "verification_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invoice_id: Mapped[str] = mapped_column(String(40), ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(48), nullable=False)
    actor: Mapped[str] = mapped_column(String(128), nullable=False)
    field_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    old_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    new_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    decision_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    invoice: Mapped["Invoice"] = relationship(back_populates="history")


class ProcessingLog(Base):
    """Operational processing log across upload, extraction, OCR, and validation stages."""

    __tablename__ = "processing_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invoice_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    stage: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class AppSetting(Base):
    """Non-secret runtime settings persisted locally (NEVER stores API keys or credentials)."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(255), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
