"""Security, file validation, hashing, and log-redaction utilities."""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path

ALLOWED_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png"}

_MAGIC_SIGNATURES: dict[str, tuple[bytes, ...]] = {
    ".pdf": (b"%PDF-",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
}

_EXT_TO_TYPE = {
    ".pdf": "PDF",
    ".png": "PNG",
    ".jpg": "JPG",
    ".jpeg": "JPEG",
}


@dataclass
class FileValidationResult:
    """Result of validating an uploaded document before processing."""

    is_valid: bool
    sanitized_filename: str
    file_type: str
    file_size_bytes: int
    document_hash: str
    error_message: str = ""


def sanitize_filename(filename: str) -> str:
    """Sanitize a user-supplied filename to prevent path traversal and injection."""
    base = Path(filename.replace("\\", "/")).name
    base = re.sub(r"[^\w.\- ]+", "_", base).strip(" .")
    if not base:
        return "uploaded_invoice"
    return base[:120]


def compute_sha256(data: bytes) -> str:
    """Compute hex SHA-256 hash of document bytes."""
    return hashlib.sha256(data).hexdigest()


def validate_uploaded_file(
    filename: str,
    file_bytes: bytes,
    max_size_mb: int = 15,
) -> FileValidationResult:
    """Validate file extension, size, and binary magic bytes (MIME signature)."""
    sanitized = sanitize_filename(filename or "")
    ext = Path(sanitized).suffix.lower()
    size_bytes = len(file_bytes or b"")

    if ext not in ALLOWED_EXTENSIONS:
        return FileValidationResult(
            is_valid=False,
            sanitized_filename=sanitized,
            file_type="UNKNOWN",
            file_size_bytes=size_bytes,
            document_hash="",
            error_message=(
                f"Unsupported file extension '{ext or 'none'}'. "
                "Only PDF, JPG, JPEG, and PNG invoices are permitted."
            ),
        )

    if size_bytes == 0:
        return FileValidationResult(
            is_valid=False,
            sanitized_filename=sanitized,
            file_type=_EXT_TO_TYPE[ext],
            file_size_bytes=0,
            document_hash="",
            error_message="Uploaded file is empty (0 bytes).",
        )

    max_bytes = max_size_mb * 1024 * 1024
    if size_bytes > max_bytes:
        return FileValidationResult(
            is_valid=False,
            sanitized_filename=sanitized,
            file_type=_EXT_TO_TYPE[ext],
            file_size_bytes=size_bytes,
            document_hash="",
            error_message=(
                f"File size ({size_bytes / (1024 * 1024):.2f} MB) exceeds the "
                f"configured maximum of {max_size_mb} MB."
            ),
        )

    header = file_bytes[:1024]
    expected_sigs = _MAGIC_SIGNATURES[ext]
    if ext == ".pdf":
        # Some PDFs have leading whitespace or UTF-8 BOM before %PDF-
        if not any(sig in header for sig in expected_sigs):
            return FileValidationResult(
                is_valid=False,
                sanitized_filename=sanitized,
                file_type="PDF",
                file_size_bytes=size_bytes,
                document_hash="",
                error_message="File content does not match a valid PDF signature (%PDF-).",
            )
    else:
        if not any(header.startswith(sig) for sig in expected_sigs):
            return FileValidationResult(
                is_valid=False,
                sanitized_filename=sanitized,
                file_type=_EXT_TO_TYPE[ext],
                file_size_bytes=size_bytes,
                document_hash="",
                error_message=f"File content does not match a valid {_EXT_TO_TYPE[ext]} image signature.",
            )

    # Reject obvious script/HTML payloads embedded right at the header
    lower_head = header.lstrip()[:64].lower()
    if lower_head.startswith((b"<html", b"<!doctype", b"<script", b"mz")):
        return FileValidationResult(
            is_valid=False,
            sanitized_filename=sanitized,
            file_type=_EXT_TO_TYPE[ext],
            file_size_bytes=size_bytes,
            document_hash="",
            error_message="Potentially unsafe file header detected and rejected.",
        )

    return FileValidationResult(
        is_valid=True,
        sanitized_filename=sanitized,
        file_type=_EXT_TO_TYPE[ext],
        file_size_bytes=size_bytes,
        document_hash=compute_sha256(file_bytes),
    )


def save_uploaded_document(
    storage_dir: Path,
    invoice_id: str,
    sanitized_filename: str,
    file_bytes: bytes,
) -> Path:
    """Persist uploaded document bytes safely inside the storage directory."""
    storage_dir.mkdir(parents=True, exist_ok=True)
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "", invoice_id)
    target = (storage_dir / f"{safe_id}_{sanitized_filename}").resolve()
    root = storage_dir.resolve()
    if root not in target.parents and target != root:
        raise ValueError("Invalid resolved storage path outside upload directory.")
    target.write_bytes(file_bytes)
    return target


def delete_stored_document(file_path: str | Path | None, storage_dir: Path) -> bool:
    """Safely delete a stored document if it resides inside storage_dir."""
    if not file_path:
        return False
    p = Path(file_path).resolve()
    root = storage_dir.resolve()
    if root not in p.parents:
        return False
    if p.exists() and p.is_file():
        os.remove(p)
        return True
    return False


def mask_bank_details(raw_bank: str | None) -> str | None:
    """Mask sensitive bank account numbers / IBANs, keeping only last 4 digits."""
    if not raw_bank:
        return None
    text = raw_bank.strip()
    if not text:
        return None

    def _mask_digits(match: re.Match[str]) -> str:
        digits = match.group(0)
        if len(digits) <= 4:
            return digits
        return "*" * (len(digits) - 4) + digits[-4:]

    # Mask IBANs and long account numbers (>= 6 digits)
    masked = re.sub(r"\b[A-Z]{2}\d{2}[A-Z0-9]{8,26}\b", lambda m: m.group(0)[:4] + "****" + m.group(0)[-4:], text)
    masked = re.sub(r"\b\d{6,18}\b", _mask_digits, masked)
    return masked


def redact_sensitive_text(text: str) -> str:
    """Redact API keys, bank accounts, and personal tokens from application logs."""
    if not text:
        return text
    redacted = re.sub(r"AIza[0-9A-Za-z\-_]{20,}", "[REDACTED_API_KEY]", text)
    redacted = re.sub(r"\b[A-Z]{2}\d{2}[A-Z0-9]{10,26}\b", "[REDACTED_IBAN]", redacted)
    redacted = re.sub(r"(?i)(account\s*(?:no|number|#)?[:\s]*)\d{6,18}", r"\1[REDACTED_ACCOUNT]", redacted)
    return redacted
