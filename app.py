"""DataGuard AI — Smart Data Validation & Quality Intelligence Platform (Streamlit App)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from ai_explanation import (
    generate_ai_summary,
    generate_rule_based_explanations,
)
from aws_integration import load_dotenv_file
from reconciliation_ui import render_reconciliation_workspace
from report import (
    build_html_report,
    build_issues_csv,
    build_issues_dataframe,
    build_json_report,
    build_markdown_report,
)
from validation import ValidationConfig, auto_detect_rules, run_validation

APP_DIR = Path(__file__).resolve().parent
SAMPLE_DIR = APP_DIR / "sample_data"


st.set_page_config(
    page_title="DataGuard AI | Smart Data Validation",
    page_icon="🛡️",
    layout="wide",
)


@st.cache_data(show_spinner=False)
def load_dataframe_from_bytes(file_bytes: bytes, filename: str) -> pd.DataFrame:
    """Load an uploaded CSV or Excel file as a string-preserving DataFrame."""
    from io import BytesIO

    buf = BytesIO(file_bytes)
    lower = filename.lower()
    if lower.endswith(".xlsx") or lower.endswith(".xls"):
        return pd.read_excel(buf, dtype=object)
    return pd.read_csv(buf, dtype=object, keep_default_na=True)


def load_sample_dataframe(sample_name: str) -> tuple[pd.DataFrame, str]:
    """Load one of the bundled sample CSV files."""
    path = SAMPLE_DIR / sample_name
    df = pd.read_csv(path, dtype=object, keep_default_na=True)
    return df, sample_name


def render_score_gauge(score_value: float, grade: str) -> go.Figure:
    """Create a clean Plotly gauge chart for the overall Data Quality Score."""
    bar_color = (
        "#16a34a" if score_value >= 90 else "#2563eb" if score_value >= 75 else "#d97706" if score_value >= 60 else "#dc2626"
    )
    fig = go.Figure(
        go.Indicator(
            mode="gauge+number",
            value=score_value,
            number={"suffix": f" / 100 ({grade})", "font": {"size": 24}},
            title={"text": "Data Quality Score", "font": {"size": 16}},
            gauge={
                "axis": {"range": [0, 100]},
                "bar": {"color": bar_color},
                "steps": [
                    {"range": [0, 60], "color": "#fee2e2"},
                    {"range": [60, 75], "color": "#fef3c7"},
                    {"range": [75, 90], "color": "#dbeafe"},
                    {"range": [90, 100], "color": "#dcfce7"},
                ],
            },
        )
    )
    fig.update_layout(height=250, margin=dict(l=20, r=20, t=40, b=10))
    return fig


def _build_config_sidebar(df: pd.DataFrame, dataset_key: str) -> ValidationConfig:
    """Render sidebar controls for configuring validation rules."""
    defaults = auto_detect_rules(df)
    columns = [str(c) for c in df.columns]

    st.sidebar.subheader("2. Validation Rules")
    st.sidebar.caption("Auto-detected from column names. Adjust any rule below.")

    dup_keys = st.sidebar.multiselect(
        "Duplicate key column(s)",
        options=columns,
        default=[c for c in defaults.duplicate_keys if c in columns],
        key=f"dup_{dataset_key}",
        help="Exact full-row duplicates are always checked. Selected keys also detect conflicting entity IDs.",
    )
    email_cols = st.sidebar.multiselect(
        "Email column(s)",
        options=columns,
        default=[c for c in defaults.email_columns if c in columns],
        key=f"email_{dataset_key}",
    )
    phone_cols = st.sidebar.multiselect(
        "Phone column(s)",
        options=columns,
        default=[c for c in defaults.phone_columns if c in columns],
        key=f"phone_{dataset_key}",
    )
    date_cols = st.sidebar.multiselect(
        "Date column(s)",
        options=columns,
        default=[c for c in defaults.date_columns if c in columns],
        key=f"date_{dataset_key}",
    )

    default_numeric_cols = [c for c in defaults.numeric_ranges if c in columns]
    numeric_cols = st.sidebar.multiselect(
        "Numeric range column(s)",
        options=columns,
        default=default_numeric_cols,
        key=f"num_cols_{dataset_key}",
    )

    numeric_ranges: dict[str, tuple[float | None, float | None]] = {}
    for col in numeric_cols:
        default_min, default_max = defaults.numeric_ranges.get(col, (0.0, None))
        with st.sidebar.expander(f"Range for `{col}`", expanded=False):
            use_min = st.checkbox(
                "Enforce minimum",
                value=default_min is not None,
                key=f"use_min_{dataset_key}_{col}",
            )
            min_val = (
                st.number_input(
                    "Min value",
                    value=float(default_min if default_min is not None else 0.0),
                    key=f"min_{dataset_key}_{col}",
                )
                if use_min
                else None
            )
            use_max = st.checkbox(
                "Enforce maximum",
                value=default_max is not None,
                key=f"use_max_{dataset_key}_{col}",
            )
            max_val = (
                st.number_input(
                    "Max value",
                    value=float(default_max if default_max is not None else 100.0),
                    key=f"max_{dataset_key}_{col}",
                )
                if use_max
                else None
            )
            numeric_ranges[col] = (min_val, max_val)

    with st.sidebar.expander("Score Weights", expanded=False):
        w_comp = st.slider("Completeness weight", 0, 100, 40, key=f"wc_{dataset_key}")
        w_uniq = st.slider("Uniqueness weight", 0, 100, 25, key=f"wu_{dataset_key}")
        w_val = st.slider("Validity weight", 0, 100, 35, key=f"wv_{dataset_key}")

    return ValidationConfig(
        duplicate_keys=dup_keys,
        email_columns=email_cols,
        phone_columns=phone_cols,
        date_columns=date_cols,
        numeric_ranges=numeric_ranges,
        weights={
            "completeness": float(w_comp),
            "uniqueness": float(w_uniq),
            "validity": float(w_val),
        },
    )


def _render_ai_sidebar_controls() -> tuple[str, str]:
    """Render shared Google Gemini AI summary settings for both workspace modes."""
    with st.sidebar.expander("✨ Optional Gemini AI Summary", expanded=False):
        st.caption(
            "Rule-based explanations always work offline. If you provide a Gemini API key, "
            "only aggregate metrics and column names are sent (never raw row data)."
        )
        model_choice = st.selectbox(
            "Gemini Model",
            options=[
                "gemini-3.5-flash",
                "gemini-3.5-flash-lite",
                "gemini-3.8-flash",
                "gemini-3.7-flash",
                "Custom model ID...",
            ],
            index=0,
            key="shared_gemini_model",
        )
        model = (
            st.text_input(
                "Custom Gemini Model ID",
                value="gemini-3.5-flash",
                key="shared_gemini_custom_model",
            )
            if model_choice == "Custom model ID..."
            else model_choice
        )
        api_key = st.text_input(
            "Gemini API Key (optional)",
            type="password",
            placeholder="Uses GEMINI_API_KEY env var if blank",
            key="shared_gemini_key",
        )
        return api_key, model.strip()


def _sync_streamlit_secrets() -> None:
    """Copy top-level Streamlit Cloud secrets into os.environ when running in Cloud."""
    try:
        for key, value in st.secrets.items():
            if isinstance(value, (str, int, float, bool)) and str(key) not in os.environ:
                os.environ[str(key)] = str(value)
    except Exception:  # noqa: BLE001 - no secrets.toml locally or in bare mode
        pass


def main() -> None:
    _sync_streamlit_secrets()
    load_dotenv_file()
    st.title("🛡️ DataGuard AI")
    st.caption(
        "Unified Data Quality, Automated Validation & Source-to-Target Reconciliation Platform — "
        "**Detect Errors. Improve Quality. Trust Your Data.**"
    )

    st.sidebar.header("Navigation")
    workspace_mode = st.sidebar.radio(
        "Workspace Mode",
        options=[
            "🔍 Data Quality Validation",
            "🔄 Source-to-Target Reconciliation & AWS",
        ],
        index=0,
    )
    ai_api_key, ai_model = _render_ai_sidebar_controls()

    if workspace_mode == "🔄 Source-to-Target Reconciliation & AWS":
        render_reconciliation_workspace(
            ai_api_key=ai_api_key,
            ai_model=ai_model,
        )
        return

    st.sidebar.header("Configuration")
    st.sidebar.subheader("1. Choose Dataset")
    source_mode = st.sidebar.radio(
        "Data source",
        options=[
            "Sample: Faulty Employees CSV",
            "Sample: Clean Employees CSV",
            "Upload CSV / Excel File",
        ],
        index=0,
    )

    df: pd.DataFrame | None = None
    dataset_name = ""

    if source_mode == "Sample: Faulty Employees CSV":
        df, dataset_name = load_sample_dataframe("sample_employees.csv")
    elif source_mode == "Sample: Clean Employees CSV":
        df, dataset_name = load_sample_dataframe("sample_employees_clean.csv")
    else:
        uploaded = st.sidebar.file_uploader(
            "Upload a CSV or Excel dataset",
            type=["csv", "xlsx", "xls"],
        )
        if uploaded is not None:
            try:
                df = load_dataframe_from_bytes(uploaded.getvalue(), uploaded.name)
                dataset_name = uploaded.name
            except Exception as exc:  # noqa: BLE001
                st.error(f"Could not read `{uploaded.name}`: {exc}")
                return

    if df is None:
        st.info(
            "Upload a CSV or Excel file from the sidebar, or choose one of the built-in "
            "sample datasets to explore DataGuard AI."
        )
        return

    if df.empty or len(df.columns) == 0:
        st.warning("The selected dataset has no rows or columns to validate.")
        return

    config = _build_config_sidebar(df, dataset_key=dataset_name)

    result = run_validation(df, config)
    explanations = generate_rule_based_explanations(result)

    # Top KPI Strip
    kpi1, kpi2, kpi3, kpi4, kpi5 = st.columns(5)
    kpi1.metric("Quality Score", f"{result.score.overall_score}/100", f"Grade {result.score.grade}")
    kpi2.metric("Clean Rows", f"{result.clean_row_count} / {result.row_count}")
    kpi3.metric("Missing Cells", f"{result.total_missing_cells}", f"{result.missing_rate_pct}%")
    kpi4.metric("Duplicate Rows", f"{result.effective_duplicate_count}")
    kpi5.metric("Format / Range Errors", f"{result.total_format_invalid}")

    with st.expander("How is the Data Quality Score calculated?", expanded=False):
        details = result.score.formula_details
        w = result.score.weights
        st.markdown(
            f"- **Completeness ({result.score.completeness_score}/100, weight {w['completeness']:.0%})**: "
            f"`1 - ({details['missing_cells']} missing / {details['total_cells']} total cells)`\n"
            f"- **Uniqueness ({result.score.uniqueness_score}/100, weight {w['uniqueness']:.0%})**: "
            f"`1 - ({details['duplicate_rows']} duplicate rows / {details['total_rows']} total rows)`\n"
            f"- **Validity ({result.score.validity_score}/100, weight {w['validity']:.0%})**: "
            f"`1 - ({details['invalid_format_cells']} invalid / {details['checked_format_cells']} checked format cells)`"
        )

    tab_overview, tab_preview, tab_details, tab_explanations, tab_report = st.tabs(
        [
            "📊 Overview & Charts",
            "📄 Dataset Preview",
            "🔍 Validation Details",
            "💡 Explanations & AI",
            "⬇️ Download Report",
        ]
    )

    with tab_overview:
        c1, c2 = st.columns([1, 1.3])
        with c1:
            st.plotly_chart(
                render_score_gauge(result.score.overall_score, result.score.grade),
                width="stretch",
            )
            sub_df = pd.DataFrame(
                {
                    "Dimension": ["Completeness", "Uniqueness", "Validity"],
                    "Score": [
                        result.score.completeness_score,
                        result.score.uniqueness_score,
                        result.score.validity_score,
                    ],
                }
            )
            fig_sub = px.bar(
                sub_df,
                x="Dimension",
                y="Score",
                range_y=[0, 100],
                text="Score",
                title="Quality Pillar Scores",
                color="Dimension",
            )
            fig_sub.update_layout(showlegend=False, height=280)
            st.plotly_chart(fig_sub, width="stretch")

        with c2:
            missing_df = pd.DataFrame(result.missing_summary)
            fig_miss = px.bar(
                missing_df,
                x="column",
                y="missing_count",
                text="missing_count",
                title="Missing Values by Column",
                labels={"column": "Column", "missing_count": "Missing Count"},
            )
            fig_miss.update_layout(height=270)
            st.plotly_chart(fig_miss, width="stretch")

            issues_df = build_issues_dataframe(result)
            if not issues_df.empty:
                cat_counts = (
                    issues_df.groupby("Category", as_index=False)
                    .size()
                    .rename(columns={"size": "Count"})
                )
                fig_cat = px.bar(
                    cat_counts,
                    x="Category",
                    y="Count",
                    text="Count",
                    color="Category",
                    title="Detected Issues by Category",
                )
                fig_cat.update_layout(showlegend=False, height=270)
                st.plotly_chart(fig_cat, width="stretch")
            else:
                st.success("Zero issues detected across all configured checks!")

    with tab_preview:
        st.subheader(f"Dataset Preview: `{dataset_name}`")
        st.write(
            f"**Rows:** {result.row_count} | **Columns:** {result.column_count} | "
            f"**Total Cells:** {result.total_cells}"
        )
        preview_df = df.copy()
        preview_df.index = preview_df.index + 1
        preview_df.index.name = "Row #"
        st.dataframe(preview_df, width="stretch")

        st.subheader("Column Schema")
        schema_df = pd.DataFrame(
            [
                {
                    "Column": m["column"],
                    "Detected Pandas Dtype": result.dtypes.get(m["column"], "object"),
                    "Non-Missing": m["non_missing_count"],
                    "Missing": m["missing_count"],
                    "Missing %": m["missing_pct"],
                }
                for m in result.missing_summary
            ]
        )
        st.dataframe(schema_df, width="stretch", hide_index=True)

    with tab_details:
        st.subheader("1. Missing Value Summary")
        miss_table = pd.DataFrame(result.missing_summary)[
            ["column", "non_missing_count", "missing_count", "missing_pct"]
        ].rename(
            columns={
                "column": "Column",
                "non_missing_count": "Non-Missing",
                "missing_count": "Missing Count",
                "missing_pct": "Missing %",
            }
        )
        st.dataframe(miss_table, width="stretch", hide_index=True)

        st.subheader("2. Duplicate Records")
        d1, d2 = st.columns(2)
        d1.info(
            f"**Exact row duplicates:** {len(result.exact_duplicate_rows)} "
            f"(Row #: {result.exact_duplicate_rows or 'None'})"
        )
        key_label = ", ".join(result.duplicate_keys_used) or "None selected"
        d2.info(
            f"**Key duplicates ({key_label}):** {len(result.key_duplicate_rows)} "
            f"(Row #: {result.key_duplicate_rows or 'None'})"
        )
        dup_indices = sorted(
            set(result.exact_duplicate_rows) | set(result.key_duplicate_rows)
        )
        if dup_indices:
            dup_preview = df.iloc[[r - 1 for r in dup_indices]].copy()
            dup_preview.index = dup_indices
            dup_preview.index.name = "Row #"
            st.dataframe(dup_preview, width="stretch")

        st.subheader("3. Format & Numeric Range Checks")
        if result.format_summaries:
            fmt_table = pd.DataFrame(
                [
                    {
                        "Column": s.column,
                        "Rule Type": s.rule_type,
                        "Rule": s.rule_description,
                        "Checked": s.checked_count,
                        "Valid": s.valid_count,
                        "Invalid": s.invalid_count,
                        "Invalid %": s.invalid_rate_pct,
                        "Sample Invalid Values": ", ".join(s.sample_invalid_values) or "—",
                    }
                    for s in result.format_summaries
                ]
            )
            st.dataframe(fmt_table, width="stretch", hide_index=True)
        else:
            st.info("No email, phone, date, or numeric range rules selected.")

        st.subheader("4. Row-Level Issue Explorer")
        issues_df = build_issues_dataframe(result)
        if issues_df.empty:
            st.success("No issues found in this dataset.")
        else:
            f1, f2 = st.columns(2)
            cats = sorted(issues_df["Category"].unique().tolist())
            sevs = sorted(issues_df["Severity"].unique().tolist())
            sel_cats = f1.multiselect("Filter by category", cats, default=cats)
            sel_sevs = f2.multiselect("Filter by severity", sevs, default=sevs)
            filtered = issues_df[
                issues_df["Category"].isin(sel_cats) & issues_df["Severity"].isin(sel_sevs)
            ]
            st.dataframe(filtered, width="stretch", hide_index=True)

    with tab_explanations:
        st.subheader("Deterministic Rule-Based Explanations & Suggested Fixes")
        for item in explanations:
            badge = {
                "High": "🔴 High",
                "Medium": "🟠 Medium",
                "Low": "🔵 Low",
                "Info": "🟢 Info",
            }.get(item.severity, item.severity)
            with st.container(border=True):
                st.markdown(f"**{badge} — {item.title}**")
                st.markdown(f"- **What happened:** {item.what_happened}")
                st.markdown(f"- **Why it matters:** {item.why_it_matters}")
                st.markdown(f"- **Suggested fix:** {item.suggested_fix}")
                if item.affected_rows:
                    st.caption(
                        f"Affected rows: {', '.join(f'#{r}' for r in item.affected_rows[:25])}"
                        + (
                            f" (+{len(item.affected_rows) - 25} more)"
                            if len(item.affected_rows) > 25
                            else ""
                        )
                    )

        st.divider()
        st.subheader("Optional Gemini AI Executive Summary (Advisory)")
        ai_state_key = (
            f"ai_summary_{dataset_name}_{len(result.issues)}_"
            f"{result.score.overall_score}_{ai_model}"
        )
        if st.button("Generate Gemini AI Summary", type="primary"):
            with st.spinner("Generating advisory summary via Google Gemini..."):
                st.session_state[ai_state_key] = generate_ai_summary(
                    result,
                    api_key=ai_api_key or None,
                    model=ai_model,
                    dataset_name=dataset_name,
                )

        ai_summary: dict[str, Any] | None = st.session_state.get(ai_state_key)
        if ai_summary is not None:
            if ai_summary["used_ai"]:
                st.info(ai_summary["message"])
            else:
                st.warning(ai_summary["message"])
            st.markdown(ai_summary["narrative"])

    with tab_report:
        st.subheader("Export Validation Findings")
        st.write(
            "Download the validation summary, transparent quality score breakdown, "
            "explanations, and row-level issue log."
        )
        ai_summary_for_export = st.session_state.get(
            f"ai_summary_{dataset_name}_{len(result.issues)}_"
            f"{result.score.overall_score}_{ai_model}"
        )
        stem = Path(dataset_name).stem or "dataset"

        html_report = build_html_report(
            result, explanations, dataset_name=dataset_name, ai_summary=ai_summary_for_export
        )
        md_report = build_markdown_report(
            result, explanations, dataset_name=dataset_name, ai_summary=ai_summary_for_export
        )
        json_report = build_json_report(
            result, explanations, dataset_name=dataset_name, ai_summary=ai_summary_for_export
        )
        csv_issues = build_issues_csv(result)

        b1, b2, b3, b4 = st.columns(4)
        b1.download_button(
            "Download HTML Report",
            data=html_report,
            file_name=f"{stem}_dataguard_report.html",
            mime="text/html",
            width="stretch",
        )
        b2.download_button(
            "Download Markdown Report",
            data=md_report,
            file_name=f"{stem}_dataguard_report.md",
            mime="text/markdown",
            width="stretch",
        )
        b3.download_button(
            "Download JSON Report",
            data=json_report,
            file_name=f"{stem}_dataguard_report.json",
            mime="application/json",
            width="stretch",
        )
        b4.download_button(
            "Download Issues CSV",
            data=csv_issues,
            file_name=f"{stem}_dataguard_issues.csv",
            mime="text/csv",
            width="stretch",
        )

        with st.expander("Preview Markdown Report", expanded=False):
            st.markdown(md_report)


if __name__ == "__main__":
    main()
