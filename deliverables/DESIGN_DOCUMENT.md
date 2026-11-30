# DataGuard AI — System Design Document

**Project:** DataGuard AI — Unified Data Quality, Automated Validation & AWS Source-to-Target Reconciliation Platform  
**Tagline:** *Detect Errors. Improve Quality. Trust Your Data.*  
**Version:** 2.0 (Streamlit + AWS Serverless Reconciliation Architecture)

---

## 1. Purpose & Scope

DataGuard AI solves two closely connected data engineering problems in one unified platform:
1. **Single-Dataset Data Quality Validation:** Automatically detects missing/whitespace values, exact and key-based duplicates, invalid email/phone/date formats, and out-of-range numeric values; computes a transparent Data Quality Score; provides rule-based and optional privacy-safe Gemini AI remediation guidance; and exports reports.
2. **Automated AWS Source-to-Target Reconciliation:** Compares source and target datasets (locally or directly from Amazon S3), validates primary keys and column mappings, identifies missing/extra/duplicate records, classifies field discrepancies (`Value Mismatch`, `Null Mismatch`, `Data Type Mismatch`, `Format Inconsistency`), orchestrates workflows via AWS Step Functions and AWS Lambda, logs to Amazon CloudWatch, and stores CSV/JSON/HTML outputs in Amazon S3.

> **UI Constraint Compliance:** All data quality, reconciliation, S3 browsing, execution monitoring, CloudWatch logging, and report downloads are hosted strictly inside the **Streamlit** dashboard (`app.py`), with zero external BI tools.

---

## 2. High-Level Architecture

```text
                        ┌──────────────────────────────────────┐
                        │     Unified Streamlit UI (app.py)    │
                        │  Mode 1: Data Quality Validation     │
                        │  Mode 2: Reconciliation & AWS        │
                        └───────────┬──────────────┬───────────┘
                                    │              │ Boto3 (IAM Role / aws login)
                                    ▼              ▼
                  ┌──────────────────────┐   ┌─────────────────────────────────┐
                  │ Core Python Engines  │   │        AWS Cloud Services       │
                  │ - validation.py      │   │ - S3 (source/, target/, reports/)│
                  │ - reconciliation.py  │   │ - Lambda Trigger (S3 Events)    │
                  │ - ai_explanation.py  │   │ - Step Functions State Machine  │
                  │ - report.py          │   │ - Worker Lambda + Pandas Layer  │
                  └──────────────────────┘   │ - CloudWatch Logs               │
                                             └─────────────────────────────────┘
```

### AWS Event-Driven & Orchestrated Flow

```mermaid
flowchart LR
    S["S3: source/*.csv"] -->|"ObjectCreated"| T["Lambda: dataguard-ai-s3-trigger"]
    G["S3: target/*.csv"] -->|"ObjectCreated"| T
    U["Streamlit UI: Start Reconciliation"] -->|"StartExecution"| SFN["AWS Step Functions: DataGuardReconciliationWorkflow"]
    T -->|"Idempotent Run ID dg-<sha256>"| SFN
    SFN -->|"Step 1: validate_datasets"| W1["Lambda: dataguard-ai-worker"]
    W1 -->|"Step 2: reconcile_and_publish"| W2["Lambda: dataguard-ai-worker"]
    W2 -->|"Write CSV / JSON / HTML + metadata"| R["S3: reports/<run_id>/"]
    W2 -->|"Structured JSON Logs"| CW["CloudWatch Logs: /aws/lambda/dataguard-ai-reconciliation"]
    R -->|"Fetch Reports & History"| U
    CW -->|"Filter & Stream Logs"| U
```

---

## 3. Module Architecture & Interfaces

| Module | Responsibility | Key Public Symbols |
| :--- | :--- | :--- |
| [app.py](file:///c:/Users/SreesanthoshPandian/new/DataGuard_AI/app.py) | Unified entry point, sidebar navigation, single-dataset validation dashboard (5 tabs) | `main`, `load_dataframe_from_bytes`, `render_score_gauge` |
| [reconciliation_ui.py](file:///c:/Users/SreesanthoshPandian/new/DataGuard_AI/reconciliation_ui.py) | Reconciliation & AWS UI: AWS config, S3 auto-fetch, PK/mapping editor, live status polling, mismatch explorer, history & logs | `render_reconciliation_workspace` |
| [validation.py](file:///c:/Users/SreesanthoshPandian/new/DataGuard_AI/validation.py) | Vectorized data validation engine & weighted quality scoring | `ValidationConfig`, `ValidationResult`, `auto_detect_rules`, `run_validation`, `missing_mask_series` |
| [reconciliation.py](file:///c:/Users/SreesanthoshPandian/new/DataGuard_AI/reconciliation.py) | Vectorized source-to-target reconciliation engine across 9 checks | `ReconciliationConfig`, `ReconciliationResult`, `auto_suggest_mappings`, `auto_suggest_primary_keys`, `reconcile_datasets` |
| [ai_explanation.py](file:///c:/Users/SreesanthoshPandian/new/DataGuard_AI/ai_explanation.py) | Offline rule-based explanations + privacy-safe Gemini advisory summary | `ExplanationItem`, `generate_rule_based_explanations`, `build_sanitized_prompt_context`, `generate_ai_summary` |
| [report.py](file:///c:/Users/SreesanthoshPandian/new/DataGuard_AI/report.py) | XSS-safe HTML, Markdown, JSON, and CSV generators for both validation and reconciliation | `build_html_report`, `build_markdown_report`, `build_json_report`, `build_issues_csv`, `build_reconciliation_csv`, `build_reconciliation_json`, `build_reconciliation_html` |
| [aws_integration.py](file:///c:/Users/SreesanthoshPandian/new/DataGuard_AI/aws_integration.py) | Boto3 client wrapper, `.env` loader, exponential-backoff retries, SHA-256 idempotency, S3/SFN/CloudWatch APIs | `AwsConfig`, `with_retry`, `compute_idempotency_key`, `list_s3_datasets`, `fetch_dataframe_from_s3`, `upload_reconciliation_reports_to_s3`, `start_step_functions_reconciliation`, `get_step_functions_status`, `fetch_cloudwatch_logs` |
| [aws/lambda_trigger.py](file:///c:/Users/SreesanthoshPandian/new/DataGuard_AI/aws/lambda_trigger.py) | Recursion-safe S3 `ObjectCreated` event handler | `lambda_handler` |
| [aws/lambda_worker.py](file:///c:/Users/SreesanthoshPandian/new/DataGuard_AI/aws/lambda_worker.py) | Step Functions task handler (`validate_datasets`, `reconcile_and_publish`) | `lambda_handler` |
| [aws/deploy_aws.py](file:///c:/Users/SreesanthoshPandian/new/DataGuard_AI/aws/deploy_aws.py) | Automated, idempotent Boto3 provisioning & Lambda layer packaging | `deploy` |

---

## 4. Algorithms & Scoring Formulas

### 4.1 Transparent Data Quality Score (`validation.py`)
- **Completeness (40% default weight):** $100 \times \left(1 - \frac{\text{Missing Cells}}{\text{Total Cells}}\right)$
- **Uniqueness (25% default weight):** $100 \times \left(1 - \frac{\text{Effective Duplicate Rows}}{\text{Total Rows}}\right)$
- **Validity (35% default weight):** $100 \times \left(1 - \frac{\text{Invalid Format/Range Cells}}{\text{Checked Non-Missing Format Cells}}\right)$
- **Overall Score:** Weighted average mapped to grades `A` ($\ge 90$), `B` ($\ge 75$), `C` ($\ge 60$), `D` ($\ge 40$), `F` ($< 40$).

### 4.2 Source-to-Target Reconciliation Checks (`reconciliation.py`)
1. **Record Count Comparison:** `source_row_count` vs `target_row_count`.
2. **Matched / Exact Match Rate:** Keys present in both datasets (`matched_key_count`), rows matching across every mapped column (`exact_match_count`), and `match_rate_pct`.
3. **Missing Source Records in Target:** Source primary keys absent in target.
4. **Extra Records in Target:** Target primary keys absent in source.
5. **Duplicate Detection:** Exact full-row and primary-key duplicates on both source and target.
6. **Field-Level Value Mismatches:** Differing values across aligned mapped columns.
7. **Null Comparisons:** Total nulls per column/dataset and asymmetric `Null Mismatch` cells.
8. **Data Type Mismatches:** Logical column type inference (`numeric`, `date`, `boolean`, `string`, `empty`) + cell-level `Data Type Mismatch` detection.
9. **Format Inconsistencies:** Detects semantically equal values with formatting drift (e.g., `+1-555-010-1001` vs `15550101001`, `2021-07-01` vs `2021/07/01`, email casing).

---

## 5. Security, Reliability & Scalability Design

- **No Lambda Recursion:**
  - S3 notifications (`aws/s3_event_notification.json`) filter strictly on `source/*.csv` and `target/*.csv`.
  - `aws/lambda_trigger.py` explicitly rejects any event key under `reports/` or outside `source/` and `target/`.
- **Idempotency:**
  - `compute_idempotency_key` computes a deterministic 24-character SHA-256 digest from dataset names, ETags, primary keys, and column mappings (`dg-<hash>`).
  - Step Functions `ExecutionAlreadyExists` and existing S3 `reports/<run_id>/run_metadata.json` markers prevent duplicate processing unless `force_rerun=True`.
- **Retry & Error Handling:**
  - Boto3 standard adaptive retries (`max_attempts=4`) combined with `with_retry` exponential backoff on transient AWS errors (`ThrottlingException`, `SlowDown`, `5xx`, `EndpointConnectionError`), plus ASL `Retry` (`MaxAttempts=3`, `BackoffRate=2.0`) and `Catch` states in `step_functions_definition.json`.
- **IAM & Secrets Hygiene:**
  - Least-privilege prefix-scoped IAM policy (`aws/iam_policy.json`) using `StringLikeIfExists` for `s3:ListBucket` and explicit ARNs for Step Functions and CloudWatch Logs.
  - S3 bucket enforces `BlockPublicAccess` and `AES256` default encryption; `.gitignore` excludes `.env`, `.venv/`, `.dataguard_history.json`, and build artifacts.
- **Privacy & XSS Safety:**
  - Gemini AI prompts (`build_sanitized_prompt_context`) transmit only aggregate metrics and column names—never raw rows or PII.
  - All HTML reports escape untrusted cell values via `html.escape`.
- **Scalability:**
  - Vectorized Pandas null/duplicate/format masks in `validation.py` and vectorized equality pre-filtering in `reconciliation.py` skip identical cells and invoke detailed classification only on differing cells.
  - Step Functions mode in `reconciliation_ui.py` fetches S3-stored JSON/CSV/HTML reports directly without re-running reconciliation locally.
