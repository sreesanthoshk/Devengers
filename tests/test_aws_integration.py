"""Unit tests for AWS integration, retry/idempotency, Step Functions, and Lambdas."""

from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
import sys
from unittest.mock import MagicMock

from botocore.exceptions import ClientError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import aws_integration  # noqa: E402
from aws import lambda_trigger, lambda_worker  # noqa: E402


def _client_error(code: str, message: str = "err", status: int = 400) -> ClientError:
    return ClientError(
        {
            "Error": {"Code": code, "Message": message},
            "ResponseMetadata": {"HTTPStatusCode": status},
        },
        "TestOperation",
    )


def test_idempotency_key_is_deterministic() -> None:
    k1 = aws_integration.compute_idempotency_key(
        "source/a.csv",
        "target/a.csv",
        ["id"],
        {"id": "id", "email": "email"},
        source_etag='"abc"',
        target_etag='"def"',
    )
    k2 = aws_integration.compute_idempotency_key(
        "source/a.csv",
        "target/a.csv",
        ["id"],
        {"email": "email", "id": "id"},
        source_etag="abc",
        target_etag="def",
    )
    assert k1 == k2
    assert len(k1) == 24


def test_with_retry_recovers_from_transient_throttling() -> None:
    calls = {"count": 0}

    def flaky_op() -> str:
        calls["count"] += 1
        if calls["count"] < 2:
            raise _client_error("ThrottlingException", status=429)
        return "ok"

    assert aws_integration.with_retry(flaky_op, max_attempts=3, base_delay=0.001) == "ok"
    assert calls["count"] == 2


def test_s3_fetch_and_upload_with_mocked_boto3(monkeypatch) -> None:
    fake_s3 = MagicMock()
    csv_body = b"id,name\n1,Alice\n"
    fake_s3.get_object.return_value = {
        "Body": BytesIO(csv_body),
        "ETag": '"etag123"',
    }

    monkeypatch.setattr(aws_integration, "_get_boto_client", lambda svc, region: fake_s3)

    cfg = aws_integration.AwsConfig(region="us-east-1", s3_bucket="my-bucket")
    df, etag = aws_integration.fetch_dataframe_from_s3(cfg, "source/test.csv")
    assert len(df) == 1
    assert etag == "etag123"

    uploaded = aws_integration.upload_reconciliation_reports_to_s3(
        cfg,
        run_id="dg-run1",
        csv_text="a,b\n1,2\n",
        json_text="{}",
        html_text="<html></html>",
        run_metadata={"run_id": "dg-run1"},
    )
    assert uploaded["csv_key"] == "reports/dg-run1/reconciliation_report.csv"
    assert uploaded["json_key"] == "reports/dg-run1/reconciliation_report.json"
    assert uploaded["html_key"] == "reports/dg-run1/reconciliation_report.html"
    assert fake_s3.put_object.call_count == 4  # csv, json, html, run_metadata.json


def test_step_functions_start_handles_idempotent_duplicate(monkeypatch) -> None:
    fake_sfn = MagicMock()
    fake_sfn.start_execution.side_effect = _client_error("ExecutionAlreadyExists")
    monkeypatch.setattr(aws_integration, "_get_boto_client", lambda svc, region: fake_sfn)

    cfg = aws_integration.AwsConfig(
        region="us-east-1",
        state_machine_arn="arn:aws:states:us-east-1:123456789012:stateMachine:DataGuardWF",
    )
    res = aws_integration.start_step_functions_reconciliation(cfg, {"x": 1}, "dg-run1")
    assert res["already_exists"] is True
    assert res["execution_arn"].endswith(":execution:DataGuardWF:dg-run1")


def test_lambda_trigger_prevents_recursion_and_starts_matching_pair(monkeypatch) -> None:
    monkeypatch.setenv(
        "DATAGUARD_STATE_MACHINE_ARN",
        "arn:aws:states:us-east-1:123456789012:stateMachine:DataGuardWF",
    )
    monkeypatch.setenv("DATAGUARD_SOURCE_PREFIX", "source/")
    monkeypatch.setenv("DATAGUARD_TARGET_PREFIX", "target/")
    monkeypatch.setenv("DATAGUARD_REPORT_PREFIX", "reports/")

    fake_s3 = MagicMock()
    fake_s3.head_object.return_value = {"ETag": '"etag1"'}
    fake_sfn = MagicMock()
    fake_sfn.start_execution.return_value = {"executionArn": "arn:aws:states:exec:1"}

    def client_factory(service, region_name=None):
        return fake_s3 if service == "s3" else fake_sfn

    monkeypatch.setattr(lambda_trigger.boto3, "client", client_factory)

    event = {
        "Records": [
            {
                "s3": {
                    "bucket": {"name": "dg-bucket"},
                    "object": {"key": "reports/dg-123/reconciliation_report.csv", "eTag": "abc"},
                }
            },
            {
                "s3": {
                    "bucket": {"name": "dg-bucket"},
                    "object": {"key": "source/employees.csv", "eTag": "def"},
                }
            },
        ]
    }
    out = lambda_trigger.lambda_handler(event)
    assert len(out["ignored"]) == 1
    assert out["ignored"][0]["reason"] == "outside_source_or_target_prefix"
    assert len(out["started"]) == 1
    assert fake_sfn.start_execution.call_count == 1
    sfn_input = json.loads(fake_sfn.start_execution.call_args.kwargs["input"])
    assert sfn_input["primary_keys"] == []
    assert sfn_input["column_mappings"] == {}
    assert sfn_input["trim_whitespace"] is True


def test_aws_config_loads_dotenv_file(tmp_path, monkeypatch) -> None:
    for var in (
        "AWS_REGION",
        "DATAGUARD_S3_BUCKET",
        "DATAGUARD_STATE_MACHINE_ARN",
    ):
        monkeypatch.delenv(var, raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "AWS_REGION=ap-south-1\n"
        "DATAGUARD_S3_BUCKET=test-dg-bucket\n"
        "DATAGUARD_STATE_MACHINE_ARN=arn:aws:states:ap-south-1:111:stateMachine:DG\n",
        encoding="utf-8",
    )
    cfg = aws_integration.AwsConfig.from_env(env_path=env_file)
    assert cfg.region == "ap-south-1"
    assert cfg.s3_bucket == "test-dg-bucket"
    assert cfg.state_machine_arn.endswith(":stateMachine:DG")


def test_lambda_worker_reconcile_and_publish_mocked(monkeypatch) -> None:
    stored: dict[str, bytes] = {}
    src_csv = b"employee_id,salary\nE001,85000\nE002,96000\n"
    tgt_csv = b"employee_id,salary\nE001,85000\nE002,99000\n"

    fake_s3 = MagicMock()

    def fake_get_object(Bucket, Key):
        if Key == "source/emp.csv":
            return {"Body": BytesIO(src_csv), "ETag": '"s1"'}
        if Key == "target/emp.csv":
            return {"Body": BytesIO(tgt_csv), "ETag": '"t1"'}
        if Key in stored:
            return {"Body": BytesIO(stored[Key]), "ETag": '"r1"'}
        raise _client_error("NoSuchKey", status=404)

    def fake_put_object(Bucket, Key, Body, ContentType=None):
        stored[Key] = Body

    fake_s3.get_object.side_effect = fake_get_object
    fake_s3.put_object.side_effect = fake_put_object

    monkeypatch.setattr(aws_integration, "_get_boto_client", lambda svc, region: fake_s3)
    monkeypatch.setattr(
        lambda_worker,
        "emit_cloudwatch_log",
        lambda *args, **kwargs: {"cloudwatch_sent": False},
    )

    resp = lambda_worker.lambda_handler(
        {
            "action": "reconcile_and_publish",
            "run_id": "dg-unit-1",
            "bucket": "dg-bucket",
            "source_key": "source/emp.csv",
            "target_key": "target/emp.csv",
            "report_prefix": "reports/",
            "primary_keys": ["employee_id"],
            "column_mappings": {"employee_id": "employee_id", "salary": "salary"},
        }
    )
    assert resp["status"] == "SUCCEEDED"
    assert "reports/dg-unit-1/reconciliation_report.csv" in stored
    assert "reports/dg-unit-1/reconciliation_report.json" in stored
    assert "reports/dg-unit-1/reconciliation_report.html" in stored
    meta = json.loads(stored["reports/dg-unit-1/run_metadata.json"].decode("utf-8"))
    assert meta["total_field_mismatches"] == 1
