
from __future__ import annotations
import streamlit as st
import pandas as pd
import numpy as np
import plotly.express as px
import plotly.graph_objects as go
from pathlib import Path
from datetime import date, timedelta, datetime
from decimal import Decimal, InvalidOperation
import json, hashlib, os, re, io, zipfile
from agents import run_financeflow, load_sample_data, money, AS_OF_DATE

st.set_page_config(page_title="FinanceFlow | AI Finance Operations", page_icon="✳", layout="wide", initial_sidebar_state="expanded")



def build_financial_report_pdf(company_name, report_period, workspace_mode, results):
    """Build a downloadable PDF summary from the latest agent results."""
    from io import BytesIO
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
        PageBreak, KeepTogether
    )
    from reportlab.graphics.shapes import Drawing, String
    from reportlab.graphics.charts.barcharts import VerticalBarChart

    rep = results.get("reports", {})
    forecast = rep.get("forecast", pd.DataFrame())
    aging = rep.get("aging", pd.DataFrame())
    ap_aging = rep.get("ap_aging", pd.DataFrame())
    cash_flow_actuals = rep.get("cash_flow_actuals", pd.DataFrame())
    invoice_checks = results.get("invoice_checks", pd.DataFrame())
    reconciliation = results.get("reconciliation", pd.DataFrame())
    alerts = results.get("alerts", pd.DataFrame())

    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=A4, rightMargin=18*mm, leftMargin=18*mm,
        topMargin=17*mm, bottomMargin=17*mm,
        title=f"{company_name} - FinanceFlow Financial Report",
        author="FinanceFlow"
    )
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(
        name="FFTitle", parent=styles["Title"], fontName="Helvetica-Bold",
        fontSize=21, leading=25, textColor=colors.HexColor("#174b37"),
        alignment=TA_LEFT, spaceAfter=5
    ))
    styles.add(ParagraphStyle(
        name="FFSub", parent=styles["Normal"], fontSize=9, leading=13,
        textColor=colors.HexColor("#64746b"), spaceAfter=12
    ))
    styles.add(ParagraphStyle(
        name="FFHead", parent=styles["Heading2"], fontSize=12, leading=15,
        textColor=colors.HexColor("#174b37"), spaceBefore=12, spaceAfter=6
    ))
    styles.add(ParagraphStyle(
        name="FFSmall", parent=styles["Normal"], fontSize=8, leading=11,
        textColor=colors.HexColor("#526158")
    ))

    story = [
        Paragraph("FinanceFlow", styles["FFTitle"]),
        Paragraph("Financial Operations Report", styles["Heading2"]),
        Paragraph(
            f"<b>Company:</b> {company_name} &nbsp;&nbsp; "
            f"<b>Reporting period:</b> {report_period} <br/>"
            f"<b>Workspace:</b> {workspace_mode} &nbsp;&nbsp; "
            f"<b>Generated:</b> {AS_OF_DATE.isoformat()}",
            styles["FFSub"]
        )
    ]

    def money_text(value):
        if value is None or pd.isna(value):
            return "Unavailable"
        try:
            return f"{Decimal(str(value)):,.2f}"
        except Exception:
            return str(value)

    def add_table(headers, rows, widths=None):
        data = [headers] + rows
        table = Table(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8f3ed")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#174b37")),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("LEADING", (0, 0), (-1, -1), 10),
            ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#dce6df")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1),
             [colors.white, colors.HexColor("#f7faf8")]),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]))
        story.append(table)

    # Actual cash-flow statement, kept separate by currency.
    story.append(Paragraph("Cash-flow statement (actuals)", styles["FFHead"]))
    actual_rows = []
    if isinstance(cash_flow_actuals, pd.DataFrame) and not cash_flow_actuals.empty:
        for _, row in cash_flow_actuals.iterrows():
            actual_rows.append([
                str(row.get("currency", "—")),
                money_text(row.get("opening_balance")),
                money_text(row.get("inflows")),
                money_text(row.get("outflows")),
                money_text(row.get("net_cash_flow")),
                money_text(row.get("bank_closing_balance")),
                "Balanced" if bool(row.get("reconciles")) else "Review"
            ])
    if actual_rows:
        add_table(["Currency", "Opening", "Inflows", "Outflows", "Net flow", "Closing", "Proof"],
                  actual_rows, [18*mm, 27*mm, 27*mm, 27*mm, 27*mm, 27*mm, 18*mm])

    # Executive snapshot
    story.append(Paragraph("Executive summary", styles["FFHead"]))
    forecast_rows = []
    if isinstance(forecast, pd.DataFrame) and not forecast.empty:
        for _, row in forecast.iterrows():
            forecast_rows.append([
                str(row.get("currency", "—")),
                str(row.get("horizon", "—")),
                money_text(row.get("projected_cash")),
                money_text(row.get("expected_inflows")),
                money_text(row.get("expected_outflows"))
            ])
    if forecast_rows:
        add_table(
            ["Currency", "Forecast week", "Projected cash", "Expected inflows", "Expected outflows"],
            forecast_rows, [20*mm, 30*mm, 37*mm, 37*mm, 37*mm]
        )
    else:
        story.append(Paragraph("No forecast data is available for this run.", styles["FFSmall"]))

    if isinstance(forecast, pd.DataFrame) and not forecast.empty:
        chart_forecast = forecast[forecast.get("currency", pd.Series("PKR", index=forecast.index)) == "PKR"].copy()
        numeric = pd.to_numeric(chart_forecast.get("projected_cash"), errors="coerce")
        if numeric.notna().any():
            drawing = Drawing(460, 150)
            chart = VerticalBarChart()
            chart.x = 42
            chart.y = 24
            chart.width = 390
            chart.height = 105
            vals = [float(v) if pd.notna(v) else 0 for v in numeric]
            chart.data = [vals]
            chart.categoryAxis.categoryNames = chart_forecast["horizon"].astype(str).tolist()
            chart.valueAxis.valueMin = min(0, min(vals))
            chart.valueAxis.valueMax = max(vals) * 1.15 if max(vals) > 0 else 1
            chart.valueAxis.valueStep = max(1, chart.valueAxis.valueMax / 4)
            chart.bars[0].fillColor = colors.HexColor("#26966a")
            chart.valueAxis.labels.fontSize = 7
            chart.categoryAxis.labels.fontSize = 8
            drawing.add(chart)
            story.append(Spacer(1, 7))
            story.append(drawing)

    # Receivables aging
    story.append(Paragraph("Accounts receivable aging", styles["FFHead"]))
    aging_rows = []
    if isinstance(aging, pd.DataFrame) and not aging.empty:
        for _, row in aging.iterrows():
            aging_rows.append([
                str(row.get("currency", "—")),
                str(row.get("aging_bucket", "—")),
                str(int(row.get("invoices", 0))),
                money_text(row.get("balance"))
            ])
    if aging_rows:
        add_table(["Currency", "Aging bucket", "Invoice count", "Outstanding balance"], aging_rows,
                  [25*mm, 55*mm, 35*mm, 60*mm])
    else:
        story.append(Paragraph("No receivables aging rows are available.", styles["FFSmall"]))

    story.append(Paragraph("Accounts payable aging", styles["FFHead"]))
    ap_aging_rows = []
    if isinstance(ap_aging, pd.DataFrame) and not ap_aging.empty:
        for _, row in ap_aging.iterrows():
            ap_aging_rows.append([str(row.get("currency", "—")), str(row.get("aging_bucket", "—")),
                                  str(int(row.get("invoices", 0))), money_text(row.get("balance"))])
    if ap_aging_rows:
        add_table(["Currency", "Aging bucket", "Invoice count", "Outstanding balance"], ap_aging_rows,
                  [25*mm, 55*mm, 35*mm, 60*mm])

    # Separate-currency bank balances and FX results.
    story.append(Paragraph("Bank balances and foreign exchange", styles["FFHead"]))
    reports = results.get("reports", {})
    balance_rows = [
        ["PKR closing balance", money_text(reports.get("cash_balance_pkr"))],
        ["USD closing balance", money_text(reports.get("cash_balance_usd"))],
        ["USD balance in PKR", money_text(reports.get("cash_balance_usd_pkr_equivalent"))],
        ["30 Nov USD/PKR rate", money_text(reports.get("fx_demo_rate"))],
    ]
    add_table(["Measure", "Value"], balance_rows, [85*mm, 90*mm])
    fx_postings = reports.get("fx_postings", pd.DataFrame())
    if isinstance(fx_postings, pd.DataFrame) and not fx_postings.empty:
        fx_rows = []
        for _, row in fx_postings.iterrows():
            fx_rows.append([str(row.get("invoice_no","—")), str(row.get("line_id","—")),
                            money_text(row.get("realised_fx_gain_loss_pkr"))])
        add_table(["Invoice", "Bank line", "Realised FX gain/loss (PKR)"], fx_rows,
                  [55*mm, 45*mm, 75*mm])

    # Agent outcomes
    story.append(Paragraph("Agent activity summary", styles["FFHead"]))
    matched = int((reconciliation.match_status == "matched").sum()) if (
        isinstance(reconciliation, pd.DataFrame) and "match_status" in reconciliation
    ) else 0
    suggested = int((reconciliation.match_status == "suggested").sum()) if (
        isinstance(reconciliation, pd.DataFrame) and "match_status" in reconciliation
    ) else 0
    unmatched = int((reconciliation.match_status == "unmatched").sum()) if (
        isinstance(reconciliation, pd.DataFrame) and "match_status" in reconciliation
    ) else 0
    validated = int((invoice_checks.status == "validated").sum()) if (
        isinstance(invoice_checks, pd.DataFrame) and "status" in invoice_checks
    ) else 0
    needs_review = int((invoice_checks.status == "needs_review").sum()) if (
        isinstance(invoice_checks, pd.DataFrame) and "status" in invoice_checks
    ) else 0
    summary_rows = [
        ["Invoice Agent", f"{len(invoice_checks)} reviewed", f"{validated} validated · {needs_review} need review"],
        ["Reconciliation Agent", f"{len(reconciliation)} bank lines", f"{matched} matched · {suggested} suggested · {unmatched} unmatched"],
        ["Anomaly Agent", f"{len(alerts)} alerts", "All alerts require human assessment"],
        ["Reporting Agent", f"{len(forecast)} forecast horizons", f"{len(aging)} receivables aging groups"],
    ]
    add_table(["Agent", "Output", "Result"], summary_rows, [48*mm, 48*mm, 79*mm])

    # Alerts table
    story.append(Paragraph("Anomalies flagged for review", styles["FFHead"]))
    if isinstance(alerts, pd.DataFrame) and not alerts.empty:
        alert_rows = []
        for _, row in alerts.head(20).iterrows():
            alert_rows.append([
                str(row.get("entity_id", "—")),
                str(row.get("level", "—")).upper(),
                str(row.get("title", "—"))[:90]
            ])
        add_table(["Record", "Risk", "Alert"], alert_rows, [40*mm, 25*mm, 110*mm])
        if len(alerts) > 20:
            story.append(Paragraph(f"Showing first 20 of {len(alerts)} alerts.", styles["FFSmall"]))
    else:
        story.append(Paragraph("No anomaly alerts were raised in this run.", styles["FFSmall"]))

    story.append(Paragraph("Important notes & limitations", styles["FFHead"]))
    notes = [
        "This report is generated from the data currently loaded in FinanceFlow and is intended for operational review, not as audited financial statements.",
        "Cash forecasts are scenario estimates based on open invoices and collection assumptions; they are not guaranteed cash receipts or payments.",
        "If multiple currencies are present, this prototype does not perform a verified FX consolidation for the report totals.",
        "Missing or derived bank balances and incomplete invoice tax details should be independently verified before financial decisions.",
        "Anomaly alerts are rule-based review signals and are not proof of fraud. Human approval remains necessary."
    ]
    for note in notes:
        story.append(Paragraph(f"• {note}", styles["FFSmall"]))
        story.append(Spacer(1, 3))

    doc.build(story)
    return buffer.getvalue()


# ---------- Design system ----------
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=Manrope:wght@400;500;600;700;800&display=swap');

:root {
  color-scheme: dark;
  --bg: #0b1220;
  --sidebar: #101b2c;
  --panel: #142238;
  --panel-soft: #192a42;
  --line: #2b3d57;
  --text: #f4f7fb;
  --muted: #b5c2d4;
  --muted-soft: #91a2ba;
  --cyan: #38bdf8;
  --green: #34d399;
}

html, body, [class*="css"] {
  font-family: 'DM Sans', sans-serif;
  color: var(--text) !important;
}
.stApp, [data-testid="stAppViewContainer"], [data-testid="stMain"] {
  background: var(--bg) !important;
  color: var(--text) !important;
}
.block-container {
  max-width: 1480px;
  padding-top: 2rem;
  padding-bottom: 3.5rem;
}
header[data-testid="stHeader"] {
  background: rgba(11,18,32,.94) !important;
}
section[data-testid="stSidebar"] {
  background: var(--sidebar) !important;
  border-right: 1px solid var(--line);
}
section[data-testid="stSidebar"] * {
  color: #e8eef7 !important;
}
section[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] p {
  color: var(--muted) !important;
}
section[data-testid="stSidebar"] .stRadio > label {
  color: var(--muted-soft) !important;
  font-size: 12px !important;
  font-weight: 700 !important;
  letter-spacing: .04em;
  text-transform: uppercase;
}
section[data-testid="stSidebar"] .stRadio [role="radiogroup"] {
  gap: 5px;
}
section[data-testid="stSidebar"] .stRadio [role="radio"] {
  padding: 9px 11px;
  border-radius: 10px;
  transition: background .15s ease;
}
section[data-testid="stSidebar"] .stRadio [role="radio"]:hover {
  background: #1b2c44;
}
section[data-testid="stSidebar"] .stRadio [aria-checked="true"] {
  background: #17364a;
  border: 1px solid #24536b;
}
.brand {
  font-family: Manrope, sans-serif;
  font-size: 26px;
  font-weight: 800;
  letter-spacing: -1px;
  color: #fff !important;
  margin: 10px 0 2px;
}
.brand span { color: #6ee7b7 !important; }
.side-caption {
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 1.5px;
  text-transform: uppercase;
  color: var(--muted-soft) !important;
  margin: 25px 0 9px;
}
.eyebrow {
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 1.5px;
  text-transform: uppercase;
  color: #7dd3fc !important;
}
h1, h2, h3, h4, h5, h6,
[data-testid="stMarkdownContainer"] h1,
[data-testid="stMarkdownContainer"] h2,
[data-testid="stMarkdownContainer"] h3 {
  font-family: Manrope, sans-serif !important;
  color: var(--text) !important;
  letter-spacing: -.45px !important;
  font-weight: 800 !important;
}
.page-title {
  font-family: Manrope, sans-serif;
  font-size: clamp(28px, 3vw, 36px);
  font-weight: 800;
  letter-spacing: -1.1px;
  margin: 3px 0 7px;
  color: var(--text) !important;
  line-height: 1.2;
}
.subtle {
  color: var(--muted) !important;
  font-size: 14px;
  line-height: 1.55;
}
p, li, label, .stMarkdown, .stText, .stCaption {
  color: #dce5f1;
  line-height: 1.55;
}
.metric {
  background: linear-gradient(145deg, #172940, #122036) !important;
  border: 1px solid var(--line) !important;
  border-radius: 16px;
  padding: 18px 19px;
  min-height: 128px;
  box-shadow: 0 7px 22px rgba(0,0,0,.14);
  transition: transform .16s ease, border-color .16s ease;
}
.metric:hover {
  transform: translateY(-2px);
  border-color: #42617f !important;
}
.metric-label {
  font-size: 12px;
  color: var(--muted) !important;
  font-weight: 600;
}
.metric-value {
  font-family: Manrope, sans-serif;
  font-size: clamp(21px, 2vw, 27px);
  font-weight: 800;
  letter-spacing: -.8px;
  margin: 9px 0 4px;
  color: #fff !important;
  overflow-wrap: anywhere;
}
.metric-foot {
  font-size: 11px;
  color: var(--muted-soft) !important;
}
.panel, .agent-card {
  background: var(--panel) !important;
  border: 1px solid var(--line) !important;
  border-radius: 16px;
  padding: 20px 22px;
  color: #eaf0f8 !important;
  box-shadow: 0 6px 20px rgba(0,0,0,.12);
}
.agent-card {
  box-sizing: border-box;
  width: 100%;
  border-radius: 15px;
  padding: 20px 22px;
  min-height: 0;
  margin: 12px 0 0 !important;
  text-align: left !important;
  transition: transform .16s ease, border-color .16s ease;
}
.agent-card:hover {
  transform: translateY(-2px);
  border-color: #42617f !important;
}
.agent-card h1, .agent-card h2, .agent-card h3,
.agent-card strong { color: #f8fafc !important; }
.agent-card-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  width: 100%;
}
.agent-card-title {
  display: flex;
  align-items: center;
  gap: 12px;
  margin: 13px 0 7px;
}
.agent-number {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 38px;
  width: 38px;
  height: 38px;
  border-radius: 11px;
  background: #173b3a;
  border: 1px solid #28645a;
  color: #6ee7b7;
  font-weight: 800;
  font-size: 13px;
}
.agent-card-title h3 { margin: 0 !important; }
.agent-card-description {
  color: var(--muted) !important;
  font-size: 13px;
  line-height: 1.6;
  margin: 0 0 17px;
}
.agent-card-details {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 12px;
  width: 100%;
}
.agent-detail {
  min-width: 0;
  padding: 12px 14px;
  border-radius: 11px;
  background: #0e1a2a;
  border: 1px solid #263a52;
  text-align: left;
}
.agent-detail .metric-label { margin-bottom: 5px; }
.agent-detail b {
  display: block;
  font-size: 12px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}
@media (max-width: 640px) {
  .agent-card-details { grid-template-columns: 1fr; }
  .agent-card { padding: 17px !important; }
}
.agent-dot {
  display: inline-block;
  width: 9px;
  height: 9px;
  border-radius: 50%;
  background: var(--green);
  margin-right: 7px;
}
.pill {
  display: inline-block;
  border-radius: 99px;
  padding: 5px 10px;
  font-size: 11px;
  font-weight: 700;
  background: #123c32 !important;
  color: #a7f3d0 !important;
}
.pill-warn { background: #493719 !important; color: #fde68a !important; }
.pill-danger { background: #4a2029 !important; color: #fecaca !important; }

.stButton > button, .stDownloadButton > button {
  min-height: 42px;
  border-radius: 11px;
  font-weight: 700;
  border: 1px solid #40536d;
  padding: .62rem 1.1rem;
  background: #1b2b42;
  color: #f8fafc !important;
  transition: all .16s ease;
}
.stButton > button:hover, .stDownloadButton > button:hover {
  border-color: var(--cyan);
  background: #203750;
  color: #fff !important;
  transform: translateY(-1px);
}
.stButton > button[kind="primary"],
.stDownloadButton > button[kind="primary"] {
  background: linear-gradient(100deg, #087e9b, #0e9b83) !important;
  border-color: #159b9a !important;
  color: #fff !important;
  box-shadow: 0 5px 16px rgba(14,155,131,.2);
}
.stButton > button[kind="primary"]:hover,
.stDownloadButton > button[kind="primary"]:hover {
  background: linear-gradient(100deg, #0b91b0, #10ad91) !important;
  box-shadow: 0 7px 20px rgba(14,155,131,.28);
}
.stTextInput input, .stNumberInput input, .stDateInput input,
.stTextArea textarea, [data-baseweb="select"] > div {
  background: #111e30 !important;
  color: #f8fafc !important;
  border-color: #40536d !important;
  border-radius: 10px !important;
}
.stTextInput label, .stNumberInput label, .stDateInput label,
.stTextArea label, .stSelectbox label, .stMultiSelect label {
  color: #dce5f1 !important;
  font-weight: 600 !important;
}
[data-testid="stFileUploader"] {
  background: #111e30;
  border: 1px dashed #49627f;
  border-radius: 13px;
  padding: 10px;
}
[data-testid="stAlert"] {
  background: #17263a !important;
  border: 1px solid #3b526f !important;
  border-radius: 12px !important;
  color: #f8fafc !important;
}
[data-testid="stAlert"] p, [data-testid="stAlert"] div,
[data-testid="stAlert"] [data-testid="stMarkdownContainer"] {
  color: #f8fafc !important;
}
div[data-testid="stDataFrame"], div[data-testid="stTable"] {
  border: 1px solid var(--line);
  border-radius: 12px;
  overflow: hidden;
}
.stTabs [data-baseweb="tab-list"] { gap: 18px; }
.stTabs [data-baseweb="tab"] {
  font-weight: 700;
  color: #cbd5e1 !important;
}
.stTabs [aria-selected="true"] {
  color: #7dd3fc !important;
  border-bottom-color: #38bdf8 !important;
}
hr { border-color: var(--line) !important; }
small, .stCaption { color: var(--muted) !important; }
.stException, .stException * { color: #fecaca !important; }

/* Make the page comfortable on smaller laptop screens too. */
@media (max-width: 900px) {
  .block-container { padding-left: 1rem; padding-right: 1rem; }
  .metric { padding: 15px; min-height: 115px; }
  .panel, .agent-card { padding: 16px; }
}
</style>
""", unsafe_allow_html=True)


def _decimal(value, default=Decimal("0.00")):
    try:
        if value is None or pd.isna(value):
            return default
        return Decimal(str(value)).quantize(Decimal("0.01"))
    except Exception:
        return default

def _sum_decimal(values):
    return sum((_decimal(value) for value in values), Decimal("0.00"))

def fmt(v, currency="PKR"):
    try:
        value = _decimal(v)
        return f"{currency} {value:,.0f}" if currency=="PKR" else f"{currency} {value:,.2f}"
    except Exception:
        return "—"

def metric(label,value,foot="",accent=""):
    st.markdown(f'<div class="metric"><div class="metric-label">{label}</div><div class="metric-value">{value}</div><div class="metric-foot">{foot}</div></div>',unsafe_allow_html=True)

def header(title,subtitle):
    st.markdown(f'<div class="eyebrow">FINANCE OPERATIONS / OVERVIEW</div><div class="page-title">{title}</div><div class="subtle">{subtitle}</div>',unsafe_allow_html=True)

def status_pill(s):
    s=str(s).lower()
    cls="pill-danger" if s in ("high","unmatched","needs_review","overdue") else ("pill-warn" if s in ("medium","suggested","partially_matched") else "pill")
    return f'<span class="{cls}">{s.replace("_"," ").title()}</span>'

if "data" not in st.session_state:
    st.session_state.data=load_sample_data()
if "results" not in st.session_state:
    st.session_state.results=None
if "activity" not in st.session_state:
    st.session_state.activity=[]
if "workspace_mode" not in st.session_state:
    st.session_state.workspace_mode = "Sample data"
if "upload_errors" not in st.session_state:
    st.session_state.upload_errors = []
if "upload_success" not in st.session_state:
    st.session_state.upload_success = False
if "upload_notices" not in st.session_state:
    st.session_state.upload_notices = []
if "detected_uploads" not in st.session_state:
    st.session_state.detected_uploads = []
if "use_cached_ai_results" not in st.session_state:
    st.session_state.use_cached_ai_results = False


# ---------- Upload handling and automatic agent execution ----------


# ---------- Smart company data import ----------
# FinanceFlow accepts common accounting / ERP column names and converts them
# into the canonical fields expected by the current agents.py.

FILE_TYPES = {
    "ap": "Accounts Payable invoices",
    "ar": "Accounts Receivable invoices",
    "bank_pkr": "PKR bank statement",
    "bank_usd": "USD bank statement",
    "vendors": "Vendor master",
    "customers": "Customer master",
    "fx": "Foreign exchange rates",
}

ALIASES = {
    "invoice_no": ["invoice_no", "invoice number", "invoice_number", "invoice id", "invoice_id",
                   "bill number", "bill_no", "bill id", "bill_id", "document number", "doc no",
                   "reference number", "voucher number"],
    "issue_date": ["issue_date", "invoice date", "invoice_date", "bill date", "bill_date",
                   "document date", "transaction date", "date"],
    "due_date": ["due_date", "due date", "payment due date", "payment_due_date", "due"],
    "party_id": ["party_id", "vendor_id", "supplier_id", "customer_id", "client_id",
                 "account_id", "party code", "vendor code", "supplier code", "customer code"],
    "party_name": ["party_name", "vendor_name", "supplier_name", "customer_name",
                   "client_name", "counterparty", "payee", "payer", "party", "vendor",
                   "supplier", "customer", "client", "name"],
    "subtotal": ["subtotal", "sub_total", "net amount", "net_amount", "taxable value",
                 "taxable_amount", "amount before tax", "amount_before_tax", "net"],
    "tax_amount": ["tax_amount", "tax amount", "vat amount", "vat_amount", "sales tax",
                   "sales_tax", "gst amount", "gst_amount", "tax"],
    "tax_rate": ["tax_rate", "tax rate", "vat rate", "vat_rate", "gst rate", "gst_rate",
                 "tax percentage", "tax_percent"],
    "total": ["total", "grand total", "grand_total", "invoice total", "invoice_total",
              "gross amount", "gross_amount", "total amount", "total_amount", "amount"],
    "amount_paid_before_period": ["amount_paid_before_period", "amount paid", "amount_paid",
                                  "paid amount", "paid_amount", "payment received",
                                  "payments received", "paid", "settled amount"],
    "currency": ["currency", "currency code", "currency_code", "ccy"],
    "line_id": ["line_id", "transaction_id", "transaction id", "bank transaction id",
                "bank_transaction_id", "entry_id", "entry id", "row id", "id"],
    "date": ["date", "transaction date", "transaction_date", "posting date", "value date",
             "booking date"],
    "description": ["description", "narration", "details", "transaction details",
                    "particulars", "memo", "remarks", "payee details"],
    "reference": ["reference", "reference_no", "reference number", "ref", "ref no",
                  "cheque number", "check number", "transaction reference"],
    "debit": ["debit", "withdrawal", "withdrawals", "money out", "paid out", "dr"],
    "credit": ["credit", "deposit", "deposits", "money in", "received", "cr"],
    "balance": ["balance", "running balance", "closing balance", "account balance"],
    "name": ["name", "vendor name", "supplier name", "customer name", "client name",
             "company name", "party name"],
    "iban": ["iban", "bank account", "bank account number", "account number"],
    "approval_limit_pkr": ["approval_limit_pkr", "approval limit", "approval_limit",
                           "authorisation limit", "authorization limit"],
    "from_currency": ["from_currency", "from currency", "base currency"],
    "to_currency": ["to_currency", "to currency", "quote currency", "target currency"],
    "rate": ["rate", "exchange rate", "exchange_rate", "fx rate"],
}

def _clean_column_name(value):
    value = str(value).strip().lower()
    value = re.sub(r"[\s\-/]+", "_", value)
    value = re.sub(r"[^a-z0-9_]", "", value)
    return re.sub(r"_+", "_", value).strip("_")

def _normalise_columns(df):
    x = df.copy()
    original = list(x.columns)
    cleaned = {_clean_column_name(c): c for c in original}
    rename = {}
    for canonical, aliases in ALIASES.items():
        candidates = {_clean_column_name(a) for a in aliases}
        found = next((cleaned[c] for c in candidates if c in cleaned), None)
        if found is not None and found != canonical and canonical not in x.columns:
            rename[found] = canonical
    x = x.rename(columns=rename)
    return x

def _detect_file_type(filename, df):
    name = Path(filename).stem.lower()
    cols = set(_normalise_columns(df).columns)
    # Explicit filename hints take priority, but content is used as fallback.
    if any(k in name for k in ["ap_invoice", "accounts_payable", "payable", "supplier_bill", "vendor_bill"]):
        return "ap"
    if any(k in name for k in ["ar_invoice", "accounts_receivable", "receivable", "customer_invoice"]):
        return "ar"
    if any(k in name for k in ["vendor", "supplier_master"]):
        return "vendors"
    if any(k in name for k in ["customer", "client_master"]):
        return "customers"
    if any(k in name for k in ["fx", "exchange_rate", "currency_rate"]):
        return "fx"
    if any(k in name for k in ["bank", "statement", "transactions", "ledger"]):
        if "currency" in cols and str(df.get("currency", pd.Series([""])).iloc[0]).upper() == "USD":
            return "bank_usd"
        if "usd" in name:
            return "bank_usd"
        if "pkr" in name:
            return "bank_pkr"
        if {"debit", "credit"} & cols or "balance" in cols:
            return "bank_pkr"
    # Content-based inference for generic filenames such as export.csv.
    if {"from_currency", "to_currency", "rate"}.issubset(cols):
        return "fx"
    if {"debit", "credit"} & cols and ({"description", "reference"} & cols):
        currency_values = set(df.get("currency", pd.Series(dtype=str)).dropna().astype(str).str.upper())
        return "bank_usd" if "USD" in currency_values else "bank_pkr"
    if {"invoice_no", "subtotal", "tax_amount"} & cols or {"total", "due_date"} & cols:
        direction = str(df.get("direction", pd.Series([""])).iloc[0]).lower() if len(df) else ""
        if "receiv" in direction or "customer" in name or "sales" in name:
            return "ar"
        if "pay" in direction or "vendor" in name or "supplier" in name or "purchase" in name:
            return "ap"
        return None
    if "iban" in cols or "approval_limit_pkr" in cols:
        return "vendors"
    if "party_id" in cols and "name" in cols:
        return "customers"
    return None

def _to_number(series):
    cleaned = series.astype(str).str.replace(",", "", regex=False).str.replace("$", "", regex=False).str.replace("₨", "", regex=False).str.strip()
    cleaned = cleaned.str.replace(r"^\((.*)\)$", r"-\1", regex=True)
    return pd.to_numeric(cleaned, errors="coerce")

def _prepare_invoice(df, key):
    x = _normalise_columns(df)
    if "party_name" not in x.columns and "name" in x.columns:
        x["party_name"] = x["name"]
    if "party_id" not in x.columns:
        x["party_id"] = x.get("party_name", pd.Series(["UNKNOWN"] * len(x))).astype(str)
    if "invoice_no" not in x.columns:
        x["invoice_no"] = [f"IMPORTED-{key.upper()}-{i+1:05d}" for i in range(len(x))]
    if "issue_date" not in x.columns:
        raise ValueError("Could not identify invoice date. Please include an invoice date column.")
    x["issue_date"] = pd.to_datetime(x["issue_date"], errors="coerce", format="%Y-%m-%d")
    if x["issue_date"].isna().any():
        raise ValueError("Some invoice dates could not be understood. Use a consistent date format such as YYYY-MM-DD.")
    if "due_date" not in x.columns:
        x["due_date"] = x["issue_date"] + pd.Timedelta(days=30)
    else:
        x["due_date"] = pd.to_datetime(x["due_date"], errors="coerce", format="%Y-%m-%d")
        x["due_date"] = x["due_date"].fillna(x["issue_date"] + pd.Timedelta(days=30))
    if "currency" not in x.columns:
        x["currency"] = "PKR"
    x["currency"] = x["currency"].fillna("PKR").astype(str).str.upper()
    if "total" in x.columns:
        x["total"] = _to_number(x["total"])
    if "subtotal" in x.columns:
        x["subtotal"] = _to_number(x["subtotal"])
    if "tax_amount" in x.columns:
        x["tax_amount"] = _to_number(x["tax_amount"])
    if "total" not in x.columns and "subtotal" in x.columns:
        x["total"] = x["subtotal"].fillna(0) + x.get("tax_amount", 0)
    if "subtotal" not in x.columns and "total" in x.columns:
        x["subtotal"] = x["total"]
    if "tax_amount" not in x.columns:
        x["tax_amount"] = 0.0
    if "tax_rate" not in x.columns:
        x["tax_rate"] = 0.0
    else:
        rate = _to_number(x["tax_rate"])
        # Convert values such as 15 to 0.15; preserve decimal rates such as 0.15.
        x["tax_rate"] = rate.apply(lambda v: v / 100 if pd.notna(v) and v > 1 else (v if pd.notna(v) else 0))
    if "amount_paid_before_period" not in x.columns:
        x["amount_paid_before_period"] = 0.0
    for col in ["subtotal", "tax_amount", "total", "amount_paid_before_period"]:
        x[col] = _to_number(x[col]).fillna(0)
    x["tax_rate"] = pd.to_numeric(x["tax_rate"], errors="coerce").fillna(0)
    if "party_name" not in x.columns:
        raise ValueError("Could not identify vendor/customer name. Include a party, supplier, vendor or customer name column.")
    return x

def _prepare_bank(df, currency):
    x = _normalise_columns(df)
    if "date" not in x.columns:
        raise ValueError("Could not identify transaction date in this bank statement.")
    x["date"] = pd.to_datetime(x["date"], errors="coerce", format="%Y-%m-%d")
    if x["date"].isna().any():
        raise ValueError("Some bank transaction dates could not be understood.")
    if "description" not in x.columns:
        x["description"] = "Imported bank transaction"
    if "reference" not in x.columns:
        x["reference"] = ""
    if "currency" not in x.columns:
        x["currency"] = currency
    x["currency"] = x["currency"].fillna(currency).astype(str).str.upper()
    if "debit" not in x.columns:
        x["debit"] = 0.0
    if "credit" not in x.columns:
        x["credit"] = 0.0
    x["debit"] = _to_number(x["debit"]).fillna(0)
    x["credit"] = _to_number(x["credit"]).fillna(0)
    if "line_id" not in x.columns:
        x["line_id"] = [f"BANK-{currency}-{i+1:06d}" for i in range(len(x))]
    if "balance" not in x.columns:
        # This is a derived running movement from zero, not a verified bank balance.
        x = x.sort_values("date").reset_index(drop=True)
        x["balance"] = (x["credit"] - x["debit"]).cumsum()
        x.attrs["balance_assumption"] = "Running balance derived from zero because the statement supplied no balance column."
    else:
        x["balance"] = _to_number(x["balance"])
    return x

def _prepare_master(df, key):
    x = _normalise_columns(df)
    if "name" not in x.columns and "party_name" in x.columns:
        x["name"] = x["party_name"]
    if "party_id" not in x.columns and "name" in x.columns:
        x["party_id"] = x["name"].astype(str).str.strip().str.upper().str.replace(r"[^A-Z0-9]+", "-", regex=True)
    if "name" not in x.columns or "party_id" not in x.columns:
        raise ValueError("Could not identify both a party name and party/customer/vendor ID.")
    if key == "vendors":
        if "iban" not in x.columns:
            x["iban"] = ""
        if "approval_limit_pkr" not in x.columns:
            x["approval_limit_pkr"] = 500000
    return x

def _prepare_fx(df):
    x = _normalise_columns(df)
    required = ["date", "from_currency", "to_currency", "rate"]
    missing = [c for c in required if c not in x.columns]
    if missing:
        raise ValueError("Could not identify FX fields: " + ", ".join(missing))
    x["date"] = pd.to_datetime(x["date"], errors="coerce", format="%Y-%m-%d")
    x["rate"] = _to_number(x["rate"])
    return x

def _uploaded_files_signature(files):
    digest = hashlib.sha256()
    for uploaded_file in files or []:
        digest.update(uploaded_file.name.encode("utf-8"))
        digest.update(uploaded_file.getvalue())
    return digest.hexdigest()

def process_uploaded_files(files):
    """Detect, normalize, validate and process company files automatically."""
    if not files:
        return
    signature = _uploaded_files_signature(files)
    if st.session_state.get("processed_upload_signature") == signature:
        return

    updated = dict(st.session_state.data)
    errors, notices, detected = [], [], []
    changed = False
    upload_root = Path(__file__).parent / "data" / "uploaded_company_files"
    pdf_dir = upload_root / "pdfs"
    pdf_dir.mkdir(parents=True, exist_ok=True)

    for uploaded_file in files:
        filename = Path(uploaded_file.name).name
        lower_name = filename.lower()
        if lower_name.endswith(".pdf"):
            try:
                (pdf_dir / filename).write_bytes(uploaded_file.getvalue())
                changed = True
            except Exception as exc:
                errors.append(f"{filename}: could not save PDF ({exc}).")
            continue

        if not lower_name.endswith(".csv"):
            errors.append(f"{filename}: unsupported format. This importer currently accepts CSV and PDF.")
            continue

        try:
            uploaded_file.seek(0)
            raw = pd.read_csv(uploaded_file, encoding="utf-8-sig")
            if raw.empty:
                errors.append(f"{filename}: file contains no data rows.")
                continue
            kind = _detect_file_type(filename, raw)
            if kind is None:
                errors.append(f"{filename}: FinanceFlow could not confidently identify this file as AP, AR, bank statement, vendor, customer or FX data. Rename it descriptively or provide a sample for column mapping.")
                continue

            if kind in ("ap", "ar"):
                normalized = _prepare_invoice(raw, kind)
            elif kind in ("bank_pkr", "bank_usd"):
                normalized = _prepare_bank(raw, "USD" if kind == "bank_usd" else "PKR")
            elif kind in ("vendors", "customers"):
                normalized = _prepare_master(raw, kind)
            else:
                normalized = _prepare_fx(raw)

            updated[kind] = normalized
            detected.append(f"{filename} → {FILE_TYPES[kind]}")
            if kind.startswith("bank_") and normalized.attrs.get("balance_assumption"):
                notices.append(f"{filename}: no balance column was found. FinanceFlow derived a running movement from zero; this is not a verified opening/closing bank balance.")
            changed = True
        except Exception as exc:
            errors.append(f"{filename}: import failed — {exc}")

    st.session_state.upload_errors = errors
    st.session_state.upload_notices = notices
    st.session_state.detected_uploads = detected

    if changed:
        updated["pdf_dir"] = pdf_dir
        updated["use_cached_ai_results"] = st.session_state.get("use_cached_ai_results", False)
        st.session_state.data = updated
        st.session_state.workspace_mode = "Company upload"
        try:
            with st.status("FinanceFlow is normalizing company data and running agents...", expanded=True) as progress:
                agent_results = run_financeflow(
                    updated,
                    progress_callback=lambda event: progress.write(
                        f"**{event.get('agent', 'Agent')}** · {event.get('message', '')}"
                    )
                )
                progress.update(label="FinanceFlow agent workflow completed.", state="complete")
            st.session_state.results = agent_results
            st.session_state.activity = agent_results.get("activity", [])
            st.session_state.upload_success = True
            st.session_state.processed_upload_signature = signature
        except Exception as exc:
            st.session_state.results = None
            st.session_state.upload_success = False
            st.session_state.upload_errors.append(f"Files were imported, but agent processing failed: {exc}")

# ---------- Sidebar ----------
with st.sidebar:
    st.markdown('<div class="brand">✳ Finance<span>Flow</span></div><div style="font-size:11px;color:#9ab4a6">AUTONOMOUS FINANCE OPERATIONS</div>',unsafe_allow_html=True)
    st.markdown('<div class="side-caption">Workspace</div>',unsafe_allow_html=True)
    page=st.radio("Navigation",["Dashboard","Agent workspace","Invoices","Reconciliation","Anomalies & review","Reports","Audit trail"],label_visibility="collapsed")
    st.markdown('<div class="side-caption">Demo controls</div>',unsafe_allow_html=True)
    st.session_state.use_cached_ai_results = st.checkbox(
        "Use cached AI results",
        value=st.session_state.use_cached_ai_results,
        help="Use saved Groq responses when available. If no cached response exists, FinanceFlow uses deterministic rules. Uncheck to allow live Groq calls when a key is configured."
    )
    if st.button("↻  Load sample data",width="stretch"):
        st.session_state.data = load_sample_data()
        st.session_state.results = None
        st.session_state.activity = []
        st.session_state.workspace_mode = "Sample data"
        st.session_state.processed_upload_signature = None
        st.session_state.upload_errors = []
        st.session_state.upload_success = False
        st.success("Sample data loaded.")
        st.rerun()
    if st.button("Reset demo",width="stretch"):
        st.session_state.data = load_sample_data()
        st.session_state.results = None
        st.session_state.activity = []
        st.session_state.workspace_mode = "Sample data"
        st.session_state.processed_upload_signature = None
        st.session_state.upload_errors = []
        st.session_state.upload_success = False
        st.rerun()
    st.markdown("---")
    st.markdown(
        f'<div style="font-size:11px;color:#9ab4a6">ACTIVE WORKSPACE</div>'
        f'<div style="font-weight:700;margin-top:4px">{st.session_state.workspace_mode}</div>'
        '<div style="font-size:11px;color:#9ab4a6">PKR + USD · Demo environment</div>',
        unsafe_allow_html=True
    )

data=dict(st.session_state.data)
data["use_cached_ai_results"] = st.session_state.get("use_cached_ai_results", False)
ap=data["ap"].copy(); ar=data["ar"].copy(); bank_pkr=data["bank_pkr"].copy(); bank_usd=data["bank_usd"].copy()
invoices=pd.concat([ap.assign(direction="payable"),ar.assign(direction="receivable")],ignore_index=True)
results=st.session_state.results

if page=="Dashboard":
    header("Your finance, in flow.","See your cash position, incoming payments, bills and items that may need attention — all in one place.")
    if results is None:
        st.info(f"Your {st.session_state.workspace_mode.lower()} workspace is ready. Start the agents to analyse your finance data and prepare your dashboard insights.")
        st.markdown(
            '<div class="subtle" style="margin:8px 0 14px">'
            'Your workspace is ready. Run the four agents to review invoices, match bank activity, '
            'flag unusual transactions and prepare financial insights.'
            '</div>',
            unsafe_allow_html=True
        )
        cta_spacer, cta_action = st.columns([3, 1.45])
        with cta_action:
            if st.button("▶  Run all agents", type="primary", width="stretch",
                         help="Start the Invoice, Reconciliation, Anomaly and Reporting agents."):
                run_data = dict(data)
                run_data["use_cached_ai_results"] = st.session_state.get("use_cached_ai_results", False)
                with st.status("Your finance team is working…", expanded=True) as progress:
                    st.session_state.results=run_financeflow(
                        run_data,
                        progress_callback=lambda event: progress.write(
                            f"**{event.get('agent', 'Agent')}** · {event.get('message', '')}"
                        )
                    )
                    progress.update(label="All FinanceFlow agents completed.", state="complete")
                    st.session_state.activity=st.session_state.results["activity"]
                st.rerun()
    else:
        st.markdown('<span class="pill">● Agents completed</span> &nbsp; <span class="subtle">Last run · just now · 4 agents</span>',unsafe_allow_html=True)
    total_cash=_decimal(bank_pkr.iloc[-1]["balance"]) if len(bank_pkr) else Decimal("0.00")
    ledger = results.get("reports", {}).get("invoice_balances") if results else None
    if isinstance(ledger, pd.DataFrame) and not ledger.empty:
        total_ar=_sum_decimal(ledger[(ledger.direction=="receivable") & (ledger.currency=="PKR")].balance_due)
        total_ap=_sum_decimal(ledger[(ledger.direction=="payable") & (ledger.currency=="PKR")].balance_due)
        total_ar_usd=_sum_decimal(ledger[(ledger.direction=="receivable") & (ledger.currency=="USD")].balance_due)
        total_ap_usd=_sum_decimal(ledger[(ledger.direction=="payable") & (ledger.currency=="USD")].balance_due)
    else:
        total_ar=sum((max(Decimal("0.00"), _decimal(t)-_decimal(p)) for t,p in zip(ar[ar.currency=="PKR"]["total"],ar[ar.currency=="PKR"]["amount_paid_before_period"])),Decimal("0.00"))
        total_ap=sum((max(Decimal("0.00"), _decimal(t)-_decimal(p)) for t,p in zip(ap[ap.currency=="PKR"]["total"],ap[ap.currency=="PKR"]["amount_paid_before_period"])),Decimal("0.00"))
        total_ar_usd=sum((max(Decimal("0.00"), _decimal(t)-_decimal(p)) for t,p in zip(ar[ar.currency=="USD"]["total"],ar[ar.currency=="USD"]["amount_paid_before_period"])),Decimal("0.00"))
        total_ap_usd=sum((max(Decimal("0.00"), _decimal(t)-_decimal(p)) for t,p in zip(ap[ap.currency=="USD"]["total"],ap[ap.currency=="USD"]["amount_paid_before_period"])),Decimal("0.00"))
    alerts=len(results["alerts"]) if results else 0
    usd_cash = results.get("reports", {}).get("cash_balance_usd") if results else None
    cols=st.columns(5)
    with cols[0]: metric("Closing cash",fmt(total_cash),"PKR operating account")
    with cols[1]: metric("USD cash",fmt(usd_cash,"USD"),"USD account; kept separate")
    with cols[2]: metric("Accounts receivable",fmt(total_ar),"PKR outstanding")
    with cols[3]: metric("Accounts payable",fmt(total_ap),"PKR outstanding")
    with cols[4]: metric("Open anomalies",str(alerts), "Requires human review")
    st.caption(f"Separate USD exposure: AR {fmt(total_ar_usd, 'USD')} · AP {fmt(total_ap_usd, 'USD')}. PKR and USD are not added together.")
    st.write("")
    left,right=st.columns([1.65,1])
    with left:
        st.markdown('<div class="panel">',unsafe_allow_html=True)
        st.markdown("**Cash movement**")
        p=bank_pkr.copy(); p["date"]=pd.to_datetime(p["date"]); p["inflow"]=pd.to_numeric(p["credit"],errors="coerce").fillna(0); p["outflow"]=pd.to_numeric(p["debit"],errors="coerce").fillna(0)
        daily=p.groupby("date")[["inflow","outflow"]].sum().reset_index()
        fig=go.Figure()
        fig.add_trace(go.Bar(x=daily.date,y=daily.inflow,name="Money in",marker_color="#35a875"))
        fig.add_trace(go.Bar(x=daily.date,y=daily.outflow,name="Money out",marker_color="#e7a36e"))
        fig.update_layout(barmode="group",height=280,margin=dict(l=0,r=0,t=10,b=0),paper_bgcolor="#142238",plot_bgcolor="#142238",legend=dict(orientation="h",y=1.12,font=dict(color="#dce5f1")),font=dict(color="#dce5f1"),xaxis=dict(showgrid=False),yaxis=dict(gridcolor="#2b3d57",tickprefix="₨"))
        st.plotly_chart(fig,width="stretch")
        st.markdown('</div>',unsafe_allow_html=True)
    with right:
        st.markdown('<div class="panel">',unsafe_allow_html=True)
        st.markdown("**Finance team status**")
        agents=[("01","Invoice Agent","Extract & validate"),("02","Reconciliation Agent","Match bank activity"),("03","Anomaly Agent","Score unusual activity"),("04","Reporting Agent","Forecast & collections")]
        for n,name,desc in agents:
            done=results is not None
            st.markdown(f'<div style="display:flex;align-items:center;gap:12px;padding:12px 0;border-bottom:1px solid #edf1ed"><div style="background:#eaf5ee;color:#167a55;border-radius:10px;padding:9px;font-weight:800">{n}</div><div style="flex:1"><div style="font-weight:700">{name}</div><div style="font-size:11px;color:#809087">{desc}</div></div><span class="pill">{"Complete" if done else "Ready"}</span></div>',unsafe_allow_html=True)
        st.markdown('</div>',unsafe_allow_html=True)
    st.write("")
    l,r=st.columns([1.25,1])
    with l:
        st.markdown("#### Recent bank activity")
        show=bank_pkr.tail(6)[["date","description","reference","debit","credit"]].copy()
        st.dataframe(show,width="stretch",hide_index=True)
    with r:
        st.markdown("#### Collections needing attention")
        due=ar.copy(); due["balance_due"]=[max(Decimal("0.00"),_decimal(t)-_decimal(p)) for t,p in zip(due.total,due.amount_paid_before_period)]; due["due_date"]=pd.to_datetime(due.due_date,errors="coerce")
        due=due[due.balance_due>0].sort_values("due_date").head(6)
        st.dataframe(due[["invoice_no","party_name","due_date","balance_due","currency"]],width="stretch",hide_index=True)

elif page=="Agent workspace":
    header("Agent workspace", "Four focused agents. One shared ledger. Human approval for risky actions.")

    with st.expander("＋ Upload company finance files", expanded=True):
        st.write("Upload company CSV exports and invoice PDFs. FinanceFlow will detect common column names, normalize recognized files, and run agents automatically.")
        uploaded_files = st.file_uploader(
            "Select company finance files",
            type=["pdf", "csv"],
            accept_multiple_files=True,
            key="finance_uploads",
        )

        st.caption(
            "File names do not have to match FinanceFlow templates. Use descriptive names such as sales invoices, supplier bills, bank statement, vendors or customers. PDF files are saved for document checks."
        )

        if uploaded_files:
            process_uploaded_files(uploaded_files)

        if st.session_state.get("upload_success"):
            st.success("Upload processed and agent workflow completed automatically.")
            st.session_state.upload_success = False

        for item in st.session_state.get("detected_uploads", []):
            st.caption("Detected: " + item)
        for notice in st.session_state.get("upload_notices", []):
            st.warning(notice)
        for error in st.session_state.get("upload_errors", []):
            st.error(error)

    st.markdown('<div class="panel">', unsafe_allow_html=True)
    st.markdown("**Agent orchestration**")
    st.caption("Invoice → Reconciliation → Anomaly Detection → Reporting")
    st.markdown(
        f'<span class="pill">Workspace: {st.session_state.workspace_mode}</span>',
        unsafe_allow_html=True
    )
    st.markdown('</div>', unsafe_allow_html=True)

    agent_info = [
        ("01", "Invoice Agent", "Validates invoice records, totals, dates and duplicates.", "PDF + AP/AR CSV", "Structured invoices · validation checks"),
        ("02", "Reconciliation Agent", "Matches bank activity to invoice records.", "PKR + USD bank statements", "Matched / suggested / unmatched lines"),
        ("03", "Anomaly Agent", "Scores explainable red flags and unusual activity.", "Invoices + bank matches", "Risk score · reason · recommended action"),
        ("04", "Reporting Agent", "Computes cash position, aging and reminder drafts.", "Shared ledger + open invoices", "Cash outlook · aging · email drafts"),
    ]

    for n, name, desc, inp, out in agent_info:
        st.markdown(
            f'<section class="agent-card">'
            f'<div class="agent-card-top">'
            f'<span class="eyebrow">SPECIALIZED AGENT · {n}</span>'
            f'<span class="pill">{"Completed" if results else "Ready"}</span>'
            f'</div>'
            f'<div class="agent-card-title">'
            f'<span class="agent-number">{n}</span>'
            f'<h3>{name}</h3>'
            f'</div>'
            f'<p class="agent-card-description">{desc}</p>'
            f'<div class="agent-card-details">'
            f'<div class="agent-detail"><div class="metric-label">INPUTS</div><b>{inp}</b></div>'
            f'<div class="agent-detail"><div class="metric-label">OUTPUTS</div><b>{out}</b></div>'
            f'</div></section>',
            unsafe_allow_html=True
        )

    if results:
        st.markdown("#### Live activity feed")
        for item in results.get("activity", []):
            st.markdown(
                f'<div style="padding:10px 14px;border-left:3px solid #35a875;'
                f'background:white;margin:6px 0;border-radius:0 10px 10px 0">'
                f'<b>{item.get("agent", "Agent")}</b> '
                f'<span class="subtle">· {item.get("time", "")}</span>'
                f'<div style="font-size:13px">{item.get("message", "")}</div></div>',
                unsafe_allow_html=True
            )

elif page=="Invoices":
    header("Invoice register","A single view of vendor payables and customer receivables.")
    direction=st.segmented_control("Invoice type",["All","Payables","Receivables"],default="All")
    if results and isinstance(results.get("reports", {}).get("invoice_balances"), pd.DataFrame):
        view=results["reports"]["invoice_balances"].copy()
    else:
        view=invoices.copy()
        view["amount_paid"]=view["amount_paid_before_period"].apply(_decimal)
        view["balance_due"]=[max(Decimal("0.00"),_decimal(t)-_decimal(p)) for t,p in zip(view.total,view.amount_paid_before_period)]
    if direction=="Payables": view=view[view.direction=="payable"]
    if direction=="Receivables": view=view[view.direction=="receivable"]
    q=st.text_input("Search invoice, party or invoice number",placeholder="Try Saddar Electronics or FF-INV…")
    if q: view=view[view.astype(str).apply(lambda x:x.str.contains(q,case=False,na=False)).any(axis=1)]
    paid_column = "amount_paid" if "amount_paid" in view.columns else "amount_paid_before_period"
    fx_rate = results.get("reports", {}).get("fx_demo_rate") if results else None
    if fx_rate is None:
        fx_table = data.get("fx", pd.DataFrame()).copy()
        if not fx_table.empty and {"date","from_currency","to_currency","rate"}.issubset(fx_table.columns):
            fx_table["date"] = pd.to_datetime(fx_table["date"], errors="coerce", format="%Y-%m-%d")
            fx_table = fx_table[(fx_table.from_currency=="USD") & (fx_table.to_currency=="PKR") &
                                (fx_table.date<=pd.Timestamp(AS_OF_DATE))].sort_values("date")
            fx_rate = _decimal(fx_table.iloc[-1].rate) if len(fx_table) else None
    def pkr_equivalent(value, currency):
        amount = _decimal(value)
        return amount if currency == "PKR" else amount * fx_rate if fx_rate is not None else None
    view["total_pkr_equivalent"] = [
        pkr_equivalent(value, currency) for value, currency in zip(view.total, view.currency)
    ]
    view["balance_pkr_equivalent"] = [
        pkr_equivalent(value, currency) for value, currency in zip(view.balance_due, view.currency)
    ]
    st.dataframe(view[["invoice_no","party_name","direction","issue_date","due_date","currency",
                       "total","total_pkr_equivalent",paid_column,"balance_due","balance_pkr_equivalent"]],
                 width="stretch",hide_index=True)
    st.caption("USD invoice amounts remain in USD; PKR-equivalent columns use the 30 Nov 2026 demo FX rate.")
    st.caption(f"{len(view)} invoices · amounts remain in their transaction currency.")
    st.markdown("#### Invoice documents")
    pdfdir=Path("data/ap_invoices_pdf")
    if pdfdir.exists():
        for f in sorted(pdfdir.glob("*.pdf")):
            with st.expander(f"▤  {f.name}"):
                st.caption("Sample source document included in the project data bundle.")
                st.download_button("Download PDF",f.read_bytes(),file_name=f.name,mime="application/pdf",key=f.name)

elif page=="Reconciliation":
    header("Bank reconciliation","Explainable matching across the PKR and USD accounts.")
    if results is None:
        st.warning("Run the agents from Dashboard or Agent workspace to generate reconciliation results.")
    else:
        rec=results["reconciliation"]
        a,b,c,d,e=st.columns(5)
        with a: metric("Bank lines",str(len(rec)),"Both currency accounts")
        with b: metric("Matched",str((rec.match_status=="matched").sum()),"Fully matched")
        with c: metric("Partial",str((rec.match_status=="partially_matched").sum()),"Partially settled")
        with d: metric("Suggested",str((rec.match_status=="suggested").sum()),"Human confirmation")
        with e: metric("Unmatched",str((rec.match_status=="unmatched").sum()),"Needs investigation")
        st.dataframe(rec,width="stretch",hide_index=True)
        postings = results.get("reports", {}).get("ledger_postings", pd.DataFrame())
        if isinstance(postings, pd.DataFrame) and not postings.empty:
            st.markdown("#### Proposed ledger postings")
            st.dataframe(postings,width="stretch",hide_index=True)
            st.caption("These are suggestions for review only; FinanceFlow does not post journal entries or move money.")
        fx_postings = results.get("reports", {}).get("fx_postings", pd.DataFrame())
        if isinstance(fx_postings, pd.DataFrame) and not fx_postings.empty:
            st.markdown("#### Realised FX gain / loss (PKR)")
            st.dataframe(fx_postings,width="stretch",hide_index=True)
        st.markdown("#### Reconciliation proof")
        for cur,stmt in [("PKR",bank_pkr),("USD",bank_usd)]:
            if len(stmt):
                opening=_decimal(stmt.balance.iloc[0]) - (_decimal(stmt.credit.iloc[0])- _decimal(stmt.debit.iloc[0]))
                closing=_decimal(stmt.balance.iloc[-1])
                credits=_sum_decimal(stmt.credit); debits=_sum_decimal(stmt.debit)
                st.markdown(f'<div class="panel" style="margin-top:10px"><b>{cur} account</b><div style="display:flex;justify-content:space-between;margin-top:12px"><span>Opening</span><b>{opening:,.2f}</b><span>+ Credits</span><b>{credits:,.2f}</b><span>− Debits</span><b>{debits:,.2f}</b><span>Closing</span><b>{closing:,.2f}</b></div></div>',unsafe_allow_html=True)

elif page=="Anomalies & review":
    header("Anomalies & review","Potential issues are surfaced for a person to decide — never silently blocked.")
    if results is None:
        st.warning("Run all agents to score anomalies.")
    else:
        alerts=results["alerts"]
        if alerts.empty: st.success("No anomalies detected in this run.")
        else:
            for _,a in alerts.iterrows():
                color="#c34d42" if a.level=="high" else "#bd8a34"
                with st.container(border=True):
                    x,y=st.columns([4,1])
                    with x:
                        st.markdown(f"**{a.entity_id} · {a.title}**")
                        st.write(a.explanation)
                        st.caption(f"Rules: {a.rules_hit} · Recommended: {a.recommended_action}")
                    with y:
                        st.markdown(f'<div style="font-size:27px;font-weight:800;color:{color}">{a.risk_score}<span style="font-size:12px"> / 100</span></div>{status_pill(a.level)}',unsafe_allow_html=True)
                        choice=st.selectbox("Review decision",["Pending","Approve","Hold","Dismiss"],key=f"review_{a.entity_id}")
                        if st.button("Save decision",key=f"save_{a.entity_id}"):
                            st.session_state.results["review_decisions"][a.entity_id]=choice
                            stamp=datetime.now().strftime("%H:%M:%S")
                            st.session_state.results["audit"].append({
                                "timestamp": stamp, "agent": "Human Reviewer",
                                "action": "review_decision", "entity_id": str(a.entity_id),
                                "rule_or_prompt": "User-selected review queue decision",
                                "confidence": 1.0, "result": f"Human decision recorded: {choice}."
                            })
                            st.session_state.results["activity"].append({
                                "time": stamp, "agent": "Human Reviewer",
                                "message": f"{a.entity_id}: review decision saved as {choice}."
                            })
                            st.success("Decision saved to this demo session and audit trail.")
        st.caption("Risk levels: 0–29 low · 30–59 medium · 60+ high. This prototype does not move money.")

elif page=="Reports":
    header("Reports & cash outlook","Review agent-generated insights and export a professional PDF report.")
    if results is None:
        st.warning("Run all agents to prepare reports.")
    else:
        rep=results["reports"]
        st.markdown("#### Download your financial report")
        company_name = st.text_input(
            "Company name for the report",
            value=st.session_state.get("report_company_name", "Your Company"),
            key="report_company_name"
        )
        period_cols = st.columns(2)
        with period_cols[0]:
            period_start = st.date_input("Reporting period — start", value=date(AS_OF_DATE.year, 1, 1), key="report_period_start")
        with period_cols[1]:
            period_end = st.date_input("Reporting period — end", value=AS_OF_DATE, key="report_period_end")
        if period_start > period_end:
            st.error("The reporting period start date must be on or before the end date.")
        else:
            period_label = f"{period_start.strftime('%d %b %Y')} – {period_end.strftime('%d %b %Y')}"
            try:
                pdf_bytes = build_financial_report_pdf(
                    company_name.strip() or "Your Company",
                    period_label,
                    st.session_state.workspace_mode,
                    results
                )
                safe_company = re.sub(r"[^A-Za-z0-9_-]+", "_", company_name.strip()) or "Company"
                st.download_button(
                    "⬇ Download financial report (PDF)",
                    data=pdf_bytes,
                    file_name=f"{safe_company}_FinanceFlow_Report_{AS_OF_DATE.isoformat()}.pdf",
                    mime="application/pdf",
                    type="primary",
                    width="stretch"
                )
            except Exception as exc:
                st.error(f"Could not generate the PDF report: {exc}")
        st.caption(f"Balances and aging are calculated as of {AS_OF_DATE.isoformat()} from the loaded records. The selected dates label the report period; they do not change the fixed demo as-of date.")

        st.divider()
        st.markdown("#### Closing bank balances")
        cash_cols=st.columns(3)
        with cash_cols[0]: metric("PKR closing balance",fmt(rep.get("cash_balance_pkr"),"PKR"),"30 Nov 2026")
        with cash_cols[1]: metric("USD closing balance",fmt(rep.get("cash_balance_usd"),"USD"),"30 Nov 2026")
        with cash_cols[2]: metric("USD in PKR",fmt(rep.get("cash_balance_usd_pkr_equivalent"),"PKR"),f"Demo FX rate: {rep.get('fx_demo_rate') or 'Unavailable'}")
        st.markdown("#### Cash-flow statement (actuals)")
        st.dataframe(rep.get("cash_flow_actuals", pd.DataFrame()),width="stretch",hide_index=True)
        st.markdown("#### Weekly cash forecast")
        forecast_currency = st.selectbox("Forecast currency", ["PKR","USD"], key="forecast_currency")
        f=rep["forecast"]
        f=f[f.currency==forecast_currency].sort_values("week")
        if len(f):
            metric_cols=st.columns(3)
            for col, week_no, label in zip(metric_cols,[4,8,13],["4-week projected cash","8-week projected cash","13-week projected cash"]):
                row=f[f.week==week_no]
                value=row.iloc[0]["projected_cash"] if len(row) else None
                with col: metric(label,fmt(value,forecast_currency),f"As of {AS_OF_DATE.isoformat()}")
            chart_data=f.copy()
            chart_data["projected_cash_plot"]=chart_data["projected_cash"].apply(lambda value: float(value) if value is not None else None)
            fig=px.area(chart_data,x="horizon",y="projected_cash_plot",markers=True,labels={"horizon":"Forecast week","projected_cash_plot":f"Projected cash ({forecast_currency})"},color_discrete_sequence=["#26966a"])
            fig.update_layout(height=300,margin=dict(l=0,r=0,t=10,b=0),paper_bgcolor="white",plot_bgcolor="white",yaxis=dict(gridcolor="#edf1ed"),xaxis=dict(showgrid=False))
            st.plotly_chart(fig,width="stretch")
            st.dataframe(f[["week","week_start","week_end","expected_inflows","expected_outflows","projected_cash"]],width="stretch",hide_index=True)
        st.markdown("#### Receivables aging")
        aging=rep["aging"]
        st.dataframe(aging,width="stretch",hide_index=True)
        st.markdown("#### Accounts payable aging")
        st.dataframe(rep.get("ap_aging", pd.DataFrame()),width="stretch",hide_index=True)
        st.markdown("#### Reminder drafts")
        for draft in rep["reminders"]:
            with st.expander(f"{draft['customer']} · {draft['invoice_no']} · {draft['balance']}"):
                st.text_area("Draft email",draft["body"],height=150,key=f"draft_{draft['invoice_no']}")
                st.caption("Draft only — sending requires a human action outside this prototype.")

elif page=="Audit trail":
    header("Audit trail","A transparent record of what each agent checked and why.")
    if results is None:
        st.warning("Run all agents to create an audit trail.")
    else: 
        st.dataframe(pd.DataFrame(results["audit"]),width="stretch",hide_index=True)
        csv=pd.DataFrame(results["audit"]).to_csv(index=False).encode()
        st.download_button("Export audit trail",csv,"financeflow_audit.csv","text/csv",type="primary")
        st.caption("Each record includes agent, action, entity, rule or prompt, confidence and result.")
