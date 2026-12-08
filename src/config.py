"""Application configuration for InvoiceGuard AI.

Reads environment variables cleanly without hardcoding secrets or API keys.
Supports both SQLite (local default) and PostgreSQL via DATABASE_URL.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env", override=False)


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


@dataclass
class AppConfig:
    """Runtime configuration resolved from environment variables."""

    base_dir: Path = BASE_DIR
    database_url: str = ""
    upload_storage_dir: Path = BASE_DIR / "data" / "uploads"
    gemini_model: str = "gemini-2.5-flash"
    default_processing_mode: str = "local"
    max_upload_size_mb: int = 15
    document_retention_days: int = 90
    high_confidence_threshold: int = 90
    medium_confidence_threshold: int = 70
    rounding_tolerance: float = 0.05
    default_currency: str = "GBP"

    def __post_init__(self) -> None:
        default_db = f"sqlite:///{(BASE_DIR / 'data' / 'invoiceguard.db').as_posix()}"
        self.database_url = os.environ.get("DATABASE_URL", "").strip() or default_db

        upload_env = os.environ.get("UPLOAD_STORAGE_DIR", "").strip()
        if upload_env:
            p = Path(upload_env)
            self.upload_storage_dir = p if p.is_absolute() else (BASE_DIR / p)
        else:
            self.upload_storage_dir = BASE_DIR / "data" / "uploads"

        self.gemini_model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash"
        mode = os.environ.get("DEFAULT_PROCESSING_MODE", "local").strip().lower()
        self.default_processing_mode = mode if mode in {"local", "ai"} else "local"
        self.max_upload_size_mb = max(1, _env_int("MAX_UPLOAD_SIZE_MB", 15))
        self.document_retention_days = max(1, _env_int("DOCUMENT_RETENTION_DAYS", 90))
        self.high_confidence_threshold = max(50, min(100, _env_int("HIGH_CONFIDENCE_THRESHOLD", 90)))
        self.medium_confidence_threshold = max(10, min(self.high_confidence_threshold - 1, _env_int("MEDIUM_CONFIDENCE_THRESHOLD", 70)))
        self.rounding_tolerance = max(0.0, _env_float("ROUNDING_TOLERANCE", 0.05))
        self.default_currency = (os.environ.get("DEFAULT_CURRENCY", "GBP").strip().upper() or "GBP")[:3]

    @staticmethod
    def get_gemini_api_key() -> str:
        """Return the Gemini API key from environment variables only.

        Never caches or persists the key to the database.
        """
        return os.environ.get("GEMINI_API_KEY", "").strip()

    @classmethod
    def has_gemini_api_key(cls) -> bool:
        return bool(cls.get_gemini_api_key())


def get_config() -> AppConfig:
    """Return an AppConfig instance reflecting current environment variables."""
    return AppConfig()
