"""ProcureAI — Enterprise AI Procurement & Compliance Automation System (Streamlit UI).

Preserves the original Ask, Audit, Review Queue, Evals, and offline demo workflows while adding:
- Business-oriented Overview Dashboard and sidebar workflow navigation
- Schema-anchored procurement CSV ingestion with downloadable templates and isolated RO snapshots
- Offline deterministic policy pre-checks (no API key required)
- Persistent audit history, immutable AI/verifier findings, and append-only human review ledger
- Business-ready Markdown audit reports and formula-safe CSV exports
- Operational monitoring (execution metrics only, strictly separated from labeled Evals)
- Session-isolated storage in Public Demonstration Mode (PROCUREAI_PUBLIC_DEMO=1)

Run: streamlit run app.py
"""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import re
import uuid

import altair as alt
import pandas as pd
import streamlit as st

from agent import config
from agent.db import fetch_all
from agent.verify import ISSUE_TYPES
from services.ingestion import (
    REQUIRED_COLUMNS,
    ingest_dataset,
    run_deterministic_precheck,
    sample_batch_csvs,
    template_csv,
)
from services.metrics import (
    analyze_exposure,
    build_monitoring_snapshot,
    po_lookup_for_dataset,
)
from services.reports import (
    EXECUTION_MODE_LABELS,
    ISSUE_LABELS,
    build_findings_csv,
    build_markdown_report,
)
from services.security import can_run_live_api, redact_secrets
from services.storage import OpsStore, get_store
from services.live_runs import ask_state_for, dataset_run_state, draft_supplier_email, persist_live_run

st.set_page_config(
    page_title="ProcureAI | Procurement Compliance Platform",
    page_icon="📑",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Executive enterprise styling & clean metric wrapping so values never truncate.
st.markdown(
    """
    <style>
      section[data-testid="stSidebar"] { min-width: 245px !important; max-width: 265px !important; border-right: 1px solid #E2E8F0; }
      div.block-container { padding-top: 1.8rem; padding-left: 2rem; padding-right: 2rem; max-width: 1280px; }
      [data-testid="stMetric"] {
        background: #FFFFFF;
        border: 1px solid #E2E8F0;
        border-top: 3px solid #1B365D;
        border-radius: 10px;
        padding: 12px 14px;
        box-shadow: 0 1px 3px rgba(15, 23, 42, 0.05);
      }
      div[data-testid="stMetricValue"] { font-size: clamp(1.05rem, 1.55vw, 1.35rem); font-weight: 700; color: #0F172A !important; line-height: 1.25; white-space: normal !important; overflow: visible !important; text-overflow: clip !important; overflow-wrap: anywhere; }
      div[data-testid="stMetricValue"] > div { overflow: visible !important; text-overflow: clip !important; white-space: normal !important; }
      div[data-testid="stMetricLabel"], div[data-testid="stMetricLabel"] > div, div[data-testid="stMetricLabel"] p { font-size: 0.78rem; font-weight: 600; color: #475569 !important; white-space: normal !important; overflow: visible !important; text-overflow: clip !important; }
      [data-testid="stExpander"], [data-testid="stVerticalBlockBorderWrapper"] {
        background: #FFFFFF;
        border-radius: 10px;
      }
      .procure-hero {
        background: linear-gradient(135deg, #0F172A 0%, #1B365D 55%, #0F766E 100%);
        color: #FFFFFF;
        border-radius: 14px;
        padding: 1.45rem 1.75rem;
        margin-bottom: 1.1rem;
        box-shadow: 0 6px 20px rgba(15, 23, 42, 0.14);
      }
      .procure-hero h2 {
        color: #FFFFFF !important;
        margin: 0 0 0.35rem 0 !important;
        font-size: 1.55rem !important;
        font-weight: 700 !important;
        letter-spacing: -0.02em;
      }
      .procure-hero p {
        color: #E2E8F0 !important;
        margin: 0 0 0.85rem 0;
        font-size: 0.96rem;
        line-height: 1.5;
      }
      .procure-pill-row { display: flex; flex-wrap: wrap; gap: 0.45rem; }
      .procure-pill {
        display: inline-block;
        padding: 0.22rem 0.65rem;
        border-radius: 999px;
        font-size: 0.76rem;
        font-weight: 600;
        background: rgba(255, 255, 255, 0.14);
        border: 1px solid rgba(255, 255, 255, 0.28);
        color: #F8FAFC;
      }
      .mode-badge {
        display: inline-block; padding: 0.22rem 0.65rem; border-radius: 0.35rem;
        font-size: 0.8rem; font-weight: 600; margin-bottom: 0.35rem;
      }
      .badge-demo { background: #E8F1F8; color: #1B365D; border: 1px solid #B7D3E8; }
      .badge-precheck { background: #ECFDF5; color: #047857; border: 1px solid #A7F3D0; }
      .badge-live { background: #FEF3E2; color: #8A4B08; border: 1px solid #F2CFA0; }
      .sidebar-brand { font-size: 1.15rem; font-weight: 800; color: #1B365D; margin-bottom: 0.1rem; }
      .sidebar-sub { font-size: 0.78rem; color: #64748B; margin-bottom: 0.75rem; }
    </style>
    """,
    unsafe_allow_html=True,
)

STATUS_ICON = {"verified": "✅", "amount_mismatch": "⚠️", "not_supported": "❌", "unverifiable": "❔"}
EXEC_BADGE_CLASS = {
    "historical_demo": "badge-demo",
    "deterministic_precheck": "badge-precheck",
    "live": "badge-live",
}
WORKFLOW_LABELS = {
    "audit": "Compliance Audit",
    "precheck": "Offline Pre-Check",
    "ask": "Spend Q&A",
}
RUN_STATUS_LABELS = {
    "completed": "Completed",
    "error": "Error",
    "refusal": "Refused",
    "max_tokens": "Token Limit",
    "budget_exhausted": "Budget Cap Reached",
    "interrupted": "Interrupted",
    "running": "Running",
}
REVIEW_STATUS_LABELS = {
    "pending": "Pending Review",
    "approved": "Approved",
    "rejected": "Rejected",
    "auto_accepted": "Auto-Accepted",
}
VERIFICATION_LABELS = {
    "verified": "Verified",
    "amount_mismatch": "Amount Mismatch",
    "not_supported": "Not Supported",
    "unverifiable": "Unverifiable",
}
SETTING_LABELS = {
    "model": "AI Model",
    "effort": "Reasoning Effort",
    "max_tool_calls": "Max Tool Calls",
    "max_cost_usd": "Max Cost per Run (USD)",
    "max_api_retries": "Max API Retries",
    "api_timeout_s": "API Timeout (s)",
    "review_confidence_threshold": "Review Confidence Threshold",
    "public_demo_mode": "Public Demo Mode",
    "storage_mode": "Session Storage",
}
STORAGE_VALUE_LABELS = {
    "session_isolated_temp_sqlite": "Private demo session",
    "local_persistent_sqlite": "Local workspace database",
}
ERROR_CATEGORY_LABELS = {
    "rate_limit": "API Rate Limit",
    "timeout": "Request Timeout",
    "authentication": "Authentication",
    "network": "Network Error",
    "invalid_response": "Invalid Model Output",
    "api_or_runtime_error": "Runtime Error",
    "validation": "Upload Validation",
    "security": "Security Guardrail",
    "precheck": "Offline Pre-Check",
    "report": "Report Export",
}
NAV_PAGES = [
    "Overview Dashboard",
    "Data Ingestion",
    "Compliance Audit",
    "Ask (Spend Q&A)",
    "Human Review Queue",
    "Audit History",
    "Operational Monitoring",
    "Evaluations",
]

SUPPLIER_ROWS = fetch_all("SELECT supplier_id, name, category FROM suppliers ORDER BY supplier_id")
SUPPLIER_NAMES = {r["supplier_id"]: r["name"] for r in SUPPLIER_ROWS}


# ---------------------------------------------------------------- session & store

ss = st.session_state
if "session_id" not in ss:
    ss.session_id = f"sess_{uuid.uuid4().hex[:12]}"
ss.setdefault("active_dataset_id", "baseline")
ss.setdefault("selected_run_id", None)
ss.setdefault("chat", [])
ss.setdefault("ask_run_state", None)
ss.setdefault("ask_dataset_id", None)
ss.setdefault("reviewer_id", "Procurement Reviewer")

try:
    store: OpsStore = get_store(session_id=ss.session_id)
    store.seed_historical_demo()
except Exception:
    st.error("Operational storage could not be initialized. Check filesystem permissions for the local state directory.")
    st.stop()


def safe_report_downloads(run: dict, findings: list[dict], po_map: dict[str, str] | None, key_prefix: str) -> None:
    """Render Markdown and CSV export buttons with business-friendly failure handling."""
    try:
        md_content = build_markdown_report(run, findings, SUPPLIER_NAMES, po_for_invoice=po_map)
        csv_content = build_findings_csv(findings, SUPPLIER_NAMES)
    except Exception as exc:
        st.error("Audit report generation encountered an error. Operational details were logged.")
        store.log_event("ERROR", "report", f"Report generation failed for {run.get('run_id', '')}: {redact_secrets(str(exc))}", run_id=str(run.get("run_id", "")))
        return
    c1, c2 = st.columns(2)
    c1.download_button(
        "Download Report (.md)",
        md_content,
        file_name=f"{run['run_id']}_report.md",
        mime="text/markdown",
        key=f"{key_prefix}_md_{run['run_id']}",
        width="stretch",
    )
    c2.download_button(
        "Download Findings (.csv)",
        csv_content,
        file_name=f"{run['run_id']}_findings.csv",
        mime="text/csv",
        key=f"{key_prefix}_csv_{run['run_id']}",
        width="stretch",
    )

live_allowed, live_reason = can_run_live_api()
public_demo = config.is_public_demo()


def load_json(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None


def execution_badge_html(execution_mode: str) -> str:
    cls = EXEC_BADGE_CLASS.get(execution_mode, "badge-demo")
    label = EXECUTION_MODE_LABELS.get(execution_mode, execution_mode)
    return f'<span class="mode-badge {cls}">{label}</span>'


def format_utc_ts(ts: str | None) -> str:
    if not ts:
        return "-"
    raw = str(ts).strip().replace("Z", "")
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(raw[:19], fmt)
            return dt.strftime("%b %d, %Y") if fmt == "%Y-%m-%d" else dt.strftime("%b %d, %Y · %H:%M UTC")
        except ValueError:
            continue
    return raw


def format_short_ts(ts: str | None) -> str:
    if not ts:
        return ""
    raw = str(ts).strip().replace("Z", "")
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(raw[:19], fmt).strftime("%b %d, %H:%M")
        except ValueError:
            continue
    return raw[:10]


def format_run_label(run: dict, *, short: bool = False) -> str:
    em = run.get("execution_mode", "")
    mode = run.get("mode", "")
    if em == "historical_demo":
        prefix = "Saved Audit" if mode == "audit" else "Saved Q&A"
    elif em == "deterministic_precheck":
        prefix = "Pre-Check" if short else "Offline Pre-Check"
    elif em == "live":
        prefix = "Live Audit" if mode == "audit" else "Live Q&A"
    else:
        prefix = WORKFLOW_LABELS.get(mode, mode.title())
    if short:
        return prefix
    ts_part = format_short_ts(run.get("started_at"))
    return f"{prefix} ({ts_part})" if ts_part else prefix


def format_model_label(model: str | None, effort: str | None = None) -> str:
    m = (model or "").strip()
    if not m or m == "deterministic-rules-v1":
        return "Deterministic rules (offline)"
    eff = (effort or "").strip()
    if eff and eff.lower() not in ("n/a", "none"):
        return f"{m} ({eff})"
    return m


def render_horizontal_exposure_chart(series: pd.Series, label_title: str, color: str = "#1B365D") -> None:
    """Render an Altair horizontal bar chart with wide label limits so category/supplier names never clip."""
    chart_df = series.reset_index()
    chart_df.columns = [label_title, "Verified Exposure ($)"]
    chart_height = max(210, len(chart_df) * 34 + 40)
    chart = (
        alt.Chart(chart_df)
        .mark_bar(color=color, cornerRadiusEnd=4)
        .encode(
            x=alt.X("Verified Exposure ($):Q", axis=alt.Axis(format="$,.0f", title=None, tickCount=4)),
            y=alt.Y(
                f"{label_title}:N",
                sort="-x",
                axis=alt.Axis(labelLimit=280, title=None),
            ),
            tooltip=[
                alt.Tooltip(f"{label_title}:N", title=label_title),
                alt.Tooltip("Verified Exposure ($):Q", format="$,.2f", title="Verified Exposure"),
            ],
        )
        .properties(height=chart_height, padding={"right": 14})
    )
    st.altair_chart(chart, width="stretch")


def split_audit_brief(text: str) -> tuple[str, str]:
    """Split a long Markdown audit brief into an executive summary and expandable detail sections."""
    cleaned = (text or "").strip()
    if not cleaned:
        return "", ""
    # Split before section 2 ("## 2." or second "## ") so visitors see the summary cleanly without a text wall
    matches = list(re.finditer(r"(?m)^##\s+", cleaned))
    if len(matches) >= 2:
        split_at = matches[1].start()
        return cleaned[:split_at].strip(), cleaned[split_at:].strip()
    if len(cleaned) > 900:
        first_para = cleaned.split("\n\n", 2)
        if len(first_para) >= 2:
            return "\n\n".join(first_para[:2]), "\n\n".join(first_para[2:])
    return cleaned, ""


def dataset_options() -> dict[str, dict]:
    opts = {
        "baseline": {
            "dataset_id": "baseline",
            "label": "Baseline Synthetic Dataset (Granite Ridge Mfg)",
            "ingestion_mode": "baseline_reference",
            "supported_policies": list(ISSUE_TYPES),
            "unsupported_policies": {},
            "db_path": str(config.DB_PATH),
            "row_counts": {
                "suppliers": len(SUPPLIER_ROWS),
                "contracts": fetch_all("SELECT COUNT(*) AS n FROM contracts")[0]["n"],
                "purchase_orders": fetch_all("SELECT COUNT(*) AS n FROM purchase_orders")[0]["n"],
                "invoices": fetch_all("SELECT COUNT(*) AS n FROM invoices")[0]["n"],
                "credits": fetch_all("SELECT COUNT(*) AS n FROM credits")[0]["n"],
            },
        }
    }
    for ds in store.list_datasets():
        if Path(ds["db_path"]).exists():
            opts[ds["dataset_id"]] = ds
    return opts


def describe_event(e: dict) -> tuple[str, str | None]:
    kind = e.get("kind")
    if kind == "tool":
        inp = e.get("input") or {}
        if e["name"] == "run_sql":
            label = f"SQL: {inp.get('purpose') or 'query'}"
            detail = f"```sql\n{inp.get('query', '')}\n```"
        elif e["name"] == "record_finding":
            v = json.loads(e["result"]).get("verification", {}) if not e.get("is_error") else {}
            label = (
                f"{STATUS_ICON.get(v.get('status'), '•')} Finding: "
                f"{ISSUE_LABELS.get(inp.get('issue_type', ''), inp.get('issue_type', ''))} "
                f"{', '.join(inp.get('record_ids') or [])} · {v.get('status', 'error')} "
                f"${(v.get('computed_amount_usd') or 0):,.2f}"
            )
            detail = inp.get("evidence")
        else:
            label = f"Tool: {e['name']}({', '.join(f'{k}={v}' for k, v in inp.items())})"
            detail = None
        if e.get("is_error"):
            label = "Error: " + label
            detail = str(e.get("result", ""))[:500]
        return label, detail
    if kind == "thinking":
        txt = (e.get("text") or "").strip()
        return ("Reasoning: " + txt.split("\n")[0][:120], txt) if txt else ("", None)
    if kind == "precheck":
        pol = ISSUE_LABELS.get(e.get("policy", ""), e.get("policy", ""))
        return f"Deterministic check: {pol} ({e.get('checked_records', 0)} records evaluated)", None
    return "", None


def render_trace(trace: list[dict], container) -> None:
    if not trace:
        container.caption("No trace events recorded for this run.")
        return
    for e in trace:
        label, detail = describe_event(e)
        if not label:
            continue
        if detail:
            with container.expander(label):
                st.markdown(detail)
        else:
            container.markdown(f"- {label}")


def run_meta(r: dict) -> str:
    status_label = RUN_STATUS_LABELS.get(r.get("status", ""), r.get("status", ""))
    return (
        f"{r.get('findings_count', len(r.get('findings', [])))} findings · "
        f"{r.get('tool_calls', 0)} tool calls · {r.get('turns', 0)} turns · "
        f"${float(r.get('cost_usd') or 0.0):.2f} · {r.get('duration_s', 0)}s · {status_label}"
    )


def live_run(fn, status_label: str, **kwargs) -> dict:
    with st.status(status_label, expanded=True) as box:
        def on_event(e):
            label, detail = describe_event(e)
            if label:
                if detail:
                    with box.expander(label):
                        st.markdown(detail)
                else:
                    box.markdown(f"- {label}")
        res = fn(on_event=on_event, **kwargs).to_dict()
        box.update(
            label=f"Done: {run_meta(res)}",
            state="complete" if res["status"] != "error" else "error",
            expanded=False,
        )
    return res


def findings_dataframe(findings: list[dict]) -> pd.DataFrame:
    return pd.DataFrame([
        {
            "ID": f["finding_id"],
            "Policy": ISSUE_LABELS.get(f["issue_type"], f["issue_type"]),
            "Supplier": SUPPLIER_NAMES.get(f["supplier_id"], f["supplier_id"]),
            "Records": ", ".join(f["record_ids"]),
            "Claimed ($)": float(f["amount_at_risk_usd"]),
            "Verified ($)": (
                None if f["verification"]["computed_amount_usd"] is None
                else float(f["verification"]["computed_amount_usd"])
            ),
            "Verification": f"{STATUS_ICON.get(f['verification']['status'], '')} {VERIFICATION_LABELS.get(f['verification']['status'], f['verification']['status'])}",
            "Review": REVIEW_STATUS_LABELS.get(f.get("review_status", ""), f.get("review_status", "")),
            "Confidence": f["confidence"],
            "Evidence": f["evidence"],
        }
        for f in findings
    ])


# ---------------------------------------------------------------- sidebar

with st.sidebar:
    st.markdown(
        '<div class="sidebar-brand">ProcureAI</div>'
        '<div class="sidebar-sub">Procurement Contract-Compliance Agent</div>',
        unsafe_allow_html=True,
    )

    page = st.radio("Workspace", NAV_PAGES, label_visibility="collapsed")
    st.divider()

    # Server-enforced execution mode control (UI cannot override server-side live restriction)
    if public_demo:
        live_enabled = False
        st.markdown('<span class="mode-badge badge-demo">Public Demo · Private Session</span>', unsafe_allow_html=True)
        st.caption("Live Claude API calls are disabled in this public demo. Offline policy pre-checks, CSV validation, saved AI audits, review decisions, and reports are ready to use.")
    elif not live_allowed:
        live_enabled = False
        st.markdown('<span class="mode-badge badge-demo">Offline / Demo Mode</span>', unsafe_allow_html=True)
        st.caption(live_reason)
    else:
        demo_toggle = st.toggle(
            "Offline / Demo mode",
            value=False,
            help="Switch off to run live Claude API audits and Q&A using your local ANTHROPIC_API_KEY.",
        )
        live_enabled = not demo_toggle
        if live_enabled:
            st.markdown('<span class="mode-badge badge-live">Private Live AI Mode</span>', unsafe_allow_html=True)
        else:
            st.markdown('<span class="mode-badge badge-demo">Offline / Demo Mode</span>', unsafe_allow_html=True)

    # Clear live chat state when toggling between live and demo so sessions never share mutable chat state
    if ss.get("live_enabled") != live_enabled:
        ss.chat = []
        ss.ask_run_state = None
        ss.ask_dataset_id = None
        ss.live_enabled = live_enabled

    st.divider()
    storage_label = "Private demo session" if store.is_session_isolated else "Local workspace database"
    st.markdown(
        f"**Model** `{format_model_label(config.MODEL, config.EFFORT)}`\n\n"
        f"**Budgets** {config.MAX_TOOL_CALLS} tools · ${config.MAX_COST_USD:.2f}/run\n\n"
        f"**Audit date** {format_utc_ts(config.AS_OF_DATE)}\n\n"
        f"**Storage** {storage_label}"
    )
    st.divider()
    st.markdown("**Built by Francesca Djoufack**")
    st.markdown(
        "- [GitHub Profile](https://github.com/FrannyBrave)\n"
        "- [Repository & Docs](https://github.com/FrannyBrave/procure.ai)\n"
        "- [Email](mailto:winniebrave9@gmail.com)"
    )
    st.caption("Synthetic data only. Do not upload real or confidential procurement records.")


datasets = dataset_options()
if ss.active_dataset_id not in datasets:
    ss.active_dataset_id = "baseline"
active_ds = datasets[ss.active_dataset_id]


# ---------------------------------------------------------------- Page 1: Overview Dashboard

if page == "Overview Dashboard":
    st.markdown(
        """
        <div class="procure-hero">
            <h2>ProcureAI: Executive Compliance Overview</h2>
            <p>
                For procurement and AP teams: catches purchase orders and invoices that drift from contract terms
                before money goes out the door. Every dollar figure is independently re-verified in Python, and
                uncertain items route straight to a human review queue.
            </p>
            <div class="procure-pill-row">
                <span class="procure-pill">6 Contract Policies</span>
                <span class="procure-pill">Python-Verified Dollar Amounts</span>
                <span class="procure-pill">Read-Only Database Boundary</span>
                <span class="procure-pill">Immutable Human Review Queue</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.caption(
        "Detected compliance exposure represents verified dollars at risk on synthetic baseline data, not automatically recovered cash."
    )

    all_runs = store.list_runs(limit=100)
    audit_runs = [r for r in all_runs if r["mode"] in ("audit", "precheck")]
    latest = audit_runs[0] if audit_runs else None
    latest_findings = store.get_findings_for_run(latest["run_id"]) if latest else []
    pending_count = sum(1 for f in latest_findings if f["review_status"] == "pending")
    approved_count = sum(1 for f in latest_findings if f["review_status"] == "approved")

    if latest:
        st.markdown(execution_badge_html(latest["execution_mode"]), unsafe_allow_html=True)
        st.caption(f"Latest compliance run: **{format_run_label(latest)}** on **{latest['dataset_label']}** ({format_utc_ts(latest['started_at'])})")

    latest_exp = analyze_exposure(
        latest_findings,
        po_for_invoice=po_lookup_for_dataset(
            Path(datasets[latest["dataset_id"]]["db_path"]) if latest and latest["dataset_id"] in datasets else config.DB_PATH,
            authorized_dir=store.uploads_dir,
        ),
    )

    k1, k2, k3, k4 = st.columns([1.45, 0.9, 1.15, 1.1])
    k1.metric("Verified Exposure", f"${latest_exp['deduplicated_exposure_usd']:,.2f}" if latest else "$0.00")
    k2.metric("Findings", len(latest_findings))
    k3.metric("Pending Review", pending_count, delta=f"{approved_count} approved" if approved_count else None)
    k4.metric("Recorded Runs", len(all_runs))
    if latest_exp["overlap_count"] > 0:
        st.caption(
            f"Conservative overlap-adjusted estimate shown (${latest_exp['deduplicated_exposure_usd']:,.2f}; "
            f"not exact deduplication); gross sum across findings is ${latest_exp['gross_verified_exposure_usd']:,.2f} "
            f"({latest_exp['overlap_count']} overlapping group(s))."
        )

    if latest and latest_findings:
        df = findings_dataframe(latest_findings)
        left, right = st.columns(2)
        with left:
            st.markdown("#### Exposure by Policy")
            by_policy = df.groupby("Policy")["Verified ($)"].sum().sort_values(ascending=False)
            render_horizontal_exposure_chart(by_policy, "Policy", color="#1B365D")
        with right:
            st.markdown("#### Exposure by Supplier")
            by_supplier = df.groupby("Supplier")["Verified ($)"].sum().sort_values(ascending=False)
            render_horizontal_exposure_chart(by_supplier, "Supplier", color="#0F766E")

    st.subheader("Recent Runs")
    if all_runs:
        hist_df = pd.DataFrame([
            {
                "Run": format_run_label(r),
                "Execution Mode": EXECUTION_MODE_LABELS.get(r["execution_mode"], r["execution_mode"]),
                "Workflow": WORKFLOW_LABELS.get(r["mode"], r["mode"]),
                "Dataset": r["dataset_label"],
                "Status": RUN_STATUS_LABELS.get(r["status"], r["status"]),
                "Findings": r["findings_count"],
                "Verified Exposure": r["verified_exposure_usd"],
                "API Cost": r["cost_usd"],
                "Started": format_utc_ts(r["started_at"]),
            }
            for r in all_runs[:10]
        ])
        st.dataframe(
            hist_df,
            hide_index=True,
            width="stretch",
            column_config={
                "Verified Exposure": st.column_config.NumberColumn(format="$%.2f"),
                "API Cost": st.column_config.NumberColumn(format="$%.4f"),
            },
        )
    else:
        st.info("No audit runs recorded yet. Visit Data Ingestion or Compliance Audit to start.")


# ---------------------------------------------------------------- Page 2: Data Ingestion

elif page == "Data Ingestion":
    st.header("Validated Procurement Data Ingestion")
    st.caption(
        "Upload schema-compatible transactional CSVs anchored to the existing supplier (`S01`–`S15`) and "
        "contract (`C01`–`C10`) catalog. Validated uploads build an isolated read-only SQLite snapshot without "
        "modifying the baseline dataset or touching evaluation answer keys."
    )
    st.info(
        "**Synthetic data only:** Do not upload real or confidential procurement records. "
        "Schema validation ensures structural and referential compatibility with the deterministic verifier, "
        "not guaranteed perfection in compliance detection on arbitrary real-world edge cases."
    )

    with st.expander("Supported Schemas, Relational Rules & Templates", expanded=False):
        st.markdown(
            "- **Full transactional batch** (`purchase_orders.csv` + `invoices.csv` + `credits.csv`): enables all 6 policies.\n"
            "- **PO + Invoices batch** (without `credits.csv`): enables 5 policies (Missed rebate excluded).\n"
            "- **Purchase Orders only**: enables 3 PO policies (Price above contract, Off-contract spend, Expired contract).\n"
            "- **Invoices only**: validated against baseline POs; enables Invoice ≠ PO and Duplicate invoice.\n"
            "- **Limits:** Max 5.0 MB and 10,000 rows per file. All free-text fields are treated strictly as untrusted data."
        )
        tcols = st.columns(3)
        for col, tname in zip(tcols, ("purchase_orders", "invoices", "credits")):
            col.download_button(
                f"Download {tname.replace('_', ' ')} template",
                template_csv(tname),
                file_name=f"{tname}_template.csv",
                mime="text/csv",
                width="stretch",
            )
            col.caption("Columns: `" + "`, `".join(REQUIRED_COLUMNS[tname]) + "`")

    st.subheader("Option 1: Load Built-In Synthetic Sample Batch")
    sample_csvs = sample_batch_csvs()
    if st.button("Load Synthetic Sample Batch & Build Snapshot", type="primary", width="stretch"):
        desc, errs, warns = ingest_dataset(
            store.uploads_dir,
            label="Synthetic Sample Batch (8 POs, 9 Invoices, 1 Credit)",
            po_bytes=sample_csvs["purchase_orders"].encode("utf-8"),
            inv_bytes=sample_csvs["invoices"].encode("utf-8"),
            cr_bytes=sample_csvs["credits"].encode("utf-8"),
            filenames={
                "purchase_orders": "sample_purchase_orders.csv",
                "invoices": "sample_invoices.csv",
                "credits": "sample_credits.csv",
            },
        )
        if errs:
            for e in errs:
                st.error(e)
        elif desc:
            store.register_dataset(desc)
            store.log_event("INFO", "validation", f"Ingested synthetic sample batch {desc['dataset_id']}", details={"row_counts": desc["row_counts"]})
            ss.active_dataset_id = desc["dataset_id"]
            st.success(f"Validated and built isolated read-only snapshot `{desc['dataset_id']}`.")
            st.rerun()
    d1, d2, d3 = st.columns(3)
    d1.download_button("POs CSV", sample_csvs["purchase_orders"], "sample_purchase_orders.csv", "text/csv", width="stretch")
    d2.download_button("Invoices CSV", sample_csvs["invoices"], "sample_invoices.csv", "text/csv", width="stretch")
    d3.download_button("Credits CSV", sample_csvs["credits"], "sample_credits.csv", "text/csv", width="stretch")

    st.divider()
    st.subheader("Option 2: Upload Custom Synthetic CSV Files")
    with st.form("csv_upload_form"):
        batch_label = st.text_input("Batch label", value="Uploaded Synthetic Batch", max_chars=80)
        u1, u2, u3 = st.columns(3)
        po_file = u1.file_uploader("purchase_orders.csv", type=["csv"])
        inv_file = u2.file_uploader("invoices.csv", type=["csv"])
        cr_file = u3.file_uploader("credits.csv (optional)", type=["csv"])
        submitted = st.form_submit_button("Validate & Create Isolated Snapshot", type="primary", width="stretch")

    if submitted:
        desc, errs, warns = ingest_dataset(
            store.uploads_dir,
            label=batch_label,
            po_bytes=po_file.getvalue() if po_file else None,
            inv_bytes=inv_file.getvalue() if inv_file else None,
            cr_bytes=cr_file.getvalue() if cr_file else None,
            filenames={
                "purchase_orders": po_file.name if po_file else "",
                "invoices": inv_file.name if inv_file else "",
                "credits": cr_file.name if cr_file else "",
            },
        )
        for w in warns:
            st.warning(w)
        if errs:
            noun = "error" if len(errs) == 1 else "errors"
            store.log_event("WARNING", "validation", f"Rejected upload ({len(errs)} validation {noun})")
            st.error(f"Validation failed with {len(errs)} {noun}. No snapshot was created.")
            for e in errs[:20]:
                st.markdown(f"- {e}")
        elif desc:
            store.register_dataset(desc)
            store.log_event(
                "INFO", "validation", f"Created isolated snapshot {desc['dataset_id']}",
                details={"ingestion_mode": desc["ingestion_mode"], "row_counts": desc["row_counts"]},
            )
            ss.active_dataset_id = desc["dataset_id"]
            st.success(f"Snapshot `{desc['dataset_id']}` created (read-only) with {len(desc['supported_policies'])} supported policies.")
            st.rerun()

    st.divider()
    st.subheader("Available Datasets & Quick Pre-Check")
    datasets = dataset_options()
    ds_keys = list(datasets.keys())
    selected_ds_id = st.selectbox(
        "Active dataset for Audit & Pre-Check",
        options=ds_keys,
        index=ds_keys.index(ss.active_dataset_id) if ss.active_dataset_id in ds_keys else 0,
        format_func=lambda k: f"{datasets[k]['label']} ({k})",
    )
    ss.active_dataset_id = selected_ds_id
    cur_ds = datasets[selected_ds_id]

    c1, c2, c3 = st.columns(3)
    rc = cur_ds["row_counts"]
    c1.metric("Purchase Orders", rc.get("purchase_orders", 0))
    c2.metric("Invoices", rc.get("invoices", 0))
    c3.metric("Credits", rc.get("credits", 0))
    st.markdown("**Supported policies:** " + ", ".join(ISSUE_LABELS[p] for p in cur_ds["supported_policies"]))
    if cur_ds.get("unsupported_policies"):
        st.caption(
            "Unavailable for this batch: "
            + " · ".join(f"{ISSUE_LABELS.get(k, k)} ({v})" for k, v in cur_ds["unsupported_policies"].items())
        )

    if st.button("Run Offline Deterministic Policy Pre-Check on Active Dataset", type="primary", width="stretch"):
        try:
            res = run_deterministic_precheck(
                Path(cur_ds["db_path"]),
                dataset_id=cur_ds["dataset_id"],
                dataset_label=cur_ds["label"],
                supported_policies=cur_ds["supported_policies"],
                authorized_dir=store.uploads_dir,
            )
            store.save_run(
                res,
                execution_mode="deterministic_precheck",
                dataset_id=cur_ds["dataset_id"],
                dataset_label=cur_ds["label"],
                audit_scope=res["audit_scope"],
                scope_records_count=res["scope_records_count"],
                evaluated_records_count=res["evaluated_records_count"],
                evaluated_records_note=res["evaluated_records_note"],
            )
            store.log_event("INFO", "precheck", f"Completed deterministic pre-check {res['run_id']}", run_id=res["run_id"])
            ss.selected_run_id = res["run_id"]
            st.success(
                f"Offline deterministic pre-check `{res['run_id']}` completed: "
                f"{len(res['findings'])} verified finding(s) found. Open **Compliance Audit** or **Human Review Queue** to inspect."
            )
        except Exception as exc:
            store.log_event("ERROR", "precheck", f"Pre-check failed: {redact_secrets(str(exc))}")
            st.error("Deterministic pre-check could not complete. Please verify the selected dataset and retry.")


# ---------------------------------------------------------------- Page 3: Compliance Audit

elif page == "Compliance Audit":
    st.header("Compliance Audit Workbench")
    st.caption(
        "Configure an audit scope over the baseline or an uploaded read-only snapshot, run an offline "
        "deterministic policy pre-check (no API key needed) or a live Claude AI audit, and export reports."
    )

    datasets = dataset_options()
    ds_keys = list(datasets.keys())
    ds_id = st.selectbox(
        "Target dataset",
        options=ds_keys,
        index=ds_keys.index(ss.active_dataset_id) if ss.active_dataset_id in ds_keys else 0,
        format_func=lambda k: f"{datasets[k]['label']} ({k})",
    )
    ss.active_dataset_id = ds_id
    target_ds = datasets[ds_id]

    with st.expander("Audit Scope & Policy Configuration", expanded=True):
        sc1, sc2 = st.columns(2)
        selected_policies = sc1.multiselect(
            "Policies to evaluate (limited to dataset-compatible policies)",
            options=target_ds["supported_policies"],
            default=target_ds["supported_policies"],
            format_func=lambda t: ISSUE_LABELS.get(t, t),
        )
        selected_suppliers = sc2.multiselect(
            "Optional supplier filter (leave empty for all suppliers)",
            options=[r["supplier_id"] for r in SUPPLIER_ROWS],
            format_func=lambda sid: f"{sid}: {SUPPLIER_NAMES.get(sid, sid)}",
        )
        d1, d2 = st.columns(2)
        date_from = d1.text_input("Optional start date (YYYY-MM-DD)", value="")
        date_to = d2.text_input("Optional end date (YYYY-MM-DD)", value="")

    act1, act2 = st.columns(2)
    run_precheck_clicked = act1.button(
        "Run Offline Pre-Check",
        type="primary",
        disabled=not selected_policies,
        help="Runs deterministic compliance rules offline (no API key required).",
        width="stretch",
    )
    run_live_clicked = act2.button(
        "Run Live Claude Audit",
        type="secondary",
        disabled=(not live_enabled or not selected_policies),
        help="Disabled in the public demo to avoid paid API calls." if not live_enabled else "Calls the Claude API.",
        width="stretch",
    )
    if not live_enabled:
        act2.caption("Disabled in the public demo to avoid paid API calls. The saved run below shows a real Claude audit.")

    if run_precheck_clicked:
        try:
            res = run_deterministic_precheck(
                Path(target_ds["db_path"]),
                dataset_id=target_ds["dataset_id"],
                dataset_label=target_ds["label"],
                issue_types=selected_policies,
                supplier_ids=selected_suppliers or None,
                date_from=date_from.strip(),
                date_to=date_to.strip(),
                supported_policies=target_ds["supported_policies"],
                authorized_dir=store.uploads_dir,
            )
            store.save_run(
                res,
                execution_mode="deterministic_precheck",
                dataset_id=target_ds["dataset_id"],
                dataset_label=target_ds["label"],
                audit_scope=res["audit_scope"],
                scope_records_count=res["scope_records_count"],
                evaluated_records_count=res["evaluated_records_count"],
                evaluated_records_note=res["evaluated_records_note"],
            )
            store.log_event("INFO", "precheck", f"Completed deterministic pre-check {res['run_id']}", run_id=res["run_id"])
            ss.selected_run_id = res["run_id"]
            st.rerun()
        except Exception as exc:
            store.log_event("ERROR", "precheck", f"Scoped pre-check failed: {redact_secrets(str(exc))}")
            st.error("Deterministic pre-check failed. Please check the selected scope/dates and try again.")

    if run_live_clicked:
        allowed_now, reason_now = can_run_live_api()
        if not allowed_now:
            st.error(reason_now)
        else:
            from agent.loop import run_audit
            rstate = dataset_run_state(store, target_ds, allowed_issue_types=selected_policies)
            try:
                res = live_run(
                    run_audit,
                    "Running live Claude compliance audit…",
                    state=rstate,
                    issue_types=selected_policies,
                    supplier_ids=selected_suppliers or None,
                    date_from=date_from.strip(),
                    date_to=date_to.strip(),
                    dataset_id=target_ds["dataset_id"],
                )
                persist_live_run(store, res, target_ds)
                ss.selected_run_id = res["run_id"]
                st.rerun()
            except PermissionError as exc:
                st.error(str(exc))
                store.log_event("WARNING", "security", f"Blocked unauthorized live audit attempt: {exc}")
            except ValueError:
                st.error("Invalid scope date. Use YYYY-MM-DD.")

    st.divider()
    audit_runs = [r for r in store.list_runs(limit=100) if r["mode"] in ("audit", "precheck")]
    if not audit_runs:
        st.info("No audit or pre-check runs recorded yet.")
    else:
        run_ids = [r["run_id"] for r in audit_runs]
        default_idx = run_ids.index(ss.selected_run_id) if ss.selected_run_id in run_ids else 0
        chosen_id = st.selectbox(
            "Inspect run",
            options=run_ids,
            index=default_idx,
            format_func=lambda rid: next(
                f"{format_run_label(r)} · {EXECUTION_MODE_LABELS.get(r['execution_mode'], r['execution_mode'])} · {r['dataset_label']}"
                for r in audit_runs if r["run_id"] == rid
            ),
        )
        ss.selected_run_id = chosen_id
        run = store.get_run(chosen_id)
        findings = store.get_findings_for_run(chosen_id)
        run_po_map = po_lookup_for_dataset(
            Path(datasets[run["dataset_id"]]["db_path"]) if run["dataset_id"] in datasets else config.DB_PATH,
            authorized_dir=store.uploads_dir,
        )
        run_exp = analyze_exposure(findings, po_for_invoice=run_po_map)

        st.markdown(execution_badge_html(run["execution_mode"]), unsafe_allow_html=True)
        if run["status"] != "completed":
            st.warning(
                f"Incomplete run ({RUN_STATUS_LABELS.get(run['status'], run['status'])}): any verified partial findings below were preserved. "
                f"{run.get('error_message') or ''}"
            )
        st.caption(run["evaluated_records_note"])

        m1, m2, m3, m4 = st.columns([0.9, 1.45, 1.1, 1.0])
        m1.metric("Findings", run["findings_count"])
        m2.metric("Verified Exposure", f"${run_exp['deduplicated_exposure_usd']:,.2f}")
        m3.metric("Escalated", run["escalated_count"])
        m4.metric("API Cost", f"${run['cost_usd']:.2f}")
        st.caption(
            f"Duration: {run['duration_s']}s · Tool calls: {run['tool_calls']} · Turns: {run['turns']} · "
            f"Status: {RUN_STATUS_LABELS.get(run['status'], run['status'])} · Gross findings sum: ${run_exp['gross_verified_exposure_usd']:,.2f}"
        )
        if run_exp["overlap_count"] > 0:
            st.info(run_exp["methodology_note"])

        safe_report_downloads(run, findings, run_po_map, key_prefix="audit")

        if findings:
            df = findings_dataframe(findings)
            left, right = st.columns(2)
            with left:
                st.markdown("**Verified exposure by policy**")
                render_horizontal_exposure_chart(df.groupby("Policy")["Verified ($)"].sum().sort_values(ascending=False), "Policy", color="#1B365D")
            with right:
                st.markdown("**Verified exposure by supplier**")
                render_horizontal_exposure_chart(df.groupby("Supplier")["Verified ($)"].sum().sort_values(ascending=False), "Supplier", color="#0F766E")
            st.dataframe(
                df,
                hide_index=True,
                width="stretch",
                column_config={
                    "Claimed ($)": st.column_config.NumberColumn(format="$%.2f"),
                    "Verified ($)": st.column_config.NumberColumn(format="$%.2f"),
                },
            )
        else:
            st.success("No compliance issues found within the selected scope.")

        st.markdown("---")
        brief_summary, brief_details = split_audit_brief(run["final_text"] or run["error_message"] or "")
        if brief_summary:
            with st.container(border=True):
                st.markdown(brief_summary)
        if brief_details:
            with st.expander("Read Full Audit Brief, Breakdown & Recommended Actions", expanded=False):
                st.markdown(brief_details)
        with st.expander(f"Execution Trace ({run_meta(run)})", expanded=False):
            render_trace(run["trace"], st)


# ---------------------------------------------------------------- Page 4: Ask (Spend Q&A)

elif page == "Ask (Spend Q&A)":
    st.header("Ask: Procurement Spend & Contract Q&A")
    st.caption("Ask open-ended questions backed by SQL evidence, contract citations, and deterministic verification.")

    examples = [
        "Which supplier has been charged the most above contract price, and on which POs?",
        "Are any contracts we still buy against already expired?",
        "Did Northline Polymers pay the volume rebates they owe us?",
    ]

    if not live_enabled:
        st.markdown(execution_badge_html("historical_demo"), unsafe_allow_html=True)
        ask_runs = store.list_runs(execution_mode="historical_demo", mode="ask", limit=5)
        saved = ask_runs[0] if ask_runs else load_json(config.RESULTS_DIR / "demo_ask.json")
        if saved:
            st.info(
                "Replaying a saved historical Claude Q&A session. Live Q&A requires Private Live AI mode "
                "with a local ANTHROPIC_API_KEY."
            )
            with st.chat_message("user"):
                st.markdown((saved.get("task") or examples[0]).split("\n\n")[0])
            with st.chat_message("assistant"):
                with st.expander(f"Agent steps · {run_meta(saved)}"):
                    render_trace(saved.get("trace", []), st)
                st.markdown(saved.get("final_text", ""))
        else:
            st.warning("No saved demo Q&A run found in results/demo_ask.json.")
    else:
        st.markdown(execution_badge_html("live"), unsafe_allow_html=True)
        for turn in ss.chat:
            with st.chat_message("user"):
                st.markdown(turn["q"])
            with st.chat_message("assistant"):
                with st.expander(f"Agent steps · {turn['meta']}"):
                    render_trace(turn["trace"], st)
                st.markdown(turn["answer"])
        cols = st.columns(len(examples))
        clicked = next((ex for c, ex in zip(cols, examples) if c.button(ex, width="stretch")), None)
        question = st.chat_input("Ask the procurement compliance agent…") or clicked
        if question:
            allowed_now, reason_now = can_run_live_api()
            if not allowed_now:
                st.error(reason_now)
            else:
                from agent.loop import run_ask
                ask_state, was_reset = ask_state_for(store, active_ds, ss.ask_run_state, ss.ask_dataset_id)
                if was_reset and ss.chat:
                    ss.chat = []   # findings context from another dataset is never carried over
                ss.ask_run_state, ss.ask_dataset_id = ask_state, active_ds["dataset_id"]
                with st.chat_message("user"):
                    st.markdown(question)
                with st.chat_message("assistant"):
                    res = live_run(
                        run_ask,
                        "Analyzing procurement records…",
                        question=question,
                        state=ask_state,
                        dataset_id=active_ds["dataset_id"],
                    )
                    st.markdown(res["final_text"] or res["error"])
                persist_live_run(store, res, active_ds)
                ss.chat.append({
                    "q": question,
                    "answer": res["final_text"] or res["error"],
                    "trace": res["trace"],
                    "meta": run_meta(res),
                })


# ---------------------------------------------------------------- Page 5: Human Review Queue

elif page == "Human Review Queue":
    st.header("Human Review Queue")
    st.caption(
        "Review escalated or verified findings, record Approve/Reject decisions with supporting notes, "
        "and preserve a complete append-only audit trail. Original AI findings and deterministic verification "
        "results are immutable and never overwritten."
    )

    runs_with_findings = [r for r in store.list_runs(limit=100) if r["findings_count"] > 0]
    if not runs_with_findings:
        st.info("No runs with findings yet. Run an offline pre-check or load demo history first.")
    else:
        rids = [r["run_id"] for r in runs_with_findings]
        findings_by_rid = store.get_all_findings_by_run(rids)
        pending_by_rid = {
            rid: sum(1 for f in findings_by_rid.get(rid, []) if f["review_status"] == "pending" or f["needs_review"])
            for rid in rids
        }
        runs_with_pending = [rid for rid in rids if pending_by_rid.get(rid, 0) > 0]

        # Default to the run that has pending review items (e.g., saved baseline audit with F-026)
        # so visitors land directly on an actionable queue rather than an empty pre-check queue.
        if ss.get("review_queue_run_id") in rids:
            default_rid = ss["review_queue_run_id"]
        elif ss.selected_run_id in rids and pending_by_rid.get(ss.selected_run_id, 0) > 0:
            default_rid = ss.selected_run_id
        elif runs_with_pending:
            default_rid = runs_with_pending[0]
        else:
            default_rid = rids[0]

        idx = rids.index(default_rid)
        c_run, c_rev = st.columns([3, 2])
        chosen_run_id = c_run.selectbox(
            "Select run to review",
            options=rids,
            index=idx,
            format_func=lambda rid: next(
                f"{format_run_label(r)} · {r['findings_count']} findings"
                + (f" · {pending_by_rid[rid]} needs review" if pending_by_rid.get(rid, 0) else " · 0 pending")
                for r in runs_with_findings if r["run_id"] == rid
            ),
        )
        ss["review_queue_run_id"] = chosen_run_id
        ss.selected_run_id = chosen_run_id
        reviewer_id = c_rev.text_input(
            "Reviewer identifier (self-declared, not SSO)",
            value=ss.reviewer_id,
            max_chars=80,
            help="Self-declared name or initials stored in the append-only decision log; no authentication system is active.",
        )
        ss.reviewer_id = reviewer_id

        run = store.get_run(chosen_run_id)
        findings = store.get_findings_for_run(chosen_run_id)
        st.markdown(execution_badge_html(run["execution_mode"]), unsafe_allow_html=True)

        filt = st.radio(
            "Filter findings",
            ["Needs review", "Pending only", "All findings"],
            horizontal=True,
        )
        if filt == "Needs review":
            queue = [f for f in findings if f["needs_review"]]
        elif filt == "Pending only":
            queue = [f for f in findings if f["review_status"] == "pending"]
        else:
            queue = findings

        approved = sum(1 for f in findings if f["review_status"] == "approved")
        rejected = sum(1 for f in findings if f["review_status"] == "rejected")
        pending = sum(1 for f in findings if f["review_status"] == "pending")
        auto_acc = sum(1 for f in findings if f["review_status"] == "auto_accepted")
        st.markdown(
            f"**{len(queue)}** shown · **{approved}** approved · **{rejected}** rejected · "
            f"**{pending}** pending · **{auto_acc}** auto-accepted"
        )

        ex1, ex2 = st.columns(2)
        ex1.download_button(
            "Export Reviewed Findings (.csv)",
            build_findings_csv(findings, SUPPLIER_NAMES),
            file_name=f"{chosen_run_id}_reviewed_findings.csv",
            mime="text/csv",
            width="stretch",
        )
        ex2.download_button(
            "Export Audit Report (.md)",
            build_markdown_report(run, findings, SUPPLIER_NAMES),
            file_name=f"{chosen_run_id}_report.md",
            mime="text/markdown",
            width="stretch",
        )

        if not queue:
            other_pending = [
                format_run_label(r)
                for r in runs_with_findings
                if r["run_id"] != chosen_run_id and pending_by_rid.get(r["run_id"], 0) > 0
            ]
            if other_pending:
                st.info(
                    f"No escalated findings in this run. Select **{other_pending[0]}** above to inspect "
                    "items awaiting human review, or switch to **All findings** to view auto-accepted items."
                )
            else:
                st.success("No findings match this filter. Switch to 'All findings' to inspect auto-accepted items.")

        for f in queue:
            v = f["verification"]
            sname = SUPPLIER_NAMES.get(f["supplier_id"], f["supplier_id"])
            v_amt = "N/A" if v["computed_amount_usd"] is None else f"${v['computed_amount_usd']:,.2f}"
            with st.container(border=True):
                left, right = st.columns([3, 2])
                with left:
                    st.markdown(
                        f"**{f['finding_id']} · {ISSUE_LABELS.get(f['issue_type'], f['issue_type'])}** · "
                        f"{sname} · `{', '.join(f['record_ids'])}`"
                    )
                    st.markdown(
                        f"Original Verification: {STATUS_ICON.get(v['status'], '')} **{VERIFICATION_LABELS.get(v['status'], v['status'])}** · "
                        f"Verified **{v_amt}** (Claimed ${f['amount_at_risk_usd']:,.2f}) · "
                        f"Confidence `{f['confidence']:.2f}` · Initial: {REVIEW_STATUS_LABELS.get(f['initial_review_status'], f['initial_review_status'])}"
                    )
                    st.markdown(f"> {f['evidence']}")
                    if f.get("contract_clause"):
                        st.caption(f"Policy / Contract Clause: {f['contract_clause']}")
                    if v.get("notes"):
                        st.caption("Verifier notes: " + " · ".join(v["notes"]))

                with right:
                    st.markdown(f"**Current Review Status:** {REVIEW_STATUS_LABELS.get(f['review_status'], f['review_status'])}")
                    if f.get("latest_decided_at"):
                        st.caption(f"Last updated {format_utc_ts(f['latest_decided_at'])} by {f['latest_reviewer_id']}")
                    with st.form(key=f"rev_form_{chosen_run_id}_{f['finding_id']}"):
                        dec = st.selectbox(
                            "Decision",
                            options=["approved", "rejected", "pending"],
                            format_func=lambda d: REVIEW_STATUS_LABELS.get(d, d.title()),
                            index=["approved", "rejected", "pending"].index(
                                f["review_status"] if f["review_status"] in ("approved", "rejected", "pending") else "approved"
                            ),
                        )
                        notes = st.text_input(
                            "Supporting notes",
                            value=f.get("latest_review_notes", ""),
                            placeholder="Reason for approval, dispute context, or escalation note",
                        )
                        save_dec = st.form_submit_button("Record Decision", width="stretch")
                        if save_dec:
                            try:
                                store.record_review_decision(
                                    chosen_run_id, f["finding_id"], dec, reviewer_id, notes
                                )
                                st.success(f"Recorded {REVIEW_STATUS_LABELS.get(dec, dec)} decision for {f['finding_id']}.")
                                st.rerun()
                            except (ValueError, KeyError) as exc:
                                st.error(str(exc))

                    if live_enabled and st.button(
                        "Draft Supplier Dispute Email",
                        key=f"draft_{chosen_run_id}_{f['finding_id']}",
                        width="stretch",
                    ):
                        from agent.loop import run_draft_email
                        run_ds = dataset_options().get(run["dataset_id"])
                        if run_ds is None:
                            st.error("The dataset for this run is no longer available in this session.")
                        else:
                            try:
                                draft_supplier_email(
                                    store, run, f, run_ds,
                                    question=(
                                        f"Draft a concise, professional dispute email to {sname} for finding "
                                        f"{f['finding_id']} ({ISSUE_LABELS.get(f['issue_type'], f['issue_type'])}, "
                                        f"records {', '.join(f['record_ids'])}) and save it with draft_supplier_email."
                                    ),
                                    runner=lambda **kw: live_run(run_draft_email, "Drafting supplier dispute email…", **kw),
                                )
                                st.rerun()
                            except PermissionError as exc:
                                st.error(str(exc))

                if f.get("decision_history"):
                    with st.expander(f"Decision Audit Trail ({len(f['decision_history'])} entry/entries)"):
                        trail_df = pd.DataFrame([
                            {
                                "Recorded At": format_utc_ts(d["decided_at"]),
                                "Reviewer (Self-Declared)": d["reviewer_id"],
                                "Decision": REVIEW_STATUS_LABELS.get(d["decision"], d["decision"]),
                                "Notes": d["notes"],
                            }
                            for d in f["decision_history"]
                        ])
                        st.dataframe(trail_df, hide_index=True, width="stretch")

                for d in [dr for dr in (run.get("drafts") or []) if dr.get("finding_id") == f["finding_id"]]:
                    with st.expander(f"Draft Email (Not Sent): {d.get('subject', '')}"):
                        st.text(d.get("body", ""))


# ---------------------------------------------------------------- Page 6: Audit History

elif page == "Audit History":
    st.header("Persistent Audit History")
    st.caption(
        "Complete record of live AI runs, offline deterministic policy pre-checks, and historical demo replays."
    )

    mode_filter = st.selectbox(
        "Filter by execution mode",
        options=["all", "live", "deterministic_precheck", "historical_demo"],
        format_func=lambda m: "All execution modes" if m == "all" else EXECUTION_MODE_LABELS.get(m, m),
    )
    runs = store.list_runs(execution_mode=None if mode_filter == "all" else mode_filter, limit=200)
    if not runs:
        st.info("No runs recorded for the selected filter.")
    else:
        df = pd.DataFrame([
            {
                "Run": format_run_label(r),
                "Execution Mode": EXECUTION_MODE_LABELS.get(r["execution_mode"], r["execution_mode"]),
                "Workflow": WORKFLOW_LABELS.get(r["mode"], r["mode"]),
                "Dataset": r["dataset_label"],
                "Status": RUN_STATUS_LABELS.get(r["status"], r["status"]),
                "Findings": r["findings_count"],
                "Verified Exposure": r["verified_exposure_usd"],
                "Escalated": r["escalated_count"],
                "Duration (s)": r["duration_s"],
                "API Cost": r["cost_usd"],
                "Started": format_utc_ts(r["started_at"]),
            }
            for r in runs
        ])
        st.dataframe(
            df,
            hide_index=True,
            width="stretch",
            column_config={
                "Verified Exposure": st.column_config.NumberColumn(format="$%.2f"),
                "API Cost": st.column_config.NumberColumn(format="$%.4f"),
            },
        )

        inspect_id = st.selectbox(
            "Inspect & export historical run",
            options=[r["run_id"] for r in runs],
            format_func=lambda rid: next(
                f"{format_run_label(r)} · {r['dataset_label']}"
                for r in runs if r["run_id"] == rid
            ),
        )
        sel_run = store.get_run(inspect_id)
        sel_findings = store.get_findings_for_run(inspect_id)
        st.markdown(execution_badge_html(sel_run["execution_mode"]), unsafe_allow_html=True)
        st.caption(sel_run["evaluated_records_note"])
        b1, b2 = st.columns(2)
        b1.download_button(
            "Download Report (Markdown)",
            build_markdown_report(sel_run, sel_findings, SUPPLIER_NAMES),
            file_name=f"{inspect_id}_report.md",
            mime="text/markdown",
            width="stretch",
        )
        b2.download_button(
            "Download Findings (CSV)",
            build_findings_csv(sel_findings, SUPPLIER_NAMES),
            file_name=f"{inspect_id}_findings.csv",
            mime="text/csv",
            width="stretch",
        )
        if sel_findings:
            st.dataframe(findings_dataframe(sel_findings), hide_index=True, width="stretch")


# ---------------------------------------------------------------- Page 7: Operational Monitoring

elif page == "Operational Monitoring":
    st.header("Operational Monitoring & Execution Telemetry")
    st.caption(
        "Tracks run speed, tool usage, review backlog, and API spend separately by execution mode so offline checks and demo replays never distort live AI cost."
    )
    with st.expander("How operational metrics are separated", expanded=False):
        st.markdown(
            "- **Strict mode separation:** Live AI runs, offline deterministic pre-checks, and saved historical demo replays are tracked separately.\n"
            "- **No blended averages:** Offline pre-checks are never averaged into LLM duration or API cost.\n"
            "- **Labeled accuracy stays isolated:** Ground-truth precision and recall appear only on the **Evaluations** page."
        )

    mode_filter = st.selectbox(
        "Execution mode slice",
        options=["all", "live", "deterministic_precheck", "historical_demo"],
        format_func=lambda m: "All execution modes (per-mode breakdown)" if m == "all" else EXECUTION_MODE_LABELS.get(m, m),
    )
    em = None if mode_filter == "all" else mode_filter
    snap = build_monitoring_snapshot(store, execution_mode=em)
    sel = snap["selected"]

    if snap["blended_warning"]:
        st.caption(snap["blended_warning"])

    if sel["total_runs"] == 0:
        st.warning(
            f"No execution records found for **{EXECUTION_MODE_LABELS.get(mode_filter, mode_filter)}**. "
            "Run an offline deterministic pre-check or live audit to populate telemetry for this mode."
        )
    else:
        r1 = st.columns([0.9, 1.15, 1.15, 1.15])
        r1[0].metric("Runs", sel["total_runs"])
        r1[1].metric(
            "Success Rate",
            "Unavailable" if sel["execution_success_rate"] is None else f"{sel['execution_success_rate']:.0%}",
            delta=f"{sel['successful_runs']} ok · {sel['failed_runs']} fail · {sel['incomplete_runs']} inc",
        )
        r1[2].metric(
            "Escalation Rate",
            "Unavailable" if sel["human_escalation_rate"] is None else f"{sel['human_escalation_rate']:.1%}",
            delta=f"{sel['escalated_findings']}/{sel['total_findings']} findings",
        )
        r1[3].metric(
            "Review Backlog",
            sel["pending_review_backlog"],
            delta=f"{sel['completed_review_decisions']} decided",
        )

        r2 = st.columns([1.2, 1.15, 1.15, 1.15])
        if em == "live":
            r2[0].metric("Live Paid API Cost", f"${snap['paid_live_api_cost_usd']:.4f}")
        elif em == "historical_demo":
            r2[0].metric("Replay Cost (Saved)", f"${snap['historical_replay_cost_usd']:.2f}")
        elif em == "deterministic_precheck":
            r2[0].metric("Pre-Check Cost", "$0.00")
        else:
            r2[0].metric(
                "Live Paid API Cost",
                f"${snap['paid_live_api_cost_usd']:.2f}",
                delta=f"Saved replay: ${snap['historical_replay_cost_usd']:.2f} (not new)",
            )
        r2[1].metric("Avg / Med Duration", "By mode" if sel["avg_duration_s"] is None else f"{sel['avg_duration_s']:.1f}s / {sel['median_duration_s']:.1f}s")
        r2[2].metric("Avg Tool Calls", "By mode" if sel["avg_tool_calls"] is None else f"{sel['avg_tool_calls']:.1f}")
        r2[3].metric("Latest Exposure", f"${sel['latest_exposure']['deduplicated_exposure_usd']:,.2f}")

    st.subheader("Breakdown by Execution Mode")
    mode_rows = []
    for mode_key, mm in snap["by_mode"].items():
        mode_rows.append({
            "Execution Mode": EXECUTION_MODE_LABELS.get(mode_key, mode_key),
            "Runs": mm["total_runs"],
            "Completed": mm["successful_runs"],
            "Failed": mm["failed_runs"],
            "Incomplete": mm["incomplete_runs"],
            "Avg Duration (s)": mm["avg_duration_s"],
            "Median Duration (s)": mm["median_duration_s"],
            "Findings": mm["total_findings"],
            "Verified": mm["verified_findings"],
            "Pending Review": mm["pending_review_backlog"],
            "Tokens (In / Out)": f"{mm['total_input_tokens']:,} / {mm['total_output_tokens']:,}",
            "Total Cost ($)": mm["total_cost_usd"],
        })
    st.dataframe(
        pd.DataFrame(mode_rows),
        hide_index=True,
        width="stretch",
        column_config={
            "Avg Duration (s)": st.column_config.NumberColumn(format="%.2f"),
            "Median Duration (s)": st.column_config.NumberColumn(format="%.2f"),
            "Total Cost ($)": st.column_config.NumberColumn(format="$%.4f"),
        },
    )

    if snap["trend_rows"]:
        # Build unique, human-readable chart labels instead of raw run IDs
        label_counts: dict[str, int] = {}
        trend_labeled = []
        for r in snap["trend_rows"]:
            base = format_run_label(r, short=True)
            label_counts[base] = label_counts.get(base, 0) + 1
            lbl = base if label_counts[base] == 1 else f"{base} #{label_counts[base]}"
            trend_labeled.append({**r, "run_label": lbl})
        tdf = pd.DataFrame(trend_labeled)
        run_order = [r["run_label"] for r in trend_labeled]

        t1, t2 = st.columns(2)
        with t1:
            st.markdown("#### Findings per Run")
            findings_long = pd.DataFrame([
                {"Run": r["run_label"], "Metric": "Findings", "Count": r["findings_count"]}
                for r in trend_labeled
            ] + [
                {"Run": r["run_label"], "Metric": "Escalated", "Count": r["escalated_count"]}
                for r in trend_labeled
            ])
            chart_findings = (
                alt.Chart(findings_long)
                .mark_bar(cornerRadiusTopLeft=3, cornerRadiusTopRight=3)
                .encode(
                    x=alt.X("Run:N", sort=run_order, axis=alt.Axis(labelAngle=-20, labelAlign="right", labelLimit=140, title=None)),
                    xOffset="Metric:N",
                    y=alt.Y("Count:Q", axis=alt.Axis(title="Count")),
                    color=alt.Color(
                        "Metric:N",
                        scale=alt.Scale(
                            domain=["Findings", "Escalated"],
                            range=["#1B365D", "#0F766E"],
                        ),
                        legend=alt.Legend(orient="top", title=None, columns=2),
                    ),
                    tooltip=["Run:N", "Metric:N", "Count:Q"],
                )
                .properties(height=280, padding={"right": 12})
            )
            st.altair_chart(chart_findings, width="stretch")
        with t2:
            st.markdown("#### Processing Duration (s)")
            chart_dur = (
                alt.Chart(tdf)
                .mark_bar(color="#1B365D", cornerRadiusTopLeft=3, cornerRadiusTopRight=3)
                .encode(
                    x=alt.X("run_label:N", sort=run_order, axis=alt.Axis(labelAngle=-20, labelAlign="right", labelLimit=140, title=None)),
                    y=alt.Y("duration_s:Q", axis=alt.Axis(title="Seconds")),
                    tooltip=[
                        alt.Tooltip("run_label:N", title="Run"),
                        alt.Tooltip("duration_s:Q", format=".1f", title="Duration (s)"),
                    ],
                )
                .properties(height=280, padding={"right": 12})
            )
            st.altair_chart(chart_dur, width="stretch")

        st.subheader("Per-Run Execution Telemetry")
        tel_df = pd.DataFrame([
            {
                "Run": r["run_label"],
                "Execution Mode": EXECUTION_MODE_LABELS.get(r["execution_mode"], r["execution_mode"]),
                "Status": RUN_STATUS_LABELS.get(r["status"], r["status"]),
                "Model": format_model_label(r["model"], r["effort"]),
                "Scope Recs": r["scope_records_count"],
                "SQL Rows": r["sql_rows_returned"],
                "Eval Recs": r["evaluated_records_count"],
                "Findings": r["findings_count"],
                "Escalated": r["escalated_count"],
                "Tokens (In/Out)": f"{r['input_tokens']:,} / {r['output_tokens']:,}",
                "Tools": r["tool_calls"],
                "Duration (s)": r["duration_s"],
                "Cost ($)": r["cost_usd"],
                "Error": r["error_message"] or "-",
            }
            for r in reversed(trend_labeled)
        ])
        st.dataframe(
            tel_df,
            hide_index=True,
            width="stretch",
            column_config={"Cost ($)": st.column_config.NumberColumn(format="$%.4f")},
        )

    c_err, c_cfg = st.columns(2)
    with c_err:
        st.subheader("Error & Incident Categories")
        if sel["errors_by_category"]:
            err_df = pd.DataFrame([
                {"Category": ERROR_CATEGORY_LABELS.get(k, k.replace("_", " ").title()), "Count": v}
                for k, v in sorted(sel["errors_by_category"].items(), key=lambda kv: kv[1], reverse=True)
            ])
            st.dataframe(err_df, hide_index=True, width="stretch")
        else:
            st.caption("No errors or failed runs recorded in this slice.")
    with c_cfg:
        st.subheader("Active Runtime Configuration")
        cfg = snap["config_snapshot"]
        cfg_rows = []
        for k, v in cfg.items():
            val_str = STORAGE_VALUE_LABELS.get(str(v), str(v))
            if k == "public_demo_mode":
                val_str = "Enabled" if v else "Disabled"
            cfg_rows.append({"Setting": SETTING_LABELS.get(k, k.replace("_", " ").title()), "Value": val_str})
        st.dataframe(
            pd.DataFrame(cfg_rows),
            hide_index=True,
            width="stretch",
        )

    st.subheader("Recent Sanitized Operational Events")
    events = snap["events"][:50]
    if events:
        ev_df = pd.DataFrame([
            {
                "Time": format_utc_ts(e["timestamp"]),
                "Level": e["level"],
                "Category": ERROR_CATEGORY_LABELS.get(e["category"], e["category"].replace("_", " ").title()),
                "Message": e["message"],
            }
            for e in events
        ])
        st.dataframe(
            ev_df,
            hide_index=True,
            width="stretch",
        )
    else:
        st.caption("No operational events logged yet.")

    with st.expander("Metric Definitions, Denominators & Limitations"):
        st.dataframe(pd.DataFrame(snap["metric_definitions"]), hide_index=True, width="stretch")


# ---------------------------------------------------------------- Page 8: Evaluations

elif page == "Evaluations":
    st.header("Labeled Evaluations (Historical Ground-Truth Benchmark)")
    st.info(
        "Evaluation metrics below are scored against an isolated synthetic answer key "
        "(26 planted issues worth $74,037.25) that the agent never sees. Uploaded datasets never alter or "
        "contaminate these labeled benchmarks."
    )

    evals = sorted(config.RESULTS_DIR.glob("eval_*.json"))
    report = load_json(evals[-1]) if evals else None
    if report and report.get("audit"):
        runs = report["audit"]
        s = report["audit_summary"]
        st.caption(
            f"Saved {len(runs)}-run baseline benchmark · Recorded {format_utc_ts(report.get('created_at'))}"
        )

        c1, c2, c3, c4 = st.columns([0.9, 1.35, 0.95, 0.95])
        c1.metric("Audit Runs", len(runs))
        c2.metric("Precision / Recall", f"{s['precision']['mean']:.0%} / {s['recall']['mean']:.0%}")
        c3.metric("Avg Cost", f"${s['cost_usd']['mean']:.2f}")
        c4.metric("Avg Time", f"{s['duration_s']['mean']:.0f}s")

        st.subheader("Audit Runs")
        st.dataframe(
            pd.DataFrame([
                {
                    "Run": f"Baseline Audit #{idx + 1}",
                    "Model": format_model_label(r["model"], r.get("effort", config.EFFORT)),
                    "Precision": r["precision"],
                    "Recall": r["recall"],
                    "F1": r["f1"],
                    "Verified $ Found": r["usd_found"],
                    "Cost": r["cost_usd"],
                    "Tool Calls": r["tool_calls"],
                    "Seconds": r["duration_s"],
                }
                for idx, r in enumerate(runs)
            ]),
            hide_index=True,
            width="stretch",
            column_config={
                "Verified $ Found": st.column_config.NumberColumn(format="$%.2f"),
                "Cost": st.column_config.NumberColumn(format="$%.4f"),
            },
        )

        st.subheader("Breakdown by Policy Type")
        per_type = pd.DataFrame([
            {
                "Policy Type": ISSUE_LABELS[t],
                "Planted": v["planted"],
                "Found (Mean)": sum(r["per_type"][t]["found"] for r in runs) / len(runs),
                "False Positives (Total)": sum(r["per_type"][t]["false_positives"] for r in runs),
            }
            for t, v in runs[0]["per_type"].items()
        ])
        st.dataframe(per_type, hide_index=True, width="stretch")

    if report and report.get("qa"):
        qa = report["qa"]
        st.subheader("Q&A Benchmark")
        st.markdown(
            f"**{qa['accuracy']:.0%}** of {qa['n']} questions correct · "
            f"mean **${qa['avg_cost_usd']:.3f}** and **{qa['avg_duration_s']}s** per question"
        )
        st.dataframe(
            pd.DataFrame([
                {
                    "Question": q["question"],
                    "Correct": "✅" if q["correct"] else "❌",
                    "Cost": q["cost_usd"],
                    "Seconds": q["duration_s"],
                }
                for q in qa["questions"]
            ]),
            hide_index=True,
            width="stretch",
            column_config={"Cost": st.column_config.NumberColumn(format="$%.4f")},
        )

    if ext := load_json(config.RESULTS_DIR / "extraction_eval.json"):
        st.subheader("Contract Term Extraction")
        st.markdown(f"**{ext['accuracy']:.0%}** accuracy across **{ext['fields_checked']}** evaluated fields.")

    if not report:
        st.info("No saved evaluation results found. Run `python evals/run_eval.py --audit-runs 3 --qa`.")
