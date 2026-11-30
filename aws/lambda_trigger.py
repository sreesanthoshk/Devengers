"""AWS Lambda S3 event trigger for DataGuard AI reconciliation (recursion-safe)."""

from __future__ import annotations

import hashlib
import json
import logging
import os
from typing import Any
from urllib.parse import unquote_plus

import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

SUPPORTED_EXTENSIONS = (".csv", ".xlsx", ".xls")


def _normalize_prefix(prefix: str) -> str:
    clean = prefix.strip().lstrip("/")
    if clean and not clean.endswith("/"):
        clean += "/"
    return clean


def _find_matching_pair(
    s3_client: Any,
    bucket: str,
    event_key: str,
    source_prefix: str,
    target_prefix: str,
) -> tuple[str, str] | None:
    """Find corresponding source/target pair sharing the same filename under target/ or source/."""
    filename = event_key.rsplit("/", 1)[-1]
    if event_key.startswith(source_prefix):
        source_key = event_key
        candidate_target = f"{target_prefix}{filename}"
        try:
            s3_client.head_object(Bucket=bucket, Key=candidate_target)
            return source_key, candidate_target
        except ClientError:
            return None
    if event_key.startswith(target_prefix):
        target_key = event_key
        candidate_source = f"{source_prefix}{filename}"
        try:
            s3_client.head_object(Bucket=bucket, Key=candidate_source)
            return candidate_source, target_key
        except ClientError:
            return None
    return None


def lambda_handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Handle S3 ObjectCreated events and start Step Functions idempotently.

    Recursion safeguards:
    1. Only objects inside DATAGUARD_SOURCE_PREFIX or DATAGUARD_TARGET_PREFIX are processed.
    2. Objects inside DATAGUARD_REPORT_PREFIX (or any other prefix) are immediately ignored.
    3. Step Functions execution names are deterministic hashes, preventing duplicate runs.
    """
    region = os.environ.get("AWS_REGION", "us-east-1")
    source_prefix = _normalize_prefix(os.environ.get("DATAGUARD_SOURCE_PREFIX", "source/"))
    target_prefix = _normalize_prefix(os.environ.get("DATAGUARD_TARGET_PREFIX", "target/"))
    report_prefix = _normalize_prefix(os.environ.get("DATAGUARD_REPORT_PREFIX", "reports/"))
    state_machine_arn = os.environ["DATAGUARD_STATE_MACHINE_ARN"]

    s3_client = boto3.client("s3", region_name=region)
    sfn_client = boto3.client("stepfunctions", region_name=region)

    started: list[dict[str, Any]] = []
    ignored: list[dict[str, str]] = []

    for record in event.get("Records", []):
        bucket = record["s3"]["bucket"]["name"]
        key = unquote_plus(record["s3"]["object"]["key"])
        etag = str(record["s3"]["object"].get("eTag", "")).strip('"')

        if key.startswith(report_prefix) or not (
            key.startswith(source_prefix) or key.startswith(target_prefix)
        ):
            ignored.append({"key": key, "reason": "outside_source_or_target_prefix"})
            continue

        if not key.lower().endswith(SUPPORTED_EXTENSIONS):
            ignored.append({"key": key, "reason": "unsupported_extension"})
            continue

        pair = _find_matching_pair(s3_client, bucket, key, source_prefix, target_prefix)
        if pair is None:
            ignored.append({"key": key, "reason": "waiting_for_counterpart_file"})
            continue

        source_key, target_key = pair
        src_head = s3_client.head_object(Bucket=bucket, Key=source_key)
        tgt_head = s3_client.head_object(Bucket=bucket, Key=target_key)
        src_etag = str(src_head.get("ETag", etag)).strip('"')
        tgt_etag = str(tgt_head.get("ETag", etag)).strip('"')

        digest = hashlib.sha256(
            f"{bucket}|{source_key}|{src_etag}|{target_key}|{tgt_etag}".encode("utf-8")
        ).hexdigest()[:24]
        run_id = f"dg-{digest}"

        step_input = {
            "run_id": run_id,
            "bucket": bucket,
            "source_key": source_key,
            "target_key": target_key,
            "source_etag": src_etag,
            "target_etag": tgt_etag,
            "report_prefix": report_prefix,
            "primary_keys": [],
            "column_mappings": {},
            "trim_whitespace": True,
            "ignore_case": False,
            "numeric_tolerance": 0.0,
            "force_rerun": False,
        }

        try:
            resp = sfn_client.start_execution(
                stateMachineArn=state_machine_arn,
                name=run_id,
                input=json.dumps(step_input),
            )
            started.append({"run_id": run_id, "execution_arn": resp["executionArn"]})
            logger.info("Started Step Functions execution %s for %s vs %s", run_id, source_key, target_key)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ExecutionAlreadyExists":
                logger.info("Idempotent skip: execution %s already exists.", run_id)
                started.append({"run_id": run_id, "execution_arn": "already_exists"})
            else:
                raise

    return {"started": started, "ignored": ignored}
