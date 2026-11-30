"""Create a least-privilege IAM user + access key for Streamlit Cloud and write gitignored TOML secrets."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import boto3
from botocore.exceptions import ClientError

PROJECT_ROOT = Path(__file__).resolve().parents[1]
AWS_DIR = PROJECT_ROOT / "aws"
IAM_USER_NAME = "dataguard-streamlit-cloud"
OUTPUT_SECRETS_FILE = PROJECT_ROOT / ".streamlit_cloud_secrets.toml"


def _load_env_dict(env_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_path.exists():
        return values
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        values[k.strip()] = v.strip().strip('"').strip("'")
    return values


def main() -> None:
    env_vals = _load_env_dict(PROJECT_ROOT / ".env")
    region = env_vals.get("AWS_REGION", "us-east-1")
    bucket = env_vals.get("DATAGUARD_S3_BUCKET", "")
    sfn_arn = env_vals.get("DATAGUARD_STATE_MACHINE_ARN", "")
    log_group = env_vals.get(
        "DATAGUARD_LOG_GROUP", "/aws/lambda/dataguard-ai-reconciliation"
    )
    gemini_key = env_vals.get("GEMINI_API_KEY", "")

    session = boto3.session.Session(region_name=region)
    sts = session.client("sts", region_name=region)
    identity = sts.get_caller_identity()
    account_id = identity["Account"]
    if not bucket:
        bucket = f"dataguard-ai-{account_id}-{region}"
    if not sfn_arn:
        sfn_arn = (
            f"arn:aws:states:{region}:{account_id}:stateMachine:"
            "DataGuardReconciliationWorkflow"
        )

    iam = session.client("iam", region_name=region)
    try:
        iam.get_user(UserName=IAM_USER_NAME)
        print(f"[OK] IAM user exists: {IAM_USER_NAME}")
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "NoSuchEntity":
            raise
        iam.create_user(UserName=IAM_USER_NAME)
        print(f"[CREATED] IAM user: {IAM_USER_NAME}")

    policy_template = (AWS_DIR / "iam_policy.json").read_text(encoding="utf-8")
    policy_text = (
        policy_template.replace("${DATAGUARD_S3_BUCKET}", bucket)
        .replace("${AWS_REGION}", region)
        .replace("${AWS_ACCOUNT_ID}", account_id)
    )
    iam.put_user_policy(
        UserName=IAM_USER_NAME,
        PolicyName="DataGuardStreamlitCloudPolicy",
        PolicyDocument=policy_text,
    )
    print("[OK] Attached least-privilege inline policy from aws/iam_policy.json")

    # Respect IAM's 2-key limit per user: delete oldest key if 2 already exist
    existing_keys: list[dict[str, Any]] = iam.list_access_keys(
        UserName=IAM_USER_NAME
    ).get("AccessKeyMetadata", [])
    if len(existing_keys) >= 2:
        oldest = sorted(existing_keys, key=lambda k: k["CreateDate"])[0]
        iam.delete_access_key(
            UserName=IAM_USER_NAME, AccessKeyId=oldest["AccessKeyId"]
        )
        print(f"[ROTATED] Deleted oldest access key: {oldest['AccessKeyId']}")

    key_resp = iam.create_access_key(UserName=IAM_USER_NAME)["AccessKey"]
    access_key_id = key_resp["AccessKeyId"]
    secret_access_key = key_resp["SecretAccessKey"]

    toml_lines = [
        f'AWS_REGION = "{region}"',
        f'AWS_ACCESS_KEY_ID = "{access_key_id}"',
        f'AWS_SECRET_ACCESS_KEY = "{secret_access_key}"',
        "",
        f'DATAGUARD_S3_BUCKET = "{bucket}"',
        f'DATAGUARD_SOURCE_PREFIX = "{env_vals.get("DATAGUARD_SOURCE_PREFIX", "source/")}"',
        f'DATAGUARD_TARGET_PREFIX = "{env_vals.get("DATAGUARD_TARGET_PREFIX", "target/")}"',
        f'DATAGUARD_REPORT_PREFIX = "{env_vals.get("DATAGUARD_REPORT_PREFIX", "reports/")}"',
        f'DATAGUARD_STATE_MACHINE_ARN = "{sfn_arn}"',
        f'DATAGUARD_LOG_GROUP = "{log_group}"',
        "",
        f'GEMINI_API_KEY = "{gemini_key}"',
        "",
    ]
    OUTPUT_SECRETS_FILE.write_text("\n".join(toml_lines), encoding="utf-8")
    print(f"[CREATED] Access key {access_key_id} for {IAM_USER_NAME}")
    print(
        f"[WRITTEN] {OUTPUT_SECRETS_FILE} (gitignored — copy into Streamlit Cloud Settings -> Secrets)"
    )


if __name__ == "__main__":
    main()
