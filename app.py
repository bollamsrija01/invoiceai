"""InvoiceGuard AI — Streamlit multipage enterprise application entrypoint."""

from __future__ import annotations

import html

import streamlit as st

from src.config import AppConfig, get_config
from src.ui_helpers import get_db, load_custom_css

st.set_page_config(
    page_title="InvoiceGuard AI",
    page_icon=":material/verified_user:",
    layout="wide",
    initial_sidebar_state="expanded",
)

load_custom_css()

# Initialize database once via cached resource
db = get_db()
cfg = get_config()

# Initialize shared session state
if "selected_invoice_id" not in st.session_state:
    st.session_state.selected_invoice_id = None
if "clerk_name" not in st.session_state:
    st.session_state.clerk_name = "Accounts Clerk"

# Define all 8 navigation pages cleanly grouped into Operations and Audit & Admin
pages = {
    "Core Workflow": [
        st.Page(
            "app_pages/dashboard.py",
            title="Dashboard",
            icon=":material/dashboard:",
            url_path="dashboard",
            help="Live overview of invoice volumes, verification statuses, duplicate risk, and recent activity.",
            default=True,
        ),
        st.Page(
            "app_pages/upload_invoice.py",
            title="Upload Invoice",
            icon=":material/upload_file:",
            url_path="upload",
            help="Upload PDF or scanned image invoices, validate file safety, and run extraction and checks.",
        ),
        st.Page(
            "app_pages/extracted_invoices.py",
            title="Extracted Invoices",
            icon=":material/fact_check:",
            url_path="extracted",
            help="Inspect extracted fields, line items, estimated reliability scores, and verbatim evidence snippets.",
        ),
        st.Page(
            "app_pages/duplicate_detection.py",
            title="Duplicate Detection",
            icon=":material/content_copy:",
            url_path="duplicates",
            help="Investigate multi-signal duplicate alerts and record clerk resolution decisions.",
        ),
        st.Page(
            "app_pages/verification_centre.py",
            title="Verification Centre",
            icon=":material/rule:",
            url_path="verification",
            help="Side-by-side document preview, field editing, validation review, and clerk verification decisions.",
        ),
    ],
    "Audit & Administration": [
        st.Page(
            "app_pages/invoice_history.py",
            title="Invoice History",
            icon=":material/history:",
            url_path="history",
            help="Search and filter processed invoices and inspect full audit trails.",
        ),
        st.Page(
            "app_pages/reports.py",
            title="Reports",
            icon=":material/analytics:",
            url_path="reports",
            help="Generate processing summaries, inspect operational logs, and export CSV or JSON reports.",
        ),
        st.Page(
            "app_pages/settings.py",
            title="Settings",
            icon=":material/settings:",
            url_path="settings",
            help="Configure processing privacy mode, confidence thresholds, validation tolerances, and retention rules.",
        ),
    ],
}

current_page = st.navigation(pages, position="sidebar")

settings = db.get_runtime_settings(cfg)
has_api_key = AppConfig.has_gemini_api_key()
is_ai_mode = settings["processing_mode"] == "ai"

# Sidebar workspace & governance panel
with st.sidebar:
    with st.container(border=True):
        st.markdown("**:blue[:material/shield_lock:] Workspace Control**")
        st.markdown(
            f"Mode: {':blue-badge[External AI]' if is_ai_mode else ':green-badge[Local Private]'}"
        )
        st.markdown(
            f"Gemini Key: {':green-badge[Configured]' if has_api_key else ':gray-badge[Not Set]'}"
        )
        st.caption(
            f"Storage: `{'SQLite' if cfg.database_url.startswith('sqlite') else 'PostgreSQL'}`"
        )
        st.text_input(
            "Active Clerk Name",
            key="clerk_name",
            help="Recorded in verification audit trails when you edit fields or update invoice status.",
        )
    st.caption("City Council Accounts Dept • Human sign-off required before any payment.")

# Shared enterprise top header banner
mode_pill = "Mode: External Gemini AI" if is_ai_mode else "Mode: Local Private OCR"
clerk_display = html.escape(str(st.session_state.get("clerk_name") or "Accounts Clerk"))
st.html(
    '<div class="ig-header-banner">'
    "<div>"
    '<p class="ig-header-title">INVOICEGUARD AI</p>'
    '<p class="ig-header-subtitle">AI-Powered Invoice Extraction, Verification &amp; Duplicate Detection.</p>'
    "</div>"
    '<div class="ig-header-pills">'
    f'<span class="ig-pill">{mode_pill}</span>'
    f'<span class="ig-pill ig-pill-neutral">Clerk: {clerk_display}</span>'
    '<span class="ig-pill ig-pill-neutral">Human Approval Required</span>'
    "</div>"
    "</div>"
)

current_page.run()
