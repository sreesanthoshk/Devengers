# DataGuard AI — Hackathon Demo Script & Slide Outline

**Tagline:** *Detect Errors. Improve Quality. Trust Your Data.*

---

## 1. Pre-Demo Checklist (2 Minutes Before Presenting)

1. Refresh your AWS session if using `aws login`:
   ```powershell
   aws login
   aws sts get-caller-identity
   ```
2. Verify `.env` is present in `DataGuard_AI/` and unit tests pass:
   ```powershell
   cd C:\Users\SreesanthoshPandian\new\DataGuard_AI
   .\.venv\Scripts\python.exe -m pytest tests -v
   ```
3. Launch Streamlit:
   ```powershell
   .\.venv\Scripts\streamlit.exe run app.py
   ```

---

## 2. 4-Minute Live Demo Flow

### Minute 0:00–1:00 — Problem & Single-Dataset Data Quality Validation
1. Open the app in **🔍 Data Quality Validation** mode with **Sample: Faulty Employees CSV**.
2. Show the KPI strip (`Quality Score`, `Clean Rows`, `Missing Cells`, `Duplicate Rows`, `Format / Range Errors`) and expand **How is the Data Quality Score calculated?** to highlight transparency.
3. Switch quickly to **Sample: Clean Employees CSV** (`100.0 / 100, Grade A`), then back to Faulty to show **📊 Overview & Charts**, **🔍 Validation Details** (filterable issue explorer), and **💡 Explanations & AI** (offline rule-based fix cards + privacy-safe optional Gemini summary).

### Minute 1:00–2:30 — Automated AWS Source-to-Target Reconciliation
1. Switch **Workspace Mode** in the sidebar to **🔄 Source-to-Target Reconciliation & AWS**.
2. Expand **☁️ AWS Integration Configuration**, point out the live S3 bucket, Step Functions ARN, CloudWatch Log Group, and click **Test AWS Connection**.
3. Select **Fetch from AWS S3** for both **Source** (`source/employees.csv`) and **Target** (`target/employees.csv`)—auto-loaded from S3.
4. Show **Primary Keys & Column Mappings** (`employee_id` + editable column mapping table).
5. Select **AWS Step Functions Workflow (Lambda Orchestration)** and click **🚀 Start Reconciliation**.
6. Point out real-time progress polling while Step Functions runs `ValidateSourceAndTarget` → `ReconcileAndPublishReports` on AWS Lambda.

### Minute 2:30–3:30 — Reconciliation Insights, History & CloudWatch
1. Walk through the reconciliation KPIs (`8` Source, `9` Target, `3` Exact Matches `37.5%`, `1` Missing in Target, `1` Extra in Target, `5` Field Mismatches).
2. Open **🔍 Matched & Unmatched** (`E005` missing, `E009` extra, `E007` duplicate) and **🧩 Field Mismatch Explorer** (filtering by `Value Mismatch`, `Null Mismatch`, `Data Type Mismatch`, `Format Inconsistency`).
3. Open **⬇️ Download & S3 Reports** to show the S3 URI (`s3://<bucket>/reports/<run_id>/`) and download the HTML/CSV/JSON report.
4. Open **📜 History & CloudWatch** and click **Refresh History from S3** and **Fetch CloudWatch Logs**.

### Minute 3:30–4:00 — Architecture & Engineering Safeguards
- Highlight recursion-safe S3 triggers (`source/` & `target/` only; `reports/` ignored), deterministic SHA-256 idempotency, exponential-backoff retries, least-privilege IAM, vectorized Pandas checks, and 18+ passing unit tests.

---

## 3. Recommended 6-Slide Presentation Deck

1. **Title & Tagline:** DataGuard AI — Unified Data Quality & AWS Source-to-Target Reconciliation.
2. **Problem Statement:** Manual CSV checks miss nulls, duplicates, format drift, and silent target migration discrepancies.
3. **Architecture Diagram:** Unified Streamlit UI + Deterministic Validation/Reconciliation Core + AWS S3 → Lambda Trigger → Step Functions → Worker Lambda → CloudWatch & S3 Reports.
4. **Core Features & Scoring:** Transparent weighted quality score (`Completeness 40%`, `Uniqueness 25%`, `Validity 35%`), 9 reconciliation checks, and 4 export formats.
5. **Engineering & Security Safeguards:** Vectorized Pandas performance, SHA-256 idempotency, retry backoff, no Lambda recursion, IAM least privilege, PII-free AI prompts.
6. **Live Demo & Future Scope:** Live walkthrough + roadmap (Parquet/Delta support, scheduled batch rules, Slack/SNS alerts).
