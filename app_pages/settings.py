"""Settings page: processing privacy mode, thresholds, retention, and database maintenance."""

from __future__ import annotations

import streamlit as st

from src.config import AppConfig, get_config
from src.extraction.ocr_engine import is_tesseract_available
from src.ui_helpers import get_db

st.header("Settings", anchor=False)
st.caption("Configure extraction privacy mode, confidence thresholds, validation tolerances, and document retention.")

db = get_db()
cfg = get_config()
settings = db.get_runtime_settings(cfg)

with st.container(border=True):
    st.subheader("Environment & Security Status", anchor=False)
    s1, s2, s3 = st.columns(3)
    s1.metric("Database Backend", "SQLite" if cfg.database_url.startswith("sqlite") else "PostgreSQL")
    s2.metric("Gemini API Key (Env)", "Configured" if AppConfig.has_gemini_api_key() else "Not Set")
    s3.metric("OCR Engine", "Tesseract OCR" if is_tesseract_available() else "RapidOCR (Local Fallback)")

    st.info(
        "API keys are loaded strictly from environment variables (GEMINI_API_KEY) and are never stored in the database or displayed in UI.",
        icon=":material/security:",
    )

with st.container(border=True):
    st.subheader("Processing & Threshold Configuration", anchor=False)
    with st.form("settings_form"):
        mode_choice = st.radio(
            "Default Processing Mode",
            ["local", "ai"],
            index=0 if settings["processing_mode"] == "local" else 1,
            format_func=lambda m: (
                "Local OCR & Deterministic Extraction (No external data transfer)"
                if m == "local"
                else "External AI-Assisted Extraction (Sends extracted text to Google Gemini)"
            ),
        )
        gemini_model = st.text_input(
            "Gemini Model ID (when External AI mode is active)",
            value=str(settings["gemini_model"]),
        )
        c1, c2, c3 = st.columns(3)
        with c1:
            high_thr = st.number_input(
                "High Confidence Threshold (%)",
                min_value=70,
                max_value=100,
                value=int(settings["high_confidence_threshold"]),
            )
        with c2:
            med_thr = st.number_input(
                "Medium Confidence Threshold (%)",
                min_value=30,
                max_value=95,
                value=int(settings["medium_confidence_threshold"]),
            )
        with c3:
            tol = st.number_input(
                "Financial Rounding Tolerance",
                min_value=0.0,
                max_value=5.0,
                step=0.01,
                value=float(settings["rounding_tolerance"]),
            )

        c4, c5, c6 = st.columns(3)
        with c4:
            ccy = st.selectbox(
                "Council Default Currency",
                ["GBP", "EUR", "USD"],
                index=["GBP", "EUR", "USD"].index(settings["default_currency"])
                if settings["default_currency"] in {"GBP", "EUR", "USD"}
                else 0,
            )
        with c5:
            max_mb = st.number_input(
                "Max Upload Size (MB)",
                min_value=1,
                max_value=50,
                value=int(settings["max_upload_size_mb"]),
            )
        with c6:
            retention = st.number_input(
                "Document Retention Policy (Days)",
                min_value=1,
                max_value=3650,
                value=int(settings["document_retention_days"]),
            )

        if st.form_submit_button("Save Settings", type="primary", icon=":material/save:"):
            if med_thr >= high_thr:
                st.error("Medium Confidence Threshold must be strictly lower than High Confidence Threshold.")
            else:
                db.save_runtime_settings(
                    {
                        "processing_mode": mode_choice,
                        "gemini_model": gemini_model.strip() or "gemini-2.5-flash",
                        "high_confidence_threshold": int(high_thr),
                        "medium_confidence_threshold": int(med_thr),
                        "rounding_tolerance": float(tol),
                        "default_currency": ccy,
                        "max_upload_size_mb": int(max_mb),
                        "document_retention_days": int(retention),
                    }
                )
                st.success("Runtime settings saved.")
                st.rerun()

with st.container(border=True):
    st.subheader("Document Retention & Data Hygiene", anchor=False)
    st.caption(
        f"Enforce the {settings['document_retention_days']}-day retention policy by purging expired document files from disk while retaining audit metadata."
    )
    if st.button("Purge Expired Stored Documents", icon=":material/cleaning_services:"):
        count = db.purge_expired_documents(
            retention_days=int(settings["document_retention_days"]),
            storage_dir=cfg.upload_storage_dir,
            actor=st.session_state.get("clerk_name", "Accounts Clerk"),
        )
        st.success(f"Retention run complete: purged {count} expired document file(s).")

    st.divider()
    invoices = db.list_invoices()
    if invoices:
        del_options = {
            inv.id: f"{inv.id} — {inv.vendor_name or 'Unknown'} ({inv.original_filename})"
            for inv in invoices
        }
        del_id = st.selectbox(
            "Select Invoice Record to Delete",
            list(del_options.keys()),
            format_func=lambda x: del_options[x],
            key="settings_del_select",
        )
        confirm_del = st.checkbox(
            "I confirm permanent deletion of this invoice record and its stored document file.",
            key="settings_del_confirm",
        )
        if st.button("Delete Selected Invoice", icon=":material/delete:", disabled=not confirm_del):
            deleted = db.delete_invoice_record(del_id, cfg.upload_storage_dir)
            if deleted:
                if st.session_state.get("selected_invoice_id") == del_id:
                    st.session_state.selected_invoice_id = None
                st.success(f"Deleted invoice {del_id} and its stored file.")
                st.rerun()
            else:
                st.error("Invoice record not found.")
