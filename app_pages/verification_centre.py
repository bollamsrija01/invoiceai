"""Verification Centre page: side-by-side human verification, field editing, and audit decisions."""

from __future__ import annotations

import json

import pandas as pd
import streamlit as st

from src.ui_helpers import (
    format_currency,
    get_db,
    render_document_preview_pages,
    render_evidence_box,
    render_payment_disclaimer,
    status_badge_markdown,
)
from src.verification.workflow import (
    can_clerk_mark_verified,
    revalidate_invoice_in_db,
)

st.header("Verification Centre", anchor=False)
st.caption("Review original invoice documents alongside extracted fields, edit inaccuracies, and record verification outcomes.")
render_payment_disclaimer()

db = get_db()
settings = db.get_runtime_settings()
invoices = db.list_invoices()

if not invoices:
    st.info("No invoices available for verification. Upload an invoice first.", icon=":material/info:")
else:
    # Prioritize NEEDS REVIEW and FLAGGED invoices in dropdown order
    priority_order = {"FLAGGED": 0, "NEEDS REVIEW": 1, "PENDING": 2, "VERIFIED": 3}
    sorted_invs = sorted(invoices, key=lambda i: (priority_order.get(i.verification_status, 9), -(i.created_at.timestamp() if i.created_at else 0)))

    options = {
        inv.id: f"[{inv.verification_status}] {inv.id} — {inv.vendor_name or 'Unknown Vendor'} ({inv.invoice_number or inv.original_filename})"
        for inv in sorted_invs
    }
    ids = list(options.keys())
    default_idx = 0
    if st.session_state.get("selected_invoice_id") in ids:
        default_idx = ids.index(st.session_state.get("selected_invoice_id"))

    selected_id = st.selectbox(
        "Select Invoice to Verify",
        ids,
        index=default_idx,
        format_func=lambda x: options[x],
        key="verif_select_invoice",
    )
    st.session_state.selected_invoice_id = selected_id
    inv = db.get_invoice_detail(selected_id)

    if inv is not None:
        # Header summary bar
        with st.container(border=True):
            s1, s2, s3, s4, s5 = st.columns(5)
            s1.markdown(f"**Status:**  \n{status_badge_markdown(inv.verification_status)}")
            s2.markdown(f"**Duplicate Risk:**  \n{status_badge_markdown(inv.duplicate_risk)}")
            s3.markdown(f"**Reliability Score:**  \n`{inv.overall_confidence:.1f}%`")
            s4.markdown(f"**Total Amount:**  \n`{format_currency(inv.grand_total, inv.currency)}`")
            s5.markdown(
                f"**Extraction:**  \n`{'Gemini AI' if inv.processing_mode == 'ai_gemini' else 'Local Deterministic'}` "
                f"(`{inv.extraction_status}`)"
            )

        # Split Left (Original Document Preview) and Right (Editable Extracted Information)
        left_col, right_col = st.columns([5, 6], gap="large")

        with left_col:
            with st.container(border=True):
                st.subheader("Original Invoice Preview", anchor=False)
                st.caption(f"File: `{inv.original_filename}` ({inv.file_type}, {inv.page_count} page(s))")
                page_pngs = render_document_preview_pages(inv.stored_file_path, inv.file_type)
                if not page_pngs:
                    st.warning(
                        "Original document preview is unavailable (file may have been purged under the document retention policy).",
                        icon=":material/visibility_off:",
                    )
                else:
                    page_idx = 0
                    if len(page_pngs) > 1:
                        page_idx = (
                            st.number_input(
                                "Preview Page",
                                min_value=1,
                                max_value=len(page_pngs),
                                value=1,
                                step=1,
                                key=f"preview_page_{inv.id}",
                            )
                            - 1
                        )
                    st.image(
                        page_pngs[page_idx],
                        caption=f"{inv.original_filename} — Page {page_idx + 1} of {len(page_pngs)}",
                        alt=f"Rendered page {page_idx + 1} of original invoice {inv.original_filename}",
                        width="stretch",
                    )

        with right_col:
            with st.container(border=True):
                st.subheader("Extracted Invoice Information (Editable)", anchor=False)
                st.caption("Edit any inaccurate values and confirm verified fields. Changes automatically re-run validations.")

                with st.form(key=f"edit_fields_form_{inv.id}"):
                    updated_inputs: dict[str, tuple[str, bool]] = {}
                    categories = [
                        ("vendor", "A. Vendor Information"),
                        ("invoice", "B. Invoice Information"),
                        ("financial", "C. Financial Information"),
                        ("payment", "D. Payment Information"),
                    ]

                    fields_by_cat: dict[str, list] = {c[0]: [] for c in categories}
                    for f in inv.fields:
                        fields_by_cat.setdefault(f.field_category, []).append(f)

                    for cat_key, cat_title in categories:
                        cat_fields = fields_by_cat.get(cat_key, [])
                        if not cat_fields:
                            continue
                        st.markdown(f"**{cat_title}**")
                        for f in cat_fields:
                            eff_val = f.verified_value if f.verified_value is not None else (f.extracted_value or "")
                            fc1, fc2 = st.columns([3, 1], vertical_alignment="bottom")
                            with fc1:
                                new_val = st.text_input(
                                    f"{f.field_name} ({f.confidence_score:.0f}% • {f.confidence_label})",
                                    value=eff_val,
                                    key=f"fld_{inv.id}_{f.field_name}",
                                    help=f"Evidence (Page {f.page_number or '?'}): {f.evidence_text or 'None'}",
                                )
                            with fc2:
                                is_ver = st.checkbox(
                                    "Verified",
                                    value=bool(f.is_verified),
                                    key=f"chk_{inv.id}_{f.field_name}",
                                )
                            updated_inputs[f.field_name] = (new_val, is_ver)
                            if f.evidence_text:
                                st.caption(f"Evidence (p.{f.page_number or '?'}): `{f.evidence_text[:120]}`")

                    save_submitted = st.form_submit_button(
                        "Save Field Edits & Re-validate",
                        type="primary",
                        icon=":material/save:",
                        width="stretch",
                    )

                    if save_submitted:
                        actor = st.session_state.get("clerk_name", "Accounts Clerk")
                        try:
                            for fname, (val, is_ver) in updated_inputs.items():
                                db.update_invoice_field(
                                    invoice_id=inv.id,
                                    field_name=fname,
                                    new_value=val,
                                    is_verified=is_ver,
                                    actor=actor,
                                )
                            revalidate_invoice_in_db(db, inv.id, settings)
                            st.success("Field edits saved, audit trail updated, and validation & duplicate checks re-evaluated.")
                            st.rerun()
                        except ValueError as exc:
                            st.error(f"Could not save edits: {exc}", icon=":material/error:")

        # Reload after potential update
        inv = db.get_invoice_detail(selected_id)
        assert inv is not None

        # Validation warnings & Duplicate alerts side by side
        v_col, d_col = st.columns(2)
        with v_col:
            with st.container(border=True):
                st.subheader("Validation Rules", anchor=False)
                val_rows = [
                    {
                        "Rule": v.rule_name,
                        "Result": v.result_label,
                        "Severity": v.severity,
                        "Explanation": v.explanation,
                        "Recommended Action": v.recommended_action,
                    }
                    for v in inv.validation_results
                ]
                st.dataframe(
                    pd.DataFrame(val_rows),
                    hide_index=True,
                    width="stretch",
                    alt="Independent validation check results for the selected invoice",
                )

        with d_col:
            with st.container(border=True):
                st.subheader("Duplicate Detection Warnings", anchor=False)
                if not inv.duplicate_matches:
                    st.success(
                        "No duplicate match found in InvoiceGuard AI database. "
                        "(Remember: external council payment systems must still be checked.)",
                        icon=":material/check_circle:",
                    )
                else:
                    for m in inv.duplicate_matches:
                        try:
                            reasons = json.loads(m.matching_reasons)
                        except Exception:
                            reasons = [m.matching_reasons]
                        prev = m.matched_invoice
                        st.markdown(
                            f"- **{m.risk_level}** vs `{prev.id}` (`{prev.invoice_number or 'No Inv #'}`) — "
                            f"Status: {status_badge_markdown(m.resolution_status)}"
                        )
                        for r in reasons:
                            st.caption(f"  • {r}")
                    if st.button("Investigate Duplicates", icon=":material/content_copy:"):
                        st.switch_page("app_pages/duplicate_detection.py")

        # Line items (editable & re-validated)
        with st.container(border=True):
            st.subheader(f"Line Items ({len(inv.line_items)})", anchor=False)
            st.caption("Edit, add, or remove line items if OCR missed a row, then save to re-validate totals.")
            li_df = pd.DataFrame(
                [
                    {
                        "Description": li.description or "",
                        "Quantity": li.quantity,
                        "Unit Price": li.unit_price,
                        "Tax Rate": li.tax_rate,
                        "Tax Amount": li.tax_amount,
                        "Line Total": li.line_total,
                        "Verified": bool(li.is_verified),
                    }
                    for li in inv.line_items
                ]
                if inv.line_items
                else {
                    "Description": pd.Series(dtype="string"),
                    "Quantity": pd.Series(dtype="float"),
                    "Unit Price": pd.Series(dtype="float"),
                    "Tax Rate": pd.Series(dtype="float"),
                    "Tax Amount": pd.Series(dtype="float"),
                    "Line Total": pd.Series(dtype="float"),
                    "Verified": pd.Series(dtype="bool"),
                }
            )
            edited_li_df = st.data_editor(
                li_df,
                num_rows="dynamic",
                hide_index=True,
                width="stretch",
                key=f"li_editor_{inv.id}",
                alt="Editable invoice line items for clerk verification",
            )
            if st.button("Save Line Items & Re-validate", key=f"save_li_{inv.id}", icon=":material/save:"):
                actor = st.session_state.get("clerk_name", "Accounts Clerk")
                clean_rows = []
                for _, row in edited_li_df.iterrows():
                    clean_rows.append(
                        {
                            "description": None if pd.isna(row.get("Description")) else str(row.get("Description")),
                            "quantity": None if pd.isna(row.get("Quantity")) else float(row.get("Quantity")),
                            "unit_price": None if pd.isna(row.get("Unit Price")) else float(row.get("Unit Price")),
                            "tax_rate": None if pd.isna(row.get("Tax Rate")) else float(row.get("Tax Rate")),
                            "tax_amount": None if pd.isna(row.get("Tax Amount")) else float(row.get("Tax Amount")),
                            "line_total": None if pd.isna(row.get("Line Total")) else float(row.get("Line Total")),
                            "is_verified": False if pd.isna(row.get("Verified")) else bool(row.get("Verified")),
                        }
                    )
                db.save_invoice_line_items(inv.id, clean_rows, actor=actor)
                revalidate_invoice_in_db(db, inv.id, settings)
                st.success("Line items updated and financial validations re-evaluated.")
                st.rerun()

        # Final Clerk Verification Decision
        with st.container(border=True):
            st.subheader("Clerk Verification Decision", anchor=False)
            eligible_verified, blockers = can_clerk_mark_verified(
                validations=inv.validation_results,
                duplicate_matches=inv.duplicate_matches,
                vendor_name=inv.vendor_name,
                invoice_number=inv.invoice_number,
                invoice_date=inv.invoice_date,
                grand_total=inv.grand_total,
            )
            if blockers:
                st.warning(
                    "This invoice cannot be marked VERIFIED until the following blockers are resolved:\n"
                    + "\n".join(f"- {b}" for b in blockers),
                    title="Verification Guardrails Active",
                    icon=":material/gpp_maybe:",
                )

            with st.form(key=f"decision_form_{inv.id}"):
                notes = st.text_area(
                    "Verification Notes / Audit Rationale",
                    value=inv.verification_notes or "",
                    placeholder="Record why this invoice was verified, sent for review, or flagged.",
                )
                b1, b2, b3 = st.columns(3)
                btn_verify = b1.form_submit_button(
                    "Mark VERIFIED",
                    type="primary",
                    icon=":material/verified:",
                    disabled=not eligible_verified,
                    width="stretch",
                )
                btn_review = b2.form_submit_button(
                    "Mark NEEDS REVIEW",
                    icon=":material/pending:",
                    width="stretch",
                )
                btn_flag = b3.form_submit_button(
                    "Mark FLAGGED",
                    icon=":material/flag:",
                    width="stretch",
                )

                actor = st.session_state.get("clerk_name", "Accounts Clerk")
                if btn_verify and eligible_verified:
                    db.set_verification_decision(inv.id, "VERIFIED", actor, notes)
                    st.success(f"Invoice {inv.id} marked VERIFIED by {actor}. (Does not authorize payment.)")
                    st.rerun()
                if btn_review:
                    db.set_verification_decision(inv.id, "NEEDS REVIEW", actor, notes)
                    st.info(f"Invoice {inv.id} marked NEEDS REVIEW by {actor}.")
                    st.rerun()
                if btn_flag:
                    db.set_verification_decision(inv.id, "FLAGGED", actor, notes)
                    st.error(f"Invoice {inv.id} marked FLAGGED by {actor}.")
                    st.rerun()
