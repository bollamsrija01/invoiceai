# 1. Project Title

**INVOICEGUARD AI** — *Intelligent Invoice Extraction, Verification & Duplicate Payment Detection System*

---

# 2. Project Overview

InvoiceGuard AI is a full-stack, audit-ready financial document intake and verification web application built for a **City Council Accounts Department**. It automates PDF text extraction, image preprocessing, OCR, structured invoice parsing, independent arithmetic and metadata validation, multi-signal duplicate detection, and human-in-the-loop verification — while strictly preserving human authority over final payment approval.

---

# 3. Problem Statement

A city council accounts team processes hundreds of supplier invoices every week across digital PDFs and scanned images. Manual re-keying into payment systems causes:

- Data-entry transcription errors and missed invoice totals.
- Incomplete supplier or purchase-order metadata.
- Slow manual verification queues.
- Duplicate invoice submissions (exact re-sends, formatting variants, or same-amount recurring bills) leading to duplicate payment risk.

InvoiceGuard AI reduces manual reading and cross-checking overhead **without** blindly trusting OCR/AI output and **without** ever auto-authorizing payments.

---

# 4. Objectives

1. Ingest and securely validate multi-format supplier invoices (`PDF`, `JPG`, `JPEG`, `PNG`).
2. Extract text from digital PDFs via PyMuPDF and scanned/image invoices via preprocessing + OCR.
3. Produce structured, Pydantic-validated JSON extraction with **field-level verbatim evidence snippets**, page numbers, and transparent reliability scores.
4. Execute independent validation rules (required fields, dates, currency, vendor consistency, invoice number syntax, financial totals, and line-item arithmetic).
5. Detect potential duplicate invoices across 5 independent signals without auto-rejecting legitimate identical-amount invoices.
6. Provide a side-by-side human **Verification Centre** with editable fields, audit history, and strict verification guardrails.
7. Maintain persistent transactional storage in SQLite (designed via SQLAlchemy for straightforward PostgreSQL upgrade) and export live `CSV` and `JSON` reports.

---

# 5. Key Features

- **Executive Dashboard:** Live database-backed KPIs and 4 interactive Plotly visualizations (Processing Trends, Verification Status Distribution, Duplicate Statistics, Monthly Invoice Value) plus recent activity table and clean empty state.
- **Secure Invoice Upload:** Multi-file upload with extension, file-size, magic-byte/MIME validation, SHA-256 hashing, and configurable exact-hash duplicate blocking.
- **Dual Privacy Processing Modes:**
  - **Local OCR & Deterministic Extraction** (default — no document data leaves the server).
  - **External AI-Assisted Extraction** (Google Gemini with strict JSON schema + Pydantic validation + controlled retry and honest deterministic fallback).
- **Field-Level Traceability:** Every extracted field stores its extracted value, clerk-verified value, verbatim evidence snippet, page number, and transparent reliability score.
- **Independent Validation Engine:** 7 rules covering required fields, dates, financials, line items, currency, vendor similarity, and invoice numbers.
- **5-Signal Duplicate Detection:** Detects identical file hashes, exact vendor + invoice number matches, formatting variants, fuzzy invoice numbers, and same-vendor identical-amount invoices.
- **Verification Centre:** Side-by-side rendered invoice preview and editable field form with live re-validation, `VERIFIED` / `NEEDS REVIEW` / `FLAGGED` decisions, and immutable audit trail.
- **Invoice History, Reports & Settings:** Multi-criteria filtering, audit trail viewer, CSV/JSON exports, redacted operational logs, configurable thresholds, and document retention purging.

---

# 6. System Architecture

```mermaid
flowchart TD
    U["Accounts Clerk (Streamlit UI)"] --> UP["Upload & Security Validator<br/>(MIME, Size, SHA-256)"]
    UP --> DOC["Document Processor<br/>(PyMuPDF Layout Text / Image Render)"]
    DOC -->|"Digital PDF Text"| EXT["Structured Extractor"]
    DOC -->|"Scanned PDF / Image"| IMG["OpenCV Preprocessing<br/>(Grayscale, Denoise, CLAHE, Deskew, Sharpen)"]
    IMG --> OCR["OCR Engine<br/>(Tesseract OCR / Local RapidOCR Fallback)"]
    OCR --> EXT

    EXT -->|"Mode: Local (Default)"| DET["Deterministic Parser"]
    EXT -->|"Mode: External AI (Optional)"| GEM["Google Gemini API<br/>(JSON + Pydantic Retry)"]
    GEM -->|"Fallback on Missing Key / Error"| DET

    DET --> CONF["Transparent Confidence Scorer<br/>(OCR Quality + Evidence Match + Format)"]
    GEM --> CONF

    CONF --> VAL["Independent Validation Engine<br/>(7 Field & Financial Rules)"]
    CONF --> DUP["Multi-Signal Duplicate Detector<br/>(5 Signals)"]

    VAL --> TRI["Verification Triage<br/>(VERIFIED / NEEDS REVIEW / FLAGGED)"]
    DUP --> TRI

    TRI --> DB[("SQLAlchemy Repository<br/>(SQLite / PostgreSQL)<br/>7 Audit & Invoice Tables")]
    DB --> UI2["Verification Centre, Dashboard,<br/>History & CSV/JSON Reports"]
    UI2 -->|"Human Clerk Review Only<br/>(Never Auto-Pays)"| ERP["Council Authorized Payment Process"]
```

---

# 7. Technology Stack

- **Frontend:** Streamlit (`>=1.42.0`, tested on `1.68.0`), Custom CSS (`assets/styles.css`), `.streamlit/config.toml`, Plotly (`>=5.24.0`)
- **Backend:** Python 3.11+
- **Document Processing & OCR:** PyMuPDF (`pymupdf`), Pillow, OpenCV (`opencv-python-headless`), `pytesseract` (primary when `tesseract` binary is installed), `rapidocr-onnxruntime` (automatic pure-wheel local fallback), `pdf2image` / `pypdfium2`
- **AI Extraction & Validation:** `google-genai`, Pydantic v2 (`>=2.9.0`), `python-dotenv`
- **Data & Matching:** Pandas (`>=2.2.3,<3.0.0`), `rapidfuzz`, Python `decimal` & `datetime`
- **Database:** SQLAlchemy 2.0 (`>=2.0.35,<2.1.0`) with SQLite (local default, WAL + foreign keys) and `DATABASE_URL` support for PostgreSQL
- **Testing & Synthetic Data:** `pytest`, Streamlit `AppTest`, `reportlab`

---

# 8. Application Workflow

1. Clerk uploads one or more `PDF`, `JPG`, `JPEG`, or `PNG` files on **Upload Invoice** and chooses **Local** or **External AI** mode.
2. Files are validated for extension, size limit, safe headers, and magic-byte signatures, then hashed (`SHA-256`) and stored securely under `data/uploads/`.
3. **PyMuPDF** extracts layout-preserved text from digital PDFs; scanned PDFs and image uploads undergo OpenCV preprocessing and OCR.
4. The **Structured Extractor** produces a `StructuredInvoicePayload` (with verbatim evidence and page references).
5. The **Confidence Scorer** computes a transparent `0–100%` estimated reliability score per field.
6. The **Validation Engine** runs 7 independent rules and the **Duplicate Detector** screens against all stored invoices.
7. The invoice is persisted atomically across the database tables with an initial triage status (`VERIFIED`, `NEEDS REVIEW`, or `FLAGGED`).
8. In **Verification Centre**, the clerk compares the rendered invoice against extracted fields, edits errors, resolves duplicate alerts, and records the final verification decision.

---

# 9. AI Extraction Methodology

- External AI extraction uses `google-genai` (`gemini-2.5-flash` configurable) with `temperature=0.0`, `response_mime_type="application/json"`, and `response_schema=StructuredInvoicePayload`.
- The system prompt explicitly instructs the model to extract **only** document-supported values, preserve original numbers without recalculating totals, return `null` for missing fields, flag ambiguities, and attach verbatim `evidence` snippets and 1-based `page` numbers.
- Responses pass through `safe_parse_invoice_json()` (handling fenced JSON and extracting outermost JSON objects) and Pydantic v2 validation, with up to 2 controlled retries on malformed JSON/validation failures.
- If `GEMINI_API_KEY` is unset, or if the API fails, the system executes **Local Deterministic extraction** (`src/extraction/deterministic_extractor.py`) and labels the record `local_deterministic` — never pretending an LLM succeeded.

---

# 10. Confidence Assessment

InvoiceGuard AI **does not** use LLM self-reported probabilities. Instead, `src/utils/confidence.py` computes an explicit, transparent **Estimated Extraction Reliability Score** (`0–100%`) per field from three weighted signals:

- **35% Document / OCR Quality:** `100%` for digital PDF text; scaled OCR mean confidence for `ocr_success` / `ocr_partial`; `15%` for `unreadable`.
- **35% Evidence Grounding:** Checks whether both the verbatim `evidence` snippet and extracted value appear in the extracted document text (exact match, case-insensitive match, normalized numeric match, or unverified).
- **30% Format & Schema Validity:** Validates ISO dates, email syntax, currency codes, numeric amounts, and invoice number patterns, penalized (`-22%`) if marked `ambiguous`.

Configurable thresholds (defaults: **90–100% High Confidence**, **70–89% Medium Confidence**, **<70% Low Confidence**) are adjustable in **Settings** and `.env`.

---

# 11. Duplicate Detection Methodology

`src/duplicate_detection/detector.py` evaluates five signals against previously stored invoices:

1. **Signal 1 (`High Risk`):** Exact normalized invoice number + normalized vendor name.
2. **Signal 2 (`Medium Risk`):** Same normalized vendor name + identical `grand_total` (within `0.01`). Never auto-rejected because legitimate recurring invoices can share identical amounts.
3. **Signal 3 (`High Risk`):** Same vendor + same invoice date + closely matching invoice number differing only in formatting/separators.
4. **Signal 4 (`Medium` / `Low Risk`):** Fuzzy invoice number similarity via `rapidfuzz`.
5. **Signal 5 (`High Risk`):** Identical `SHA-256` document file hash.

All duplicate alerts require human investigation in **Duplicate Detection** (`Confirmed Duplicate` vs `Marked Distinct (Legitimate)`).

---

# 12. Validation Rules

1. **Rule 1 — Required Fields:** Checks presence of `vendor_name`, `invoice_number`, `invoice_date`, and `grand_total`.
2. **Rule 2 — Date Validation:** Flags missing/unparseable dates, `due_date < invoice_date`, >7-day future dates, and >5-year-old dates.
3. **Rule 3 — Financial Validation:** Verifies `Subtotal + Tax + Additional Charges - Discount == Grand Total` using `Decimal` arithmetic within configurable `rounding_tolerance` (default `0.05`), and flags zero/negative totals or `amount_due > grand_total`.
4. **Rule 4 — Line Item Validation:** Verifies `quantity * unit_price` (accounting for tax rate/amount) per line and reconciles line sums against `subtotal` / `grand_total`.
5. **Rule 5 — Currency Validation:** Detects missing currency or mismatch against council default (`GBP`).
6. **Rule 6 — Vendor Validation:** Checks structural validity and flags fuzzy near-matches against previously recorded suppliers (`78–99%` similarity).
7. **Rule 7 — Invoice Number Validation:** Flags missing, short, digitless, or placeholder (`N/A`, `TBD`, `0000`) invoice numbers.

Every failure is labelled **`Potential Issue`** or **`Requires Review`** — never assuming fraud.

---

# 13. Human-in-the-Loop Verification

- **Initial Triage:**
  - `FLAGGED`: Unreadable document, unresolved `High Risk` duplicate, or critical financial arithmetic mismatch.
  - `NEEDS REVIEW`: Missing mandatory fields, low/medium reliability score, unresolved `Medium`/`Low` duplicate, or validation warnings.
  - `VERIFIED`: Mandatory fields present, critical checks pass, no unresolved duplicates.
- **Verification Guardrails (`can_clerk_mark_verified`):** Clerks cannot mark an invoice `VERIFIED` while critical validation errors or unresolved `High Risk` / `Confirmed Duplicate` matches exist.
- **Payment Governance Banner:** Displayed on Dashboard, Verification Centre, and Reports: *"Verification status does not authorize payment. Final payment approval must be completed through the council's authorized payment process."*

---

# 14. Database Structure

Implemented in `src/database/models.py` and `src/database/db.py` using SQLAlchemy 2.0:

1. `invoices` — Core invoice metadata, normalized vendor/invoice keys, financials, masked bank details, reliability score, duplicate risk, and verification status.
2. `invoice_fields` — Per-field extracted value, clerk-verified value, confidence score/label, verbatim evidence snippet, page number, and verification state.
3. `invoice_line_items` — Line-by-line descriptions, quantities, unit prices, taxes, totals, confidence, and evidence.
4. `validation_results` — Rule outcomes, severity, explanations, and recommended actions.
5. `duplicate_matches` — Matched invoice pairs, risk level, match score, JSON matching reasons, and clerk resolution status.
6. `verification_history` — Immutable audit trail (`CREATED`, `FIELD_EDITED`, `FIELD_CONFIRMED`, `STATUS_CHANGED`, `DUPLICATE_RESOLVED`, `DOCUMENT_DELETED`).
7. `processing_logs` — Redacted stage-level operational logs (`UPLOAD`, `PDF_EXTRACT`, `OCR`, `AI_EXTRACT`, `VALIDATION`, `DUPLICATE_CHECK`).
8. `app_settings` — Non-secret UI configuration overrides (never stores API keys).

---

# 15. Installation Instructions

```bash
git clone <your-repo-url>
cd invoiceguard-ai
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS/Linux:
source .venv/bin/activate

pip install -r requirements.txt
```

**Optional system dependencies (for Tesseract OCR):**
- **Ubuntu/Debian (and Streamlit Community Cloud via `packages.txt`):** `sudo apt-get install -y tesseract-ocr tesseract-ocr-eng poppler-utils`
- **Windows:** Install Tesseract OCR if desired; otherwise InvoiceGuard AI automatically uses its bundled local `rapidocr-onnxruntime` engine when `tesseract` is not on `PATH`.

---

# 16. Environment Configuration

Copy `.env.example` to `.env` (never commit `.env`):

```env
GEMINI_API_KEY=
GEMINI_MODEL=gemini-2.5-flash
DEFAULT_PROCESSING_MODE=local
DATABASE_URL=sqlite:///data/invoiceguard.db
MAX_UPLOAD_SIZE_MB=15
DOCUMENT_RETENTION_DAYS=90
HIGH_CONFIDENCE_THRESHOLD=90
MEDIUM_CONFIDENCE_THRESHOLD=70
ROUNDING_TOLERANCE=0.05
DEFAULT_CURRENCY=GBP
```

---

# 17. Running the Application

```bash
streamlit run app.py
```

Open `http://localhost:8501` in your browser.

---

# 18. Running Tests

Generate the 5 synthetic sample invoices and run the full `pytest` suite (26 tests, including headless Streamlit `AppTest` checks for all 8 pages):

```bash
python sample_invoices/generator.py
pytest -v
```

---

# 19. Deployment Instructions (Streamlit Community Cloud)

1. Push the repository (excluding `.env`, `data/`, and `*.db`) to GitHub.
2. Sign in to [share.streamlit.io](https://share.streamlit.io) and select **New app** pointing to `app.py`.
3. Streamlit Cloud automatically installs Python dependencies from `requirements.txt` and system packages (`tesseract-ocr`, `tesseract-ocr-eng`, `poppler-utils`, `libgl1`) from `packages.txt`.
4. Add `GEMINI_API_KEY` (if using External AI mode) under **App Settings -> Secrets** or environment variables — never commit secrets.
5. **Free-Hosting Storage Limitation:** Streamlit Community Cloud uses ephemeral container filesystems; local SQLite (`data/invoiceguard.db`) and uploaded files in `data/uploads/` reset on app reboot/redeploy. For persistent production use, point `DATABASE_URL` to a managed PostgreSQL database and store document files in private cloud object storage.

---

# 20. Design Decisions

- **`app_pages/` with `st.navigation` instead of legacy `pages/`:** Streamlit 1.68 recommends `app_pages/` when using `st.navigation` and `st.Page` so legacy auto-discovery does not conflict with explicit sidebar navigation.
- **SQLAlchemy 2.0 (`<2.1.0`) over raw `sqlite3`:** Enables clean transactional integrity across 7 relational tables locally on SQLite while keeping PostgreSQL migration a single `DATABASE_URL` change.
- **PyMuPDF Layout-Preserving Text + Image Previews:** Word-coordinate grouping reconstructs table rows accurately from PDFs and renders crisp page PNGs for the Verification Centre without requiring extra browser PDF plugins.
- **Dual OCR Strategy (`pytesseract` + `rapidocr-onnxruntime` fallback):** Uses Tesseract when installed (such as on Streamlit Cloud via `packages.txt`) and seamlessly falls back to local ONNX OCR on environments without a Tesseract binary.

---

# 21. Assumptions

See [QUESTIONS_AND_ASSUMPTIONS.md](QUESTIONS_AND_ASSUMPTIONS.md) for the complete list of 15 open council discovery questions and working engineering assumptions.

---

# 22. Known Limitations

1. **Internal Database Duplicate Scope:** Duplicate screening checks only invoices ingested into InvoiceGuard AI and does **not** prove an invoice was never paid in a separate external ERP/finance system.
2. **Deterministic Parser Layout Variance:** In Local Deterministic mode (without an LLM), highly unconventional invoice layouts or OCR symbol distortions (e.g., `£` misread as `f` or `±`) can leave currency or individual line items unparsed — which is why those records are automatically routed to `NEEDS REVIEW`.
3. **Ephemeral Free Hosting Storage:** SQLite and `data/uploads/` do not persist across container restarts on free-tier cloud hosting without external PostgreSQL and object storage.
4. **Single-Tenant Authentication:** Built-in OIDC/RBAC is not active in the standalone local build; clerks identify themselves via the sidebar `Active Clerk Name` for audit logging.

---

# 23. Privacy and Security

- Extension, file-size, and binary magic-byte checks reject spoofed or unsafe uploads.
- Bank account numbers and IBANs are masked (`****1234`) before storage/display, and API keys are redacted from `processing_logs`.
- `GEMINI_API_KEY` is read strictly from environment variables and never persisted to SQLite.
- Local mode guarantees zero external transmission of council supplier invoices; External AI mode displays an explicit disclosure before processing.
- Configurable document retention purging deletes expired uploaded files from disk while retaining audit metadata.

---

# 24. AI Tools Used

- **Google Gemini API (`google-genai`)** — Optional external structured JSON extraction mode (disabled by default in favor of Local mode unless enabled and configured with `GEMINI_API_KEY`).
- **RapidOCR / Tesseract OCR** — Local optical character recognition for scanned PDFs and image invoices.
- **AI Coding Assistant (Antigravity)** — Assisted with architecture, modular implementation, test authoring, and verification.

---

# 25. Future Enhancements

- Connect a read-only City Council **Approved Supplier Master** and **Historical Paid Invoices** ledger.
- Add OIDC/SSO authentication (`st.login`) with role-based permissions (Accounts Clerk vs Finance Approver).
- Migrate persistence to managed **PostgreSQL** and encrypted **S3/Azure Blob** document storage.
- Support direct SFTP/API export batches for council ERP systems (SAP, Oracle, Unit4/Agresso, Civica).
- Add multi-language OCR packs and e-invoicing (UBL/Peppol XML) ingestion.
