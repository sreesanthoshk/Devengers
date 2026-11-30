# DataGuard AI — Detailed Metrics Report

All metrics below were measured directly from the executed codebase, automated test suite, synthetic scalability benchmarks, live Google Gemini (`gemini-3.5-flash`) API calls, and live AWS Step Functions / S3 / CloudWatch runs (`us-east-1`, account `340450459404`). Raw machine-readable metrics are stored in [metrics_summary.json](metrics_summary.json).

---

## 1. Automated Verification, Cloud & AI Metrics

| Check | Scope | Result | Measured Timing |
| :--- | :--- | :--- | :--- |
| **Pytest Unit Suite** | `test_validation.py`, `test_explanations_and_report.py`, `test_reconciliation.py`, `test_aws_integration.py` | **20 / 20 Passed (100%)** | `6.41s` (`10.36s` subprocess) |
| **Live Streamlit Cloud App** | Deployed at `https://dataguard-ai-devengers.streamlit.app` with `_sync_streamlit_secrets` + IAM user `dataguard-streamlit-cloud` | **Deployed & Verified** | — |
| **Data Quality Gemini Summary** | `generate_ai_summary` on `sample_employees.csv` (anonymized metrics only) | **Success (`gemini-3.5-flash`)** | — |
| **Reconciliation Gemini Summary** | `generate_reconciliation_ai_summary` on `dg-live-smoke-003` (anonymized metrics only) | **Success (`gemini-3.5-flash`)** | — |
| **Live AWS Step Functions Run** | `dg-live-smoke-003` (`ValidateSourceAndTarget` → `ReconcileAndPublishReports` → S3 JSON/CSV/HTML) | **SUCCEEDED** | `4.141s` |

---

## 2. Single-Dataset Data Quality Metrics

Measured on the bundled sample datasets (`8` columns each):

| Metric | Faulty Dataset (`sample_employees.csv`) | Clean Baseline (`sample_employees_clean.csv`) |
| :--- | ---: | ---: |
| **Total Rows** | `10` | `8` |
| **Total Columns** | `8` | `8` |
| **Clean Rows (Zero Issues)** | `2` | `8` |
| **Missing / Empty Cells** | `3` (`3.75%`) | `0` (`0.0%`) |
| **Effective Duplicate Rows** | `2` | `0` |
| **Format / Range Errors** | `12` | `0` |
| **Total Detected Issues** | `17` | `0` |
| **Completeness Score (Weight 40%)** | `96.2 / 100` | `100.0 / 100` |
| **Uniqueness Score (Weight 25%)** | `80.0 / 100` | `100.0 / 100` |
| **Validity Score (Weight 35%)** | `75.5 / 100` | `100.0 / 100` |
| **Overall Data Quality Score** | **`84.9 / 100` (Grade `B`)** | **`100.0 / 100` (Grade `A`)** |

Output artifacts saved in [outputs/](outputs/) (with embedded live Gemini AI summary):
- [sample_employees_validation_report.html](outputs/sample_employees_validation_report.html)
- [sample_employees_validation_report.md](outputs/sample_employees_validation_report.md)
- [sample_employees_validation_report.json](outputs/sample_employees_validation_report.json)
- [sample_employees_issues.csv](outputs/sample_employees_issues.csv)
- [sample_employees_clean_validation_report.json](outputs/sample_employees_clean_validation_report.json)

---

## 3. Live AWS Source-to-Target Reconciliation Metrics

Measured from live AWS Step Functions run **`dg-live-smoke-003`** on `s3://dataguard-ai-340450459404-us-east-1` (`source/employees.csv` vs `target/employees.csv`), queried with IAM user `dataguard-streamlit-cloud`:

| Reconciliation Metric | Measured Value |
| :--- | ---: |
| **Workflow Status** | `SUCCEEDED` |
| **End-to-End Step Functions Duration** | `4.141 s` |
| **Source Quality Score** | `100.0 / 100` |
| **Target Quality Score** | `95.9 / 100` |
| **Total Source Records** | `8` |
| **Total Target Records** | `9` |
| **Matched Primary Keys** | `7` |
| **Exact Record Matches** | `3` (`37.5%`) |
| **Missing Source Records in Target** | `1` (`E005`) |
| **Extra Records in Target** | `1` (`E009`) |
| **Duplicate Rows (Source / Target)** | `0` / `1` (`E007`) |
| **Total Field-Level Mismatches** | `5` |
| **— Value Mismatches** | `1` |
| **— Null Mismatches** | `1` |
| **— Data Type Mismatches** | `1` |
| **— Format Inconsistencies** | `2` |
| **S3 Reconciliation History Runs Stored** | `9` |
| **CloudWatch Log Events Recorded** | `33` |

S3 & AI reconciliation output artifacts saved in [outputs/](outputs/):
- [reconciliation_report.csv](outputs/reconciliation_report.csv)
- [reconciliation_report.json](outputs/reconciliation_report.json)
- [reconciliation_report.html](outputs/reconciliation_report.html)
- [s3_run_metadata.json](outputs/s3_run_metadata.json)
- [reconciliation_ai_summary.md](outputs/reconciliation_ai_summary.md)

---

## 4. Scalability & Performance Benchmarks

Measured on synthetic 6-column datasets (`employee_id`, `email`, `phone`, `join_date`, `age`, `salary`) using the vectorized `run_validation` and `reconcile_datasets` engines:

| Dataset Rows | Validation Time (s) | Validation Throughput (rows/s) | Reconciliation Time (s) | Reconciliation Throughput (rows/s) |
| ---: | ---: | ---: | ---: | ---: |
| `1,000` | `0.0691` | `14,472` | `0.1520` | `6,579` |
| `10,000` | `0.2043` | `48,948` | `0.2841` | `35,199` |
| `50,000` | `0.9351` | `53,470` | `0.6268` | `79,770` |

---

## 5. AWS Deployment Footprint

| Artifact | Measured Size |
| :--- | ---: |
| Lambda Application Bundle (`dataguard_lambda.zip`) | `29,729 bytes` (~`29 KB`) |
| Lambda Pandas + OpenPyXL Layer (`dataguard_pandas_layer.zip`) | `29,809,237 bytes` (~`28.4 MB`) |
| Worker Lambda Config | Python 3.12 (`x86_64`), `1024 MB` memory, `180s` timeout |
| Trigger Lambda Config | Python 3.12 (`x86_64`), `256 MB` memory, `30s` timeout |
