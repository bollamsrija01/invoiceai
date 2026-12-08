"""Headless Streamlit AppTest smoke tests across all 8 pages."""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest


APP_ENTRY = Path(__file__).resolve().parent.parent / "app.py"


@pytest.mark.parametrize(
    "page_path",
    [
        "app_pages/dashboard.py",
        "app_pages/upload_invoice.py",
        "app_pages/extracted_invoices.py",
        "app_pages/duplicate_detection.py",
        "app_pages/verification_centre.py",
        "app_pages/invoice_history.py",
        "app_pages/reports.py",
        "app_pages/settings.py",
    ],
)
def test_all_pages_render_without_exception(isolated_env, page_path: str):
    """Ensure every page in st.navigation loads cleanly without runtime errors."""
    at = AppTest.from_file(str(APP_ENTRY), default_timeout=15).run()
    assert not at.exception
    at.switch_page(page_path).run()
    assert not at.exception
