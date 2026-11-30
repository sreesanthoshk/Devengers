"""AWS Lambda worker invoked by Step Functions for DataGuard AI reconciliation."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
from typing import Any

from aws_integration import (
    AwsConfig,
    check_existing_s3_run,
    emit_cloudwatch_log,
    fetch_dataframe_from_s3,
    upload_reconciliation_reports_to_s3,
)
from reconciliation import ReconciliationConfig, reconcile_datasets
from report import (
    build_reconciliation_csv,
    build_reconciliation_html,
    build_reconciliation_json,
)
from validation import run_validation

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


def lambda_handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Step Functions task dispatcher: validate -> reconcile -> publish_reports."""
    action = event.get("action", "reconcile_and_publish")
    region = event.get("region") or os.environ.get("AWS_REGION", "us-east-1")
    bucket = event["bucket"]
    source_key = event["source_key"]
    target_key = event["target_key"]
    report_prefix = event.get("report_prefix", "reports/")
    run_id = event["run_id"]

    cfg = AwsConfig(
        region=region,
        s3_bucket=bucket,
        report_prefix=report_prefix,
        cloudwatch_log_group=os.environ.get(
            "DATAGUARD_LOG_GROUP", "/aws/lambda/dataguard-ai-reconciliation"
        ),
    )

    if action == "validate_datasets":
        emit_cloudwatch_log(cfg, run_id, f"Validating source={source_key}, target={target_key}")
        src_df, src_etag = fetch_dataframe_from_s3(cfg, source_key)
        tgt_df, tgt_etag = fetch_dataframe_from_s3(cfg, target_key)
        src_val = run_validation(src_df)
        tgt_val = run_validation(tgt_df)
        return {
            **event,
            "source_etag": src_etag,
            "target_etag": tgt_etag,
            "source_quality_score": src_val.score.overall_score,
            "target_quality_score": tgt_val.score.overall_score,
        }

    # Idempotency check before heavy work or publishing
    if not event.get("force_rerun", False):
        existing = check_existing_s3_run(cfg, run_id)
        if existing is not None:
            emit_cloudwatch_log(cfg, run_id, "Idempotent hit: returning existing S3 reports.")
            return {**event, "status": "COMPLETED_CACHED", "metadata": existing}

    src_df, src_etag = fetch_dataframe_from_s3(cfg, source_key)
    tgt_df, tgt_etag = fetch_dataframe_from_s3(cfg, target_key)

    recon_cfg = ReconciliationConfig(
        primary_keys=event.get("primary_keys", []),
        column_mappings=event.get("column_mappings", {}),
        trim_whitespace=bool(event.get("trim_whitespace", True)),
        ignore_case=bool(event.get("ignore_case", False)),
        numeric_tolerance=float(event.get("numeric_tolerance", 0.0)),
    )

    emit_cloudwatch_log(cfg, run_id, "Running source-to-target reconciliation engine.")
    recon = reconcile_datasets(src_df, tgt_df, recon_cfg)

    run_metadata = {
        "run_id": run_id,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "execution_mode": "aws_step_functions",
        "bucket": bucket,
        "source_name": source_key,
        "target_name": target_key,
        "source_etag": src_etag,
        "target_etag": tgt_etag,
        "source_quality_score": event.get("source_quality_score"),
        "target_quality_score": event.get("target_quality_score"),
        "source_row_count": recon.source_row_count,
        "target_row_count": recon.target_row_count,
        "exact_match_count": recon.exact_match_count,
        "match_rate_pct": recon.match_rate_pct,
        "missing_in_target_count": recon.missing_in_target_count,
        "extra_in_target_count": recon.extra_in_target_count,
        "total_field_mismatches": recon.total_field_mismatches,
        "status": "SUCCEEDED",
    }

    csv_text = build_reconciliation_csv(recon)
    json_text = build_reconciliation_json(recon, run_metadata=run_metadata)
    html_text = build_reconciliation_html(recon, run_metadata=run_metadata)

    uploaded = upload_reconciliation_reports_to_s3(
        cfg,
        run_id=run_id,
        csv_text=csv_text,
        json_text=json_text,
        html_text=html_text,
        run_metadata=run_metadata,
    )
    emit_cloudwatch_log(
        cfg,
        run_id,
        "Published reconciliation reports to S3.",
        details={"uploaded_keys": uploaded},
    )

    return {
        "run_id": run_id,
        "status": "SUCCEEDED",
        "metadata": {**run_metadata, **uploaded},
    }
