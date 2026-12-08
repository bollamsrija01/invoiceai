"""Financial arithmetic and line-item consistency validation rules."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from src.validation.field_validator import ValidationIssue


def _to_dec(val: float | int | str | None) -> Decimal | None:
    if val is None:
        return None
    try:
        return Decimal(str(val))
    except (InvalidOperation, ValueError):
        return None


def run_financial_validations(
    subtotal: float | None,
    tax_amount: float | None,
    discount: float | None,
    additional_charges: float | None,
    grand_total: float | None,
    amount_due: float | None,
    line_items: list[dict[str, Any]],
    rounding_tolerance: float = 0.05,
) -> list[ValidationIssue]:
    """Execute Rule 3 (Financial Totals) and Rule 4 (Line Item Consistency)."""
    issues: list[ValidationIssue] = []
    tol = Decimal(str(rounding_tolerance))

    d_sub = _to_dec(subtotal)
    d_tax = _to_dec(tax_amount) or Decimal("0.00")
    d_disc = _to_dec(discount) or Decimal("0.00")
    d_chg = _to_dec(additional_charges) or Decimal("0.00")
    d_gtot = _to_dec(grand_total)
    d_due = _to_dec(amount_due)

    # Rule 3: Financial Calculation Validation
    if d_gtot is None:
        issues.append(
            ValidationIssue(
                rule_name="Rule 3: Financial Validation",
                passed=False,
                result_label="Requires Review",
                severity="Critical",
                explanation="Grand Total is missing; financial reconciliation cannot be completed.",
                recommended_action="Inspect the invoice summary block and enter the Grand Total.",
            )
        )
    elif d_gtot <= Decimal("0.00"):
        issues.append(
            ValidationIssue(
                rule_name="Rule 3: Financial Validation",
                passed=False,
                result_label="Potential Issue",
                severity="Critical",
                explanation=f"Grand Total ({d_gtot:.2f}) is zero or negative.",
                recommended_action="Confirm whether this document is a credit note or an extraction error.",
            )
        )
    elif d_sub is not None:
        expected = d_sub + d_tax + d_chg - d_disc
        diff = abs(expected - d_gtot)
        if diff > tol:
            issues.append(
                ValidationIssue(
                    rule_name="Rule 3: Financial Validation",
                    passed=False,
                    result_label="Potential Issue",
                    severity="Critical",
                    explanation=(
                        f"Subtotal ({d_sub:.2f}) + Tax ({d_tax:.2f}) + Charges ({d_chg:.2f}) "
                        f"- Discount ({d_disc:.2f}) = {expected:.2f}, which differs from "
                        f"Grand Total ({d_gtot:.2f}) by {diff:.2f} (tolerance {tol:.2f})."
                    ),
                    recommended_action="Review supplier arithmetic and extracted tax/discount figures before verification.",
                )
            )
        elif d_due is not None and abs(d_due - d_gtot) > tol and d_due > d_gtot:
            issues.append(
                ValidationIssue(
                    rule_name="Rule 3: Financial Validation",
                    passed=False,
                    result_label="Potential Issue",
                    severity="Warning",
                    explanation=f"Amount Due ({d_due:.2f}) exceeds Grand Total ({d_gtot:.2f}).",
                    recommended_action="Check for brought-forward balances or extraction errors.",
                )
            )
        else:
            issues.append(
                ValidationIssue(
                    rule_name="Rule 3: Financial Validation",
                    passed=True,
                    result_label="Passed",
                    severity="Info",
                    explanation=(
                        f"Financial totals reconcile within tolerance ({tol:.2f}): "
                        f"{d_sub:.2f} + {d_tax:.2f} + {d_chg:.2f} - {d_disc:.2f} = {d_gtot:.2f}."
                    ),
                    recommended_action="No action required.",
                )
            )
    else:
        issues.append(
            ValidationIssue(
                rule_name="Rule 3: Financial Validation",
                passed=False,
                result_label="Requires Review",
                severity="Warning",
                explanation=f"Grand Total ({d_gtot:.2f}) extracted, but Subtotal was not identified to verify arithmetic.",
                recommended_action="Confirm Subtotal and Tax breakdown manually on the original invoice.",
            )
        )

    # Rule 4: Line Item Validation
    if not line_items:
        issues.append(
            ValidationIssue(
                rule_name="Rule 4: Line Item Validation",
                passed=False,
                result_label="Requires Review",
                severity="Warning",
                explanation="No structured line items were extracted to cross-check against the invoice subtotal.",
                recommended_action="Verify line-item quantities and unit prices visually on the document preview.",
            )
        )
    else:
        line_errors: list[str] = []
        line_sum = Decimal("0.00")
        lines_with_total = 0

        for idx, item in enumerate(line_items, start=1):
            qty = _to_dec(item.get("quantity"))
            unit_p = _to_dec(item.get("unit_price"))
            l_tax = _to_dec(item.get("tax_amount")) or Decimal("0.00")
            l_rate = _to_dec(item.get("tax_rate"))
            l_tot = _to_dec(item.get("line_total"))

            if l_tot is not None:
                line_sum += l_tot
                lines_with_total += 1

            if qty is not None and unit_p is not None and l_tot is not None:
                net = qty * unit_p
                net_plus_tax = net + l_tax
                if l_tax == Decimal("0.00") and l_rate is not None and l_rate > 0:
                    net_plus_tax = net * (Decimal("1.00") + (l_rate / Decimal("100")))
                # Line total may be net (excl tax) or gross (incl tax)
                if abs(net - l_tot) > tol and abs(net_plus_tax - l_tot) > tol:
                    line_errors.append(
                        f"Line {idx} ('{(item.get('description') or '')[:30]}'): "
                        f"{qty} x {unit_p:.2f} = {net:.2f}, extracted line total = {l_tot:.2f}."
                    )

        # Also check sum of line totals vs subtotal (or grand total if subtotal absent)
        if lines_with_total > 0 and d_sub is not None:
            if abs(line_sum - d_sub) > (tol * max(1, lines_with_total)):
                # Could be tax-inclusive line totals matching grand total
                if d_gtot is None or abs(line_sum - d_gtot) > (tol * max(1, lines_with_total)):
                    line_errors.append(
                        f"Sum of extracted line totals ({line_sum:.2f}) does not match "
                        f"Subtotal ({d_sub:.2f}) or Grand Total ({d_gtot if d_gtot is not None else 'N/A'})."
                    )

        if line_errors:
            issues.append(
                ValidationIssue(
                    rule_name="Rule 4: Line Item Validation",
                    passed=False,
                    result_label="Potential Issue",
                    severity="Critical" if len(line_errors) > 0 and d_sub is not None else "Warning",
                    explanation=" ".join(line_errors),
                    recommended_action="Check line-item quantities, unit prices, and subtotal on the original invoice.",
                )
            )
        else:
            issues.append(
                ValidationIssue(
                    rule_name="Rule 4: Line Item Validation",
                    passed=True,
                    result_label="Passed",
                    severity="Info",
                    explanation=f"All {len(line_items)} extracted line item(s) reconcile with quantity x unit price and invoice totals.",
                    recommended_action="No action required.",
                )
            )

    return issues
