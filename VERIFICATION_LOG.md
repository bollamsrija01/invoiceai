# Verification Log — InvoiceGuard AI

This log documents genuine execution results obtained by running the five synthetic test invoices through InvoiceGuard AI's end-to-end ingestion, OCR, extraction, validation, and duplicate detection pipeline (`processing_mode="local"` / `local_deterministic`, `GEMINI_API_KEY` unset), alongside the automated `pytest` suite (`26 passed in 34.48s`).

> **Gemini Live API Verification Status:** `GEMINI_API_KEY` is not configured in this environment, so live external Gemini network calls were **not** executed and no live AI extraction results are fabricated here. Gemini JSON schema validation, controlled retry on malformed JSON/timeouts, and deterministic fallback on API errors were verified via mocked unit tests (`tests/test_extraction.py`).

> **Governance Reminder:** Verification statuses produced by InvoiceGuard AI do **not** authorize payment. Every flagged or reviewable record requires human clerk verification, and final payment approval must remain with the City Council's authorized payment process.

---

## Summary of Test Invoices Executed

| Test ID | File | Document Type | Extraction Status | Overall Reliability | Duplicate Risk | Initial Triage Outcome |
|---|---|---|---|---|---|---|
| `INV-TEST-01` | `clean_invoice.pdf` | Digital PDF | `text_extracted` (100.0%) | 99.5% | `No Match Found` | `VERIFIED` |
| `INV-TEST-02` | `scanned_invoice.pdf` | Image-only Scanned PDF | `ocr_success` (98.58%) | 94.3% | `No Match Found` | `NEEDS REVIEW` |
| `INV-TEST-03` | `messy_invoice.png` | Blurry / Skewed PNG | `ocr_success` (97.84%) | 93.4% | `No Match Found` | `NEEDS REVIEW` |
| `INV-TEST-04` | `duplicate_invoice.pdf` | Digital PDF (Re-submitted) | `text_extracted` (100.0%) | 99.5% | `High Risk` | `FLAGGED` |
| `INV-TEST-05` | `inconsistent_invoice.pdf` | Digital PDF (Bad Total) | `text_extracted` (100.0%) | 99.5% | `No Match Found` | `FLAGGED` |

---

## Detailed Execution Records

### INV-TEST-01: Clean Invoice (`sample_invoices/clean_invoice.pdf`)

- **Input Description:** Clean, computer-generated multi-line-item PDF invoice from synthetic supplier *Apex Municipal Supplies Ltd*.
- **Expected Extraction:**
  - Vendor: `Apex Municipal Supplies Ltd`
  - Invoice Number: `INV-2026-1042`
  - Invoice Date: `2026-11-10`, Due Date: `2026-12-10`, PO: `PO-CC-8821`, Currency: `GBP`
  - 3 Line Items summing to `1450.00`, VAT `290.00`, Grand Total `1740.00`
- **Actual Extraction (Observed):**
  - Mode: `local_deterministic` | Status: `text_extracted` (100.0% quality) | Overall Confidence: `99.5%`
  - Vendor: `Apex Municipal Supplies Ltd`
  - Invoice Number: `INV-2026-1042`
  - Invoice Date: `2026-11-10`, Due Date: `2026-12-10`, PO: `PO-CC-8821`, Currency: `GBP`
  - Subtotal: `1450.0`, Tax: `290.0`, Grand Total: `1740.0`
  - Line Items: `3` extracted and reconciled (`20 x 22.50 = 450.00`, `5 x 160.00 = 800.00`, `4 x 50.00 = 200.00`)
- **Incorrect or Missing Fields:** Optional fields absent on invoice (`discount`, `additional_charges`, `amount_due`) correctly returned `null`.
- **Validation Warnings:** None (all 7 validation rules passed).
- **Duplicate Detection Result:** `No Match Found`.
- **Manual Verification Method:** Visual comparison in Verification Centre (left document preview vs right field panel) and `tests/test_extraction.py::test_clean_pdf_invoice_extraction`.
- **Final Outcome:** **Passed (`VERIFIED`)** — Clerk still retains final sign-off responsibility before external ERP payment.

---

### INV-TEST-02: Scanned Invoice (`sample_invoices/scanned_invoice.pdf`)

- **Input Description:** Image-based scanned PDF (no embedded text layer), rotated `1.6°` with synthetic scanner noise, from *Northgate Civil Engineering Ltd*.
- **Expected Extraction:**
  - Vendor: `Northgate Civil Engineering Ltd`
  - Invoice Number: `NRC-2026-088`
  - Dates: `2026-11-15` / `2026-12-15`, PO: `PO-CC-9014`, Currency: `GBP`
  - 2 Line Items (`1700.00` + `700.00`), Subtotal `2400.00`, VAT `480.00`, Grand Total `2880.00`
- **Actual Extraction (Observed):**
  - Mode: `local_deterministic` | Status: `ocr_success` (RapidOCR fallback; mean OCR confidence `98.58%`) | Overall Confidence: `94.3%`
  - Vendor: `Northgate Civil Engineering Ltd`
  - Invoice Number: `NRC-2026-088`
  - Dates: `2026-11-15` / `2026-12-15`, PO: `PO-CC-9014`
  - Subtotal: `2400.0`, Tax: `480.0`, Grand Total: `2880.0`
  - Line Items: `2` extracted and reconciled (`Road Resurfacing Zone B`: `1700.00`, `Safety Signage Hire`: `700.00`).
- **Incorrect or Missing Fields:**
  - `currency` was `null` because RapidOCR misread the `£` glyph in `Subtotal: £2400.00` as `f` (`Subtotal: f2400.00`) and `±` on line 2 (`Safety Signage Hire 4 ±175.00 700.00`). The updated multi-layout line-item parser handled the `±` OCR artifact cleanly and recovered line 2.
  - Optional/absent fields: `vendor_phone`, `discount`, `additional_charges`, `amount_due`, `bank_details_masked`.
- **Validation Warnings (Observed):**
  - `Rule 5: Currency Validation` (`Warning`): *"Currency could not be identified on the invoice."*
  - All other rules (including `Rule 4: Line Item Validation`) passed.
- **Duplicate Detection Result:** `No Match Found`.
- **Manual Verification Method:** Inspected raw OCR text output (`--- PAGE 1 (OCR) ---`) and verified in Verification Centre that the missing `£` currency warning was accurately surfaced while both line items reconciled to `2400.00`.
- **Final Outcome:** **Correctly Routed to `NEEDS REVIEW`** — Clerk confirms `GBP` currency in Verification Centre.

---

### INV-TEST-03: Messy Invoice (`sample_invoices/messy_invoice.png`)

- **Input Description:** Low-resolution (`820x1020px`), skewed (`-2.2°`), Gaussian-blurred (`radius=0.9`, Laplacian sharpness score `12.4`) PNG image with sparse layout from *Crestview Cleaning Services*.
- **Expected Extraction:**
  - Vendor: `Crestview Cleaning Services`
  - Invoice Number: `CC-99X`, Date: `2026-11-18` (from `18/11/2026`)
  - Subtotal: `350.00`, Tax: `70.00`, Grand Total: `420.00`
  - Image quality and missing-field warnings surfaced.
- **Actual Extraction (Observed):**
  - Mode: `local_deterministic` | Status: `ocr_success` (`97.84%` after upscaling `1.71x`, grayscale, denoising, CLAHE contrast enhancement, deskew, and sharpening) | Overall Confidence: `93.4%`
  - Vendor: `Crestview Cleaning Services`
  - Invoice Number: `CC-99X`
  - Invoice Date: `2026-11-18`
  - Subtotal: `350.0`, Tax: `70.0`, Grand Total: `420.0`
  - Line Items: `0` extracted.
- **Incorrect or Missing Fields:** `currency` (`£` misread by OCR), `line_items` (0 parsed due to blurry spacing), plus fields genuinely absent from the sparse document (`vendor_email`, `vendor_phone`, `vendor_tax_id`, `due_date`, `po_number`, `discount`, `additional_charges`, `amount_due`, `payment_terms`, `bank_details_masked`).
- **Validation Warnings (Observed):**
  - `Rule 5: Currency Validation` (`Warning`): *"Currency could not be identified on the invoice."*
  - `Rule 4: Line Item Validation` (`Warning`): *"No structured line items were extracted to cross-check against the invoice subtotal."*
  - Pipeline Quality Warnings: *"Low image resolution (820x1020px); upscaled prior to OCR."* and *"Image appears blurry (sharpness score 12.4); manual verification advised."*
- **Duplicate Detection Result:** `No Match Found`.
- **Manual Verification Method:** Verified via `tests/test_extraction.py::test_blurry_messy_invoice_image` and Verification Centre side-by-side image inspection.
- **Final Outcome:** **Correctly Routed to `NEEDS REVIEW`** — Key financial header values survived preprocessing and OCR, while missing currency/line items and blur warnings properly triggered clerk review.

---

### INV-TEST-04: Duplicate Invoice (`sample_invoices/duplicate_invoice.pdf`)

- **Input Description:** Re-submitted PDF invoice from *Apex Municipal Supplies Ltd* with identical invoice number `INV-2026-1042`, date `2026-11-10`, and grand total `1740.00`, but distinct PDF byte stream / SHA-256 hash (`Payment Terms: Net 30 Days (Re-submitted copy)`).
- **Expected Extraction & Detection:**
  - Same extracted values as `INV-TEST-01`.
  - Duplicate detection must flag `High Risk` via Signal 1 (exact normalized invoice number + normalized vendor) and Signal 2 (same vendor + identical total amount), even though the file hash differs.
- **Actual Extraction (Observed):**
  - Mode: `local_deterministic` | Status: `text_extracted` (100.0%) | Overall Confidence: `99.5%`
  - Vendor: `Apex Municipal Supplies Ltd`, Invoice Number: `INV-2026-1042`, Grand Total: `1740.0`
- **Incorrect or Missing Fields:** None (`discount`, `additional_charges`, `amount_due` absent on source).
- **Validation Warnings:** None on arithmetic/fields.
- **Duplicate Detection Result:** **`High Risk`** (matched against `INV-TEST-01` via Signal 1 and Signal 2).
- **Manual Verification Method:** Inspected on Duplicate Detection page (`app_pages/duplicate_detection.py`) and verified in `tests/test_duplicates.py::test_duplicate_invoice_and_hash_detection`.
- **Final Outcome:** **Correctly `FLAGGED`** — Prevented from being marked `VERIFIED` until a human clerk resolves the `High Risk` duplicate alert.

---

### INV-TEST-05: Financially Inconsistent Invoice (`sample_invoices/inconsistent_invoice.pdf`)

- **Input Description:** Clean digital PDF from *Harbour IT Solutions Ltd* (`HIS-2026-419`) where line items (`600.00 + 400.00 = 1000.00` subtotal) plus VAT (`200.00`) equal `1200.00`, but the printed Grand Total is `1550.00` (a `350.00` discrepancy).
- **Expected Extraction & Validation:**
  - Must preserve the printed `1550.00` Grand Total without silently "fixing" it.
  - `Rule 3: Financial Validation` must detect the `350.00` arithmetic mismatch and flag the invoice.
- **Actual Extraction (Observed):**
  - Mode: `local_deterministic` | Status: `text_extracted` (100.0%) | Overall Confidence: `99.5%`
  - Vendor: `Harbour IT Solutions Ltd`, Invoice Number: `HIS-2026-419`, Subtotal: `1000.0`, Tax: `200.0`, Grand Total: `1550.0`, Line Items: `2`.
- **Incorrect or Missing Fields:** None (optional `discount`, `additional_charges`, `amount_due` absent on source).
- **Validation Warnings (Observed):**
  - `Rule 3: Financial Validation` (`Critical`): *"Subtotal (1000.00) + Tax (200.00) + Charges (0.00) - Discount (0.00) = 1200.00, which differs from Grand Total (1550.00) by 350.00 (tolerance 0.05)."*
- **Duplicate Detection Result:** `No Match Found`.
- **Manual Verification Method:** Verified via `tests/test_database.py::test_database_persistence_edit_revalidation_and_export` — confirmed invoice starts `FLAGGED`, remains blocked from `VERIFIED` while mismatch exists, and passes re-validation once clerk edits `grand_total` to `1200.00` and logs the edit in `verification_history`.
- **Final Outcome:** **Correctly `FLAGGED`** (and verified post-correction workflow).

---

## Automated Test Suite Summary (`pytest -v`)

Executed after final code edits on `2026-12-04`:

- **Total tests:** 26
- **Passed:** 26 (`tests/test_app_ui.py` [8 pages], `tests/test_database.py` [2], `tests/test_duplicates.py` [3], `tests/test_extraction.py` [9], `tests/test_validation.py` [4])
- **Failed / Skipped:** 0
- **Live Server Check (`--server.enableAgentApi=true`):** All 8 pages (`dashboard`, `upload`, `extracted`, `duplicates`, `verification`, `history`, `reports`, `settings`) loaded with `status=ready`, `exceptions=0`, and zero server console warnings.
