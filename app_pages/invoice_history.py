"""Invoice History page: search, filter, and inspect complete audit trails."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from src.ui_helpers import format_currency, get_db, status_badge_markdown

st.header("Invoice History", anchor=False)
st.caption("Filter processed invoices and inspect complete extraction, validation, and verification audit history.")

db = get_db()

with st.container(border=True):
    f1, f2, f3 = st.columns([2, 1, 1])
    with f1:
        vendor_q = st.text_input(
            "Search Vendor, Invoice Number, or Filename",
            placeholder="e.g., Apex, INV-2026...",
            key="hist_search",
        )
    with f2:
        status_filter = st.selectbox(
            "Verification Status",
            ["All", "VERIFIED", "NEEDS REVIEW", "FLAGGED", "PENDING"],
            key="hist_status",
        )
    with f3:
        dup_filter = st.selectbox(
            "Duplicate Risk",
            ["All", "High Risk", "Medium Risk", "Low Risk", "No Match Found"],
            key="hist_dup_risk",
        )

    f4, f5, f6, f7 = st.columns(4)
    with f4:
        date_from = st.text_input("Invoice Date From (YYYY-MM-DD)", placeholder="2026-01-01", key="hist_dfrom")
    with f5:
        date_to = st.text_input("Invoice Date To (YYYY-MM-DD)", placeholder="2026-12-31", key="hist_dto")
    with f6:
        min_amt_raw = st.text_input("Min Amount", placeholder="0.00", key="hist_min")
    with f7:
        max_amt_raw = st.text_input("Max Amount", placeholder="100000.00", key="hist_max")

    def _to_float_or_none(raw: str) -> float | None:
        s = raw.strip()
        if not s:
            return None
        try:
            return float(s)
        except ValueError:
            return None

    invoices = db.list_invoices(
        vendor_query=vendor_q,
        status=status_filter,
        duplicate_risk=dup_filter,
        date_from=date_from.strip() or None,
        date_to=date_to.strip() or None,
        min_amount=_to_float_or_none(min_amt_raw),
        max_amount=_to_float_or_none(max_amt_raw),
    )

if not invoices:
    st.info("No invoice records match the current filters.", icon=":material/search_off:")
else:
    df_hist = pd.DataFrame(
        [
            {
                "Invoice ID": inv.id,
                "Invoice Number": inv.invoice_number or "—",
                "Vendor Name": inv.vendor_name or "—",
                "Invoice Date": inv.invoice_date or "—",
                "Total Amount": inv.grand_total,
                "Currency": inv.currency or "—",
                "Processing Date": inv.created_at.strftime("%Y-%m-%d %H:%M") if inv.created_at else "—",
                "Verification Status": inv.verification_status,
                "Duplicate Risk": inv.duplicate_risk,
                "Confidence (%)": inv.overall_confidence,
            }
            for inv in invoices
        ]
    )
    st.dataframe(
        df_hist,
        hide_index=True,
        width="stretch",
        alt="Filtered invoice processing history",
        column_config={
            "Total Amount": st.column_config.NumberColumn("Total Amount", format="%.2f"),
            "Confidence (%)": st.column_config.ProgressColumn("Confidence (%)", min_value=0, max_value=100, format="%.1f%%"),
        },
    )

    st.subheader("Inspect Invoice Audit Trail", anchor=False)
    options = {
        inv.id: f"{inv.id} — {inv.vendor_name or 'Unknown'} ({inv.invoice_number or inv.original_filename})"
        for inv in invoices
    }
    chosen_id = st.selectbox(
        "Open Invoice Record",
        list(options.keys()),
        format_func=lambda x: options[x],
        key="hist_open_id",
    )
    detail = db.get_invoice_detail(chosen_id)
    if detail is not None:
        with st.container(border=True):
            c1, c2, c3, c4 = st.columns(4)
            c1.markdown(f"**Vendor:** {detail.vendor_name or '—'}")
            c2.markdown(f"**Invoice #:** {detail.invoice_number or '—'}")
            c3.markdown(f"**Total:** {format_currency(detail.grand_total, detail.currency)}")
            c4.markdown(f"**Status:** {status_badge_markdown(detail.verification_status)}")

            if st.button("Open in Verification Centre", type="primary", icon=":material/rule:"):
                st.session_state.selected_invoice_id = detail.id
                st.switch_page("app_pages/verification_centre.py")

            st.markdown("**Verification & Modification Audit Trail**")
            if detail.history:
                hist_rows = [
                    {
                        "Timestamp (UTC)": h.created_at.strftime("%Y-%m-%d %H:%M:%S") if h.created_at else "—",
                        "Action": h.action,
                        "Actor": h.actor,
                        "Field": h.field_name or "—",
                        "Old Value": h.old_value or "—",
                        "New Value": h.new_value or "—",
                        "Decision": h.decision_status or "—",
                        "Comment": h.comment or "—",
                    }
                    for h in detail.history
                ]
                st.dataframe(
                    pd.DataFrame(hist_rows),
                    hide_index=True,
                    width="stretch",
                    alt="Complete verification and edit audit trail for the selected invoice",
                )
            else:
                st.caption("No audit trail entries recorded yet.")
