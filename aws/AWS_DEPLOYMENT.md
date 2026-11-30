# DataGuard AI — AWS Deployment Guide

This guide explains how to deploy the automated AWS backend (Amazon S3, AWS Lambda, AWS Step Functions, and Amazon CloudWatch) and connect it to the unified **DataGuard AI** Streamlit dashboard.

---

## 1. Architecture & Recursion Prevention

```text
s3://<bucket>/source/*.csv ─┐
                            ├─▶ S3 Event Notification ─▶ Lambda (lambda_trigger.py)
s3://<bucket>/target/*.csv ─┘                                   │
                                  (ignores reports/* prefix,    │ deterministic run_id
                                   checks matching pair)        ▼
                                                    AWS Step Functions
                                                    (step_functions_definition.json)
                                                                │
                                        ┌───────────────────────┴───────────────────────┐
                                        ▼                                               ▼
                         ValidateSourceAndTarget                       ReconcileAndPublishReports
                         (lambda_worker.py)                            (lambda_worker.py)
                                                                                        │
                                                                                        ▼
                                                         s3://<bucket>/reports/<run_id>/{csv,json,html}
                                                         + Amazon CloudWatch Logs
                                                                                        │
                                                                                        ▼
                                                                      Streamlit Dashboard (app.py)
```

**How Lambda recursion is prevented:**
1. `aws/s3_event_notification.json` restricts S3 triggers exclusively to prefixes `source/` and `target/`.
2. `aws/lambda_trigger.py` explicitly ignores any key under `reports/` (`DATAGUARD_REPORT_PREFIX`) and exits immediately unless a matching counterpart file exists.
3. Step Functions execution names use a deterministic SHA-256 `run_id` (`dg-<hash>`), so duplicate S3 deliveries hit `ExecutionAlreadyExists` cleanly.

---

## 2. Automated One-Command Deployment (Recommended)

Once you have authenticated with AWS (`aws login` or `aws configure`), run the automated deployment script from `DataGuard_AI/`:

```powershell
.\.venv\Scripts\python.exe aws\deploy_aws.py --upload-samples
```

This script automatically creates the S3 bucket & prefixes, least-privilege IAM roles, packaged Lambda functions (`dataguard-ai-worker` and `dataguard-ai-s3-trigger` with the AWS-managed `AWSSDKPandas-Python312` layer), Step Functions state machine, S3 event notifications, and writes your local `.env` file.

---

## 3. Manual Setup Reference (S3 Bucket & Folder Prefixes)

1. Create an S3 bucket (e.g., `dataguard-ai-reconciliation-prod`) with Block Public Access enabled and default SSE-S3 or KMS encryption.
2. Create three prefixes:
   - `source/`
   - `target/`
   - `reports/`

---

## 3. Create Least-Privilege IAM Roles

Use [iam_policy.json](iam_policy.json) (substituting `${DATAGUARD_S3_BUCKET}`, `${AWS_REGION}`, and `${AWS_ACCOUNT_ID}`):

1. **Lambda Execution Role** (`DataGuardLambdaRole`):
   - Attach the custom policy from `aws/iam_policy.json` plus `AWSLambdaBasicExecutionRole`.
2. **Step Functions Role** (`DataGuardStepFunctionsRole`):
   - Allow `lambda:InvokeFunction` on the worker Lambda ARN and `logs:*` delivery permissions.
3. **Streamlit App Role / IAM User**:
   - Attach the policy from `aws/iam_policy.json` (or run Streamlit on EC2/ECS with that IAM instance/task role). Never embed AWS secret keys in code or Git.

---

## 4. Package & Deploy the AWS Lambda Functions

Create a deployment bundle containing `validation.py`, `reconciliation.py`, `report.py`, `aws_integration.py`, `aws/lambda_trigger.py`, and `aws/lambda_worker.py` (plus a Lambda Layer or bundled wheel for `pandas` and `openpyxl`).

### A. Worker Lambda (`dataguard-ai-worker`)
- **Handler:** `aws.lambda_worker.lambda_handler`
- **Runtime:** Python 3.12
- **Timeout / Memory:** 120–300s, 1024 MB+
- **Environment variables:**
  - `DATAGUARD_LOG_GROUP=/aws/lambda/dataguard-ai-reconciliation`

### B. Trigger Lambda (`dataguard-ai-s3-trigger`)
- **Handler:** `aws.lambda_trigger.lambda_handler`
- **Runtime:** Python 3.12
- **Environment variables:**
  - `DATAGUARD_SOURCE_PREFIX=source/`
  - `DATAGUARD_TARGET_PREFIX=target/`
  - `DATAGUARD_REPORT_PREFIX=reports/`
  - `DATAGUARD_STATE_MACHINE_ARN=arn:aws:states:<region>:<account>:stateMachine:DataGuardReconciliationWorkflow`

---

## 5. Create the AWS Step Functions State Machine

1. Open **AWS Step Functions → State machines → Create state machine**.
2. Paste [step_functions_definition.json](step_functions_definition.json) and replace `${DATAGUARD_WORKER_LAMBDA_ARN}` with the worker Lambda ARN.
3. Name it `DataGuardReconciliationWorkflow` and attach `DataGuardStepFunctionsRole`.

---

## 6. Wire S3 Event Notifications

1. Grant S3 permission to invoke `dataguard-ai-s3-trigger`:
   ```bash
   aws lambda add-permission \
     --function-name dataguard-ai-s3-trigger \
     --statement-id s3-trigger-permission \
     --action lambda:InvokeFunction \
     --principal s3.amazonaws.com \
     --source-arn arn:aws:s3:::dataguard-ai-reconciliation-prod
   ```
2. Apply [s3_event_notification.json](s3_event_notification.json) (replacing placeholders) via the S3 console or `aws s3api put-bucket-notification-configuration`.

---

## 7. Connect the Streamlit Dashboard

Set environment variables before launching Streamlit (or enter bucket/ARN values in the **AWS Integration Configuration** panel in the UI):

```powershell
$env:AWS_REGION = "us-east-1"
$env:DATAGUARD_S3_BUCKET = "dataguard-ai-reconciliation-prod"
$env:DATAGUARD_SOURCE_PREFIX = "source/"
$env:DATAGUARD_TARGET_PREFIX = "target/"
$env:DATAGUARD_REPORT_PREFIX = "reports/"
$env:DATAGUARD_STATE_MACHINE_ARN = "arn:aws:states:us-east-1:123456789012:stateMachine:DataGuardReconciliationWorkflow"
$env:DATAGUARD_LOG_GROUP = "/aws/lambda/dataguard-ai-reconciliation"

.\.venv\Scripts\streamlit.exe run app.py
```

Switch the sidebar **Workspace Mode** to **🔄 Source-to-Target Reconciliation & AWS** to browse S3 files, configure primary keys and column mappings, start local or Step Functions runs, inspect field-level mismatches, download CSV/JSON/HTML reports, and view S3 reconciliation history & CloudWatch logs.
