"""Extracted Invoices page: inspect structured fields, evidence snippets, and reliability scores."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from src.ui_helpers import format_currency, get_db, render_evidence_box, status_badge_markdown

st.header("Extracted Invoices", anchor=False)
st.caption(
    "Inspect field-level extracted values, verbatim document evidence, page references, "
    "and estimated extraction reliability scores."
)

db = get_db()
invoices = db.list_invoices()

if not invoices:
    st.info("No extracted invoices found in the database. Upload an invoice first.", icon=":material/info:")
else:
    options = {
        inv.id: f"{inv.id} — {inv.vendor_name or 'Unknown Vendor'} ({inv.invoice_number or inv.original_filename})"
        for inv in invoices
    }
    ids = list(options.keys())
    default_idx = 0
    if st.session_state.get("selected_invoice_id") in ids:
        default_idx = ids.index(st.session_state.selected_invoice_id)

    selected_id = st.selectbox(
        "Select Invoice Record",
        ids,
        index=default_idx,
        format_func=lambda x: options[x],
        key="extracted_select_invoice",
    )
    st.session_state.selected_invoice_id = selected_id
    inv = db.get_invoice_detail(selected_id)

    if inv is not None:
        # Summary metadata card
        with st.container(border=True):
            m1, m2, m3, m4, m5 = st.columns(5)
            m1.metric("Extraction Mode", "Gemini AI" if inv.processing_mode == "ai_gemini" else "Local Deterministic")
            m2.metric("Document Readability", inv.extraction_status)
            m3.metric("OCR / Text Quality", f"{inv.ocr_quality_score:.1f}%")
            m4.metric("Overall Reliability", f"{inv.overall_confidence:.1f}%")
            m5.metric("Grand Total", format_currency(inv.grand_total, inv.currency))

            st.caption(
                "Note: Confidence scores indicate estimated extraction reliability based on OCR quality, "
                "evidence matching, and format checks — not calibrated probabilities or payment authorization."
            )

        # Field-level extraction & evidence table
        with st.container(border=True):
            st.subheader("Field-Level Extraction, Confidence & Evidence", anchor=False)
            field_rows = []
            for f in inv.fields:
                eff_val = f.verified_value if f.verified_value is not None else f.extracted_value
                field_rows.append(
                    {
                        "Category": f.field_category.title(),
                        "Field": f.field_name,
                        "Extracted Value": f.extracted_value or "—",
                        "Current / Verified Value": eff_val or "—",
                        "Confidence (%)": f.confidence_score,
                        "Reliability Level": f.confidence_label,
                        "Evidence Snippet": f.evidence_text or "—",
                        "Page": f.page_number,
                        "State": f.verification_state,
                    }
                )
            st.dataframe(
                pd.DataFrame(field_rows),
                hide_index=True,
                width="stretch",
                alt="Extracted invoice fields with estimated reliability scores and verbatim evidence",
                column_config={
                    "Confidence (%)": st.column_config.ProgressColumn(
                        "Confidence (%)", min_value=0, max_value=100, format="%.1f%%"
                    ),
                    "Page": st.column_config.NumberColumn("Page", format="%d"),
                },
            )

        # Evidence spotlight for fields needing review
        low_or_med = [f for f in inv.fields if f.confidence_score < 90 and (f.extracted_value or f.evidence_text)]
        if low_or_med:
            with st.container(border=True):
                st.subheader("Fields Flagged for Review (Evidence Trace)", anchor=False)
                for f in low_or_med:
                    st.markdown(
                        f"**{f.field_name}** = `{f.extracted_value or 'Missing'}` "
                        f"({f.confidence_score:.1f}% — {status_badge_markdown(f.confidence_label)}, Page {f.page_number or '?'})"
                    )
                    render_evidence_box(f.evidence_text)

        # Line items
        with st.container(border=True):
            st.subheader(f"Extracted Line Items ({len(inv.line_items)})", anchor=False)
            if inv.line_items:
                li_rows = [
                    {
                        "#": li.line_index,
                        "Description": li.description or "—",
                        "Quantity": li.quantity,
                        "Unit Price": li.unit_price,
                        "Tax Rate (%)": li.tax_rate,
                        "Tax Amount": li.tax_amount,
                        "Line Total": li.line_total,
                        "Confidence (%)": li.confidence_score,
                        "Page": li.page_number,
                    }
                    for li in inv.line_items
                ]
                st.dataframe(
                    pd.DataFrame(li_rows),
                    hide_index=True,
                    width="stretch",
                    alt="Extracted invoice line items with quantities, unit prices, and line totals",
                )
            else:
                st.caption("No structured line items were extracted from this document.")

        # Raw text inspection
        exp_raw = st.expander("View Raw Extracted Document Text", expanded=False, on_change="rerun")
        if exp_raw.open:
            with exp_raw:
                st.code(inv.raw_text or "No text extracted.", language="text")

        if st.button("Open in Verification Centre", type="primary", icon=":material/rule:"):
            st.switch_page("app_pages/verification_centre.py")
