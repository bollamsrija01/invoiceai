# Questions & Assumptions — InvoiceGuard AI

> **Document Purpose:** This document records open discovery questions for the City Council Accounts Department alongside explicit working assumptions made during engineering of InvoiceGuard AI.
>
> **Important Notice:** The City Council has **not** yet provided formal answers to the discovery questions below. Confirmed requirements (derived strictly from the project brief) are separated from engineering assumptions.

---

## 1. Confirmed Requirements (From Project Brief)

The following requirements are confirmed by the project specification:

1. **Supported Upload Formats:** PDF invoices and scanned image invoices (`JPG`, `JPEG`, `PNG`), with multi-file upload support.
2. **Governance & Human Control:**
   - The system must never assume AI-extracted values are correct.
   - Every extracted field must carry traceability (confidence score, evidence snippet, page reference, verification state).
   - The system must never automatically authorize payment; final payment approval must remain with an authorized human clerk via the council's authorized payment process.
3. **Processing & Privacy Modes:**
   - Must support both local OCR/deterministic extraction and external AI-assisted extraction (with API keys stored only in environment variables, never hardcoded or stored in the database).
   - Must clearly label fallback mode when no AI API key is configured.
4. **Validation & Duplicate Detection:**
   - Independent validation rules (required fields, dates, financial arithmetic, line items, currency, vendor consistency, invoice number patterns).
   - Multi-signal duplicate detection (exact invoice number + normalized vendor, same vendor + same amount, formatting differences, fuzzy invoice numbers, SHA-256 document hash), with human verification required before rejecting/resolving potential duplicates.
   - Clear disclosure that internal DB duplicate checks cannot prove an invoice has never been paid in an external system.
5. **Verification Outcomes:** `VERIFIED`, `NEEDS REVIEW`, and `FLAGGED`, backed by an audit trail (`verification_history`).
6. **Reporting:** Exportable `CSV` and `JSON` reports reflecting live database records.
7. **Database:** SQLite for local development, structured cleanly for PostgreSQL migration.

---

## 2. Discovery Questions for the City Council & Working Assumptions

| # | Question for the City Council | Working Assumption Applied in Current Build | Impact if Assumption Differs |
|---|---|---|---|
| **1** | **Which invoice formats are commonly received?** (e.g., native digital PDFs, scanned PDFs, JPEG/PNG photos, TIFF, DOCX, e-invoicing XML/UBL?) | Assumed PDF, JPG, JPEG, and PNG cover primary ingestion; multi-page PDFs are supported. TIFF and XML/UBL are out of scope for v1. | Additional MIME parsers (`python-docx`, XML/UBL parser, multi-frame TIFF) would be added to `src/extraction/`. |
| **2** | **How many invoices arrive per week?** (Peak volume and batch sizes?) | Assumed ~200–500 invoices/week (~30–100/day), suitable for SQLite in single-node deployment and batch uploads of 1–25 files per session. | High concurrent volume (>2,000/week or multi-clerk simultaneous writes) would require migrating `DATABASE_URL` to PostgreSQL and adding background job queues. |
| **3** | **Which languages appear on invoices?** | Assumed English-language invoices for v1 (matching `tesseract-ocr-eng` and English regex/prompt rules). | Multilingual invoices would require installing additional Tesseract language packs and locale-aware date/number parsers. |
| **4** | **Which currencies are accepted?** | Assumed `GBP` is the council's primary currency, while `USD` and `EUR` are recognized and flagged as requiring foreign-currency review. | Additional ISO-4217 currencies and daily FX conversion rules can be added to `src/validation/field_validator.py`. |
| **5** | **Is there an existing supplier database?** (Can we sync an approved vendor master list with tax IDs and bank details?) | Assumed no live external supplier master API is connected yet. Vendor validation currently checks structural quality and compares against previously ingested vendors in InvoiceGuard AI's database. | Connecting a read-only supplier master table/API would allow strict vendor ID matching and new-supplier fraud checks. |
| **6** | **Is there an existing payment management system?** (e.g., SAP, Oracle, Civica, Agresso/Unit4?) | Assumed no direct ERP writeback integration exists yet; InvoiceGuard AI acts as a pre-payment extraction, verification, and screening workbench. | Verified records would later export in the ERP's specific batch import schema. |
| **7** | **Can the application access historical paid invoices?** | Assumed historical paid-invoice records from the council's legacy payment system are **not** yet connected. Duplicate detection runs strictly against invoices stored in InvoiceGuard AI's own database, and the UI explicitly warns staff of this limitation. | Importing a historical invoice ledger (vendor, invoice #, date, amount, payment status) would close the pre-deployment duplicate gap. |
| **8** | **What information is mandatory for payment processing?** | Assumed four core mandatory fields (`Vendor Name`, `Invoice Number`, `Invoice Date`, `Grand Total`), plus optional `PO Number`, `Due Date`, `Currency`, and `VAT/Tax ID`. | If the council enforces strict "No PO, No Pay" policy, `Rule 1: Required Fields` can be updated in `field_validator.py` to require `PO Number`. |
| **9** | **What are the council's duplicate detection rules?** | Assumed 5 weighted signals: exact normalized invoice # + vendor (`High Risk`), identical SHA-256 file hash (`High Risk`), formatting-variant invoice # + same date/vendor (`High Risk`), same vendor + identical amount (`Medium Risk`, never auto-rejected), and fuzzy invoice # similarity (`Medium`/`Low Risk`). | Thresholds (fuzzy similarity %, amount tolerance, date window) can be tuned to match internal audit rules. |
| **10** | **What confidence level is acceptable?** | Assumed configurable estimated reliability thresholds of **90–100% (High Confidence)**, **70–89% (Medium Confidence)**, and **<70% (Low Confidence)**, computed transparently from OCR quality, verbatim evidence matching, and format checks. | Thresholds are adjustable in the Settings page and `.env` without code changes. |
| **11** | **Who can verify and approve invoices?** (Role-based access control, clerk vs supervisor limits?) | Assumed an authenticated intranet deployment where clerks enter/confirm their active clerk name (recorded in `verification_history`). Built-in multi-user RBAC/SSO is not enforced in the standalone Streamlit prototype. | Production council rollout should integrate OIDC/SSO (`st.login`) and separate clerk vs finance-officer roles. |
| **12** | **What is the document retention policy?** | Assumed a configurable default retention window of **90 days** for stored original document files, with an explicit purge utility that deletes files from disk while retaining anonymized/audit metadata. | Public-sector financial records often require 6–7 year archival in immutable object storage (e.g., S3/Azure Blob with legal hold). |
| **13** | **Can supplier documents be processed using external AI services?** | Assumed external LLM APIs (Google Gemini) may require explicit data-governance sign-off; therefore **Local OCR & Deterministic mode** is the safe default, and External AI mode displays an explicit privacy disclosure before upload. | If external AI is prohibited by council Information Governance, External AI mode can be disabled via policy/config. |
| **14** | **What security and data protection standards must be followed?** | Assumed UK GDPR / Data Protection Act principles, strict file-type & MIME validation, no API keys in DB/logs, masked bank account digits (`****1234`) in UI/logs, and no public exposure of uploaded documents. | Production hosting must run inside a private VPC/intranet with TLS, encrypted-at-rest storage, and centralized SIEM logging. |
| **15** | **Should the application integrate with an existing accounting system?** | Assumed CSV/JSON export fulfills initial reporting and handoff needs, while database access uses SQLAlchemy so future ERP/PostgreSQL connectors can be added cleanly. | Phase 2 would add an authenticated REST API or SFTP export job for the council's ERP. |
