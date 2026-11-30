"""AWS Boto3 integration, retry/idempotency helpers, CloudWatch logging, and history store."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
from io import BytesIO
import json
import logging
import os
from pathlib import Path
import time
from typing import Any, Callable, TypeVar

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import BotoCoreError, ClientError, EndpointConnectionError
import pandas as pd

logger = logging.getLogger("dataguard_ai.aws")
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    )
    logger.addHandler(handler)
logger.setLevel(logging.INFO)

T = TypeVar("T")
TRANSIENT_ERROR_CODES = {
    "Throttling",
    "ThrottlingException",
    "RequestLimitExceeded",
    "SlowDown",
    "ServiceUnavailable",
    "InternalError",
    "InternalServerError",
    "RequestTimeout",
}

LOCAL_HISTORY_FILE = Path(__file__).resolve().parent / ".dataguard_history.json"
DEFAULT_ENV_FILE = Path(__file__).resolve().parent / ".env"


def load_dotenv_file(env_path: Path = DEFAULT_ENV_FILE) -> None:
    """Load key=value pairs from .env into os.environ if not already set."""
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and val and key not in os.environ:
            os.environ[key] = val


@dataclass
class AwsConfig:
    """Environment-backed AWS configuration (uses IAM roles/default credential chain)."""

    region: str = "us-east-1"
    s3_bucket: str = ""
    source_prefix: str = "source/"
    target_prefix: str = "target/"
    report_prefix: str = "reports/"
    state_machine_arn: str = ""
    cloudwatch_log_group: str = "/aws/lambda/dataguard-ai-reconciliation"

    @classmethod
    def from_env(cls, env_path: Path = DEFAULT_ENV_FILE) -> "AwsConfig":
        """Load configuration from environment variables (and optional .env) without storing secrets."""
        load_dotenv_file(env_path)
        return cls(
            region=os.environ.get("AWS_REGION")
            or os.environ.get("AWS_DEFAULT_REGION")
            or "us-east-1",
            s3_bucket=os.environ.get("DATAGUARD_S3_BUCKET", "").strip(),
            source_prefix=_normalize_prefix(
                os.environ.get("DATAGUARD_SOURCE_PREFIX", "source/")
            ),
            target_prefix=_normalize_prefix(
                os.environ.get("DATAGUARD_TARGET_PREFIX", "target/")
            ),
            report_prefix=_normalize_prefix(
                os.environ.get("DATAGUARD_REPORT_PREFIX", "reports/")
            ),
            state_machine_arn=os.environ.get("DATAGUARD_STATE_MACHINE_ARN", "").strip(),
            cloudwatch_log_group=os.environ.get(
                "DATAGUARD_LOG_GROUP", "/aws/lambda/dataguard-ai-reconciliation"
            ).strip(),
        )


def _normalize_prefix(prefix: str) -> str:
    clean = prefix.strip().lstrip("/")
    if clean and not clean.endswith("/"):
        clean += "/"
    return clean


def _get_boto_client(service_name: str, region: str) -> Any:
    boto_cfg = BotoConfig(
        region_name=region,
        retries={"max_attempts": 4, "mode": "standard"},
        connect_timeout=10,
        read_timeout=30,
    )
    return boto3.client(service_name, region_name=region, config=boto_cfg)


def with_retry(
    operation: Callable[[], T],
    *,
    max_attempts: int = 3,
    base_delay: float = 0.5,
) -> T:
    """Execute a Boto3 operation with exponential backoff on transient AWS errors."""
    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            return operation()
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)
            if code in TRANSIENT_ERROR_CODES or status >= 500:
                last_exc = exc
                if attempt < max_attempts:
                    time.sleep(base_delay * (2 ** (attempt - 1)))
                    continue
            raise
        except (EndpointConnectionError, BotoCoreError) as exc:
            last_exc = exc
            if attempt < max_attempts:
                time.sleep(base_delay * (2 ** (attempt - 1)))
                continue
            raise
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("Retry loop terminated unexpectedly.")


def compute_idempotency_key(
    source_name: str,
    target_name: str,
    primary_keys: list[str],
    column_mappings: dict[str, str],
    source_etag: str = "",
    target_etag: str = "",
) -> str:
    """Compute a deterministic SHA-256 run key for idempotent reconciliation."""
    payload = {
        "source_name": source_name,
        "target_name": target_name,
        "source_etag": source_etag.strip('"'),
        "target_etag": target_etag.strip('"'),
        "primary_keys": sorted(primary_keys),
        "column_mappings": dict(sorted(column_mappings.items())),
    }
    encoded = json.dumps(payload, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:24]


def test_aws_connectivity(config: AwsConfig) -> dict[str, Any]:
    """Verify IAM credentials (STS) and optional S3 bucket accessibility."""
    try:
        sts = _get_boto_client("sts", config.region)
        identity = with_retry(lambda: sts.get_caller_identity())
        result: dict[str, Any] = {
            "ok": True,
            "account": identity.get("Account", ""),
            "arn": identity.get("Arn", ""),
            "bucket_ok": None,
            "message": f"Authenticated as {identity.get('Arn', 'IAM principal')}",
        }
        if config.s3_bucket:
            s3 = _get_boto_client("s3", config.region)
            with_retry(lambda: s3.head_bucket(Bucket=config.s3_bucket))
            result["bucket_ok"] = True
            result["message"] += f" | Bucket '{config.s3_bucket}' reachable."
        return result
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "bucket_ok": False,
            "message": f"AWS connection check failed: {exc}",
        }


def list_s3_datasets(config: AwsConfig, prefix: str) -> list[dict[str, Any]]:
    """List CSV and Excel objects in an S3 prefix."""
    if not config.s3_bucket:
        return []
    s3 = _get_boto_client("s3", config.region)
    norm_prefix = _normalize_prefix(prefix)
    paginator = s3.get_paginator("list_objects_v2")
    objects: list[dict[str, Any]] = []

    def _collect() -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for page in paginator.paginate(Bucket=config.s3_bucket, Prefix=norm_prefix):
            for obj in page.get("Contents", []):
                key = obj["Key"]
                lower = key.lower()
                if key.endswith("/") or not (
                    lower.endswith(".csv")
                    or lower.endswith(".xlsx")
                    or lower.endswith(".xls")
                ):
                    continue
                found.append(
                    {
                        "key": key,
                        "size_bytes": obj.get("Size", 0),
                        "etag": str(obj.get("ETag", "")).strip('"'),
                        "last_modified": (
                            obj["LastModified"].isoformat()
                            if hasattr(obj.get("LastModified"), "isoformat")
                            else str(obj.get("LastModified", ""))
                        ),
                    }
                )
        return sorted(found, key=lambda x: x["last_modified"], reverse=True)

    objects = with_retry(_collect)
    return objects


def fetch_dataframe_from_s3(
    config: AwsConfig, key: str
) -> tuple[pd.DataFrame, str]:
    """Download a CSV or Excel object from S3 and return (DataFrame, etag)."""
    if not config.s3_bucket:
        raise ValueError("S3 bucket name is required.")
    s3 = _get_boto_client("s3", config.region)
    resp = with_retry(lambda: s3.get_object(Bucket=config.s3_bucket, Key=key))
    raw_bytes = resp["Body"].read()
    etag = str(resp.get("ETag", "")).strip('"')
    buf = BytesIO(raw_bytes)
    lower = key.lower()
    if lower.endswith(".xlsx") or lower.endswith(".xls"):
        df = pd.read_excel(buf, dtype=object)
    else:
        df = pd.read_csv(buf, dtype=object, keep_default_na=True)
    return df, etag


def fetch_s3_text_object(config: AwsConfig, key: str) -> str:
    """Fetch UTF-8 text content from S3."""
    s3 = _get_boto_client("s3", config.region)
    resp = with_retry(lambda: s3.get_object(Bucket=config.s3_bucket, Key=key))
    return resp["Body"].read().decode("utf-8")


def upload_dataframe_to_s3(
    config: AwsConfig, df: pd.DataFrame, key: str
) -> str:
    """Upload a DataFrame as UTF-8 CSV to S3 and return its ETag."""
    if not config.s3_bucket:
        raise ValueError("S3 bucket name is required.")
    s3 = _get_boto_client("s3", config.region)
    csv_bytes = df.to_csv(index=False).encode("utf-8")
    resp = with_retry(
        lambda: s3.put_object(
            Bucket=config.s3_bucket,
            Key=key,
            Body=csv_bytes,
            ContentType="text/csv",
        )
    )
    return str(resp.get("ETag", "")).strip('"')


def check_existing_s3_run(
    config: AwsConfig, run_id: str
) -> dict[str, Any] | None:
    """Return existing run_metadata.json from S3 if this run_id already completed."""
    if not config.s3_bucket:
        return None
    s3 = _get_boto_client("s3", config.region)
    meta_key = f"{_normalize_prefix(config.report_prefix)}{run_id}/run_metadata.json"
    try:
        resp = with_retry(lambda: s3.get_object(Bucket=config.s3_bucket, Key=meta_key))
        return json.loads(resp["Body"].read().decode("utf-8"))
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code in ("NoSuchKey", "404", "NotFound"):
            return None
        raise


def upload_reconciliation_reports_to_s3(
    config: AwsConfig,
    run_id: str,
    csv_text: str,
    json_text: str,
    html_text: str,
    run_metadata: dict[str, Any],
) -> dict[str, str]:
    """Upload CSV, JSON, HTML reports and metadata to S3 under reports/<run_id>/."""
    if not config.s3_bucket:
        raise ValueError("S3 bucket name is required to upload reports.")
    s3 = _get_boto_client("s3", config.region)
    base_prefix = f"{_normalize_prefix(config.report_prefix)}{run_id}/"

    files = {
        "csv_key": (f"{base_prefix}reconciliation_report.csv", csv_text, "text/csv"),
        "json_key": (
            f"{base_prefix}reconciliation_report.json",
            json_text,
            "application/json",
        ),
        "html_key": (f"{base_prefix}reconciliation_report.html", html_text, "text/html"),
    }

    uploaded_keys: dict[str, str] = {}
    for label, (obj_key, body, content_type) in files.items():
        with_retry(
            lambda k=obj_key, b=body, ct=content_type: s3.put_object(
                Bucket=config.s3_bucket,
                Key=k,
                Body=b.encode("utf-8"),
                ContentType=ct,
            )
        )
        uploaded_keys[label] = obj_key

    enriched_meta = {**run_metadata, **uploaded_keys}
    meta_key = f"{base_prefix}run_metadata.json"
    with_retry(
        lambda: s3.put_object(
            Bucket=config.s3_bucket,
            Key=meta_key,
            Body=json.dumps(enriched_meta, indent=2).encode("utf-8"),
            ContentType="application/json",
        )
    )
    uploaded_keys["metadata_key"] = meta_key
    return uploaded_keys


def list_reconciliation_history_from_s3(
    config: AwsConfig, limit: int = 25
) -> list[dict[str, Any]]:
    """Read past reconciliation run metadata files stored under the S3 report prefix."""
    if not config.s3_bucket:
        return []
    s3 = _get_boto_client("s3", config.region)
    prefix = _normalize_prefix(config.report_prefix)
    paginator = s3.get_paginator("list_objects_v2")
    meta_objs: list[dict[str, Any]] = []

    def _list_meta() -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for page in paginator.paginate(Bucket=config.s3_bucket, Prefix=prefix):
            for obj in page.get("Contents", []):
                if obj["Key"].endswith("run_metadata.json"):
                    items.append(obj)
        items.sort(key=lambda o: str(o.get("LastModified", "")), reverse=True)
        return items[:limit]

    meta_objs = with_retry(_list_meta)
    history: list[dict[str, Any]] = []
    for obj in meta_objs:
        try:
            text = fetch_s3_text_object(config, obj["Key"])
            history.append(json.loads(text))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Skipping unreadable history metadata %s: %s", obj["Key"], exc)
    return history


def start_step_functions_reconciliation(
    config: AwsConfig,
    payload: dict[str, Any],
    execution_name: str,
) -> dict[str, Any]:
    """Start (or idempotently retrieve) an AWS Step Functions execution."""
    if not config.state_machine_arn:
        raise ValueError("Step Functions State Machine ARN is required.")
    sfn = _get_boto_client("stepfunctions", config.region)
    safe_name = execution_name[:80]

    try:
        resp = with_retry(
            lambda: sfn.start_execution(
                stateMachineArn=config.state_machine_arn,
                name=safe_name,
                input=json.dumps(payload),
            )
        )
        return {
            "execution_arn": resp["executionArn"],
            "already_exists": False,
            "status": "RUNNING",
        }
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code == "ExecutionAlreadyExists":
            # Construct deterministic execution ARN from stateMachineArn
            exec_arn = config.state_machine_arn.replace(
                ":stateMachine:", ":execution:"
            ) + f":{safe_name}"
            return {
                "execution_arn": exec_arn,
                "already_exists": True,
                "status": "RUNNING",
            }
        raise


def get_step_functions_status(
    config: AwsConfig, execution_arn: str
) -> dict[str, Any]:
    """Poll current status and output of an AWS Step Functions execution."""
    sfn = _get_boto_client("stepfunctions", config.region)
    resp = with_retry(lambda: sfn.describe_execution(executionArn=execution_arn))
    parsed_output = None
    if resp.get("output"):
        try:
            parsed_output = json.loads(resp["output"])
        except json.JSONDecodeError:
            parsed_output = resp["output"]
    return {
        "status": resp.get("status", "UNKNOWN"),
        "start_date": (
            resp["startDate"].isoformat()
            if hasattr(resp.get("startDate"), "isoformat")
            else str(resp.get("startDate", ""))
        ),
        "stop_date": (
            resp["stopDate"].isoformat()
            if hasattr(resp.get("stopDate"), "isoformat")
            else str(resp.get("stopDate", ""))
        ),
        "output": parsed_output,
        "error": resp.get("error", ""),
        "cause": resp.get("cause", ""),
    }


def emit_cloudwatch_log(
    config: AwsConfig,
    run_id: str,
    message: str,
    level: str = "INFO",
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Emit structured log locally and optionally to Amazon CloudWatch Logs."""
    entry = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "run_id": run_id,
        "level": level,
        "message": message,
        "details": details or {},
    }
    log_line = json.dumps(entry)
    getattr(logger, level.lower(), logger.info)(log_line)

    if not config.cloudwatch_log_group or not config.s3_bucket:
        return {"cloudwatch_sent": False, "entry": entry}

    try:
        logs_client = _get_boto_client("logs", config.region)
        stream_name = f"dataguard-{datetime.now(timezone.utc).strftime('%Y-%m-%d')}"
        try:
            logs_client.create_log_group(logGroupName=config.cloudwatch_log_group)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "ResourceAlreadyExistsException":
                raise
        try:
            logs_client.create_log_stream(
                logGroupName=config.cloudwatch_log_group, logStreamName=stream_name
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "ResourceAlreadyExistsException":
                raise
        logs_client.put_log_events(
            logGroupName=config.cloudwatch_log_group,
            logStreamName=stream_name,
            logEvents=[
                {
                    "timestamp": int(time.time() * 1000),
                    "message": log_line,
                }
            ],
        )
        return {"cloudwatch_sent": True, "entry": entry}
    except Exception as exc:  # noqa: BLE001 - CloudWatch optional when running locally
        logger.debug("CloudWatch put_log_events skipped: %s", exc)
        return {"cloudwatch_sent": False, "entry": entry}


def fetch_cloudwatch_logs(
    config: AwsConfig, limit: int = 30
) -> list[dict[str, Any]]:
    """Fetch recent reconciliation log events from Amazon CloudWatch Logs."""
    if not config.cloudwatch_log_group:
        return []
    logs_client = _get_boto_client("logs", config.region)
    streams_resp = with_retry(
        lambda: logs_client.describe_log_streams(
            logGroupName=config.cloudwatch_log_group,
            orderBy="LastEventTime",
            descending=True,
            limit=5,
        )
    )
    collected: list[dict[str, Any]] = []
    for stream in streams_resp.get("logStreams", []):
        stream_name = stream.get("logStreamName", "")
        if not stream_name:
            continue
        ev_resp = with_retry(
            lambda sn=stream_name: logs_client.get_log_events(
                logGroupName=config.cloudwatch_log_group,
                logStreamName=sn,
                limit=limit,
                startFromHead=False,
            )
        )
        for e in ev_resp.get("events", []):
            collected.append(
                {
                    "timestamp_ms": e.get("timestamp", 0),
                    "timestamp": datetime.fromtimestamp(
                        e["timestamp"] / 1000.0, tz=timezone.utc
                    ).isoformat(),
                    "stream": stream_name,
                    "message": e.get("message", ""),
                }
            )
    collected.sort(key=lambda x: x["timestamp_ms"], reverse=True)
    return [
        {k: v for k, v in item.items() if k != "timestamp_ms"}
        for item in collected[:limit]
    ]


def append_local_history(
    record: dict[str, Any], history_path: Path = LOCAL_HISTORY_FILE
) -> None:
    """Persist reconciliation run metadata locally for offline history tracking."""
    existing = load_local_history(history_path=history_path)
    filtered = [r for r in existing if r.get("run_id") != record.get("run_id")]
    updated = [record] + filtered
    history_path.write_text(json.dumps(updated[:50], indent=2), encoding="utf-8")


def load_local_history(
    history_path: Path = LOCAL_HISTORY_FILE,
) -> list[dict[str, Any]]:
    """Load local reconciliation history records."""
    if not history_path.exists():
        return []
    try:
        data = json.loads(history_path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def config_to_dict(config: AwsConfig) -> dict[str, Any]:
    """Serialize AwsConfig into a dictionary."""
    return asdict(config)
