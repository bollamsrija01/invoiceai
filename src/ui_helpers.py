"""Shared Streamlit UI helpers, cached DB resource, and formatting utilities."""

from __future__ import annotations

import html
import io
from pathlib import Path

import pymupdf as fitz
import streamlit as st
from PIL import Image

from src.config import BASE_DIR, AppConfig, get_config
from src.database.db import DatabaseManager


@st.cache_resource
def get_db() -> DatabaseManager:
    """Return a shared DatabaseManager instance."""
    cfg = get_config()
    return DatabaseManager(cfg.database_url)


def load_custom_css() -> None:
    """Inject project stylesheet cleanly via st.html."""
    css_path = BASE_DIR / "assets" / "styles.css"
    if css_path.exists():
        css = css_path.read_text(encoding="utf-8")
        st.html(f"<style>{css}</style>")


def format_currency(amount: float | None, currency: str | None = "GBP") -> str:
    if amount is None:
        return "—"
    ccy = (currency or "GBP").upper()
    sym = {"GBP": "£", "USD": "$", "EUR": "€"}.get(ccy, f"{ccy} ")
    return f"{sym}{amount:,.2f}"


def status_badge_markdown(status: str | None) -> str:
    """Accessible colored + text status badge using native Streamlit markdown badges."""
    s = (status or "UNKNOWN").upper()
    if s in {"VERIFIED", "HIGH CONFIDENCE", "PASSED", "NO MATCH FOUND"}:
        return f":green-badge[{s}]"
    if s in {"NEEDS REVIEW", "PENDING", "MEDIUM CONFIDENCE", "REQUIRES REVIEW", "MEDIUM RISK", "LOW RISK", "OCR_PARTIAL"}:
        return f":orange-badge[{s}]"
    if s in {"FLAGGED", "LOW CONFIDENCE", "POTENTIAL ISSUE", "HIGH RISK", "UNREADABLE"}:
        return f":red-badge[{s}]"
    return f":gray-badge[{s}]"


def render_payment_disclaimer() -> None:
    st.html(
        '<div class="ig-disclaimer-box">'
        "<strong>Governance Notice:</strong> Verification status does not authorize payment. "
        "Final payment approval must be completed through the council's authorized payment process."
        "</div>"
    )


def render_evidence_box(text: str | None) -> None:
    safe = html.escape(text) if text else "No verbatim evidence snippet available."
    st.html(f'<div class="ig-evidence-snippet">{safe}</div>')


@st.cache_data(max_entries=32, ttl=300)
def render_document_preview_pages(file_path_str: str | None, file_type: str) -> list[bytes]:
    """Render stored PDF or image invoice into PNG bytes per page for side-by-side preview."""
    if not file_path_str:
        return []
    p = Path(file_path_str)
    if not p.exists() or not p.is_file():
        return []
    raw = p.read_bytes()
    if file_type.upper() == "PDF":
        pages: list[bytes] = []
        doc = fitz.open(stream=raw, filetype="pdf")
        try:
            for idx in range(doc.page_count):
                pix = doc.load_page(idx).get_pixmap(matrix=fitz.Matrix(2.0, 2.0), alpha=False)
                pages.append(pix.tobytes("png"))
        finally:
            doc.close()
        return pages
    else:
        img = Image.open(io.BytesIO(raw)).convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return [buf.getvalue()]
