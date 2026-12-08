"""Reports page: database-backed processing reports, logs, and CSV/JSON export."""

from __future__ import annotations

import pandas as pd
import plotly.express as px
import streamlit as st

from src.reporting.exporter import (
    build_invoices_dataframe,
    build_summary_report,
    export_report_csv,
    export_report_json,
)
from src.ui_helpers import get_db, render_payment_disclaimer

st.header("Reports & Export", anchor=False)
st.caption("Generate real-time audit summaries and export sanitized invoice records in CSV or JSON format.")
render_payment_disclaimer()

db = get_db()
summary = build_summary_report(db)

r1, r2, r3, r4, r5, r6 = st.columns(6)
r1.metric("Total Processed", summary["total_invoices_processed"], border=True)
r2.metric("Extracted OK", summary["successfully_extracted_invoices"], border=True)
r3.metric("Needs Review", summary["invoices_requiring_review"], border=True)
r4.metric("Flagged", summary["flagged_invoices"], border=True)
r5.metric("Potential Duplicates", summary["potential_duplicate_invoices"], border=True)
r6.metric("Financial Failures", summary["financial_validation_failures"], border=True)

with st.container(border=True):
    st.subheader("Export Reports", anchor=False)
    st.caption(
        "Exports reflect live database records. Sensitive bank account digits are masked and API keys are never included."
    )
    dl1, dl2 = st.columns(2)
    with dl1:
        csv_data = export_report_csv(db)
        st.download_button(
            "Download CSV Report",
            data=csv_data,
            file_name="invoiceguard_report.csv",
            mime="text/csv",
            type="primary",
            icon=":material/download:",
            width="stretch",
        )
    with dl2:
        json_data = export_report_json(db)
        st.download_button(
            "Download JSON Report",
            data=json_data,
            file_name="invoiceguard_report.json",
            mime="application/json",
            icon=":material/data_object:",
            width="stretch",
        )

df = build_invoices_dataframe(db)
if not df.empty:
    with st.container(border=True):
        st.subheader("Processing Outcome Breakdown", anchor=False)
        breakdown = pd.DataFrame(
            {
                "Metric": [
                    "Successfully Extracted",
                    "Verified",
                    "Requiring Review",
                    "Flagged",
                    "Potential Duplicates",
                    "Financial Validation Failures",
                ],
                "Count": [
                    summary["successfully_extracted_invoices"],
                    summary["verified_invoices"],
                    summary["invoices_requiring_review"],
                    summary["flagged_invoices"],
                    summary["potential_duplicate_invoices"],
                    summary["financial_validation_failures"],
                ],
            }
        )
        fig = px.bar(
            breakdown,
            x="Metric",
            y="Count",
            text="Count",
            color_discrete_sequence=["#1D4ED8"],
        )
        fig.update_layout(
            height=300,
            margin=dict(l=16, r=16, t=16, b=16),
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(0,0,0,0)",
            yaxis=dict(dtick=1, gridcolor="#E2E8F0"),
        )
        st.plotly_chart(
            fig,
            width="stretch",
            alt="Summary counts of extraction, verification, duplicate, and financial validation outcomes",
        )

    with st.container(border=True):
        st.subheader("Sanitized Export Preview", anchor=False)
        st.dataframe(
            df,
            hide_index=True,
            width="stretch",
            alt="Sanitized invoice records table matching CSV and JSON exports",
        )
else:
    st.info("No invoice records available to chart or preview yet.", icon=":material/info:")

with st.container(border=True):
    st.subheader("Operational Processing Logs (Redacted)", anchor=False)
    logs = db.get_processing_logs(limit=100)
    if logs:
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Timestamp (UTC)": lg.created_at.strftime("%Y-%m-%d %H:%M:%S") if lg.created_at else "—",
                        "Invoice ID": lg.invoice_id or "—",
                        "Stage": lg.stage,
                        "Status": lg.status,
                        "Duration (ms)": lg.duration_ms,
                        "Message": lg.message,
                    }
                    for lg in logs
                ]
            ),
            hide_index=True,
            width="stretch",
            alt="Recent redacted system processing logs across upload, OCR, extraction, and validation",
        )
    else:
        st.caption("No processing logs recorded yet.")
