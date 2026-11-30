"""Streamlit UI module for AWS-integrated Source-to-Target Reconciliation."""

from __future__ import annotations

from datetime import datetime, timezone
from io import BytesIO
import json
from pathlib import Path
import time
from typing import Any

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from ai_explanation import (
    generate_reconciliation_ai_summary,
    generate_reconciliation_explanations,
)
from aws_integration import (
    AwsConfig,
    append_local_history,
    check_existing_s3_run,
    compute_idempotency_key,
    emit_cloudwatch_log,
    fetch_cloudwatch_logs,
    fetch_dataframe_from_s3,
    fetch_s3_text_object,
    get_step_functions_status,
    list_reconciliation_history_from_s3,
    list_s3_datasets,
    load_local_history,
    start_step_functions_reconciliation,
    test_aws_connectivity,
    upload_dataframe_to_s3,
    upload_reconciliation_reports_to_s3,
)
from reconciliation import (
    ReconciliationConfig,
    ReconciliationResult,
    auto_suggest_mappings,
    auto_suggest_primary_keys,
    reconcile_datasets,
)
from report import (
    build_reconciliation_csv,
    build_reconciliation_html,
    build_reconciliation_json,
    build_reconciliation_mismatches_dataframe,
)
from validation import run_validation

APP_DIR = Path(__file__).resolve().parent
SAMPLE_DIR = APP_DIR / "sample_data"


def _read_uploaded_df(file_bytes: bytes, filename: str) -> pd.DataFrame:
    buf = BytesIO(file_bytes)
    lower = filename.lower()
    if lower.endswith(".xlsx") or lower.endswith(".xls"):
        return pd.read_excel(buf, dtype=object)
    return pd.read_csv(buf, dtype=object, keep_default_na=True)


def _read_sample_df(filename: str) -> pd.DataFrame:
    return pd.read_csv(SAMPLE_DIR / filename, dtype=object, keep_default_na=True)


def _render_aws_config_panel() -> AwsConfig:
    """Render AWS Boto3 configuration controls without storing raw secrets."""
    defaults = AwsConfig.from_env()
    with st.expander("☁️ AWS Integration Configuration (S3, Step Functions, CloudWatch)", expanded=False):
        st.caption(
            "Uses standard AWS IAM roles / environment credentials via Boto3. "
            "No AWS access keys are stored in code."
        )
        c1, c2, c3 = st.columns(3)
        region = c1.text_input("AWS Region", value=defaults.region, key="aws_region")
        s3_bucket = c2.text_input(
            "S3 Bucket",
            value=defaults.s3_bucket,
            placeholder="my-dataguard-bucket",
            key="aws_bucket",
        )
        log_group = c3.text_input(
            "CloudWatch Log Group",
            value=defaults.cloudwatch_log_group,
            key="aws_log_group",
        )

        p1, p2, p3, p4 = st.columns(4)
        source_prefix = p1.text_input(
            "Source Prefix", value=defaults.source_prefix, key="aws_src_prefix"
        )
        target_prefix = p2.text_input(
            "Target Prefix", value=defaults.target_prefix, key="aws_tgt_prefix"
        )
        report_prefix = p3.text_input(
            "Report Prefix", value=defaults.report_prefix, key="aws_rpt_prefix"
        )
        sfn_arn = p4.text_input(
            "Step Functions ARN (optional)",
            value=defaults.state_machine_arn,
            placeholder="arn:aws:states:...:stateMachine:...",
            key="aws_sfn_arn",
        )

        cfg = AwsConfig(
            region=region.strip() or "us-east-1",
            s3_bucket=s3_bucket.strip(),
            source_prefix=source_prefix.strip() or "source/",
            target_prefix=target_prefix.strip() or "target/",
            report_prefix=report_prefix.strip() or "reports/",
            state_machine_arn=sfn_arn.strip(),
            cloudwatch_log_group=log_group.strip(),
        )

        if st.button("Test AWS Connection", key="btn_test_aws"):
            status = test_aws_connectivity(cfg)
            if status["ok"]:
                st.success(status["message"])
            else:
                st.warning(status["message"])

        return cfg


def _select_dataset(
    side_label: str,
    prefix: str,
    aws_cfg: AwsConfig,
    sample_options: list[tuple[str, str]],
) -> tuple[pd.DataFrame | None, str, str, str | None]:
    """Select and load either Source or Target dataset from Sample, Local Upload, or S3.

    Returns (df, display_name, etag, s3_key).
    """
    key_prefix = side_label.lower()
    st.markdown(f"#### {side_label} Dataset")
    modes = [opt[0] for opt in sample_options] + [
        "Upload Local CSV / Excel",
        "Fetch from AWS S3",
    ]
    mode = st.radio(
        f"{side_label} source",
        options=modes,
        key=f"{key_prefix}_mode",
        horizontal=True,
    )

    for label, filename in sample_options:
        if mode == label:
            return _read_sample_df(filename), filename, "", None

    if mode == "Upload Local CSV / Excel":
        uploaded = st.file_uploader(
            f"Upload {side_label} CSV/Excel",
            type=["csv", "xlsx", "xls"],
            key=f"{key_prefix}_upload",
        )
        if uploaded is not None:
            try:
                df = _read_uploaded_df(uploaded.getvalue(), uploaded.name)
                return df, uploaded.name, "", None
            except Exception as exc:  # noqa: BLE001
                st.error(f"Could not read {uploaded.name}: {exc}")
        return None, "", "", None

    # Fetch from AWS S3
    if not aws_cfg.s3_bucket:
        st.info("Configure an S3 Bucket above to browse and fetch files from S3.")
        return None, "", "", None

    s3_list_state_key = f"{key_prefix}_s3_objects_{aws_cfg.s3_bucket}_{prefix}"
    refresh_clicked = st.button(f"Refresh {side_label} S3 Files", key=f"refresh_{key_prefix}_s3")
    if refresh_clicked or s3_list_state_key not in st.session_state:
        try:
            st.session_state[s3_list_state_key] = list_s3_datasets(aws_cfg, prefix)
        except Exception as exc:  # noqa: BLE001
            st.error(f"Failed to list S3 objects under `{prefix}`: {exc}")
            st.session_state[s3_list_state_key] = []

    objects: list[dict[str, Any]] = st.session_state.get(s3_list_state_key, [])
    if not objects:
        st.caption(f"No CSV/Excel files found in `s3://{aws_cfg.s3_bucket}/{prefix}`.")
        return None, "", "", None

    obj_keys = [o["key"] for o in objects]
    selected_key = st.selectbox(
        f"Select {side_label} S3 object",
        options=obj_keys,
        key=f"{key_prefix}_s3_select",
    )
    if selected_key:
        cache_key = f"{key_prefix}_s3_loaded_{aws_cfg.s3_bucket}_{selected_key}"
        if cache_key not in st.session_state:
            try:
                with st.spinner(f"Fetching `{selected_key}` from S3..."):
                    df, etag = fetch_dataframe_from_s3(aws_cfg, selected_key)
                    st.session_state[cache_key] = (df, etag)
            except Exception as exc:  # noqa: BLE001
                st.error(f"Failed to fetch `{selected_key}` from S3: {exc}")
                return None, "", "", selected_key
        df, etag = st.session_state[cache_key]
        return df, selected_key, etag, selected_key

    return None, "", "", None


def _render_record_comparison_chart(recon: ReconciliationResult) -> go.Figure:
    """Bar chart comparing Source vs Target counts and reconciliation outcomes."""
    chart_df = pd.DataFrame(
        {
            "Metric": [
                "Source Records",
                "Target Records",
                "Exact Matches",
                "Matched w/ Mismatches",
                "Missing in Target",
                "Extra in Target",
            ],
            "Count": [
                recon.source_row_count,
                recon.target_row_count,
                recon.exact_match_count,
                recon.records_with_mismatches_count,
                recon.missing_in_target_count,
                recon.extra_in_target_count,
            ],
        }
    )
    fig = px.bar(
        chart_df,
        x="Metric",
        y="Count",
        text="Count",
        color="Metric",
        title="Source vs Target Record Count & Match Breakdown",
    )
    fig.update_layout(showlegend=False, height=320)
    return fig


def _render_mismatch_by_column_chart(recon: ReconciliationResult) -> go.Figure | None:
    """Stacked bar chart of mismatches by column and mismatch category."""
    rows = []
    for col in recon.column_summaries:
        if col.total_mismatches == 0:
            continue
        rows.extend(
            [
                {"Column": col.source_column, "Type": "Value Mismatch", "Count": col.value_mismatches},
                {"Column": col.source_column, "Type": "Null Mismatch", "Count": col.null_mismatches},
                {"Column": col.source_column, "Type": "Data Type Mismatch", "Count": col.type_mismatches},
                {"Column": col.source_column, "Type": "Format Inconsistency", "Count": col.format_inconsistencies},
            ]
        )
    if not rows:
        return None
    df = pd.DataFrame(rows)
    df = df[df["Count"] > 0]
    fig = px.bar(
        df,
        x="Column",
        y="Count",
        color="Type",
        barmode="stack",
        text="Count",
        title="Field Mismatches by Column & Discrepancy Type",
    )
    fig.update_layout(height=320)
    return fig


def render_reconciliation_workspace(
    ai_api_key: str = "",
    ai_model: str = "gemini-3.5-flash",
) -> None:
    """Render the unified AWS-backed Source-to-Target Reconciliation workspace."""
    st.subheader("🔄 Automated Source-to-Target Data Validation & Reconciliation")
    st.caption(
        "Compare source and target datasets from local files or Amazon S3, configure primary keys "
        "& column mappings, run validation + reconciliation (locally or via AWS Step Functions), "
        "and export CSV, JSON, and HTML reports."
    )

    aws_cfg = _render_aws_config_panel()

    col_src, col_tgt = st.columns(2)
    with col_src:
        src_df, src_name, src_etag, src_s3_key = _select_dataset(
            "Source",
            aws_cfg.source_prefix,
            aws_cfg,
            [
                ("Sample: Clean Source CSV", "sample_employees_clean.csv"),
                ("Sample: Faulty Source CSV", "sample_employees.csv"),
            ],
        )
    with col_tgt:
        tgt_df, tgt_name, tgt_etag, tgt_s3_key = _select_dataset(
            "Target",
            aws_cfg.target_prefix,
            aws_cfg,
            [
                ("Sample: Target Employees CSV", "sample_target_employees.csv"),
                ("Sample: Clean Target CSV", "sample_employees_clean.csv"),
            ],
        )

    if src_df is None or tgt_df is None:
        st.info("Select or upload both a **Source** and a **Target** dataset to configure reconciliation.")
        return

    if src_df.empty or tgt_df.empty:
        st.warning("Both Source and Target datasets must contain at least one row.")
        return

    # 3. Primary Keys & Column Mapping Configuration
    st.markdown("### Primary Keys & Column Mappings")
    pair_key = f"{src_name}__{tgt_name}"
    src_cols = [str(c) for c in src_df.columns]
    tgt_cols = [str(c) for c in tgt_df.columns]

    suggested_mappings = auto_suggest_mappings(src_df, tgt_df)
    suggested_pks = auto_suggest_primary_keys(src_df, tgt_df)

    k1, k2, k3, k4 = st.columns([2, 1, 1, 1])
    primary_keys = k1.multiselect(
        "Primary key column(s) (Source names)",
        options=src_cols,
        default=suggested_pks,
        key=f"pk_{pair_key}",
        help="Composite keys are supported. Used to match records between Source and Target.",
    )
    trim_ws = k2.checkbox("Trim whitespace", value=True, key=f"trim_{pair_key}")
    ignore_case = k3.checkbox("Ignore string case", value=False, key=f"icase_{pair_key}")
    num_tol = k4.number_input(
        "Numeric tolerance", min_value=0.0, value=0.0, step=0.01, key=f"tol_{pair_key}"
    )

    mapping_rows = [
        {
            "Include": s in suggested_mappings,
            "Source Column": s,
            "Target Column": suggested_mappings.get(s, tgt_cols[0] if tgt_cols else ""),
        }
        for s in src_cols
    ]
    edited_mappings = st.data_editor(
        pd.DataFrame(mapping_rows),
        column_config={
            "Include": st.column_config.CheckboxColumn("Include", default=True),
            "Source Column": st.column_config.TextColumn("Source Column", disabled=True),
            "Target Column": st.column_config.SelectboxColumn(
                "Target Column", options=tgt_cols, required=True
            ),
        },
        hide_index=True,
        width="stretch",
        key=f"map_editor_{pair_key}",
    )

    column_mappings: dict[str, str] = {}
    for _, r in edited_mappings.iterrows():
        if bool(r["Include"]) and r["Target Column"] in tgt_cols:
            column_mappings[str(r["Source Column"])] = str(r["Target Column"])

    if not column_mappings:
        st.warning("Include at least one mapped column pair to run reconciliation.")
        return

    # 4. Execution Mode & Start Reconciliation Trigger
    e1, e2, e3 = st.columns([2, 1.2, 1])
    exec_mode = e1.radio(
        "Execution Engine",
        options=[
            "Direct Reconciliation Engine (Local / S3-connected)",
            "AWS Step Functions Workflow (Lambda Orchestration)",
        ],
        horizontal=True,
        key="recon_exec_mode",
    )
    upload_to_s3 = e2.checkbox(
        "Store reports in S3",
        value=bool(aws_cfg.s3_bucket),
        disabled=not bool(aws_cfg.s3_bucket),
        key="recon_upload_s3",
    )
    force_rerun = e3.checkbox(
        "Force re-run (ignore cache)", value=False, key="recon_force_rerun"
    )

    start_clicked = st.button("🚀 Start Reconciliation", type="primary")

    if start_clicked:
        run_id = "dg-" + compute_idempotency_key(
            source_name=src_name,
            target_name=tgt_name,
            primary_keys=primary_keys,
            column_mappings=column_mappings,
            source_etag=src_etag,
            target_etag=tgt_etag,
        )
        recon_cfg = ReconciliationConfig(
            primary_keys=primary_keys,
            column_mappings=column_mappings,
            trim_whitespace=trim_ws,
            ignore_case=ignore_case,
            numeric_tolerance=float(num_tol),
        )

        with st.status("Running automated validation & reconciliation...", expanded=True) as status_box:
            progress = st.progress(0)

            if exec_mode.startswith("AWS Step Functions"):
                if not (aws_cfg.s3_bucket and aws_cfg.state_machine_arn):
                    st.error(
                        "AWS Step Functions mode requires an S3 Bucket and Step Functions State Machine ARN."
                    )
                    status_box.update(label="Configuration incomplete", state="error")
                    return

                # Auto-stage sample or local uploaded files into S3 if not fetched from S3
                effective_src_key = src_s3_key
                effective_tgt_key = tgt_s3_key
                effective_src_etag = src_etag
                effective_tgt_etag = tgt_etag
                try:
                    if not effective_src_key:
                        staged_src = f"{aws_cfg.source_prefix}{Path(src_name).stem}.csv"
                        st.write(f"Staging local source dataset to `s3://{aws_cfg.s3_bucket}/{staged_src}`...")
                        effective_src_etag = upload_dataframe_to_s3(aws_cfg, src_df, staged_src)
                        effective_src_key = staged_src
                    if not effective_tgt_key:
                        staged_tgt = f"{aws_cfg.target_prefix}{Path(tgt_name).stem}.csv"
                        st.write(f"Staging local target dataset to `s3://{aws_cfg.s3_bucket}/{staged_tgt}`...")
                        effective_tgt_etag = upload_dataframe_to_s3(aws_cfg, tgt_df, staged_tgt)
                        effective_tgt_key = staged_tgt
                except Exception as exc:  # noqa: BLE001
                    st.error(
                        f"Failed to stage local dataset to S3 (ensure IAM policy allows s3:PutObject on "
                        f"`{aws_cfg.source_prefix}*` and `{aws_cfg.target_prefix}*`): {exc}"
                    )
                    status_box.update(label="S3 staging permission error", state="error")
                    return

                run_id = "dg-" + compute_idempotency_key(
                    source_name=effective_src_key,
                    target_name=effective_tgt_key,
                    primary_keys=primary_keys,
                    column_mappings=column_mappings,
                    source_etag=effective_src_etag,
                    target_etag=effective_tgt_etag,
                )

                st.write(f"1/3 Triggering Step Functions execution `{run_id}`...")
                progress.progress(20)
                sfn_payload = {
                    "run_id": run_id,
                    "bucket": aws_cfg.s3_bucket,
                    "source_key": effective_src_key,
                    "target_key": effective_tgt_key,
                    "report_prefix": aws_cfg.report_prefix,
                    "primary_keys": primary_keys,
                    "column_mappings": column_mappings,
                    "trim_whitespace": trim_ws,
                    "ignore_case": ignore_case,
                    "numeric_tolerance": float(num_tol),
                    "force_rerun": force_rerun,
                }
                try:
                    start_info = start_step_functions_reconciliation(
                        aws_cfg, sfn_payload, execution_name=run_id
                    )
                    exec_arn = start_info["execution_arn"]
                    st.write(f"2/3 Polling Step Functions status (`{exec_arn}`)...")
                    progress.progress(50)
                    final_status = {"status": "RUNNING"}
                    for _ in range(45):
                        final_status = get_step_functions_status(aws_cfg, exec_arn)
                        if final_status["status"] != "RUNNING":
                            break
                        time.sleep(2)
                    if final_status["status"] != "SUCCEEDED":
                        st.error(
                            f"Step Functions execution ended with status `{final_status['status']}`: "
                            f"{final_status.get('error')} {final_status.get('cause')}"
                        )
                        status_box.update(label="Step Functions execution failed", state="error")
                        return

                    progress.progress(85)
                    st.write("3/3 Fetching Step Functions CSV, JSON, and HTML reports from S3...")
                    sfn_out = final_status.get("output") or {}
                    run_metadata = sfn_out.get("metadata") or check_existing_s3_run(aws_cfg, run_id) or {}
                    json_text = fetch_s3_text_object(aws_cfg, run_metadata["json_key"])
                    csv_text = fetch_s3_text_object(aws_cfg, run_metadata["csv_key"])
                    html_text = fetch_s3_text_object(aws_cfg, run_metadata["html_key"])
                    parsed_json = json.loads(json_text)
                    recon = ReconciliationResult.from_dict(parsed_json["reconciliation_result"])
                    src_score = float(run_metadata.get("source_quality_score") or 0.0)
                    tgt_score = float(run_metadata.get("target_quality_score") or 0.0)
                except Exception as exc:  # noqa: BLE001
                    st.error(f"Step Functions error: {exc}")
                    status_box.update(label="Step Functions error", state="error")
                    return
            else:
                st.write("1/4 Running DataGuard AI quality validation on Source & Target...")
                progress.progress(25)
                src_val = run_validation(src_df)
                tgt_val = run_validation(tgt_df)
                src_score = src_val.score.overall_score
                tgt_score = tgt_val.score.overall_score

                st.write("2/4 Running Source-to-Target reconciliation checks...")
                progress.progress(55)
                recon = reconcile_datasets(src_df, tgt_df, recon_cfg)

                run_metadata = {
                    "run_id": run_id,
                    "created_at_utc": datetime.now(timezone.utc).isoformat(),
                    "execution_mode": "direct",
                    "bucket": aws_cfg.s3_bucket,
                    "source_name": src_name,
                    "target_name": tgt_name,
                    "source_etag": src_etag,
                    "target_etag": tgt_etag,
                    "source_quality_score": src_score,
                    "target_quality_score": tgt_score,
                    "source_row_count": recon.source_row_count,
                    "target_row_count": recon.target_row_count,
                    "exact_match_count": recon.exact_match_count,
                    "match_rate_pct": recon.match_rate_pct,
                    "missing_in_target_count": recon.missing_in_target_count,
                    "extra_in_target_count": recon.extra_in_target_count,
                    "total_field_mismatches": recon.total_field_mismatches,
                    "status": "SUCCEEDED",
                }

                st.write("3/4 Generating CSV, JSON, and HTML reconciliation reports...")
                progress.progress(80)
                csv_text = build_reconciliation_csv(recon)
                json_text = build_reconciliation_json(recon, run_metadata=run_metadata)
                html_text = build_reconciliation_html(recon, run_metadata=run_metadata)

                s3_uploaded: dict[str, str] = {}
                if upload_to_s3 and aws_cfg.s3_bucket:
                    try:
                        existing = None if force_rerun else check_existing_s3_run(aws_cfg, run_id)
                        if existing is not None:
                            s3_uploaded = {
                                k: existing[k]
                                for k in ("csv_key", "json_key", "html_key", "metadata_key")
                                if k in existing
                            }
                            st.write("Idempotent hit: reusing existing S3 report objects.")
                        else:
                            s3_uploaded = upload_reconciliation_reports_to_s3(
                                aws_cfg, run_id, csv_text, json_text, html_text, run_metadata
                            )
                            st.write(f"Uploaded reports to `s3://{aws_cfg.s3_bucket}/{aws_cfg.report_prefix}{run_id}/`")
                    except Exception as exc:  # noqa: BLE001
                        st.warning(f"Local reconciliation succeeded, but S3 report upload failed: {exc}")

                run_metadata.update(s3_uploaded)
                emit_cloudwatch_log(
                    aws_cfg,
                    run_id,
                    f"Reconciliation completed for {src_name} vs {tgt_name}",
                    details={
                        "exact_matches": recon.exact_match_count,
                        "mismatches": recon.total_field_mismatches,
                        "missing_in_target": recon.missing_in_target_count,
                        "extra_in_target": recon.extra_in_target_count,
                    },
                )

            append_local_history(run_metadata)
            progress.progress(100)
            status_box.update(label=f"Reconciliation complete (Run ID: {run_id})", state="complete")

        st.session_state["latest_recon_bundle"] = {
            "recon": recon,
            "src_score": src_score,
            "tgt_score": tgt_score,
            "metadata": run_metadata,
            "csv_text": csv_text,
            "json_text": json_text,
            "html_text": html_text,
        }

    bundle = st.session_state.get("latest_recon_bundle")
    if bundle is not None:
        recon: ReconciliationResult = bundle["recon"]
        src_score = bundle["src_score"]
        tgt_score = bundle["tgt_score"]
        meta = bundle["metadata"]

        st.divider()
        st.markdown(f"### Reconciliation Results — Run `{meta['run_id']}`")

        m1, m2, m3, m4, m5, m6 = st.columns(6)
        m1.metric("Source Records", recon.source_row_count, f"Quality {src_score}/100")
        m2.metric("Target Records", recon.target_row_count, f"Quality {tgt_score}/100")
        m3.metric("Exact Matches", recon.exact_match_count, f"{recon.match_rate_pct}%")
        m4.metric("Missing in Target", recon.missing_in_target_count)
        m5.metric("Extra in Target", recon.extra_in_target_count)
        m6.metric("Field Mismatches", recon.total_field_mismatches)

        t_summary, t_records, t_mismatches, t_schema, t_ai, t_reports, t_history = st.tabs(
            [
                "📊 Summary & Charts",
                "🔍 Matched & Unmatched",
                "🧩 Field Mismatch Explorer",
                "🧬 Nulls, Types & Formats",
                "💡 Explanations & AI",
                "⬇️ Download & S3 Reports",
                "📜 History & CloudWatch",
            ]
        )

        with t_summary:
            c1, c2 = st.columns(2)
            with c1:
                st.plotly_chart(
                    _render_record_comparison_chart(recon), width="stretch"
                )
            with c2:
                fig_col = _render_mismatch_by_column_chart(recon)
                if fig_col is not None:
                    st.plotly_chart(fig_col, width="stretch")
                else:
                    st.success("No field-level mismatches detected across matched records!")

            s1, s2, s3, s4 = st.columns(4)
            s1.info(f"**Duplicates:** Source `{recon.source_duplicate_count}` | Target `{recon.target_duplicate_count}`")
            s2.info(f"**Null Mismatches:** `{recon.null_mismatch_count}` (Total nulls S/T: `{recon.source_total_nulls}/{recon.target_total_nulls}`)")
            s3.info(f"**Data Type Mismatches:** `{recon.value_type_mismatch_count}` cells (`{recon.column_type_mismatch_count}` cols)")
            s4.info(f"**Format Inconsistencies:** `{recon.format_inconsistency_count}`")

        with t_records:
            st.markdown("#### Missing Source Records in Target")
            if recon.missing_in_target:
                st.dataframe(pd.DataFrame(recon.missing_in_target), width="stretch", hide_index=True)
            else:
                st.success("All source primary keys exist in the target dataset.")

            st.markdown("#### Extra Records in Target")
            if recon.extra_in_target:
                st.dataframe(pd.DataFrame(recon.extra_in_target), width="stretch", hide_index=True)
            else:
                st.success("No unexpected extra records found in the target dataset.")

            st.markdown("#### Duplicate Primary Keys / Rows")
            d1, d2 = st.columns(2)
            d1.write(f"**Source duplicate rows:** `{recon.source_duplicate_rows or 'None'}`")
            d2.write(f"**Target duplicate rows:** `{recon.target_duplicate_rows or 'None'}`")

        with t_mismatches:
            mm_df = build_reconciliation_mismatches_dataframe(recon)
            if mm_df.empty:
                st.success("Zero field-level mismatches detected!")
            else:
                f1, f2, f3 = st.columns(3)
                m_types = sorted(mm_df["Mismatch Type"].unique().tolist())
                m_cols = sorted(mm_df["Source Column"].unique().tolist())
                sel_types = f1.multiselect("Mismatch Type", m_types, default=m_types)
                sel_cols = f2.multiselect("Column", m_cols, default=m_cols)
                key_filter = f3.text_input("Search Key", placeholder="e.g. E002")
                filtered = mm_df[
                    mm_df["Mismatch Type"].isin(sel_types)
                    & mm_df["Source Column"].isin(sel_cols)
                ]
                if key_filter.strip():
                    filtered = filtered[
                        filtered["Key"].str.contains(key_filter.strip(), case=False, na=False)
                    ]
                st.dataframe(filtered, width="stretch", hide_index=True)

        with t_schema:
            col_table = pd.DataFrame(
                [
                    {
                        "Source Column": c.source_column,
                        "Target Column": c.target_column,
                        "Source Type": c.source_inferred_type,
                        "Target Type": c.target_inferred_type,
                        "Type Compatible": c.type_compatible,
                        "Source Nulls": c.source_nulls,
                        "Target Nulls": c.target_nulls,
                        "Value Mismatches": c.value_mismatches,
                        "Null Mismatches": c.null_mismatches,
                        "Type Mismatches": c.type_mismatches,
                        "Format Inconsistencies": c.format_inconsistencies,
                    }
                    for c in recon.column_summaries
                ]
            )
            st.dataframe(col_table, width="stretch", hide_index=True)
            if recon.unmapped_source_columns or recon.unmapped_target_columns:
                st.caption(
                    f"Unmapped Source Columns: `{recon.unmapped_source_columns or 'None'}` | "
                    f"Unmapped Target Columns: `{recon.unmapped_target_columns or 'None'}`"
                )

        with t_ai:
            st.markdown("#### Deterministic Reconciliation Explanations & Suggested Fixes")
            recon_explanations = generate_reconciliation_explanations(recon)
            for item in recon_explanations:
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
            st.markdown("#### Optional Gemini AI Reconciliation Summary (Advisory)")
            recon_ai_key = f"recon_ai_summary_{meta['run_id']}_{ai_model}"
            if st.button("Generate Gemini Reconciliation Summary", type="primary", key="btn_recon_ai"):
                with st.spinner("Generating reconciliation summary via Google Gemini..."):
                    st.session_state[recon_ai_key] = generate_reconciliation_ai_summary(
                        recon,
                        api_key=ai_api_key or None,
                        model=ai_model or None,
                        run_metadata=meta,
                    )

            recon_ai_summary = st.session_state.get(recon_ai_key)
            if recon_ai_summary is not None:
                if recon_ai_summary["used_ai"]:
                    st.info(recon_ai_summary["message"])
                else:
                    st.warning(recon_ai_summary["message"])
                st.markdown(recon_ai_summary["narrative"])

        with t_reports:
            if meta.get("csv_key"):
                st.success(
                    f"Reports stored in S3: `s3://{meta.get('bucket')}/{aws_cfg.report_prefix}{meta['run_id']}/`"
                )
            b1, b2, b3 = st.columns(3)
            b1.download_button(
                "Download Reconciliation CSV",
                data=bundle["csv_text"],
                file_name=f"{meta['run_id']}_reconciliation.csv",
                mime="text/csv",
                width="stretch",
            )
            b2.download_button(
                "Download Reconciliation JSON",
                data=bundle["json_text"],
                file_name=f"{meta['run_id']}_reconciliation.json",
                mime="application/json",
                width="stretch",
            )
            b3.download_button(
                "Download Reconciliation HTML",
                data=bundle["html_text"],
                file_name=f"{meta['run_id']}_reconciliation.html",
                mime="text/html",
                width="stretch",
            )
            with st.expander("Preview JSON Report", expanded=False):
                st.code(bundle["json_text"][:4000], language="json")

        with t_history:
            _render_history_and_logs(aws_cfg)
    else:
        st.divider()
        _render_history_and_logs(aws_cfg)


def _render_history_and_logs(aws_cfg: AwsConfig) -> None:
    """Render S3 + local reconciliation history and recent CloudWatch Logs."""
    st.markdown("#### Reconciliation History")
    local_hist = load_local_history()
    s3_hist: list[dict[str, Any]] = []
    if aws_cfg.s3_bucket and st.button("Refresh History from S3", key="btn_refresh_hist"):
        try:
            s3_hist = list_reconciliation_history_from_s3(aws_cfg)
            st.session_state["s3_recon_history"] = s3_hist
        except Exception as exc:  # noqa: BLE001
            st.warning(f"Could not fetch S3 reconciliation history: {exc}")
    s3_hist = st.session_state.get("s3_recon_history", [])

    combined_by_id: dict[str, dict[str, Any]] = {}
    for item in local_hist + s3_hist:
        rid = item.get("run_id")
        if rid and rid not in combined_by_id:
            combined_by_id[rid] = item

    if combined_by_id:
        hist_rows = [
            {
                "Run ID": r.get("run_id"),
                "Timestamp (UTC)": r.get("created_at_utc"),
                "Mode": r.get("execution_mode"),
                "Source": r.get("source_name"),
                "Target": r.get("target_name"),
                "Match %": r.get("match_rate_pct"),
                "Mismatches": r.get("total_field_mismatches"),
                "Missing": r.get("missing_in_target_count"),
                "Extra": r.get("extra_in_target_count"),
                "Status": r.get("status"),
            }
            for r in combined_by_id.values()
        ]
        st.dataframe(pd.DataFrame(hist_rows), width="stretch", hide_index=True)

        s3_runs = [r for r in combined_by_id.values() if r.get("json_key")]
        if s3_runs and aws_cfg.s3_bucket:
            sel_run = st.selectbox(
                "Inspect stored S3 JSON report",
                options=[r["run_id"] for r in s3_runs],
                key="sel_s3_hist_run",
            )
            if st.button("Load S3 Report", key="btn_load_s3_hist"):
                meta_match = next(r for r in s3_runs if r["run_id"] == sel_run)
                try:
                    raw = fetch_s3_text_object(aws_cfg, meta_match["json_key"])
                    st.json(json.loads(raw))
                except Exception as exc:  # noqa: BLE001
                    st.error(f"Failed to fetch S3 report: {exc}")
    else:
        st.caption("No reconciliation runs recorded yet.")

    st.markdown("#### Amazon CloudWatch Logs")
    if aws_cfg.cloudwatch_log_group and st.button("Fetch CloudWatch Logs", key="btn_cw_logs"):
        try:
            events = fetch_cloudwatch_logs(aws_cfg, limit=25)
            st.session_state["cw_log_events"] = events
        except Exception as exc:  # noqa: BLE001
            st.warning(f"CloudWatch query skipped/failed: {exc}")
    cw_events = st.session_state.get("cw_log_events", [])
    if cw_events:
        st.dataframe(pd.DataFrame(cw_events), width="stretch", hide_index=True)
    else:
        st.caption("Click **Fetch CloudWatch Logs** when connected to AWS to inspect remote pipeline logs.")
