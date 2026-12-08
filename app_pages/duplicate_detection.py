"""Duplicate Detection page: multi-signal duplicate alerts and human resolution."""

from __future__ import annotations

import json

import pandas as pd
import streamlit as st

from src.ui_helpers import format_currency, get_db, status_badge_markdown

st.header("Duplicate Detection", anchor=False)
st.caption("Investigate potential duplicate invoices flagged across 5 independent matching signals.")

st.warning(
    "Important Limitation: Duplicate checks compare against InvoiceGuard AI's internal database only. "
    "No match here does NOT prove that an invoice has never been paid through another council payment system.",
    title="Scope of Duplicate Screening",
    icon=":material/info:",
)

db = get_db()
matches = db.list_all_duplicate_matches()

if not matches:
    st.success(
        "No potential duplicate matches have been flagged across the current invoice database.",
        icon=":material/check_circle:",
    )
else:
    filter_col1, filter_col2 = st.columns(2)
    with filter_col1:
        res_filter = st.segmented_control(
            "Resolution Status",
            ["All", "Unresolved", "Confirmed Duplicate", "Marked Distinct (Legitimate)"],
            default="All",
            required=True,
            key="dup_res_filter",
        )
    with filter_col2:
        risk_filter = st.segmented_control(
            "Risk Level",
            ["All", "High Risk", "Medium Risk", "Low Risk"],
            default="All",
            required=True,
            key="dup_risk_filter",
        )

    filtered = [
        m
        for m in matches
        if (res_filter == "All" or m.resolution_status == res_filter)
        and (risk_filter == "All" or m.risk_level == risk_filter)
    ]

    rows = []
    for m in filtered:
        curr = m.invoice
        prev = m.matched_invoice
        try:
            reasons = json.loads(m.matching_reasons)
        except Exception:
            reasons = [m.matching_reasons]
        rows.append(
            {
                "Match ID": m.id,
                "Current Invoice": f"{curr.invoice_number or 'Missing'} ({curr.id})",
                "Previous Invoice": f"{prev.invoice_number or 'Missing'} ({prev.id})",
                "Vendor": curr.vendor_name or prev.vendor_name or "Unknown",
                "Amount": format_currency(curr.grand_total, curr.currency),
                "Invoice Date": curr.invoice_date or "—",
                "Risk Level": m.risk_level,
                "Match Score": m.match_score,
                "Matching Reasons": " | ".join(reasons),
                "Resolution": m.resolution_status,
            }
        )

    st.dataframe(
        pd.DataFrame(rows) if rows else pd.DataFrame(columns=["Match ID", "Current Invoice", "Previous Invoice", "Risk Level"]),
        hide_index=True,
        width="stretch",
        alt="Potential duplicate invoice matches and resolution statuses",
    )

    st.subheader("Investigate & Resolve Potential Duplicate", anchor=False)
    for m in filtered:
        curr = m.invoice
        prev = m.matched_invoice
        try:
            reasons = json.loads(m.matching_reasons)
        except Exception:
            reasons = [m.matching_reasons]

        with st.container(border=True):
            h1, h2 = st.columns([3, 1])
            h1.markdown(
                f"**Match #{m.id}**: `{curr.id}` (**{curr.invoice_number or 'No Inv #'}**) "
                f"vs prior `{prev.id}` (**{prev.invoice_number or 'No Inv #'}**)"
            )
            h2.markdown(f"{status_badge_markdown(m.risk_level)} • {status_badge_markdown(m.resolution_status)}")

            c_left, c_right = st.columns(2)
            with c_left:
                st.markdown("**Current Uploaded Invoice**")
                st.write(
                    f"Vendor: {curr.vendor_name or '—'}  \n"
                    f"Date: {curr.invoice_date or '—'}  \n"
                    f"Total: {format_currency(curr.grand_total, curr.currency)}  \n"
                    f"File: `{curr.original_filename}`"
                )
            with c_right:
                st.markdown("**Previously Recorded Invoice**")
                st.write(
                    f"Vendor: {prev.vendor_name or '—'}  \n"
                    f"Date: {prev.invoice_date or '—'}  \n"
                    f"Total: {format_currency(prev.grand_total, prev.currency)}  \n"
                    f"Status: {prev.verification_status} (`{prev.original_filename}`)"
                )

            st.markdown("**Matching Signals:**")
            for r in reasons:
                st.markdown(f"- {r}")

            with st.form(key=f"resolve_dup_form_{m.id}"):
                note = st.text_input(
                    "Clerk Investigation Note",
                    value=m.resolution_note or "",
                    placeholder="e.g., Confirmed distinct monthly retainer for April vs March.",
                    key=f"dup_note_{m.id}",
                )
                b1, b2, b3 = st.columns(3)
                mark_distinct = b1.form_submit_button(
                    "Mark Distinct (Legitimate)",
                    icon=":material/check:",
                    width="stretch",
                )
                confirm_dup = b2.form_submit_button(
                    "Confirm Duplicate",
                    type="primary",
                    icon=":material/block:",
                    width="stretch",
                )
                open_verif = b3.form_submit_button(
                    "Open in Verification Centre",
                    icon=":material/rule:",
                    width="stretch",
                )

                actor = st.session_state.get("clerk_name", "Accounts Clerk")
                if mark_distinct:
                    db.resolve_duplicate_match(
                        m.id,
                        "Marked Distinct (Legitimate)",
                        actor,
                        note or "Clerk confirmed two distinct legitimate invoices.",
                    )
                    st.success(f"Match #{m.id} marked as Distinct (Legitimate).")
                    st.rerun()
                if confirm_dup:
                    db.resolve_duplicate_match(
                        m.id,
                        "Confirmed Duplicate",
                        actor,
                        note or "Clerk confirmed duplicate invoice.",
                    )
                    db.set_verification_decision(
                        curr.id,
                        "FLAGGED",
                        actor,
                        note or f"Flagged due to confirmed duplicate with {prev.id}.",
                    )
                    st.warning(f"Match #{m.id} confirmed as Duplicate and invoice {curr.id} FLAGGED.")
                    st.rerun()
                if open_verif:
                    st.session_state.selected_invoice_id = curr.id
                    st.switch_page("app_pages/verification_centre.py")
