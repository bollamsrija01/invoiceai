"""Dashboard page: live database KPIs, Plotly visualizations, and recent activity."""

from __future__ import annotations

import pandas as pd
import plotly.express as px
import streamlit as st

from src.ui_helpers import format_currency, get_db, render_payment_disclaimer

st.header("Executive Dashboard", anchor=False)
st.caption("Real-time operational overview derived strictly from persisted invoice records.")
render_payment_disclaimer()

db = get_db()
metrics = db.get_dashboard_metrics()
invoices = metrics["invoices"]

# Top KPI summary cards
c1, c2, c3, c4, c5, c6 = st.columns(6)
c1.metric("Total Invoices", f"{metrics['total_invoices']}", border=True)
c2.metric("Pending Verification", f"{metrics['pending_verification']}", border=True)
c3.metric("Verified Invoices", f"{metrics['verified_invoices']}", border=True)
c4.metric("Flagged Invoices", f"{metrics['flagged_invoices']}", border=True)
c5.metric("Potential Duplicates", f"{metrics['potential_duplicates']}", border=True)
c6.metric("Total Invoice Value", format_currency(metrics["total_invoice_value"], "GBP"), border=True)

if not invoices:
    with st.container(border=True):
        st.info(
            "No invoices have been uploaded yet. All metrics and charts will populate automatically from database records once invoices are processed.",
            icon=":material/info:",
        )
        if st.button("Upload Your First Invoice", type="primary", icon=":material/upload_file:"):
            st.switch_page("app_pages/upload_invoice.py")
else:
    df = pd.DataFrame(
        [
            {
                "invoice_id": inv.id,
                "invoice_number": inv.invoice_number or "Missing",
                "vendor": inv.vendor_name or "Unknown Vendor",
                "invoice_date": inv.invoice_date,
                "created_date": inv.created_at.strftime("%Y-%m-%d") if inv.created_at else None,
                "month": (
                    inv.invoice_date[:7]
                    if inv.invoice_date and len(inv.invoice_date) >= 7
                    else (inv.created_at.strftime("%Y-%m") if inv.created_at else "Unknown")
                ),
                "total_amount": float(inv.grand_total or 0.0),
                "verification_status": inv.verification_status,
                "duplicate_risk": inv.duplicate_risk,
                "confidence_score": float(inv.overall_confidence or 0.0),
            }
            for inv in invoices
        ]
    )

    col_left, col_right = st.columns(2)

    # 1. Invoice Processing Trends
    with col_left:
        with st.container(border=True):
            st.subheader("1. Invoice Processing Trends", anchor=False)
            trend_df = (
                df.groupby("created_date", as_index=False)
                .size()
                .rename(columns={"size": "Invoices Processed", "created_date": "Date"})
                .sort_values("Date")
            )
            fig_trend = px.area(
                trend_df,
                x="Date",
                y="Invoices Processed",
                markers=True,
                color_discrete_sequence=["#1D4ED8"],
            )
            fig_trend.update_layout(
                margin=dict(l=16, r=16, t=16, b=16),
                height=290,
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(0,0,0,0)",
                yaxis=dict(dtick=1, gridcolor="#E2E8F0"),
                xaxis=dict(gridcolor="#E2E8F0"),
            )
            st.plotly_chart(
                fig_trend,
                width="stretch",
                alt="Invoice processing volume trend by ingestion date",
            )

    # 2. Verification Status Distribution
    with col_right:
        with st.container(border=True):
            st.subheader("2. Verification Status Distribution", anchor=False)
            status_df = (
                df.groupby("verification_status", as_index=False)
                .size()
                .rename(columns={"size": "Count", "verification_status": "Status"})
            )
            color_map = {
                "VERIFIED": "#15803D",
                "NEEDS REVIEW": "#D97706",
                "PENDING": "#0284C7",
                "FLAGGED": "#B91C1C",
            }
            fig_status = px.pie(
                status_df,
                names="Status",
                values="Count",
                hole=0.45,
                color="Status",
                color_discrete_map=color_map,
            )
            fig_status.update_layout(
                margin=dict(l=16, r=16, t=16, b=16),
                height=290,
                paper_bgcolor="rgba(0,0,0,0)",
            )
            st.plotly_chart(
                fig_status,
                width="stretch",
                alt="Distribution of invoices across verification statuses",
            )

    col_left2, col_right2 = st.columns(2)

    # 3. Duplicate Invoice Statistics
    with col_left2:
        with st.container(border=True):
            st.subheader("3. Duplicate Invoice Statistics", anchor=False)
            risk_order = ["High Risk", "Medium Risk", "Low Risk", "No Match Found"]
            dup_counts = df["duplicate_risk"].value_counts().reindex(risk_order, fill_value=0).reset_index()
            dup_counts.columns = ["Duplicate Risk", "Invoices"]
            dup_colors = {
                "High Risk": "#B91C1C",
                "Medium Risk": "#D97706",
                "Low Risk": "#0284C7",
                "No Match Found": "#15803D",
            }
            fig_dup = px.bar(
                dup_counts,
                x="Duplicate Risk",
                y="Invoices",
                color="Duplicate Risk",
                color_discrete_map=dup_colors,
                text="Invoices",
            )
            fig_dup.update_layout(
                showlegend=False,
                margin=dict(l=16, r=16, t=16, b=16),
                height=290,
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(0,0,0,0)",
                yaxis=dict(dtick=1, gridcolor="#E2E8F0"),
            )
            st.plotly_chart(
                fig_dup,
                width="stretch",
                alt="Invoice counts grouped by duplicate detection risk level",
            )

    # 4. Monthly Invoice Value
    with col_right2:
        with st.container(border=True):
            st.subheader("4. Monthly Invoice Value", anchor=False)
            monthly_df = (
                df.groupby("month", as_index=False)["total_amount"]
                .sum()
                .rename(columns={"month": "Month", "total_amount": "Total Value"})
                .sort_values("Month")
            )
            fig_month = px.bar(
                monthly_df,
                x="Month",
                y="Total Value",
                color_discrete_sequence=["#1E40AF"],
                text_auto=".2s",
            )
            fig_month.update_layout(
                margin=dict(l=16, r=16, t=16, b=16),
                height=290,
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(0,0,0,0)",
                yaxis=dict(gridcolor="#E2E8F0"),
            )
            st.plotly_chart(
                fig_month,
                width="stretch",
                alt="Monthly total invoice values across processed records",
            )

    # Recent activity table
    with st.container(border=True):
        st.subheader("Recent Activity", anchor=False)
        recent_df = df[
            [
                "invoice_number",
                "vendor",
                "invoice_date",
                "total_amount",
                "verification_status",
                "confidence_score",
            ]
        ].head(15)
        st.dataframe(
            recent_df,
            hide_index=True,
            width="stretch",
            alt="Recent invoice processing activity with verification status and confidence scores",
            column_config={
                "invoice_number": st.column_config.TextColumn("Invoice Number"),
                "vendor": st.column_config.TextColumn("Vendor"),
                "invoice_date": st.column_config.TextColumn("Invoice Date"),
                "total_amount": st.column_config.NumberColumn("Total Amount", format="%.2f"),
                "verification_status": st.column_config.TextColumn("Verification Status"),
                "confidence_score": st.column_config.ProgressColumn(
                    "Confidence Score", min_value=0, max_value=100, format="%.1f%%"
                ),
            },
        )
