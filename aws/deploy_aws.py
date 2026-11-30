"""Automated, idempotent AWS provisioning script for DataGuard AI.

Prerequisites:
    1. Authenticate your AWS session first (e.g., `aws login` or `aws configure`).
    2. Run: `python aws/deploy_aws.py --upload-samples`

This script uses the active Boto3 credential chain (never hardcodes credentials)
and provisions:
    - Amazon S3 bucket (with public access block, AES256 encryption, and source/target/reports prefixes)
    - Least-privilege IAM roles for Lambda and Step Functions
    - Packaged AWS Lambda functions (dataguard-ai-worker & dataguard-ai-s3-trigger)
    - AWS Step Functions state machine (DataGuardReconciliationWorkflow)
    - Recursion-safe S3 event notifications (source/ and target/ only)
    - Local .env file for automatic Streamlit configuration
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import time
from typing import Any
import zipfile

import boto3
from botocore.exceptions import ClientError

PROJECT_ROOT = Path(__file__).resolve().parents[1]
AWS_DIR = PROJECT_ROOT / "aws"

LAMBDA_ROLE_NAME = "DataGuardLambdaExecutionRole"
SFN_ROLE_NAME = "DataGuardStepFunctionsRole"
WORKER_LAMBDA_NAME = "dataguard-ai-worker"
TRIGGER_LAMBDA_NAME = "dataguard-ai-s3-trigger"
STATE_MACHINE_NAME = "DataGuardReconciliationWorkflow"
LOG_GROUP_NAME = "/aws/lambda/dataguard-ai-reconciliation"

CORE_APP_FILES = [
    "validation.py",
    "reconciliation.py",
    "report.py",
    "aws_integration.py",
    "ai_explanation.py",
]


def _ensure_s3_bucket(s3: Any, bucket: str, region: str) -> None:
    try:
        s3.head_bucket(Bucket=bucket)
        print(f"[OK] S3 bucket already exists: {bucket}")
    except ClientError:
        kwargs: dict[str, Any] = {"Bucket": bucket}
        if region != "us-east-1":
            kwargs["CreateBucketConfiguration"] = {"LocationConstraint": region}
        s3.create_bucket(**kwargs)
        print(f"[CREATED] S3 bucket: {bucket}")

    s3.put_public_access_block(
        Bucket=bucket,
        PublicAccessBlockConfiguration={
            "BlockPublicAcls": True,
            "IgnorePublicAcls": True,
            "BlockPublicPolicy": True,
            "RestrictPublicBuckets": True,
        },
    )
    s3.put_bucket_encryption(
        Bucket=bucket,
        ServerSideEncryptionConfiguration={
            "Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]
        },
    )
    for prefix in ("source/", "target/", "reports/"):
        s3.put_object(Bucket=bucket, Key=prefix, Body=b"")


def _ensure_iam_role(
    iam: Any,
    role_name: str,
    trust_service: str,
    inline_policy_name: str,
    policy_doc: dict[str, Any],
    managed_arns: list[str] | None = None,
) -> tuple[str, bool]:
    trust_policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Service": trust_service},
                "Action": "sts:AssumeRole",
            }
        ],
    }
    created = False
    try:
        resp = iam.get_role(RoleName=role_name)
        role_arn = resp["Role"]["Arn"]
        print(f"[OK] IAM role exists: {role_name}")
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "NoSuchEntity":
            raise
        resp = iam.create_role(
            RoleName=role_name,
            AssumeRolePolicyDocument=json.dumps(trust_policy),
            Description=f"Least-privilege role for DataGuard AI ({trust_service})",
        )
        role_arn = resp["Role"]["Arn"]
        created = True
        print(f"[CREATED] IAM role: {role_name}")

    for arn in managed_arns or []:
        iam.attach_role_policy(RoleName=role_name, PolicyArn=arn)

    iam.put_role_policy(
        RoleName=role_name,
        PolicyName=inline_policy_name,
        PolicyDocument=json.dumps(policy_doc),
    )
    return role_arn, created


def _build_lambda_zip(output_zip: Path) -> Path:
    output_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for filename in CORE_APP_FILES:
            src = PROJECT_ROOT / filename
            if src.exists():
                zf.write(src, arcname=filename)

        for py_file in AWS_DIR.glob("*.py"):
            if py_file.name != "deploy_aws.py":
                zf.write(py_file, arcname=f"aws/{py_file.name}")

    print(f"[PACKAGED] Lambda code bundle: {output_zip} ({output_zip.stat().st_size // 1024} KB)")
    return output_zip


def _ensure_pandas_layer(
    lambda_client: Any,
    s3_client: Any,
    bucket: str,
    layer_name: str = "dataguard-pandas-openpyxl-py312",
) -> list[str]:
    """Build (if needed) and publish a clean Linux x86_64 pandas+openpyxl Lambda layer."""
    layer_root = AWS_DIR / "dist" / "layer"
    layer_python = layer_root / "python"
    layer_zip = AWS_DIR / "dist" / "dataguard_pandas_layer.zip"

    if not layer_python.exists() or not any(layer_python.iterdir()):
        layer_python.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                "uv",
                "pip",
                "install",
                "--target",
                str(layer_python),
                "--python-platform",
                "x86_64-manylinux2014",
                "--python-version",
                "3.12",
                "--only-binary=:all:",
                "pandas",
                "openpyxl",
            ],
            check=True,
        )

    if not layer_zip.exists():
        with zipfile.ZipFile(layer_zip, "w", zipfile.ZIP_DEFLATED) as zf:
            for item in layer_root.rglob("*"):
                if item.is_file() and "__pycache__" not in item.parts:
                    zf.write(item, arcname=str(item.relative_to(layer_root)))
        print(f"[PACKAGED] Pandas layer zip: {layer_zip} ({layer_zip.stat().st_size // (1024 * 1024)} MB)")

    try:
        existing = lambda_client.list_layer_versions(LayerName=layer_name, MaxItems=1).get(
            "LayerVersions", []
        )
        if existing:
            arn = existing[0]["LayerVersionArn"]
            print(f"[OK] Reusing existing Lambda layer: {arn}")
            return [arn]
    except ClientError:
        pass

    s3_layer_key = "deployments/dataguard_pandas_layer.zip"
    s3_client.upload_file(str(layer_zip), bucket, s3_layer_key)
    resp = lambda_client.publish_layer_version(
        LayerName=layer_name,
        Description="Linux x86_64 pandas + openpyxl for DataGuard AI Python 3.12",
        Content={"S3Bucket": bucket, "S3Key": s3_layer_key},
        CompatibleRuntimes=["python3.12"],
        CompatibleArchitectures=["x86_64"],
    )
    arn = resp["LayerVersionArn"]
    print(f"[CREATED] Lambda layer: {arn}")
    return [arn]


def _upsert_lambda(
    lambda_client: Any,
    *,
    function_name: str,
    handler: str,
    role_arn: str,
    zip_bytes: bytes,
    env_vars: dict[str, str],
    layers: list[str],
    timeout: int = 120,
    memory_size: int = 1024,
) -> str:
    try:
        lambda_client.get_function(FunctionName=function_name)
        lambda_client.update_function_code(
            FunctionName=function_name, ZipFile=zip_bytes, Publish=True
        )
        waiter = lambda_client.get_waiter("function_updated_v2")
        waiter.wait(FunctionName=function_name)
        resp = lambda_client.update_function_configuration(
            FunctionName=function_name,
            Role=role_arn,
            Handler=handler,
            Runtime="python3.12",
            Timeout=timeout,
            MemorySize=memory_size,
            Environment={"Variables": env_vars},
            Layers=layers,
        )
        waiter.wait(FunctionName=function_name)
        print(f"[UPDATED] Lambda function: {function_name}")
        return resp["FunctionArn"]
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ResourceNotFoundException":
            raise
        resp = lambda_client.create_function(
            FunctionName=function_name,
            Runtime="python3.12",
            Role=role_arn,
            Handler=handler,
            Code={"ZipFile": zip_bytes},
            Timeout=timeout,
            MemorySize=memory_size,
            Publish=True,
            Environment={"Variables": env_vars},
            Layers=layers,
        )
        waiter = lambda_client.get_waiter("function_active_v2")
        waiter.wait(FunctionName=function_name)
        print(f"[CREATED] Lambda function: {function_name}")
        return resp["FunctionArn"]


def _upsert_state_machine(
    sfn: Any,
    *,
    name: str,
    role_arn: str,
    definition_json: str,
    account_id: str,
    region: str,
) -> str:
    candidate_arn = f"arn:aws:states:{region}:{account_id}:stateMachine:{name}"
    try:
        sfn.describe_state_machine(stateMachineArn=candidate_arn)
        sfn.update_state_machine(
            stateMachineArn=candidate_arn,
            definition=definition_json,
            roleArn=role_arn,
        )
        print(f"[UPDATED] Step Functions state machine: {candidate_arn}")
        return candidate_arn
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "StateMachineDoesNotExist":
            raise
        resp = sfn.create_state_machine(
            name=name,
            definition=definition_json,
            roleArn=role_arn,
            type="STANDARD",
        )
        print(f"[CREATED] Step Functions state machine: {resp['stateMachineArn']}")
        return resp["stateMachineArn"]


def _wire_s3_notification(
    s3: Any,
    lambda_client: Any,
    *,
    bucket: str,
    trigger_arn: str,
) -> None:
    try:
        lambda_client.add_permission(
            FunctionName=TRIGGER_LAMBDA_NAME,
            StatementId="DataGuardS3InvokePermission",
            Action="lambda:InvokeFunction",
            Principal="s3.amazonaws.com",
            SourceArn=f"arn:aws:s3:::{bucket}",
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ResourceConflictException":
            raise

    notif_cfg = {
        "LambdaFunctionConfigurations": [
            {
                "Id": "DataGuardSourceCsvTrigger",
                "LambdaFunctionArn": trigger_arn,
                "Events": ["s3:ObjectCreated:*"],
                "Filter": {
                    "Key": {
                        "FilterRules": [
                            {"Name": "prefix", "Value": "source/"},
                            {"Name": "suffix", "Value": ".csv"},
                        ]
                    }
                },
            },
            {
                "Id": "DataGuardTargetCsvTrigger",
                "LambdaFunctionArn": trigger_arn,
                "Events": ["s3:ObjectCreated:*"],
                "Filter": {
                    "Key": {
                        "FilterRules": [
                            {"Name": "prefix", "Value": "target/"},
                            {"Name": "suffix", "Value": ".csv"},
                        ]
                    }
                },
            },
        ]
    }
    s3.put_bucket_notification_configuration(
        Bucket=bucket,
        NotificationConfiguration=notif_cfg,
    )
    print(f"[OK] S3 event notifications wired on bucket '{bucket}' (source/*.csv & target/*.csv)")


def deploy(bucket: str | None, region: str | None, upload_samples: bool) -> None:
    session = boto3.session.Session(region_name=region) if region else boto3.session.Session()
    resolved_region = session.region_name or "us-east-1"

    sts = session.client("sts", region_name=resolved_region)
    identity = sts.get_caller_identity()
    account_id = identity["Account"]
    print(f"[AUTH] Using AWS account {account_id} in region {resolved_region} ({identity['Arn']})")

    resolved_bucket = bucket or f"dataguard-ai-{account_id}-{resolved_region}"

    s3 = session.client("s3", region_name=resolved_region)
    iam = session.client("iam", region_name=resolved_region)
    lambda_client = session.client("lambda", region_name=resolved_region)
    sfn = session.client("stepfunctions", region_name=resolved_region)

    # 1. S3 bucket & prefixes
    _ensure_s3_bucket(s3, resolved_bucket, resolved_region)

    # 2. IAM Policy & Roles
    policy_template = (AWS_DIR / "iam_policy.json").read_text(encoding="utf-8")
    resolved_policy_text = (
        policy_template.replace("${DATAGUARD_S3_BUCKET}", resolved_bucket)
        .replace("${AWS_REGION}", resolved_region)
        .replace("${AWS_ACCOUNT_ID}", account_id)
    )
    policy_doc = json.loads(resolved_policy_text)

    lambda_role_arn, lambda_created = _ensure_iam_role(
        iam,
        role_name=LAMBDA_ROLE_NAME,
        trust_service="lambda.amazonaws.com",
        inline_policy_name="DataGuardLambdaAccessPolicy",
        policy_doc=policy_doc,
        managed_arns=[
            "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
        ],
    )

    if lambda_created:
        print("[WAIT] Waiting 10s for IAM role propagation...")
        time.sleep(10)

    # 3. Package Lambda zip & ensure clean Pandas+OpenPyXL layer
    zip_path = _build_lambda_zip(AWS_DIR / "dist" / "dataguard_lambda.zip")
    zip_bytes = zip_path.read_bytes()
    layers = _ensure_pandas_layer(lambda_client, s3, resolved_bucket)

    # 4. Deploy Worker Lambda
    worker_arn = _upsert_lambda(
        lambda_client,
        function_name=WORKER_LAMBDA_NAME,
        handler="aws.lambda_worker.lambda_handler",
        role_arn=lambda_role_arn,
        zip_bytes=zip_bytes,
        env_vars={"DATAGUARD_LOG_GROUP": LOG_GROUP_NAME},
        layers=layers,
        timeout=180,
        memory_size=1024,
    )

    # 5. Deploy Step Functions State Machine
    sfn_policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": ["lambda:InvokeFunction"],
                "Resource": [worker_arn, f"{worker_arn}:*"],
            }
        ],
    }
    sfn_role_arn, sfn_created = _ensure_iam_role(
        iam,
        role_name=SFN_ROLE_NAME,
        trust_service="states.amazonaws.com",
        inline_policy_name="DataGuardStepFunctionsInvokePolicy",
        policy_doc=sfn_policy,
    )
    if sfn_created:
        print("[WAIT] Waiting 10s for Step Functions IAM role propagation...")
        time.sleep(10)

    sfn_def = (AWS_DIR / "step_functions_definition.json").read_text(encoding="utf-8")
    sfn_def = sfn_def.replace("${DATAGUARD_WORKER_LAMBDA_ARN}", worker_arn)
    state_machine_arn = _upsert_state_machine(
        sfn,
        name=STATE_MACHINE_NAME,
        role_arn=sfn_role_arn,
        definition_json=sfn_def,
        account_id=account_id,
        region=resolved_region,
    )

    # 6. Deploy S3 Event Trigger Lambda & wire bucket notifications
    trigger_arn = _upsert_lambda(
        lambda_client,
        function_name=TRIGGER_LAMBDA_NAME,
        handler="aws.lambda_trigger.lambda_handler",
        role_arn=lambda_role_arn,
        zip_bytes=zip_bytes,
        env_vars={
            "DATAGUARD_SOURCE_PREFIX": "source/",
            "DATAGUARD_TARGET_PREFIX": "target/",
            "DATAGUARD_REPORT_PREFIX": "reports/",
            "DATAGUARD_STATE_MACHINE_ARN": state_machine_arn,
        },
        layers=[],
        timeout=30,
        memory_size=256,
    )
    _wire_s3_notification(
        s3, lambda_client, bucket=resolved_bucket, trigger_arn=trigger_arn
    )

    # 7. Optionally upload sample source & target CSVs
    if upload_samples:
        src_sample = PROJECT_ROOT / "sample_data" / "sample_employees_clean.csv"
        tgt_sample = PROJECT_ROOT / "sample_data" / "sample_target_employees.csv"
        s3.upload_file(str(src_sample), resolved_bucket, "source/employees.csv")
        s3.upload_file(str(tgt_sample), resolved_bucket, "target/employees.csv")
        print(
            f"[UPLOADED] Sample datasets to s3://{resolved_bucket}/source/employees.csv "
            f"and s3://{resolved_bucket}/target/employees.csv"
        )

    # 8. Write local .env for Streamlit
    env_file = PROJECT_ROOT / ".env"
    env_content = "\n".join(
        [
            f"AWS_REGION={resolved_region}",
            f"DATAGUARD_S3_BUCKET={resolved_bucket}",
            "DATAGUARD_SOURCE_PREFIX=source/",
            "DATAGUARD_TARGET_PREFIX=target/",
            "DATAGUARD_REPORT_PREFIX=reports/",
            f"DATAGUARD_STATE_MACHINE_ARN={state_machine_arn}",
            f"DATAGUARD_LOG_GROUP={LOG_GROUP_NAME}",
            "",
        ]
    )
    env_file.write_text(env_content, encoding="utf-8")
    print(f"[WRITTEN] {env_file}")
    print("\nDeployment complete! Launch Streamlit with: .\\.venv\\Scripts\\streamlit.exe run app.py")


def main() -> None:
    parser = argparse.ArgumentParser(description="Deploy DataGuard AI AWS infrastructure")
    parser.add_argument("--bucket", default=None, help="Target S3 bucket name")
    parser.add_argument("--region", default=None, help="AWS region (e.g. us-east-1)")
    parser.add_argument(
        "--upload-samples",
        action="store_true",
        help="Upload sample source & target CSVs to S3 after deployment",
    )
    args = parser.parse_args()
    deploy(bucket=args.bucket, region=args.region, upload_samples=args.upload_samples)


if __name__ == "__main__":
    main()
