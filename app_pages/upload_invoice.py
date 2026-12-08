"""Upload Invoice page: multi-file validation, privacy mode selection, and ingestion."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from src.config import AppConfig
from src.pipeline import process_and_store_invoice
from src.ui_helpers import get_db, status_badge_markdown
from src.utils.security import validate_uploaded_file

st.header("Upload Invoice", anchor=False)
st.caption("Upload PDF or scanned image invoices for OCR, structured extraction, validation, and duplicate screening.")

db = get_db()
settings = db.get_runtime_settings()
max_mb = int(settings["max_upload_size_mb"])

with st.container(border=True):
    st.subheader("Processing Mode & Privacy Notice", anchor=False)
    col_m1, col_m2 = st.columns([2, 3])
    with col_m1:
        default_idx = 1 if settings["processing_mode"] == "ai" else 0
        selected_mode_label = st.radio(
            "Extraction Mode",
            [
                "Local OCR & Deterministic Extraction (Private)",
                "External AI-Assisted Extraction (Google Gemini)",
            ],
            index=default_idx,
            key="upload_mode_radio",
        )
        chosen_mode = "ai" if "External AI" in selected_mode_label else "local"

    with col_m2:
        if chosen_mode == "local":
            st.info(
                "Local mode processes documents entirely on this server using PyMuPDF, image preprocessing, and local OCR/pattern extraction. No document text leaves this environment.",
                title="Local Processing Privacy",
                icon=":material/lock:",
            )
        else:
            if AppConfig.has_gemini_api_key():
                st.warning(
                    "External AI mode sends extracted invoice text to Google's Gemini API for structured JSON extraction. Do not upload restricted documents unless approved by council policy.",
                    title="External AI Data Disclosure",
                    icon=":material/cloud_upload:",
                )
            else:
                st.warning(
                    "GEMINI_API_KEY is not set in environment variables. Processing will automatically run in clearly labelled Local Deterministic fallback mode without inventing AI output.",
                    title="API Key Not Configured",
                    icon=":material/key_off:",
                )

    block_exact_dup_files = st.checkbox(
        "Reject exact duplicate file submissions (identical SHA-256 hash)",
        value=False,
        help="When unchecked, identical files are still ingested and flagged as High Risk duplicates for audit visibility.",
    )

with st.container(border=True):
    uploaded_files = st.file_uploader(
        "Select Supplier Invoice Files (PDF, JPG, JPEG, PNG)",
        type=["pdf", "jpg", "jpeg", "png"],
        accept_multiple_files=True,
        help=f"Maximum {max_mb} MB per file. File headers are verified against allowed MIME signatures.",
    )

    if uploaded_files:
        preview_rows = []
        valid_queue: list[tuple[str, bytes]] = []
        for uf in uploaded_files:
            raw_bytes = uf.getvalue()
            val = validate_uploaded_file(uf.name, raw_bytes, max_size_mb=max_mb)
            existing_hash = db.find_by_document_hash(val.document_hash) if val.is_valid else []
            upload_status = "Ready" if val.is_valid else f"Rejected: {val.error_message}"
            if val.is_valid and existing_hash:
                upload_status = f"Ready (Hash matches existing {existing_hash[0].id})"
            preview_rows.append(
                {
                    "Filename": val.sanitized_filename,
                    "File Type": val.file_type,
                    "File Size (KB)": round(val.file_size_bytes / 1024, 1),
                    "Upload Status": upload_status,
                    "Processing Status": "Pending" if val.is_valid else "Blocked",
                }
            )
            if val.is_valid:
                valid_queue.append((uf.name, raw_bytes))

        st.dataframe(
            pd.DataFrame(preview_rows),
            hide_index=True,
            width="stretch",
            alt="Pre-processing validation status of uploaded invoice files",
        )

        if st.button(
            "Process Invoice",
            type="primary",
            icon=":material/play_arrow:",
            disabled=len(valid_queue) == 0,
            key="process_invoices_btn",
        ):
            progress = st.progress(0, text="Starting invoice processing pipeline...")
            results_summary = []
            total = len(uploaded_files)

            for idx, uf in enumerate(uploaded_files, start=1):
                progress.progress(
                    int(((idx - 1) / total) * 100),
                    text=f"Processing {uf.name} ({idx}/{total})...",
                )
                res = process_and_store_invoice(
                    filename=uf.name,
                    file_bytes=uf.getvalue(),
                    db=db,
                    processing_mode=chosen_mode,
                    actor=st.session_state.get("clerk_name", "Accounts Clerk"),
                    allow_duplicate_file_hash=not block_exact_dup_files,
                )
                results_summary.append((uf.name, res))

            progress.progress(100, text="Processing complete.")

            st.subheader("Processing Results", anchor=False)
            for fname, res in results_summary:
                if not res.success:
                    st.error(f"**{fname}**: {res.error_message}", icon=":material/error:")
                else:
                    inv = res.invoice
                    assert inv is not None
                    st.session_state.selected_invoice_id = inv.id
                    with st.container(border=True):
                        c1, c2, c3, c4 = st.columns([2, 1, 1, 1])
                        c1.markdown(
                            f"**{inv.original_filename}** (`{inv.id}`)  \n"
                            f"Vendor: **{inv.vendor_name or 'Not extracted'}** • "
                            f"Invoice #: **{inv.invoice_number or 'Not extracted'}**"
                        )
                        c2.markdown(f"Status: {status_badge_markdown(inv.verification_status)}")
                        c3.markdown(f"Duplicate: {status_badge_markdown(inv.duplicate_risk)}")
                        c4.markdown(
                            f"Mode: `{inv.processing_mode}`  \n"
                            f"Confidence: **{inv.overall_confidence:.1f}%**"
                        )
                        if res.warnings:
                            for w in res.warnings:
                                st.warning(w, icon=":material/warning:")
    else:
        st.caption("No files selected yet. Upload one or more PDF, JPG, JPEG, or PNG invoices above.")
