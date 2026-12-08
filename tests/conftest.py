"""Pytest configuration and shared fixtures for InvoiceGuard AI."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.config import AppConfig
from src.database.db import DatabaseManager


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Provide an isolated SQLite database and upload directory per test."""
    db_file = tmp_path / "test_invoiceguard.db"
    upload_dir = tmp_path / "uploads"
    db_url = f"sqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(upload_dir))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    # Keep Streamlit user config/credentials isolated inside tmp_path (avoids sandbox ~/.streamlit block)
    st_home = tmp_path / "st_home"
    (st_home / ".streamlit").mkdir(parents=True, exist_ok=True)
    (st_home / ".streamlit" / "credentials.toml").write_text('[general]\nemail = ""\n', encoding="utf-8")
    monkeypatch.setenv("HOME", str(st_home))
    monkeypatch.setenv("USERPROFILE", str(st_home))

    cfg = AppConfig()
    db = DatabaseManager(db_url)
    return cfg, db
