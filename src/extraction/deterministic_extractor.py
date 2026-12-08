"""Local deterministic invoice parser (no external AI calls).

Extracts structured invoice fields, line items, and verbatim evidence snippets
using pattern matching and layout heuristics. Never invents missing fields.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Iterable

from src.extraction.pdf_processor import DocumentProcessingResult
from src.extraction.schemas import (
    ExtractedFieldEvidence,
    ExtractedLineItem,
    StructuredInvoicePayload,
)


_MONTH_DATE_PATTERNS = (
    "%Y-%m-%d",
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%m/%d/%Y",
    "%d.%m.%Y",
    "%d %b %Y",
    "%d %B %Y",
    "%b %d, %Y",
    "%B %d, %Y",
    "%Y/%m/%d",
)


def normalize_date_str(raw: str | None) -> str | None:
    """Parse common invoice date formats into ISO YYYY-MM-DD, or return None."""
    if not raw:
        return None
    cleaned = re.sub(r"(\d+)(st|nd|rd|th)\b", r"\1", raw.strip(), flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned)
    for fmt in _MONTH_DATE_PATTERNS:
        try:
            dt = datetime.strptime(cleaned, fmt)
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _parse_amount(raw: str | None) -> float | None:
    if not raw:
        return None
    s = raw.strip().replace(",", "")
    s = re.sub(r"[^\d.\-]", "", s)
    if not s or s in {"-", "."}:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _detect_currency(text: str) -> tuple[str | None, str | None]:
    if "£" in text or re.search(r"\bGBP\b", text):
        m = re.search(r"(?:£\s*\d[\d,.]*|\bGBP\b)", text)
        return "GBP", (m.group(0) if m else "GBP")
    if "€" in text or re.search(r"\bEUR\b", text):
        m = re.search(r"(?:€\s*\d[\d,.]*|\bEUR\b)", text)
        return "EUR", (m.group(0) if m else "EUR")
    if "$" in text or re.search(r"\bUSD\b", text):
        m = re.search(r"(?:\$\s*\d[\d,.]*|\bUSD\b)", text)
        return "USD", (m.group(0) if m else "USD")
    return None, None


def _find_first_match(
    pages: Iterable[tuple[int, str]],
    patterns: list[str],
    group_idx: int = 1,
) -> tuple[str | None, str | None, int | None]:
    """Return (captured_value, verbatim_line_or_match, page_number)."""
    for page_num, page_text in pages:
        for pat in patterns:
            m = re.search(pat, page_text, flags=re.IGNORECASE | re.MULTILINE)
            if m:
                val = m.group(group_idx).strip()
                # Find the enclosing line for clean evidence
                line_start = page_text.rfind("\n", 0, m.start()) + 1
                line_end = page_text.find("\n", m.end())
                if line_end == -1:
                    line_end = len(page_text)
                evidence = page_text[line_start:line_end].strip()
                if val:
                    return val, evidence, page_num
    return None, None, None


def _extract_vendor_name(pages: list[tuple[int, str]]) -> ExtractedFieldEvidence:
    # 1. Explicit label
    val, ev, pg = _find_first_match(
        pages,
        [
            r"(?:Supplier|Vendor|From|Billed\s+By|Company\s+Name)\s*[:\-]\s*([^\n\r]{3,80})",
        ],
    )
    if val and not re.match(r"^(?:invoice|tax|vat|bill\s+to|city\s+council)", val, re.I):
        return ExtractedFieldEvidence(value=val, evidence=ev, page=pg)

    # 2. First prominent header line on Page 1 that looks like a supplier name
    if pages:
        p1_num, p1_text = pages[0]
        skip_re = re.compile(
            r"^(?:tax\s+invoice|invoice|receipt|statement|remittance|bill\s+to|ship\s+to|to:|date|page\s+\d|---)",
            re.IGNORECASE,
        )
        for line in p1_text.splitlines():
            clean = line.strip()
            # Strip right-hand header column if two-column layout merged on same Y-line
            clean = re.split(
                r"\s{2,}(?:TAX\s+INVOICE|INVOICE|RECEIPT|STATEMENT|DATE|PAGE\s+\d)\b",
                clean,
                maxsplit=1,
                flags=re.IGNORECASE,
            )[0].strip()
            if len(clean) < 3 or len(clean) > 85:
                continue
            if skip_re.match(clean):
                continue
            # Avoid pure addresses/postcodes/numbers/emails/urls
            if re.match(r"^[\d\s\-/+().£$€]+$", clean):
                continue
            if "@" in clean or clean.lower().startswith("http"):
                continue
            # Prefer lines with corporate suffixes or capitalized words
            if re.search(r"\b(?:Ltd|Limited|PLC|LLP|Inc|Corp|Services|Supplies|Solutions|Group|Council|Contractors|Engineering)\b", clean, re.I):
                return ExtractedFieldEvidence(value=clean, evidence=clean, page=p1_num)
        # Fallback: first non-skipped header line within top 5 lines
        checked = 0
        for line in p1_text.splitlines():
            clean = line.strip()
            if not clean or clean.startswith("---"):
                continue
            checked += 1
            if checked > 5:
                break
            if skip_re.match(clean) or "@" in clean or re.match(r"^[\d\s\-/+().£$€]+$", clean):
                continue
            if re.search(r"[A-Za-z]{3,}", clean):
                return ExtractedFieldEvidence(value=clean, evidence=clean, page=p1_num, ambiguous=True)

    return ExtractedFieldEvidence()


def _extract_vendor_address(pages: list[tuple[int, str]], vendor_name: str | None) -> ExtractedFieldEvidence:
    val, ev, pg = _find_first_match(
        pages,
        [r"(?:Supplier\s+Address|Vendor\s+Address|Address)\s*[:\-]\s*([^\n\r]{8,140})"],
    )
    if val:
        return ExtractedFieldEvidence(value=val, evidence=ev, page=pg)

    # Look at the 1-3 lines immediately following vendor_name on page 1
    if vendor_name and pages:
        p1_num, p1_text = pages[0]
        lines = [ln.strip() for ln in p1_text.splitlines() if ln.strip()]
        for idx, ln in enumerate(lines):
            if vendor_name in ln:
                addr_parts: list[str] = []
                for nxt in lines[idx + 1 : idx + 4]:
                    # Strip right-hand header column on address lines (e.g. "Invoice Date: ...")
                    nxt = re.split(
                        r"\s{2,}(?:Invoice|Due\s+Date|PO\s+Number|Date|VAT|Email|Tel)\b",
                        nxt,
                        maxsplit=1,
                        flags=re.IGNORECASE,
                    )[0].strip()
                    if not nxt or re.search(r"^(?:email|tel|phone|vat|tax\s*id|invoice\s*(?:no|number|#)|bill\s*to|date)", nxt, re.I):
                        break
                    if re.search(r"\d|[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}|Street|Road|Ave|Lane|Park|House|Way|London|Manchester|Birmingham|Leeds", nxt, re.I):
                        addr_parts.append(nxt)
                if addr_parts:
                    joined = ", ".join(addr_parts)
                    return ExtractedFieldEvidence(value=joined, evidence=joined, page=p1_num)
                break
    return ExtractedFieldEvidence()


def _extract_line_items(pages: list[tuple[int, str]]) -> list[ExtractedLineItem]:
    items: list[ExtractedLineItem] = []
    # Match rows like:
    # "Office Paper A4 Boxes    10    24.50    20%    49.00    245.00"
    # or "Server Maintenance       2     450.00   900.00"
    # or "1. Consulting Services   5 hrs  £100.00  £500.00"
    row_5num = re.compile(
        r"^(?:\d+[\.\)]\s*)?([A-Za-z][A-Za-z0-9\s,&/\-\(\)\.\']+?)\s{2,}(\d+(?:\.\d+)?)\s+[£$€]?(\d[\d,]*\.\d{2})\s+(\d+(?:\.\d+)?)%?\s+[£$€]?(\d[\d,]*\.\d{2})\s+[£$€]?(\d[\d,]*\.\d{2})\s*$"
    )
    row_3num = re.compile(
        r"^(?:\d+[\.\)]\s*)?([A-Za-z][A-Za-z0-9\s,&/\-\(\)\.\']+?)\s+(\d+(?:\.\d+)?)\s+(?:[A-Za-z]+\s+)?[£$€]?(\d[\d,]*\.\d{2})\s+(?:\d+(?:\.\d+)?%\s+)?[£$€]?(\d[\d,]*\.\d{2})\s*$"
    )
    row_2num = re.compile(
        r"^(?:\d+[\.\)]\s*)?([A-Za-z][A-Za-z0-9\s,&/\-\(\)\.\']{4,60}?)\s+[£$€](\d[\d,]*\.\d{2})\s+[£$€](\d[\d,]*\.\d{2})\s*$"
    )
    skip_header = re.compile(
        r"(?:subtotal|sub-total|sub\s+total|vat|tax|total|amount\s+due|balance|discount|delivery|additional|page\s+\d|description\s+qty)",
        re.IGNORECASE,
    )

    for page_num, page_text in pages:
        for raw_line in page_text.splitlines():
            line = raw_line.strip()
            if not line or skip_header.search(line):
                continue

            m5 = row_5num.match(line)
            if m5:
                items.append(
                    ExtractedLineItem(
                        description=m5.group(1).strip(),
                        quantity=_parse_amount(m5.group(2)),
                        unit_price=_parse_amount(m5.group(3)),
                        tax_rate=_parse_amount(m5.group(4)),
                        tax_amount=_parse_amount(m5.group(5)),
                        line_total=_parse_amount(m5.group(6)),
                        evidence=line,
                        page=page_num,
                    )
                )
                continue

            m3 = row_3num.match(line)
            if m3:
                desc = m3.group(1).strip()
                qty = _parse_amount(m3.group(2))
                unit_p = _parse_amount(m3.group(3))
                tot = _parse_amount(m3.group(4))
                # Guard against matching phone/address lines
                if qty is not None and unit_p is not None and tot is not None and len(desc) >= 3:
                    items.append(
                        ExtractedLineItem(
                            description=desc,
                            quantity=qty,
                            unit_price=unit_p,
                            line_total=tot,
                            evidence=line,
                            page=page_num,
                        )
                    )
                    continue

            m2 = row_2num.match(line)
            if m2:
                desc = m2.group(1).strip()
                unit_p = _parse_amount(m2.group(2))
                tot = _parse_amount(m2.group(3))
                if unit_p is not None and tot is not None:
                    items.append(
                        ExtractedLineItem(
                            description=desc,
                            quantity=1.0,
                            unit_price=unit_p,
                            line_total=tot,
                            evidence=line,
                            page=page_num,
                        )
                    )

    return items


def extract_invoice_deterministic(doc_result: DocumentProcessingResult) -> StructuredInvoicePayload:
    """Extract structured invoice data deterministically from processed document text."""
    pages = [(p.page_number, p.text) for p in doc_result.pages if p.text.strip()]
    full_text = doc_result.combined_text
    ambiguities: list[str] = []

    vendor_name = _extract_vendor_name(pages)
    vendor_address = _extract_vendor_address(pages, str(vendor_name.value) if vendor_name.value else None)

    v_email, v_email_ev, v_email_pg = _find_first_match(
        pages, [r"([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})"]
    )
    v_phone, v_phone_ev, v_phone_pg = _find_first_match(
        pages,
        [
            r"(?:Tel|Telephone|Phone|Mob|Mobile)\s*[:\-]?\s*([+\d][\d\s\-()]{7,20}\d)",
        ],
    )
    v_tax_id, v_tax_ev, v_tax_pg = _find_first_match(
        pages,
        [
            r"(?:VAT\s*(?:No|Number|Reg|Registration)?|Tax\s*ID|GST\s*No|EIN|TIN)\s*[:\-#]?\s*([A-Z]{0,3}\s*[\dA-Z\-]{6,18})",
        ],
    )

    # Invoice Number (allow single spaces inside invoice reference, but stop at double-space column gaps)
    inv_no, inv_ev, inv_pg = _find_first_match(
        pages,
        [
            r"(?:Invoice\s*(?:Number|No\.?|#)|Inv\s*(?:No\.?|#)|Document\s*No\.?)\s*[:\-]?\s*([A-Z0-9](?:[A-Z0-9\-/]| [A-Z0-9]){2,32})",
        ],
    )

    # Dates
    raw_inv_date, inv_dt_ev, inv_dt_pg = _find_first_match(
        pages,
        [
            r"(?:Invoice\s*Date|Date\s*of\s*Issue|Issue\s*Date|Dated?)\s*[:\-]?\s*(\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}|[A-Za-z]{3,9}\s+\d{1,2},\s*\d{4})",
        ],
    )
    norm_inv_date = normalize_date_str(raw_inv_date)
    inv_date_ambiguous = False
    if raw_inv_date and not norm_inv_date:
        inv_date_ambiguous = True
        ambiguities.append(f"Unrecognized invoice date format: '{raw_inv_date}'")
        norm_inv_date = raw_inv_date

    raw_due_date, due_ev, due_pg = _find_first_match(
        pages,
        [
            r"(?:Due\s*Date|Payment\s*Due(?:\s*Date)?|Pay\s*By)\s*[:\-]?\s*(\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}|[A-Za-z]{3,9}\s+\d{1,2},\s*\d{4})",
        ],
    )
    norm_due_date = normalize_date_str(raw_due_date)
    due_date_ambiguous = False
    if raw_due_date and not norm_due_date:
        due_date_ambiguous = True
        ambiguities.append(f"Unrecognized due date format: '{raw_due_date}'")
        norm_due_date = raw_due_date

    po_no, po_ev, po_pg = _find_first_match(
        pages,
        [r"(?:Purchase\s*Order(?:\s*No\.?|\s*Number)?|PO\s*(?:Number|No\.?|#))\s*[:\-]?\s*([A-Z0-9][A-Z0-9\-/]{2,32})"],
    )

    currency_code, currency_ev = _detect_currency(full_text)

    # Financials (allow optional OCR currency misread like £ -> E/f right before digits)
    sub_raw, sub_ev, sub_pg = _find_first_match(
        pages,
        [r"(?:Sub[\-\s]?Total|Net\s*(?:Amount|Total))\s*[:\-]?\s*(?:[£$€]|[Ef](?=\d))?\s*(\d[\d,]*\.\d{2})"],
    )
    tax_raw, tax_ev, tax_pg = _find_first_match(
        pages,
        [r"(?:VAT(?:\s*\(\d+%?\))?|Tax(?:\s*Amount)?|Sales\s*Tax)\s*[:\-]?\s*(?:[£$€]|[Ef](?=\d))?\s*(\d[\d,]*\.\d{2})"],
    )
    disc_raw, disc_ev, disc_pg = _find_first_match(
        pages,
        [r"(?:Discount|Less\s*Discount)\s*[:\-]?\s*[\-]?(?:[£$€]|[Ef](?=\d))?\s*(\d[\d,]*\.\d{2})"],
    )
    chg_raw, chg_ev, chg_pg = _find_first_match(
        pages,
        [r"(?:Additional\s*Charges?|Shipping|Delivery(?:\s*Fee)?|Handling)\s*[:\-]?\s*(?:[£$€]|[Ef](?=\d))?\s*(\d[\d,]*\.\d{2})"],
    )
    gtot_raw, gtot_ev, gtot_pg = _find_first_match(
        pages,
        [
            r"(?:Grand\s*Total|Total\s*(?:Payable|Amount|Due|Incl\.?\s*VAT)|Invoice\s*Total|^Total)\s*[:\-]?\s*(?:[£$€]|[Ef](?=\d))?\s*(\d[\d,]*\.\d{2})",
        ],
    )
    due_amt_raw, due_amt_ev, due_amt_pg = _find_first_match(
        pages,
        [r"(?:Amount\s*Due|Balance\s*Due|Total\s*Due)\s*[:\-]?\s*(?:[£$€]|[Ef](?=\d))?\s*(\d[\d,]*\.\d{2})"],
    )

    pay_terms, pt_ev, pt_pg = _find_first_match(
        pages,
        [r"(?:Payment\s*Terms|Terms)\s*[:\-]\s*([^\n\r]{3,80})"],
    )
    bank_raw, bank_ev, bank_pg = _find_first_match(
        pages,
        [r"((?:Sort\s*Code|IBAN|Account\s*(?:No|Number|#)|BIC|SWIFT)\s*[:\-]?[^\n\r]{4,90})"],
    )

    line_items = _extract_line_items(pages)

    return StructuredInvoicePayload(
        vendor_name=vendor_name,
        vendor_address=vendor_address,
        vendor_email=ExtractedFieldEvidence(value=v_email, evidence=v_email_ev, page=v_email_pg),
        vendor_phone=ExtractedFieldEvidence(value=v_phone, evidence=v_phone_ev, page=v_phone_pg),
        vendor_tax_id=ExtractedFieldEvidence(value=v_tax_id, evidence=v_tax_ev, page=v_tax_pg),
        invoice_number=ExtractedFieldEvidence(value=inv_no, evidence=inv_ev, page=inv_pg),
        invoice_date=ExtractedFieldEvidence(
            value=norm_inv_date, evidence=inv_dt_ev, page=inv_dt_pg, ambiguous=inv_date_ambiguous
        ),
        due_date=ExtractedFieldEvidence(
            value=norm_due_date, evidence=due_ev, page=due_pg, ambiguous=due_date_ambiguous
        ),
        po_number=ExtractedFieldEvidence(value=po_no, evidence=po_ev, page=po_pg),
        currency=ExtractedFieldEvidence(value=currency_code, evidence=currency_ev, page=1 if currency_code else None),
        subtotal=ExtractedFieldEvidence(value=_parse_amount(sub_raw), evidence=sub_ev, page=sub_pg),
        tax_amount=ExtractedFieldEvidence(value=_parse_amount(tax_raw), evidence=tax_ev, page=tax_pg),
        discount=ExtractedFieldEvidence(value=_parse_amount(disc_raw), evidence=disc_ev, page=disc_pg),
        additional_charges=ExtractedFieldEvidence(value=_parse_amount(chg_raw), evidence=chg_ev, page=chg_pg),
        grand_total=ExtractedFieldEvidence(value=_parse_amount(gtot_raw), evidence=gtot_ev, page=gtot_pg),
        amount_due=ExtractedFieldEvidence(value=_parse_amount(due_amt_raw), evidence=due_amt_ev, page=due_amt_pg),
        payment_terms=ExtractedFieldEvidence(value=pay_terms, evidence=pt_ev, page=pt_pg),
        bank_account_details=ExtractedFieldEvidence(value=bank_raw, evidence=bank_ev, page=bank_pg),
        line_items=line_items,
        ambiguities=ambiguities,
    )
