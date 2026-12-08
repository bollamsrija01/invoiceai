"""End-to-end invoice ingestion, extraction, validation, duplicate detection, and persistence pipeline."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.config import AppConfig, get_config
from src.database.db import (
    DatabaseManager,
    normalize_invoice_number,
    normalize_vendor_name,
)
from src.database.models import Invoice
from src.duplicate_detection.detector import detect_duplicate_candidates
from src.extraction.ai_extractor import extract_invoice_structured
from src.extraction.deterministic_extractor import normalize_date_str
from src.extraction.pdf_processor import process_document_bytes
from src.extraction.schemas import ExtractedFieldEvidence, StructuredInvoicePayload
from src.utils.confidence import assess_field_confidence, compute_overall_confidence
from src.utils.security import (
    mask_bank_details,
    save_uploaded_document,
    validate_uploaded_file,
)
from src.validation.field_validator import run_field_validations
from src.validation.financial_validator import run_financial_validations
from src.verification.workflow import evaluate_initial_verification_status


FIELD_REGISTRY: list[tuple[str, str]] = [
    ("vendor", "vendor_name"),
    ("vendor", "vendor_address"),
    ("vendor", "vendor_email"),
    ("vendor", "vendor_phone"),
    ("vendor", "vendor_tax_id"),
    ("invoice", "invoice_number"),
    ("invoice", "invoice_date"),
    ("invoice", "due_date"),
    ("invoice", "po_number"),
    ("invoice", "currency"),
    ("financial", "subtotal"),
    ("financial", "tax_amount"),
    ("financial", "discount"),
    ("financial", "additional_charges"),
    ("financial", "grand_total"),
    ("financial", "amount_due"),
    ("payment", "payment_terms"),
    ("payment", "bank_account_details"),
]


@dataclass
class PipelineResult:
    success: bool
    invoice: Invoice | None = None
    invoice_id: str | None = None
    is_exact_file_duplicate: bool = False
    warnings: list[str] = field(default_factory=list)
    error_message: str = ""


def process_and_store_invoice(
    *,
    filename: str,
    file_bytes: bytes,
    db: DatabaseManager,
    cfg: AppConfig | None = None,
    processing_mode: str | None = None,
    actor: str = "Accounts Clerk",
    allow_duplicate_file_hash: bool = True,
) -> PipelineResult:
    """Validate, extract, score, validate, check duplicates, and persist an invoice."""
    t0 = time.perf_counter()
    cfg = cfg or get_config()
    settings = db.get_runtime_settings(cfg)
    max_mb = int(settings.get("max_upload_size_mb", cfg.max_upload_size_mb))
    mode = processing_mode or str(settings.get("processing_mode", cfg.default_processing_mode))
    gemini_model = str(settings.get("gemini_model", cfg.gemini_model))
    high_thr = int(settings.get("high_confidence_threshold", cfg.high_confidence_threshold))
    med_thr = int(settings.get("medium_confidence_threshold", cfg.medium_confidence_threshold))
    rounding_tol = float(settings.get("rounding_tolerance", cfg.rounding_tolerance))
    default_ccy = str(settings.get("default_currency", cfg.default_currency))

    # 1. File validation
    val_res = validate_uploaded_file(filename, file_bytes, max_size_mb=max_mb)
    if not val_res.is_valid:
        db.add_processing_log("UPLOAD", "ERROR", f"Rejected '{filename}': {val_res.error_message}")
        return PipelineResult(success=False, error_message=val_res.error_message)

    # Check if exact file hash was already uploaded
    existing_hash_matches = db.find_by_document_hash(val_res.document_hash)
    if existing_hash_matches and not allow_duplicate_file_hash:
        prev_id = existing_hash_matches[0].id
        msg = (
            f"Duplicate file submission blocked: '{val_res.sanitized_filename}' matches "
            f"existing invoice record {prev_id} (identical SHA-256 hash)."
        )
        db.add_processing_log("UPLOAD", "WARNING", msg)
        return PipelineResult(
            success=False,
            is_exact_file_duplicate=True,
            error_message=msg,
        )

    invoice_id = f"INV-{uuid.uuid4().hex[:10].upper()}"
    stored_path = save_uploaded_document(
        Path(cfg.upload_storage_dir),
        invoice_id,
        val_res.sanitized_filename,
        file_bytes,
    )
    db.add_processing_log(
        "UPLOAD",
        "SUCCESS",
        f"Validated and stored '{val_res.sanitized_filename}' ({val_res.file_type}, {val_res.file_size_bytes} bytes).",
        invoice_id=invoice_id,
    )

    # 2. Document Processing & OCR
    t_doc = time.perf_counter()
    doc_res = process_document_bytes(file_bytes, val_res.file_type)
    doc_ms = int((time.perf_counter() - t_doc) * 1000)
    warnings: list[str] = list(doc_res.warnings)

    db.add_processing_log(
        "OCR" if doc_res.extraction_status != "text_extracted" else "PDF_EXTRACT",
        "WARNING" if doc_res.extraction_status in {"ocr_partial", "unreadable"} else "SUCCESS",
        f"Document extraction status={doc_res.extraction_status}, pages={doc_res.page_count}, quality={doc_res.ocr_quality_score:.1f}%",
        invoice_id=invoice_id,
        duration_ms=doc_ms,
    )

    # 3. Structured Extraction (Local Deterministic or Gemini AI)
    t_ext = time.perf_counter()
    ext_res = extract_invoice_structured(
        doc_res,
        processing_mode=mode,
        gemini_model=gemini_model,
    )
    ext_ms = int((time.perf_counter() - t_ext) * 1000)
    warnings.extend(ext_res.warnings)
    payload: StructuredInvoicePayload = ext_res.payload

    db.add_processing_log(
        "AI_EXTRACT",
        "WARNING" if ext_res.warnings else "SUCCESS",
        f"Mode={ext_res.mode_used}, schema_valid={ext_res.schema_valid}, line_items={len(payload.line_items)}",
        invoice_id=invoice_id,
        duration_ms=ext_ms,
    )

    # 4. Field-level Confidence & Evidence
    fields_data: list[dict[str, Any]] = []
    field_scores: dict[str, float] = {}
    for category, fname in FIELD_REGISTRY:
        fe: ExtractedFieldEvidence = getattr(payload, fname)
        raw_val_str = None if fe.value is None else str(fe.value).strip()
        if fname == "bank_account_details" and raw_val_str:
            raw_val_str = mask_bank_details(raw_val_str)

        assessment = assess_field_confidence(
            field_name=fname,
            field_ev=fe,
            raw_text=doc_res.combined_text,
            extraction_status=doc_res.extraction_status,
            ocr_quality_score=doc_res.ocr_quality_score,
            schema_valid=ext_res.schema_valid,
            high_threshold=high_thr,
            medium_threshold=med_thr,
        )
        field_scores[fname] = assessment.score
        db_fname = "bank_details_masked" if fname == "bank_account_details" else fname
        fields_data.append(
            {
                "field_category": category,
                "field_name": db_fname,
                "extracted_value": raw_val_str,
                "verified_value": None,
                "confidence_score": assessment.score,
                "confidence_label": assessment.label,
                "evidence_text": (
                    mask_bank_details(fe.evidence) if fname == "bank_account_details" else fe.evidence
                ),
                "page_number": fe.page,
                "is_verified": False,
                "verification_state": assessment.verification_state,
            }
        )

    overall_conf = compute_overall_confidence(payload, field_scores)

    # Line items
    line_items_data: list[dict[str, Any]] = []
    for idx, li in enumerate(payload.line_items, start=1):
        ev_present = bool(li.evidence and li.evidence.lower() in doc_res.combined_text.lower())
        li_conf = round(
            min(100.0, (doc_res.ocr_quality_score * 0.5) + (45.0 if ev_present else 25.0)),
            1,
        )
        line_items_data.append(
            {
                "line_index": idx,
                "description": li.description,
                "quantity": li.quantity,
                "unit_price": li.unit_price,
                "tax_rate": li.tax_rate,
                "tax_amount": li.tax_amount,
                "line_total": li.line_total,
                "confidence_score": li_conf,
                "evidence_text": li.evidence,
                "page_number": li.page or 1,
                "is_verified": False,
            }
        )

    # 5. Independent Validation Rules
    vendor_name = payload.get_str_field("vendor_name")
    invoice_number = payload.get_str_field("invoice_number")
    raw_inv_date = payload.get_str_field("invoice_date")
    raw_due_date = payload.get_str_field("due_date")
    invoice_date = normalize_date_str(raw_inv_date) or raw_inv_date
    due_date = normalize_date_str(raw_due_date) or raw_due_date
    currency = payload.get_str_field("currency")
    subtotal = payload.get_numeric_field("subtotal")
    tax_amount = payload.get_numeric_field("tax_amount")
    discount = payload.get_numeric_field("discount")
    additional_charges = payload.get_numeric_field("additional_charges")
    grand_total = payload.get_numeric_field("grand_total")
    amount_due = payload.get_numeric_field("amount_due")

    known_vendors = db.get_known_vendors()
    field_issues = run_field_validations(
        vendor_name=vendor_name,
        invoice_number=invoice_number,
        invoice_date=invoice_date,
        due_date=due_date,
        grand_total=grand_total,
        currency=currency,
        known_vendors=known_vendors,
        default_currency=default_ccy,
    )
    fin_issues = run_financial_validations(
        subtotal=subtotal,
        tax_amount=tax_amount,
        discount=discount,
        additional_charges=additional_charges,
        grand_total=grand_total,
        amount_due=amount_due,
        line_items=line_items_data,
        rounding_tolerance=rounding_tol,
    )
    all_validations = field_issues + fin_issues

    db.add_processing_log(
        "VALIDATION",
        "WARNING" if any(not v.passed for v in all_validations) else "SUCCESS",
        f"Ran {len(all_validations)} validation rules; issues={sum(1 for v in all_validations if not v.passed)}",
        invoice_id=invoice_id,
    )

    # 6. Duplicate Detection
    existing_invoices = db.get_all_invoices_for_duplicate_check()
    dup_risk, dup_candidates = detect_duplicate_candidates(
        document_hash=val_res.document_hash,
        vendor_name=vendor_name,
        invoice_number=invoice_number,
        invoice_date=invoice_date,
        grand_total=grand_total,
        existing_invoices=existing_invoices,
    )
    db.add_processing_log(
        "DUPLICATE_CHECK",
        "WARNING" if dup_risk != "No Match Found" else "SUCCESS",
        f"Duplicate risk={dup_risk}, candidate_matches={len(dup_candidates)}",
        invoice_id=invoice_id,
    )

    # 7. Verification Status Triage
    initial_status = evaluate_initial_verification_status(
        extraction_status=doc_res.extraction_status,
        overall_confidence=overall_conf,
        duplicate_risk=dup_risk,
        validations=all_validations,
        medium_threshold=med_thr,
    )

    invoice_record_data: dict[str, Any] = {
        "id": invoice_id,
        "original_filename": val_res.sanitized_filename,
        "stored_file_path": str(stored_path),
        "file_type": val_res.file_type,
        "file_size_bytes": val_res.file_size_bytes,
        "document_hash": val_res.document_hash,
        "processing_mode": ext_res.mode_used,
        "extraction_status": doc_res.extraction_status,
        "ocr_quality_score": doc_res.ocr_quality_score,
        "page_count": doc_res.page_count,
        "raw_text": doc_res.combined_text,
        "vendor_name": vendor_name,
        "vendor_name_normalized": normalize_vendor_name(vendor_name),
        "vendor_address": payload.get_str_field("vendor_address"),
        "vendor_email": payload.get_str_field("vendor_email"),
        "vendor_phone": payload.get_str_field("vendor_phone"),
        "vendor_tax_id": payload.get_str_field("vendor_tax_id"),
        "invoice_number": invoice_number,
        "invoice_number_normalized": normalize_invoice_number(invoice_number),
        "invoice_date": invoice_date,
        "due_date": due_date,
        "po_number": payload.get_str_field("po_number"),
        "currency": currency,
        "subtotal": subtotal,
        "tax_amount": tax_amount,
        "discount": discount,
        "additional_charges": additional_charges,
        "grand_total": grand_total,
        "amount_due": amount_due,
        "payment_terms": payload.get_str_field("payment_terms"),
        "bank_details_masked": mask_bank_details(payload.get_str_field("bank_account_details")),
        "overall_confidence": overall_conf,
        "duplicate_risk": dup_risk,
        "verification_status": initial_status,
        "verification_notes": "; ".join(warnings) if warnings else None,
    }

    initial_history = {
        "action": "CREATED",
        "actor": actor,
        "decision_status": initial_status,
        "comment": (
            f"Ingested via {ext_res.mode_used} ({doc_res.extraction_status}). "
            f"Initial triage status: {initial_status}. Duplicate risk: {dup_risk}."
        ),
    }

    saved = db.create_invoice_record(
        invoice_data=invoice_record_data,
        fields_data=fields_data,
        line_items_data=line_items_data,
        validations_data=[v.to_dict() for v in all_validations],
        duplicates_data=[d.to_db_dict() for d in dup_candidates],
        initial_history=initial_history,
    )

    total_ms = int((time.perf_counter() - t0) * 1000)
    db.add_processing_log(
        "UPLOAD",
        "SUCCESS",
        f"Pipeline completed in {total_ms} ms with triage status {initial_status}.",
        invoice_id=invoice_id,
        duration_ms=total_ms,
    )

    return PipelineResult(
        success=True,
        invoice=saved,
        invoice_id=invoice_id,
        is_exact_file_duplicate=bool(existing_hash_matches),
        warnings=warnings,
    )
