"""Tests for multi-signal duplicate invoice detection and legitimate identical-amount handling."""

from __future__ import annotations

from pathlib import Path

from sample_invoices.generator import generate_all_sample_invoices
from src.pipeline import process_and_store_invoice


def test_duplicate_invoice_and_hash_detection(isolated_env, tmp_path: Path):
    """Test 9 & duplicate hashes: Exact duplicate invoice & identical file hash detection."""
    cfg, db = isolated_env
    paths = generate_all_sample_invoices(tmp_path)

    res1 = process_and_store_invoice(
        filename="clean_invoice.pdf",
        file_bytes=paths["clean"].read_bytes(),
        db=db,
        cfg=cfg,
        processing_mode="local",
    )
    assert res1.success and res1.invoice is not None
    assert res1.invoice.duplicate_risk == "No Match Found"

    # Upload duplicate_invoice.pdf (different PDF bytes/hash, same vendor & invoice number)
    res2 = process_and_store_invoice(
        filename="duplicate_invoice.pdf",
        file_bytes=paths["duplicate"].read_bytes(),
        db=db,
        cfg=cfg,
        processing_mode="local",
    )
    assert res2.success and res2.invoice is not None
    assert res2.invoice.duplicate_risk == "High Risk"
    assert res2.invoice.verification_status == "FLAGGED"
    assert len(res2.invoice.duplicate_matches) >= 1

    # Re-upload exact same file bytes with blocking enabled -> blocked
    res_blocked = process_and_store_invoice(
        filename="clean_invoice_copy.pdf",
        file_bytes=paths["clean"].read_bytes(),
        db=db,
        cfg=cfg,
        processing_mode="local",
        allow_duplicate_file_hash=False,
    )
    assert not res_blocked.success
    assert res_blocked.is_exact_file_duplicate


def test_two_legitimate_invoices_identical_amounts(isolated_env, tmp_path: Path):
    """Test 10: Two legitimate invoices with same vendor & amount trigger Medium Risk, not auto-reject."""
    cfg, db = isolated_env
    from sample_invoices.generator import _draw_clean_pdf

    inv_a = tmp_path / "retainer_nov.pdf"
    inv_b = tmp_path / "retainer_dec.pdf"

    _draw_clean_pdf(
        inv_a,
        vendor_name="Metro Grounds Maintenance Ltd",
        vendor_addr="5 Park Rd, Manchester, M2 1AA",
        vendor_email="ar@metrogrounds.example.co.uk",
        vendor_phone="0161 555 0101",
        vat_no="GB111222333",
        inv_no="MGM-2026-11",
        inv_date="2026-11-01",
        due_date="2026-12-01",
        po_no="PO-CC-7001",
        items=[("Monthly Grounds Retainer - Nov", "1", "1000.00", "1000.00")],
        subtotal="1000.00",
        tax="200.00",
        grand_total="1200.00",
    )
    _draw_clean_pdf(
        inv_b,
        vendor_name="Metro Grounds Maintenance Ltd",
        vendor_addr="5 Park Rd, Manchester, M2 1AA",
        vendor_email="ar@metrogrounds.example.co.uk",
        vendor_phone="0161 555 0101",
        vat_no="GB111222333",
        inv_no="MGM-2026-12",
        inv_date="2026-12-01",
        due_date="2026-12-31",
        po_no="PO-CC-7002",
        items=[("Monthly Grounds Retainer - Dec", "1", "1000.00", "1000.00")],
        subtotal="1000.00",
        tax="200.00",
        grand_total="1200.00",
    )

    r1 = process_and_store_invoice(
        filename="retainer_nov.pdf",
        file_bytes=inv_a.read_bytes(),
        db=db,
        cfg=cfg,
    )
    assert r1.success

    r2 = process_and_store_invoice(
        filename="retainer_dec.pdf",
        file_bytes=inv_b.read_bytes(),
        db=db,
        cfg=cfg,
    )
    assert r2.success and r2.invoice is not None
    # Same vendor + same amount -> Medium Risk, sent for NEEDS REVIEW (not auto-rejected/flagged)
    assert r2.invoice.duplicate_risk == "Medium Risk"
    assert r2.invoice.verification_status == "NEEDS REVIEW"

    # Clerk resolves as legitimate distinct invoice and marks VERIFIED
    match_id = r2.invoice.duplicate_matches[0].id
    db.resolve_duplicate_match(
        match_id,
        "Marked Distinct (Legitimate)",
        "Jane Clerk",
        "December monthly retainer distinct from November.",
    )
    db.set_verification_decision(r2.invoice.id, "VERIFIED", "Jane Clerk", "Verified legitimate retainer.")
    updated = db.get_invoice_detail(r2.invoice.id)
    assert updated is not None
    assert updated.duplicate_risk == "No Match Found"
    assert updated.verification_status == "VERIFIED"


def test_formatting_variant_fuzzy_and_post_edit_duplicate_recheck(isolated_env, tmp_path: Path):
    """Test Signal 3 formatting diff, Signal 4 fuzzy invoice #, and post-edit duplicate recheck."""
    cfg, db = isolated_env
    from sample_invoices.generator import _draw_clean_pdf
    from src.verification.workflow import revalidate_invoice_in_db

    base_pdf = tmp_path / "base.pdf"
    fmt_variant_pdf = tmp_path / "variant.pdf"
    typo_pdf = tmp_path / "typo.pdf"

    _draw_clean_pdf(
        base_pdf,
        vendor_name="Oakshire Waste Services Ltd",
        vendor_addr="10 Depot Ln, Oakshire",
        vendor_email="ar@oakshirewaste.example.co.uk",
        vendor_phone="01865 555 010",
        vat_no="GB222333444",
        inv_no="OWS-2026-500",
        inv_date="2026-11-12",
        due_date="2026-12-12",
        po_no="PO-CC-6001",
        items=[("Refuse Collection", "1", "800.00", "800.00")],
        subtotal="800.00",
        tax="160.00",
        grand_total="960.00",
    )
    _draw_clean_pdf(
        fmt_variant_pdf,
        vendor_name="Oakshire Waste Services",
        vendor_addr="10 Depot Ln, Oakshire",
        vendor_email="ar@oakshirewaste.example.co.uk",
        vendor_phone="01865 555 010",
        vat_no="GB222333444",
        inv_no="OWS 2026/500",
        inv_date="2026-11-12",
        due_date="2026-12-12",
        po_no="PO-CC-6001",
        items=[("Refuse Collection", "1", "800.00", "800.00")],
        subtotal="800.00",
        tax="160.00",
        grand_total="960.00",
    )
    _draw_clean_pdf(
        typo_pdf,
        vendor_name="Oakshire Waste Services Ltd",
        vendor_addr="10 Depot Ln, Oakshire",
        vendor_email="ar@oakshirewaste.example.co.uk",
        vendor_phone="01865 555 010",
        vat_no="GB222333444",
        inv_no="OWS-2026-999",
        inv_date="2026-11-12",
        due_date="2026-12-12",
        po_no="PO-CC-6009",
        items=[("Special Clearance", "1", "500.00", "500.00")],
        subtotal="500.00",
        tax="100.00",
        grand_total="600.00",
    )

    r_base = process_and_store_invoice(filename="base.pdf", file_bytes=base_pdf.read_bytes(), db=db, cfg=cfg)
    assert r_base.success

    # Signal 3: OWS 2026/500 vs OWS-2026-500 + legal suffix difference -> High Risk
    r_var = process_and_store_invoice(filename="variant.pdf", file_bytes=fmt_variant_pdf.read_bytes(), db=db, cfg=cfg)
    assert r_var.success and r_var.invoice is not None
    assert r_var.invoice.duplicate_risk == "High Risk"

    # Upload non-duplicate invoice, then edit invoice_number to match OWS-2026-500 -> revalidation catches duplicate
    r_typo = process_and_store_invoice(filename="typo.pdf", file_bytes=typo_pdf.read_bytes(), db=db, cfg=cfg)
    assert r_typo.success and r_typo.invoice is not None
    assert r_typo.invoice.duplicate_risk == "No Match Found"

    db.update_invoice_field(
        invoice_id=r_typo.invoice.id,
        field_name="invoice_number",
        new_value="OWS-2026-500",
        is_verified=True,
        actor="Clerk",
    )
    revalidate_invoice_in_db(db, r_typo.invoice.id, db.get_runtime_settings(cfg))
    reloaded = db.get_invoice_detail(r_typo.invoice.id)
    assert reloaded is not None
    assert reloaded.duplicate_risk == "High Risk"
    assert len(reloaded.duplicate_matches) >= 1
