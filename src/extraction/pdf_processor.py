"""Document processing pipeline for PDFs and scanned images.

Step 1: Determine whether an uploaded PDF contains extractable text.
Step 2: Extract text via PyMuPDF if sufficient text exists.
Step 3: If scanned or insufficient text, render pages to images and run OCR.
Step 4: For uploaded images, preprocess and run OCR directly.
Step 5: Retain page references and surface clear readability status.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field

import pymupdf as fitz  # PyMuPDF
from PIL import Image

from src.extraction.image_processor import preprocess_image_for_ocr
from src.extraction.ocr_engine import run_ocr_on_image


@dataclass
class PageTextResult:
    page_number: int
    text: str
    method: str  # "pdf_text" | "ocr"
    ocr_confidence: float
    status: str  # "text_extracted" | "ocr_success" | "ocr_partial" | "unreadable"
    preview_png_bytes: bytes
    warnings: list[str] = field(default_factory=list)


@dataclass
class DocumentProcessingResult:
    extraction_status: str  # "text_extracted" | "ocr_success" | "ocr_partial" | "unreadable"
    ocr_quality_score: float
    page_count: int
    pages: list[PageTextResult]
    combined_text: str
    warnings: list[str] = field(default_factory=list)


def _extract_pdf_page_layout_text(page: fitz.Page) -> str:
    """Extract PDF text while preserving horizontal table rows via word coordinates."""
    words = page.get_text("words")
    if not words:
        return (page.get_text("text") or "").strip()

    # word tuple: (x0, y0, x1, y1, word, block_no, line_no, word_no)
    sorted_words = sorted(words, key=lambda w: (round(w[1] / 4.0), w[0]))
    rows: list[list[tuple[float, float, str]]] = []
    last_y: float | None = None
    for w in sorted_words:
        x0, y0, x1, _, txt = float(w[0]), float(w[1]), float(w[2]), float(w[3]), str(w[4])
        if last_y is None or abs(y0 - last_y) > 5.0:
            rows.append([(x0, x1, txt)])
            last_y = y0
        else:
            rows[-1].append((x0, x1, txt))

    lines_out: list[str] = []
    for row in rows:
        row.sort(key=lambda item: item[0])
        parts: list[str] = []
        prev_x1: float | None = None
        for x0, x1, txt in row:
            if prev_x1 is not None:
                gap = x0 - prev_x1
                # Insert double-space separator across column gaps to aid table row parsing
                parts.append("  " if gap > 14.0 else " ")
            parts.append(txt)
            prev_x1 = x1
        lines_out.append("".join(parts))

    return "\n".join(lines_out).strip()


def _has_meaningful_pdf_text(text: str) -> bool:
    """Return True if extracted PDF text looks like real document text rather than empty/noise."""
    cleaned = text.strip()
    alnum = sum(1 for c in cleaned if c.isalnum())
    words = len(cleaned.split())
    return alnum >= 50 and words >= 10


def _render_pdf_page_png(
    page: fitz.Page,
    dpi: int = 240,
    pdf_bytes: bytes | None = None,
    page_index: int = 0,
) -> bytes:
    """Render a PDF page to PNG via PyMuPDF with pypdfium2/pdf2image fallback."""
    try:
        zoom = dpi / 72.0
        mat = fitz.Matrix(zoom, zoom)
        pix = page.get_pixmap(matrix=mat, alpha=False)
        return pix.tobytes("png")
    except Exception:
        if pdf_bytes is not None:
            try:
                import pypdfium2 as pdfium  # type: ignore[import-untyped]

                pdf = pdfium.PdfDocument(pdf_bytes)
                try:
                    bitmap = pdf[page_index].render(scale=dpi / 72.0)
                    pil_img = bitmap.to_pil()
                    buf = io.BytesIO()
                    pil_img.save(buf, format="PNG")
                    return buf.getvalue()
                finally:
                    pdf.close()
            except Exception:
                pass
            from pdf2image import convert_from_bytes

            imgs = convert_from_bytes(pdf_bytes, dpi=dpi, first_page=page_index + 1, last_page=page_index + 1)
            if imgs:
                buf = io.BytesIO()
                imgs[0].save(buf, format="PNG")
                return buf.getvalue()
        raise


def process_document_bytes(file_bytes: bytes, file_type: str) -> DocumentProcessingResult:
    """Extract text and preview images from a PDF or image invoice."""
    ftype = file_type.upper()
    pages_out: list[PageTextResult] = []
    all_warnings: list[str] = []

    if ftype == "PDF":
        try:
            doc = fitz.open(stream=file_bytes, filetype="pdf")
        except Exception as exc:
            return DocumentProcessingResult(
                extraction_status="unreadable",
                ocr_quality_score=0.0,
                page_count=0,
                pages=[],
                combined_text="",
                warnings=[f"Failed to open PDF document: {exc}"],
            )

        if doc.page_count == 0:
            return DocumentProcessingResult(
                extraction_status="unreadable",
                ocr_quality_score=0.0,
                page_count=0,
                pages=[],
                combined_text="",
                warnings=["PDF contains zero pages."],
            )

        try:
            for idx in range(doc.page_count):
                page_num = idx + 1
                page = doc.load_page(idx)
                raw_page_text = _extract_pdf_page_layout_text(page)
                preview_png = _render_pdf_page_png(page, dpi=180, pdf_bytes=file_bytes, page_index=idx)

                if _has_meaningful_pdf_text(raw_page_text):
                    pages_out.append(
                        PageTextResult(
                            page_number=page_num,
                            text=raw_page_text.strip(),
                            method="pdf_text",
                            ocr_confidence=100.0,
                            status="text_extracted",
                            preview_png_bytes=preview_png,
                        )
                    )
                else:
                    # Scanned PDF or image-only page: render at higher DPI and run OCR
                    ocr_png = _render_pdf_page_png(page, dpi=260, pdf_bytes=file_bytes, page_index=idx)
                    prep = preprocess_image_for_ocr(ocr_png)
                    ocr_res = run_ocr_on_image(prep.processed_pil, prep.original_pil)
                    page_warnings = list(ocr_res.warnings)
                    if prep.is_blurry:
                        page_warnings.append(
                            f"Page {page_num} appears blurry (sharpness score {prep.blur_score:.1f})."
                        )
                    all_warnings.extend(page_warnings)
                    pages_out.append(
                        PageTextResult(
                            page_number=page_num,
                            text=ocr_res.text,
                            method="ocr",
                            ocr_confidence=ocr_res.mean_confidence,
                            status=ocr_res.status,
                            preview_png_bytes=preview_png,
                            warnings=page_warnings,
                        )
                    )
        finally:
            doc.close()

    else:
        # Image upload (PNG, JPG, JPEG)
        try:
            prep = preprocess_image_for_ocr(file_bytes)
        except Exception as exc:
            return DocumentProcessingResult(
                extraction_status="unreadable",
                ocr_quality_score=0.0,
                page_count=0,
                pages=[],
                combined_text="",
                warnings=[f"Failed to decode image invoice: {exc}"],
            )

        buf = io.BytesIO()
        prep.original_pil.save(buf, format="PNG")
        preview_png = buf.getvalue()

        ocr_res = run_ocr_on_image(prep.processed_pil, prep.original_pil)
        page_warnings = list(ocr_res.warnings)
        if prep.is_low_resolution:
            page_warnings.append(
                f"Low image resolution ({prep.width}x{prep.height}px); upscaled prior to OCR."
            )
        if prep.is_blurry:
            page_warnings.append(
                f"Image appears blurry (sharpness score {prep.blur_score:.1f}); manual verification advised."
            )
        all_warnings.extend(page_warnings)
        pages_out.append(
            PageTextResult(
                page_number=1,
                text=ocr_res.text,
                method="ocr",
                ocr_confidence=ocr_res.mean_confidence,
                status=ocr_res.status,
                preview_png_bytes=preview_png,
                warnings=page_warnings,
            )
        )

    # Determine overall document status and OCR quality score
    statuses = [p.status for p in pages_out]
    if not pages_out or all(s == "unreadable" for s in statuses):
        overall_status = "unreadable"
    elif all(s == "text_extracted" for s in statuses):
        overall_status = "text_extracted"
    elif any(s in {"ocr_partial", "unreadable"} for s in statuses):
        overall_status = "ocr_partial"
    else:
        overall_status = "ocr_success"

    avg_quality = sum(p.ocr_confidence for p in pages_out) / len(pages_out) if pages_out else 0.0
    combined_chunks = [
        f"--- PAGE {p.page_number} ({p.method.upper()}) ---\n{p.text}"
        for p in pages_out
        if p.text.strip()
    ]
    combined_text = "\n\n".join(combined_chunks)

    if not combined_text.strip():
        overall_status = "unreadable"
        all_warnings.append("Document produced no readable text; extraction cannot proceed reliably.")

    return DocumentProcessingResult(
        extraction_status=overall_status,
        ocr_quality_score=round(avg_quality, 2),
        page_count=len(pages_out),
        pages=pages_out,
        combined_text=combined_text,
        warnings=list(dict.fromkeys(all_warnings)),
    )
