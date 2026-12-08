"""Tests for independent field, date, currency, financial, and line-item validation rules."""

from __future__ import annotations

from datetime import date

from src.validation.field_validator import run_field_validations
from src.validation.financial_validator import run_financial_validations


def test_missing_invoice_number_and_missing_vendor_name():
    """Tests 4 & 5: Missing invoice number and missing vendor name trigger Critical Review."""
    issues = run_field_validations(
        vendor_name=None,
        invoice_number=None,
        invoice_date="2026-11-10",
        due_date="2026-12-10",
        grand_total=500.00,
        currency="GBP",
        reference_today=date(2026, 12, 4),
    )
    by_rule = {i.rule_name: i for i in issues}
    assert not by_rule["Rule 1: Required Fields"].passed
    assert "Vendor Name" in by_rule["Rule 1: Required Fields"].explanation
    assert "Invoice Number" in by_rule["Rule 1: Required Fields"].explanation
    assert not by_rule["Rule 6: Vendor Validation"].passed
    assert not by_rule["Rule 7: Invoice Number Validation"].passed


def test_incorrect_date_format_and_due_before_issue():
    """Test 6: Invalid date format and due date earlier than invoice date are flagged."""
    issues_bad_fmt = run_field_validations(
        vendor_name="Apex Supplies Ltd",
        invoice_number="INV-101",
        invoice_date="31-99-2026",
        due_date="2026-12-10",
        grand_total=100.0,
        currency="GBP",
        reference_today=date(2026, 12, 4),
    )
    date_rule = next(i for i in issues_bad_fmt if "Date Validation" in i.rule_name)
    assert not date_rule.passed
    assert date_rule.severity == "Critical"

    issues_order = run_field_validations(
        vendor_name="Apex Supplies Ltd",
        invoice_number="INV-102",
        invoice_date="2026-11-20",
        due_date="2026-11-01",
        grand_total=100.0,
        currency="GBP",
        reference_today=date(2026, 12, 4),
    )
    order_rule = next(i for i in issues_order if "Date Validation" in i.rule_name)
    assert not order_rule.passed
    assert "earlier than invoice date" in order_rule.explanation


def test_invalid_total_amount_and_multiple_line_items():
    """Tests 7 & 8: Financial total mismatch and multiple line items validation."""
    # Valid multiple line items matching subtotal + tax = grand total
    valid_items = [
        {"description": "Item A", "quantity": 10, "unit_price": 22.50, "line_total": 225.00},
        {"description": "Item B", "quantity": 5, "unit_price": 100.00, "line_total": 500.00},
    ]
    res_ok = run_financial_validations(
        subtotal=725.00,
        tax_amount=145.00,
        discount=0.0,
        additional_charges=0.0,
        grand_total=870.00,
        amount_due=870.00,
        line_items=valid_items,
        rounding_tolerance=0.05,
    )
    assert all(r.passed for r in res_ok)

    # Invalid Grand Total (e.g. 1550 vs expected 1200) and line item mismatch
    bad_items = [
        {"description": "License", "quantity": 1, "unit_price": 600.00, "line_total": 600.00},
        {"description": "Audit", "quantity": 2, "unit_price": 200.00, "line_total": 450.00},  # 2*200=400 != 450
    ]
    res_bad = run_financial_validations(
        subtotal=1000.00,
        tax_amount=200.00,
        discount=0.0,
        additional_charges=0.0,
        grand_total=1550.00,
        amount_due=1550.00,
        line_items=bad_items,
        rounding_tolerance=0.05,
    )
    by_rule = {r.rule_name: r for r in res_bad}
    assert not by_rule["Rule 3: Financial Validation"].passed
    assert by_rule["Rule 3: Financial Validation"].severity == "Critical"
    assert not by_rule["Rule 4: Line Item Validation"].passed
