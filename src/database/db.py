"""Database engine, session management, and transactional repository for InvoiceGuard AI.

Supports SQLite (with WAL & foreign keys enabled) and PostgreSQL via SQLAlchemy 2.x.
"""

from __future__ import annotations

import json
import re
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from sqlalchemy import create_engine, event, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, joinedload, sessionmaker

from src.config import AppConfig, get_config
from src.database.models import (
    AppSetting,
    Base,
    DuplicateMatch,
    Invoice,
    InvoiceField,
    InvoiceLineItem,
    ProcessingLog,
    ValidationResult,
    VerificationHistory,
    utcnow,
)
from src.utils.security import delete_stored_document, redact_sensitive_text


def normalize_vendor_name(name: str | None) -> str:
    """Normalize vendor name for matching (strip punctuation, legal suffixes, whitespace)."""
    if not name:
        return ""
    s = name.lower().strip()
    s = re.sub(r"[^\w\s]", " ", s)
    # Remove common legal entity suffixes conservatively
    suffixes = {"ltd", "limited", "inc", "incorporated", "llc", "plc", "corp", "corporation", "co"}
    tokens = [t for t in s.split() if t and t not in suffixes]
    return " ".join(tokens) if tokens else re.sub(r"\s+", " ", s).strip()


def normalize_invoice_number(inv_no: str | None) -> str:
    """Normalize invoice number by uppercasing and removing separators."""
    if not inv_no:
        return ""
    return re.sub(r"[^A-Z0-9]", "", inv_no.upper())


class DatabaseManager:
    """Transactional database repository supporting SQLite and PostgreSQL."""

    def __init__(self, database_url: str | None = None) -> None:
        cfg = get_config()
        self.database_url = database_url or cfg.database_url
        self._ensure_sqlite_dir()

        connect_args: dict[str, Any] = {}
        if self.database_url.startswith("sqlite"):
            connect_args["check_same_thread"] = False

        self.engine: Engine = create_engine(
            self.database_url,
            echo=False,
            future=True,
            pool_pre_ping=True,
            connect_args=connect_args,
        )

        if self.database_url.startswith("sqlite"):
            @event.listens_for(self.engine, "connect")
            def _set_sqlite_pragma(dbapi_connection: Any, connection_record: Any) -> None:
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.close()

        self.SessionLocal = sessionmaker(
            bind=self.engine,
            autoflush=False,
            expire_on_commit=False,
            class_=Session,
        )
        self.init_db()

    def _ensure_sqlite_dir(self) -> None:
        if self.database_url.startswith("sqlite:///") and ":memory:" not in self.database_url:
            raw_path = self.database_url.replace("sqlite:///", "", 1)
            db_path = Path(raw_path)
            db_path.parent.mkdir(parents=True, exist_ok=True)

    def init_db(self) -> None:
        """Create all schema tables if they do not already exist."""
        Base.metadata.create_all(bind=self.engine)

    def close(self) -> None:
        """Dispose pooled database connections cleanly."""
        self.engine.dispose()

    @contextmanager
    def transaction(self) -> Iterator[Session]:
        """Provide a transactional database session that commits or rolls back cleanly."""
        session = self.SessionLocal()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    # ------------------------------------------------------------------
    # Settings (non-secret only)
    # ------------------------------------------------------------------
    _ALLOWED_SETTING_KEYS = {
        "processing_mode",
        "gemini_model",
        "high_confidence_threshold",
        "medium_confidence_threshold",
        "rounding_tolerance",
        "document_retention_days",
        "default_currency",
        "max_upload_size_mb",
    }

    def get_runtime_settings(self, cfg: AppConfig | None = None) -> dict[str, Any]:
        """Merge environment defaults with persisted non-secret UI settings."""
        cfg = cfg or get_config()
        defaults: dict[str, Any] = {
            "processing_mode": cfg.default_processing_mode,
            "gemini_model": cfg.gemini_model,
            "high_confidence_threshold": cfg.high_confidence_threshold,
            "medium_confidence_threshold": cfg.medium_confidence_threshold,
            "rounding_tolerance": cfg.rounding_tolerance,
            "document_retention_days": cfg.document_retention_days,
            "default_currency": cfg.default_currency,
            "max_upload_size_mb": cfg.max_upload_size_mb,
        }
        with self.SessionLocal() as session:
            rows = session.scalars(select(AppSetting)).all()
            for row in rows:
                if row.key not in self._ALLOWED_SETTING_KEYS:
                    continue
                val = row.value
                if row.key in {"high_confidence_threshold", "medium_confidence_threshold", "document_retention_days", "max_upload_size_mb"}:
                    try:
                        defaults[row.key] = int(val)
                    except ValueError:
                        pass
                elif row.key == "rounding_tolerance":
                    try:
                        defaults[row.key] = float(val)
                    except ValueError:
                        pass
                else:
                    defaults[row.key] = val
        return defaults

    def save_runtime_settings(self, updates: dict[str, Any]) -> None:
        """Persist non-secret runtime settings; explicitly rejects secret keys."""
        with self.transaction() as session:
            for key, value in updates.items():
                if key not in self._ALLOWED_SETTING_KEYS:
                    continue
                existing = session.get(AppSetting, key)
                if existing is None:
                    session.add(AppSetting(key=key, value=str(value)))
                else:
                    existing.value = str(value)
                    existing.updated_at = utcnow()

    # ------------------------------------------------------------------
    # Logs
    # ------------------------------------------------------------------
    def add_processing_log(
        self,
        stage: str,
        status: str,
        message: str,
        invoice_id: str | None = None,
        duration_ms: int | None = None,
    ) -> None:
        safe_msg = redact_sensitive_text(message)[:2000]
        with self.transaction() as session:
            session.add(
                ProcessingLog(
                    invoice_id=invoice_id,
                    stage=stage,
                    status=status,
                    message=safe_msg,
                    duration_ms=duration_ms,
                )
            )

    def get_processing_logs(self, invoice_id: str | None = None, limit: int = 100) -> list[ProcessingLog]:
        with self.SessionLocal() as session:
            stmt = select(ProcessingLog).order_by(ProcessingLog.created_at.desc(), ProcessingLog.id.desc())
            if invoice_id:
                stmt = stmt.where(ProcessingLog.invoice_id == invoice_id)
            return list(session.scalars(stmt.limit(limit)).all())

    # ------------------------------------------------------------------
    # Invoices CRUD & Queries
    # ------------------------------------------------------------------
    def find_by_document_hash(self, doc_hash: str) -> list[Invoice]:
        with self.SessionLocal() as session:
            stmt = (
                select(Invoice)
                .where(Invoice.document_hash == doc_hash)
                .order_by(Invoice.created_at.asc())
            )
            return list(session.scalars(stmt).all())

    def get_all_invoices_for_duplicate_check(self, exclude_invoice_id: str | None = None) -> list[Invoice]:
        with self.SessionLocal() as session:
            stmt = select(Invoice).order_by(Invoice.created_at.desc())
            if exclude_invoice_id:
                stmt = stmt.where(Invoice.id != exclude_invoice_id)
            return list(session.scalars(stmt).all())

    def get_known_vendors(self) -> list[str]:
        with self.SessionLocal() as session:
            stmt = (
                select(Invoice.vendor_name)
                .where(Invoice.vendor_name.is_not(None))
                .distinct()
            )
            return [v for v in session.scalars(stmt).all() if v]

    def create_invoice_record(
        self,
        invoice_data: dict[str, Any],
        fields_data: list[dict[str, Any]],
        line_items_data: list[dict[str, Any]],
        validations_data: list[dict[str, Any]],
        duplicates_data: list[dict[str, Any]],
        initial_history: dict[str, Any],
    ) -> Invoice:
        """Persist a newly processed invoice and all related records atomically."""
        with self.transaction() as session:
            inv = Invoice(**invoice_data)
            session.add(inv)
            session.flush()

            for f in fields_data:
                session.add(InvoiceField(invoice_id=inv.id, **f))

            for idx, item in enumerate(line_items_data, start=1):
                item_copy = dict(item)
                item_copy.setdefault("line_index", idx)
                session.add(InvoiceLineItem(invoice_id=inv.id, **item_copy))

            for v in validations_data:
                session.add(ValidationResult(invoice_id=inv.id, **v))

            for d in duplicates_data:
                session.add(DuplicateMatch(invoice_id=inv.id, **d))

            session.add(VerificationHistory(invoice_id=inv.id, **initial_history))

        return self.get_invoice_detail(inv.id)  # type: ignore[return-value]

    def get_invoice_detail(self, invoice_id: str) -> Invoice | None:
        with self.SessionLocal() as session:
            stmt = (
                select(Invoice)
                .options(
                    joinedload(Invoice.fields),
                    joinedload(Invoice.line_items),
                    joinedload(Invoice.validation_results),
                    joinedload(Invoice.duplicate_matches).joinedload(DuplicateMatch.matched_invoice),
                    joinedload(Invoice.history),
                )
                .where(Invoice.id == invoice_id)
            )
            return session.scalars(stmt).unique().one_or_none()

    def list_invoices(
        self,
        vendor_query: str | None = None,
        status: str | None = None,
        duplicate_risk: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        min_amount: float | None = None,
        max_amount: float | None = None,
    ) -> list[Invoice]:
        with self.SessionLocal() as session:
            stmt = (
                select(Invoice)
                .options(
                    joinedload(Invoice.validation_results),
                    joinedload(Invoice.duplicate_matches),
                )
                .order_by(Invoice.created_at.desc())
            )
            if status and status != "All":
                stmt = stmt.where(Invoice.verification_status == status)
            if duplicate_risk and duplicate_risk != "All":
                stmt = stmt.where(Invoice.duplicate_risk == duplicate_risk)
            if min_amount is not None:
                stmt = stmt.where(Invoice.grand_total >= min_amount)
            if max_amount is not None:
                stmt = stmt.where(Invoice.grand_total <= max_amount)

            results = list(session.scalars(stmt).unique().all())

            # Python-side filtering for flexible partial vendor match & date range strings
            filtered: list[Invoice] = []
            vq = (vendor_query or "").strip().lower()
            for inv in results:
                if vq:
                    haystack = f"{inv.vendor_name or ''} {inv.invoice_number or ''} {inv.original_filename}".lower()
                    if vq not in haystack:
                        continue
                if date_from and inv.invoice_date:
                    if inv.invoice_date < date_from:
                        continue
                elif date_from and not inv.invoice_date:
                    continue
                if date_to and inv.invoice_date:
                    if inv.invoice_date > date_to:
                        continue
                elif date_to and not inv.invoice_date:
                    continue
                filtered.append(inv)
            return filtered

    def list_all_duplicate_matches(self) -> list[DuplicateMatch]:
        with self.SessionLocal() as session:
            stmt = (
                select(DuplicateMatch)
                .options(
                    joinedload(DuplicateMatch.invoice),
                    joinedload(DuplicateMatch.matched_invoice),
                )
                .order_by(DuplicateMatch.created_at.desc())
            )
            return list(session.scalars(stmt).unique().all())

    # ------------------------------------------------------------------
    # Human Verification Updates & Audit Trail
    # ------------------------------------------------------------------
    def update_invoice_field(
        self,
        invoice_id: str,
        field_name: str,
        new_value: str | None,
        is_verified: bool,
        actor: str,
        comment: str | None = None,
    ) -> None:
        """Update a single extracted field and append an audit trail entry."""
        _INVOICE_COLUMN_MAP = {
            "vendor_name": str,
            "vendor_address": str,
            "vendor_email": str,
            "vendor_phone": str,
            "vendor_tax_id": str,
            "invoice_number": str,
            "invoice_date": str,
            "due_date": str,
            "po_number": str,
            "currency": str,
            "subtotal": float,
            "tax_amount": float,
            "discount": float,
            "additional_charges": float,
            "grand_total": float,
            "amount_due": float,
            "payment_terms": str,
            "bank_details_masked": str,
        }

        with self.transaction() as session:
            inv = session.get(Invoice, invoice_id)
            if inv is None:
                raise ValueError(f"Invoice '{invoice_id}' not found.")

            field_row = session.scalar(
                select(InvoiceField).where(
                    InvoiceField.invoice_id == invoice_id,
                    InvoiceField.field_name == field_name,
                )
            )
            if field_row is None:
                raise ValueError(f"Field '{field_name}' not found on invoice '{invoice_id}'.")

            current_effective = field_row.verified_value if field_row.verified_value is not None else field_row.extracted_value
            cleaned_new = new_value.strip() if isinstance(new_value, str) and new_value.strip() != "" else None
            changed = (current_effective or "") != (cleaned_new or "")

            if changed:
                field_row.verified_value = cleaned_new
                field_row.verification_state = "Verified" if is_verified else "Edited"
                field_row.is_verified = is_verified
                field_row.updated_at = utcnow()

                # Sync to main Invoice table column
                if field_name in _INVOICE_COLUMN_MAP:
                    caster = _INVOICE_COLUMN_MAP[field_name]
                    if cleaned_new is None:
                        setattr(inv, field_name, None)
                    elif caster is float:
                        stripped_num = cleaned_new.replace(",", "")
                        for sym in ("£", "$", "€", "GBP", "USD", "EUR"):
                            stripped_num = stripped_num.replace(sym, "")
                        stripped_num = stripped_num.strip()
                        try:
                            parsed_num = float(stripped_num)
                        except ValueError as exc:
                            raise ValueError(
                                f"Field '{field_name}' requires a valid numeric value (got '{cleaned_new}')."
                            ) from exc
                        setattr(inv, field_name, parsed_num)
                    else:
                        setattr(inv, field_name, cleaned_new)

                    if field_name == "vendor_name":
                        inv.vendor_name_normalized = normalize_vendor_name(cleaned_new)
                    elif field_name == "invoice_number":
                        inv.invoice_number_normalized = normalize_invoice_number(cleaned_new)

                session.add(
                    VerificationHistory(
                        invoice_id=invoice_id,
                        action="FIELD_EDITED",
                        actor=actor,
                        field_name=field_name,
                        old_value=current_effective,
                        new_value=cleaned_new,
                        comment=comment or f"Clerk edited {field_name}",
                    )
                )
            elif is_verified != field_row.is_verified:
                field_row.is_verified = is_verified
                field_row.verification_state = "Verified" if is_verified else "Needs Review"
                field_row.updated_at = utcnow()
                session.add(
                    VerificationHistory(
                        invoice_id=invoice_id,
                        action="FIELD_CONFIRMED",
                        actor=actor,
                        field_name=field_name,
                        old_value=current_effective,
                        new_value=current_effective,
                        comment=comment or f"Clerk {'confirmed' if is_verified else 'unconfirmed'} {field_name}",
                    )
                )

            inv.updated_at = utcnow()

    def replace_validation_results(
        self,
        invoice_id: str,
        validations_data: list[dict[str, Any]],
    ) -> None:
        with self.transaction() as session:
            existing = session.scalars(
                select(ValidationResult).where(ValidationResult.invoice_id == invoice_id)
            ).all()
            for row in existing:
                session.delete(row)
            session.flush()
            for v in validations_data:
                session.add(ValidationResult(invoice_id=invoice_id, **v))

    def save_invoice_line_items(
        self,
        invoice_id: str,
        line_items: list[dict[str, Any]],
        actor: str,
        comment: str | None = None,
    ) -> None:
        """Replace line items for an invoice after clerk review and log audit entry."""
        with self.transaction() as session:
            inv = session.get(Invoice, invoice_id)
            if inv is None:
                raise ValueError(f"Invoice '{invoice_id}' not found.")

            existing = session.scalars(
                select(InvoiceLineItem).where(InvoiceLineItem.invoice_id == invoice_id)
            ).all()
            old_count = len(existing)
            for row in existing:
                session.delete(row)
            session.flush()

            kept_count = 0
            for idx, item in enumerate(line_items, start=1):
                desc = (item.get("description") or "").strip() if item.get("description") is not None else ""
                qty = item.get("quantity")
                unit_p = item.get("unit_price")
                l_tot = item.get("line_total")
                if not desc and qty is None and unit_p is None and l_tot is None:
                    continue
                kept_count += 1
                session.add(
                    InvoiceLineItem(
                        invoice_id=invoice_id,
                        line_index=kept_count,
                        description=desc or None,
                        quantity=float(qty) if qty is not None else None,
                        unit_price=float(unit_p) if unit_p is not None else None,
                        tax_rate=float(item["tax_rate"]) if item.get("tax_rate") is not None else None,
                        tax_amount=float(item["tax_amount"]) if item.get("tax_amount") is not None else None,
                        line_total=float(l_tot) if l_tot is not None else None,
                        confidence_score=float(item.get("confidence_score") or 100.0),
                        evidence_text=item.get("evidence_text"),
                        page_number=int(item["page_number"]) if item.get("page_number") is not None else 1,
                        is_verified=bool(item.get("is_verified", True)),
                    )
                )

            inv.updated_at = utcnow()
            session.add(
                VerificationHistory(
                    invoice_id=invoice_id,
                    action="LINE_ITEMS_EDITED",
                    actor=actor,
                    field_name="line_items",
                    old_value=f"{old_count} item(s)",
                    new_value=f"{kept_count} item(s)",
                    comment=comment or f"Clerk updated invoice line items ({kept_count} row(s)).",
                )
            )

    def sync_duplicate_matches(
        self,
        invoice_id: str,
        duplicates_data: list[dict[str, Any]],
    ) -> str:
        """Refresh unresolved duplicate matches after field edits while preserving resolved decisions."""
        with self.transaction() as session:
            inv = session.get(Invoice, invoice_id)
            if inv is None:
                raise ValueError(f"Invoice '{invoice_id}' not found.")

            existing_rows = session.scalars(
                select(DuplicateMatch).where(DuplicateMatch.invoice_id == invoice_id)
            ).all()
            resolved_by_target = {
                row.matched_invoice_id: row
                for row in existing_rows
                if row.resolution_status != "Unresolved"
            }
            for row in existing_rows:
                if row.resolution_status == "Unresolved":
                    session.delete(row)
            session.flush()

            for d in duplicates_data:
                target_id = d["matched_invoice_id"]
                if target_id in resolved_by_target:
                    # Keep clerk's existing resolution, update matching reasons/score
                    resolved_row = resolved_by_target[target_id]
                    resolved_row.match_score = d["match_score"]
                    resolved_row.matching_reasons = d["matching_reasons"]
                else:
                    session.add(DuplicateMatch(invoice_id=invoice_id, **d))

            session.flush()
            all_matches = session.scalars(
                select(DuplicateMatch).where(DuplicateMatch.invoice_id == invoice_id)
            ).all()
            unresolved = [m for m in all_matches if m.resolution_status == "Unresolved"]
            confirmed = [m for m in all_matches if m.resolution_status == "Confirmed Duplicate"]
            if confirmed:
                inv.duplicate_risk = "High Risk"
            elif any(m.risk_level == "High Risk" for m in unresolved):
                inv.duplicate_risk = "High Risk"
            elif any(m.risk_level == "Medium Risk" for m in unresolved):
                inv.duplicate_risk = "Medium Risk"
            elif any(m.risk_level == "Low Risk" for m in unresolved):
                inv.duplicate_risk = "Low Risk"
            else:
                inv.duplicate_risk = "No Match Found"
            inv.updated_at = utcnow()
            return inv.duplicate_risk

    def resolve_duplicate_match(
        self,
        match_id: int,
        resolution_status: str,
        actor: str,
        note: str,
    ) -> None:
        with self.transaction() as session:
            match = session.get(DuplicateMatch, match_id)
            if match is None:
                raise ValueError(f"DuplicateMatch '{match_id}' not found.")
            old_status = match.resolution_status
            match.resolution_status = resolution_status
            match.resolved_by = actor
            match.resolution_note = note
            match.resolved_at = utcnow()

            # Recompute invoice duplicate_risk based on remaining unresolved matches
            inv = session.get(Invoice, match.invoice_id)
            if inv is not None:
                all_matches = session.scalars(
                    select(DuplicateMatch).where(DuplicateMatch.invoice_id == inv.id)
                ).all()
                unresolved = [m for m in all_matches if m.resolution_status == "Unresolved"]
                confirmed = [m for m in all_matches if m.resolution_status == "Confirmed Duplicate"]
                if confirmed:
                    inv.duplicate_risk = "High Risk"
                elif any(m.risk_level == "High Risk" for m in unresolved):
                    inv.duplicate_risk = "High Risk"
                elif any(m.risk_level == "Medium Risk" for m in unresolved):
                    inv.duplicate_risk = "Medium Risk"
                elif any(m.risk_level == "Low Risk" for m in unresolved):
                    inv.duplicate_risk = "Low Risk"
                else:
                    inv.duplicate_risk = "No Match Found"
                inv.updated_at = utcnow()

            session.add(
                VerificationHistory(
                    invoice_id=match.invoice_id,
                    action="DUPLICATE_RESOLVED",
                    actor=actor,
                    field_name=f"match_id:{match_id}",
                    old_value=old_status,
                    new_value=resolution_status,
                    comment=note,
                )
            )

    def set_verification_decision(
        self,
        invoice_id: str,
        new_status: str,
        actor: str,
        notes: str | None = None,
    ) -> None:
        allowed = {"VERIFIED", "NEEDS REVIEW", "FLAGGED"}
        if new_status not in allowed:
            raise ValueError(f"Invalid verification status '{new_status}'.")
        with self.transaction() as session:
            inv = session.get(Invoice, invoice_id)
            if inv is None:
                raise ValueError(f"Invoice '{invoice_id}' not found.")
            old_status = inv.verification_status
            inv.verification_status = new_status
            inv.verified_by = actor
            inv.verified_at = utcnow()
            if notes is not None:
                inv.verification_notes = notes
            inv.updated_at = utcnow()

            session.add(
                VerificationHistory(
                    invoice_id=invoice_id,
                    action="STATUS_CHANGED",
                    actor=actor,
                    old_value=old_status,
                    new_value=new_status,
                    decision_status=new_status,
                    comment=notes or f"Status set to {new_status} by {actor}",
                )
            )

    def purge_expired_documents(self, retention_days: int, storage_dir: Path, actor: str = "system_retention") -> int:
        """Delete stored document files older than retention_days while keeping audit metadata."""
        cutoff = utcnow() - timedelta(days=retention_days)
        purged = 0
        with self.transaction() as session:
            stmt = select(Invoice).where(
                Invoice.stored_file_path.is_not(None),
                Invoice.created_at < cutoff,
            )
            for inv in session.scalars(stmt).all():
                if delete_stored_document(inv.stored_file_path, storage_dir):
                    purged += 1
                inv.stored_file_path = None
                session.add(
                    VerificationHistory(
                        invoice_id=inv.id,
                        action="DOCUMENT_DELETED",
                        actor=actor,
                        comment=f"Stored document purged per {retention_days}-day retention policy.",
                    )
                )
        return purged

    def delete_invoice_record(self, invoice_id: str, storage_dir: Path) -> bool:
        """Delete an invoice record and its stored file from disk."""
        with self.transaction() as session:
            inv = session.get(Invoice, invoice_id)
            if inv is None:
                return False
            delete_stored_document(inv.stored_file_path, storage_dir)
            session.delete(inv)
        return True

    # ------------------------------------------------------------------
    # Dashboard & Reporting Aggregations (100% real DB queries)
    # ------------------------------------------------------------------
    def get_dashboard_metrics(self) -> dict[str, Any]:
        with self.SessionLocal() as session:
            invoices = list(session.scalars(select(Invoice).order_by(Invoice.created_at.desc())).all())
            total = len(invoices)
            pending_review = sum(1 for i in invoices if i.verification_status in {"PENDING", "NEEDS REVIEW"})
            verified = sum(1 for i in invoices if i.verification_status == "VERIFIED")
            flagged = sum(1 for i in invoices if i.verification_status == "FLAGGED")
            potential_dups = sum(1 for i in invoices if i.duplicate_risk in {"High Risk", "Medium Risk", "Low Risk"})
            total_value = sum(float(i.grand_total or 0.0) for i in invoices)

            # Financial validation failure count
            fin_fail_count = session.scalar(
                select(func.count(ValidationResult.id)).where(
                    ValidationResult.rule_name.ilike("%Financial%"),
                    ValidationResult.passed.is_(False),
                )
            ) or 0

            return {
                "total_invoices": total,
                "pending_verification": pending_review,
                "verified_invoices": verified,
                "flagged_invoices": flagged,
                "potential_duplicates": potential_dups,
                "total_invoice_value": round(total_value, 2),
                "financial_validation_failures": int(fin_fail_count),
                "invoices": invoices,
            }
