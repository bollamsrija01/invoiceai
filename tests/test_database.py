"""Tests for SQLite/SQLAlchemy persistence, audit trails, exports, and retention."""

from __future__ import annotations

import json
from pathlib import Path

from sample_invoices.generator import generate_all_sample_invoices
from src.pipeline import process_and_store_invoice
from src.reporting.exporter import build_summary_report, export_report_csv, export_report_json
from src.verification.workflow import revalidate_invoice_in_db


def test_database_persistence_edit_revalidation_and_export(isolated_env, tmp_path: Path):
    """Test persistence across all tables, clerk edit audit trail, revalidation, and CSV/JSON exports."""
    cfg, db = isolated_env
    paths = generate_all_sample_invoices(tmp_path)

    res = process_and_store_invoice(
        filename="inconsistent_invoice.pdf",
        file_bytes=paths["inconsistent"].read_bytes(),
        db=db,
        cfg=cfg,
    )
    assert res.success and res.invoice is not None
    inv = res.invoice
    assert inv.verification_status == "FLAGGED"
    assert any(not v.passed and "Financial" in v.rule_name for v in inv.validation_results)

    # Clerk corrects grand_total to 1200.00 and confirms field
    db.update_invoice_field(
        invoice_id=inv.id,
        field_name="grand_total",
        new_value="1200.00",
        is_verified=True,
        actor="Senior Clerk",
    )
    settings = db.get_runtime_settings(cfg)
    reval = revalidate_invoice_in_db(db, inv.id, settings)
    assert all(r.passed for r in reval)

    db.set_verification_decision(inv.id, "VERIFIED", "Senior Clerk", "Corrected grand total typo.")
    reloaded = db.get_invoice_detail(inv.id)
    assert reloaded is not None
    assert reloaded.grand_total == 1200.00
    assert reloaded.verification_status == "VERIFIED"
    assert any(h.action == "FIELD_EDITED" for h in reloaded.history)
    assert any(h.action == "STATUS_CHANGED" for h in reloaded.history)

    # Verify reporting & exports match DB
    summary = build_summary_report(db)
    assert summary["total_invoices_processed"] == 1
    assert summary["verified_invoices"] == 1

    csv_out = export_report_csv(db)
    assert inv.id in csv_out
    json_out = json.loads(export_report_json(db))
    assert len(json_out["invoices"]) == 1
    assert json_out["invoices"][0]["grand_total"] == 1200.0


def test_line_item_editing_invalid_numeric_guard_and_retention_purge(isolated_env, tmp_path: Path):
    """Test editable line items, invalid numeric edit guard, and document retention purging."""
    from datetime import datetime, timedelta, timezone
    import pytest
    from src.database.models import Invoice

    cfg, db = isolated_env
    paths = generate_all_sample_invoices(tmp_path)

    res = process_and_store_invoice(
        filename="scanned_invoice.pdf",
        file_bytes=paths["scanned"].read_bytes(),
        db=db,
        cfg=cfg,
    )
    assert res.success and res.invoice is not None
    inv = res.invoice

    # Invalid numeric value raises ValueError rather than silently ignoring
    with pytest.raises(ValueError, match="valid numeric value"):
        db.update_invoice_field(
            invoice_id=inv.id,
            field_name="grand_total",
            new_value="not-a-number",
            is_verified=False,
            actor="Clerk",
        )

    # Clerk fixes missing currency and adds the 2nd line item missed by OCR
    db.update_invoice_field(inv.id, "currency", "GBP", True, "Clerk")
    db.save_invoice_line_items(
        inv.id,
        [
            {"description": "Road Resurfacing Zone B", "quantity": 2, "unit_price": 850.0, "line_total": 1700.0, "is_verified": True},
            {"description": "Safety Signage Hire", "quantity": 4, "unit_price": 175.0, "line_total": 700.0, "is_verified": True},
        ],
        actor="Clerk",
    )
    reval = revalidate_invoice_in_db(db, inv.id, db.get_runtime_settings(cfg))
    assert all(r.passed for r in reval)

    # Backdate created_at beyond retention policy and purge document file on disk
    with db.transaction() as session:
        row = session.get(Invoice, inv.id)
        assert row is not None
        stored = Path(row.stored_file_path or "")
        assert stored.exists()
        row.created_at = datetime.now(timezone.utc) - timedelta(days=120)

    purged = db.purge_expired_documents(retention_days=90, storage_dir=cfg.upload_storage_dir, actor="RetentionJob")
    assert purged == 1
    after = db.get_invoice_detail(inv.id)
    assert after is not None
    assert after.stored_file_path is None
    assert any(h.action == "DOCUMENT_DELETED" for h in after.history)
