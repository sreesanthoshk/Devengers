# DataGuard AI — System Design Document

**Project:** DataGuard AI — Unified Data Quality, Automated Validation & AWS Source-to-Target Reconciliation Platform  
**Tagline:** *Detect Errors. Improve Quality. Trust Your Data.*  
**Version:** 2.1 (Streamlit Cloud + AWS Serverless Reconciliation + Dual-Mode Gemini AI)  
**Live App:** `https://dataguard-ai-devengers.streamlit.app`

---

## 1. Purpose & Scope

DataGuard AI unifies two core data engineering workflows inside one **Streamlit** platform (with zero external BI tools):

1. **Single-Dataset Data Quality Validation:** Vectorized checks for missing/whitespace values, exact and key-based duplicates, invalid email/phone/date formats, and out-of-range numeric values; transparent weighted Data Quality Score; deterministic rule-based explanations + privacy-safe **Google Gemini (`gemini-3.5-flash`)** executive summaries; and downloadable HTML, Markdown, JSON, and CSV reports.
2. **Automated AWS Source-to-Target Reconciliation:** Compares source and target datasets (local uploads, samples, or Amazon S3), configures primary keys and column mappings, detects missing/extra/duplicate records and field-level discrepancies (`Value Mismatch`, `Null Mismatch`, `Data Type Mismatch`, `Format Inconsistency`), orchestrates execution via **AWS Step Functions** and **AWS Lambda**, logs structured events to **Amazon CloudWatch**, generates **Gemini AI** reconciliation summaries, and stores CSV/JSON/HTML reports in **Amazon S3**.

---

## 2. End-to-End Architecture

```text
  ┌─────────────────────────────────────────────────────────────────────┐
  │       Streamlit Dashboard (app.py — Local or Streamlit Cloud)       │
  │  Mode 1: Data Quality Validation  |  Mode 2: Reconciliation & AWS   │
  │  Config: st.secrets (Cloud) -> os.environ -> .env (Local)           │
  └───────────────┬─────────────────────────────┬───────────────────────┘
                  │                             │ Boto3 (IAM User / Role)
                  ▼                             ▼
  ┌───────────────────────────────┐   ┌─────────────────────────────────┐
  │    Core Python & AI Layer     │   │      AWS Serverless Backend     │
  │  - validation.py (Vectorized) │   │  - S3 (source/, target/, reports/)│
  │  - reconciliation.py (Vector) │   │  - Trigger Lambda (S3 Events)   │
  │  - ai_explanation.py (Gemini) │   │  - Step Functions State Machine │
  │  - report.py (CSV/JSON/HTML)  │   │  - Worker Lambda + Pandas Layer │
  └───────────────────────────────┘   │  - CloudWatch Logs              │
                                      └─────────────────────────────────┘
```

### AWS Event-Driven & Orchestrated Flow

```mermaid
flowchart LR
    S["S3: source/*.csv"] -->|"ObjectCreated"| T["Lambda: dataguard-ai-s3-trigger"]
    G["S3: target/*.csv"] -->|"ObjectCreated"| T
    U["Streamlit Cloud / Local UI"] -->|"StartExecution (IAM User)"| SFN["AWS Step Functions: DataGuardReconciliationWorkflow"]
    T -->|"Idempotent Run ID dg-<sha256>"| SFN
    SFN -->|"Step 1: validate_datasets"| W1["Lambda: dataguard-ai-worker"]
    W1 -->|"Step 2: reconcile_and_publish"| W2["Lambda: dataguard-ai-worker"]
    W2 -->|"Write CSV / JSON / HTML + metadata"| R["S3: reports/<run_id>/"]
    W2 -->|"Structured JSON Logs"| CW["CloudWatch Logs: /aws/lambda/dataguard-ai-reconciliation"]
    R -->|"Fetch Reports & History"| U
    CW -->|"Describe Streams & Get Events"| U
```

---

## 3. Module Architecture & Interfaces

| Module | Responsibility | Key Public Symbols |
| :--- | :--- | :--- |
| [app.py](file:///c:/Users/SreesanthoshPandian/new/DataGuard_AI/app.py) | Unified entry point, `_sync_streamlit_secrets`, shared Gemini sidebar, Mode 1 dashboard (5 tabs) | `main`, `_sync_streamlit_secrets`, `_render_ai_sidebar_controls`, `render_score_gauge` |
| [reconciliation_ui.py](file:///c:/Users/SreesanthoshPandian/new/DataGuard_AI/reconciliation_ui.py) | Mode 2 UI: AWS config, S3 auto-fetch & auto-staging, PK/mapping editor, live polling, mismatch explorer, Gemini AI tab, history & CloudWatch viewer | `render_reconciliation_workspace` |
| [validation.py](file:///c:/Users/SreesanthoshPandian/new/DataGuard_AI/validation.py) | Vectorized data validation engine & transparent quality scoring | `ValidationConfig`, `ValidationResult`, `auto_detect_rules`, `run_validation`, `missing_mask_series` |
| [reconciliation.py](file:///c:/Users/SreesanthoshPandian/new/DataGuard_AI/reconciliation.py) | Vectorized source-to-target reconciliation engine across 9 checks + S3 JSON roundtrip | `ReconciliationConfig`, `ReconciliationResult`, `auto_suggest_mappings`, `auto_suggest_primary_keys`, `reconcile_datasets` |
| [ai_explanation.py](file:///c:/Users/SreesanthoshPandian/new/DataGuard_AI/ai_explanation.py) | Offline rule-based explanations + privacy-safe Gemini summaries (`gemini-3.5-flash` + fallback chain) for both modes | `ExplanationItem`, `generate_rule_based_explanations`, `generate_ai_summary`, `generate_reconciliation_explanations`, `generate_reconciliation_ai_summary` |
| [report.py](file:///c:/Users/SreesanthoshPandian/new/DataGuard_AI/report.py) | XSS-safe HTML, Markdown, JSON, and CSV generators for validation & reconciliation | `build_html_report`, `build_markdown_report`, `build_json_report`, `build_issues_csv`, `build_reconciliation_csv`, `build_reconciliation_json`, `build_reconciliation_html` |
| [aws_integration.py](file:///c:/Users/SreesanthoshPandian/new/DataGuard_AI/aws_integration.py) | Boto3 client wrapper, `.env` loader, exponential-backoff retries, SHA-256 idempotency, S3/SFN/CloudWatch APIs | `AwsConfig`, `with_retry`, `compute_idempotency_key`, `list_s3_datasets`, `fetch_dataframe_from_s3`, `upload_dataframe_to_s3`, `upload_reconciliation_reports_to_s3`, `start_step_functions_reconciliation`, `get_step_functions_status`, `fetch_cloudwatch_logs` |
| [aws/lambda_trigger.py](file:///c:/Users/SreesanthoshPandian/new/DataGuard_AI/aws/lambda_trigger.py) | Recursion-safe S3 `ObjectCreated` event handler | `lambda_handler` |
| [aws/lambda_worker.py](file:///c:/Users/SreesanthoshPandian/new/DataGuard_AI/aws/lambda_worker.py) | Step Functions task handler (`validate_datasets`, `reconcile_and_publish`) | `lambda_handler` |
| [aws/deploy_aws.py](file:///c:/Users/SreesanthoshPandian/new/DataGuard_AI/aws/deploy_aws.py) | Automated, idempotent Boto3 deployment & Linux `x86_64` Pandas layer publisher | `deploy` |
| [aws/setup_streamlit_secrets.py](file:///c:/Users/SreesanthoshPandian/new/DataGuard_AI/aws/setup_streamlit_secrets.py) | Provisions least-privilege `dataguard-streamlit-cloud` IAM user & gitignored Streamlit Secrets TOML | `main` |

---

## 4. Algorithms & Scoring Formulas

### 4.1 Transparent Data Quality Score (`validation.py`)
- **Completeness (40% default weight):** $100 \times \left(1 - \frac{\text{Missing Cells}}{\text{Total Cells}}\right)$
- **Uniqueness (25% default weight):** $100 \times \left(1 - \frac{\text{Effective Duplicate Rows}}{\text{Total Rows}}\right)$
- **Validity (35% default weight):** $100 \times \left(1 - \frac{\text{Invalid Format/Range Cells}}{\text{Checked Non-Missing Format Cells}}\right)$
- **Overall Score:** Weighted average mapped to grades `A` ($\ge 90$), `B` ($\ge 75$), `C` ($\ge 60$), `D` ($\ge 40$), `F` ($< 40$).

### 4.2 Source-to-Target Reconciliation Checks (`reconciliation.py`)
1. **Record Count Comparison:** `source_row_count` vs `target_row_count`.
2. **Matched / Exact Match Rate:** Matched keys (`matched_key_count`), rows matching on all mapped columns (`exact_match_count`), and `match_rate_pct`.
3. **Missing Source Records in Target:** Source primary keys absent in target.
4. **Extra Records in Target:** Target primary keys absent in source.
5. **Duplicate Detection:** Exact full-row and primary-key duplicates on both source and target.
6. **Field-Level Value Mismatches:** Differing values across aligned mapped columns.
7. **Null Comparisons:** Total nulls per column/dataset and asymmetric `Null Mismatch` cells.
8. **Data Type Mismatches:** Logical column type inference (`numeric`, `date`, `boolean`, `string`, `empty`) + cell-level `Data Type Mismatch` detection.
9. **Format Inconsistencies:** Semantically equal values with formatting drift (e.g., `+1-555-010-1001` vs `15550101001`, `2021-07-01` vs `2021/07/01`, email casing).

---

## 5. Security, Reliability & Scalability Design

- **No Lambda Recursion:** S3 notifications (`aws/s3_event_notification.json`) filter strictly on `source/*.csv` and `target/*.csv`; `aws/lambda_trigger.py` rejects keys under `reports/` or outside `source/` and `target/`.
- **Idempotency:** `compute_idempotency_key` computes a deterministic 24-character SHA-256 digest from dataset names, ETags, primary keys, and column mappings (`dg-<hash>`), preventing duplicate Step Functions or S3 runs unless `force_rerun=True`.
- **Retry & Error Handling:** Boto3 adaptive retries (`max_attempts=4`), `with_retry` exponential backoff on transient AWS errors (`ThrottlingException`, `SlowDown`, `5xx`), ASL `Retry` (`MaxAttempts=3`, `BackoffRate=2.0`) and `Catch` states, plus automatic Gemini model fallback across `("gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.7-flash")`.
- **IAM & Secrets Hygiene:** Least-privilege IAM policy (`aws/iam_policy.json` with `StringLikeIfExists` on `s3:ListBucket`) shared across `DataGuardLambdaExecutionRole` and `dataguard-streamlit-cloud`; S3 enforces `BlockPublicAccess` and `AES256`; `.gitignore` excludes `.env`, `.streamlit_cloud_secrets.toml`, `.venv/`, `.dataguard_history.json`, and `aws/dist/`.
- **Privacy & XSS Safety:** Gemini prompts (`build_sanitized_prompt_context` and `build_sanitized_reconciliation_prompt`) transmit only aggregate counts and column names—never raw rows or PII. All HTML reports escape cell text via `html.escape`.
- **Scalability:** Vectorized Pandas null/duplicate/format masks in `validation.py` and vectorized equality pre-filtering in `reconciliation.py` inspect only differing cells; Streamlit loads Step Functions JSON/CSV/HTML outputs directly from S3 via `ReconciliationResult.from_dict`.
