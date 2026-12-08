"""Tests for PDF extraction, OCR, image preprocessing, AI JSON parsing, and file security."""

from __future__ import annotations

import io
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image, ImageDraw, ImageFilter

from sample_invoices.generator import generate_all_sample_invoices
from src.extraction.ai_extractor import extract_invoice_structured, safe_parse_invoice_json
from src.extraction.pdf_processor import DocumentProcessingResult, PageTextResult, process_document_bytes
from src.extraction.schemas import StructuredInvoicePayload
from src.utils.security import validate_uploaded_file


def test_clean_pdf_invoice_extraction(tmp_path: Path):
    """Test 1: Clean PDF invoice extracts text cleanly with multiple line items."""
    paths = generate_all_sample_invoices(tmp_path)
    pdf_bytes = paths["clean"].read_bytes()
    doc_res = process_document_bytes(pdf_bytes, "PDF")

    assert doc_res.extraction_status == "text_extracted"
    assert doc_res.ocr_quality_score == 100.0
    assert doc_res.page_count == 1

    ext_res = extract_invoice_structured(doc_res, processing_mode="local")
    assert ext_res.mode_used == "local_deterministic"
    p = ext_res.payload
    assert p.get_str_field("vendor_name") == "Apex Municipal Supplies Ltd"
    assert p.get_str_field("invoice_number") == "INV-2026-1042"
    assert p.get_str_field("invoice_date") == "2026-11-10"
    assert p.get_numeric_field("subtotal") == 1450.00
    assert p.get_numeric_field("tax_amount") == 290.00
    assert p.get_numeric_field("grand_total") == 1740.00
    assert len(p.line_items) == 3


def test_scanned_pdf_invoice_ocr(tmp_path: Path):
    """Test 2: Image-only scanned PDF triggers OCR and extracts key invoice data."""
    paths = generate_all_sample_invoices(tmp_path)
    pdf_bytes = paths["scanned"].read_bytes()
    doc_res = process_document_bytes(pdf_bytes, "PDF")

    assert doc_res.extraction_status in {"ocr_success", "ocr_partial"}
    assert doc_res.page_count == 1
    assert "NRC-2026-088" in doc_res.combined_text or "Northgate" in doc_res.combined_text

    ext_res = extract_invoice_structured(doc_res, processing_mode="local")
    p = ext_res.payload
    assert p.get_str_field("invoice_number") == "NRC-2026-088"
    assert p.get_numeric_field("grand_total") == 2880.00


def test_blurry_messy_invoice_image(tmp_path: Path):
    """Test 3: Low-res blurry PNG image runs preprocessing + OCR and surfaces warnings."""
    paths = generate_all_sample_invoices(tmp_path)
    png_bytes = paths["messy"].read_bytes()
    doc_res = process_document_bytes(png_bytes, "PNG")

    assert doc_res.extraction_status in {"ocr_success", "ocr_partial"}
    assert doc_res.page_count == 1
    assert any("Low image resolution" in w or "blurry" in w.lower() for w in doc_res.warnings)

    ext_res = extract_invoice_structured(doc_res, processing_mode="local")
    assert ext_res.payload.get_numeric_field("grand_total") == 420.00


def test_blank_unreadable_image_fails_gracefully():
    """Test OCR failure on blank/unreadable image without fabricating values."""
    blank = Image.new("RGB", (600, 600), color=(255, 255, 255))
    buf = io.BytesIO()
    blank.save(buf, format="PNG")

    doc_res = process_document_bytes(buf.getvalue(), "PNG")
    assert doc_res.extraction_status == "unreadable"

    ext_res = extract_invoice_structured(doc_res, processing_mode="local")
    assert ext_res.payload.get_str_field("vendor_name") is None
    assert ext_res.payload.get_str_field("invoice_number") is None
    assert ext_res.payload.get_numeric_field("grand_total") is None


def test_invalid_file_uploads_rejected():
    """Test extension, MIME magic bytes, empty file, and size limit enforcement."""
    # Fake PDF containing HTML/script
    res_fake = validate_uploaded_file("malicious.pdf", b"<html><script>alert(1)</script></html>")
    assert not res_fake.is_valid
    assert "PDF signature" in res_fake.error_message

    # Unsupported extension
    res_exe = validate_uploaded_file("payload.exe", b"MZ\x90\x00")
    assert not res_exe.is_valid

    # Empty file
    res_empty = validate_uploaded_file("empty.png", b"")
    assert not res_empty.is_valid

    # Oversized file
    res_big = validate_uploaded_file("huge.pdf", b"%PDF-" + (b"0" * (2 * 1024 * 1024)), max_size_mb=1)
    assert not res_big.is_valid


def test_malformed_ai_response_retries_and_fallback(monkeypatch):
    """Test safe JSON parsing, retry on malformed LLM JSON, and honest deterministic fallback."""
    fenced = '```json\n{"vendor_name": {"value": "Acme Ltd", "evidence": "Acme Ltd", "page": 1}, "line_items": []}\n```'
    parsed = safe_parse_invoice_json(fenced)
    assert isinstance(parsed, StructuredInvoicePayload)
    assert parsed.get_str_field("vendor_name") == "Acme Ltd"

    doc_res = DocumentProcessingResult(
        extraction_status="text_extracted",
        ocr_quality_score=100.0,
        page_count=1,
        pages=[
            PageTextResult(
                page_number=1,
                text="Vendor: Fallback Supplies Ltd\nInvoice Number: FB-2026-01\nGrand Total: £120.00",
                method="pdf_text",
                ocr_confidence=100.0,
                status="text_extracted",
                preview_png_bytes=b"",
            )
        ],
        combined_text="Vendor: Fallback Supplies Ltd\nInvoice Number: FB-2026-01\nGrand Total: £120.00",
    )

    monkeypatch.setenv("GEMINI_API_KEY", "AIzaFakeKeyForUnitTestOnly1234567890")
    bad_resp = MagicMock()
    bad_resp.text = "NOT VALID JSON AT ALL {{{{"

    with patch("src.extraction.ai_extractor.genai.Client") as mock_client_cls:
        mock_client_cls.return_value.models.generate_content.return_value = bad_resp
        ext_res = extract_invoice_structured(doc_res, processing_mode="ai", max_retries=1)

    assert ext_res.mode_used == "local_deterministic"
    assert ext_res.schema_valid is False
    assert any("Fell back to Local Deterministic" in w for w in ext_res.warnings)
    assert ext_res.payload.get_str_field("invoice_number") == "FB-2026-01"


def test_ai_extraction_retry_succeeds_and_schema_coercion(monkeypatch):
    """Test controlled retry recovering from malformed JSON + Pydantic scalar/negative coercion."""
    coerced = StructuredInvoicePayload.model_validate(
        {
            "vendor_name": "Scalar Vendor Ltd",
            "discount": "(50.00)",
            "grand_total": "NaN",
            "line_items": [{"description": "Item", "quantity": "2", "unit_price": "£25.00", "line_total": "50.00"}],
        }
    )
    assert coerced.vendor_name.ambiguous is True
    assert coerced.get_str_field("vendor_name") == "Scalar Vendor Ltd"
    assert coerced.get_numeric_field("discount") == -50.0
    assert coerced.get_numeric_field("grand_total") is None

    doc_res = DocumentProcessingResult(
        extraction_status="text_extracted",
        ocr_quality_score=100.0,
        page_count=1,
        pages=[
            PageTextResult(
                page_number=1,
                text="Gemini Supplies Ltd\nInvoice Number: GEM-2026-77\nInvoice Date: 2026-11-25\nGrand Total: £600.00",
                method="pdf_text",
                ocr_confidence=100.0,
                status="text_extracted",
                preview_png_bytes=b"",
            )
        ],
        combined_text="Gemini Supplies Ltd\nInvoice Number: GEM-2026-77\nInvoice Date: 2026-11-25\nGrand Total: £600.00",
    )

    monkeypatch.setenv("GEMINI_API_KEY", "AIzaFakeKeyForUnitTestOnly1234567890")
    bad_resp = MagicMock()
    bad_resp.text = "{broken json"
    good_resp = MagicMock()
    good_resp.text = json.dumps(
        {
            "vendor_name": {"value": "Gemini Supplies Ltd", "evidence": "Gemini Supplies Ltd", "page": 1},
            "invoice_number": {"value": "GEM-2026-77", "evidence": "Invoice Number: GEM-2026-77", "page": 1},
            "invoice_date": {"value": "2026-11-25", "evidence": "Invoice Date: 2026-11-25", "page": 1},
            "grand_total": {"value": 600.0, "evidence": "Grand Total: £600.00", "page": 1},
            "line_items": [],
        }
    )

    with patch("src.extraction.ai_extractor.genai.Client") as mock_client_cls:
        mock_client_cls.return_value.models.generate_content.side_effect = [bad_resp, good_resp]
        ext_res = extract_invoice_structured(doc_res, processing_mode="ai", max_retries=2)

    assert ext_res.mode_used == "ai_gemini"
    assert ext_res.schema_valid is True
    assert ext_res.retries_used == 1
    assert ext_res.payload.get_str_field("invoice_number") == "GEM-2026-77"
    assert ext_res.payload.get_numeric_field("grand_total") == 600.0
