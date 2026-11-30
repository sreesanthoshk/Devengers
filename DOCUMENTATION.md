# DataGuard AI — Project Documentation & User Guide

**Tagline:** *Detect Errors. Improve Quality. Trust Your Data.*

This document explains **what has been built so far**, **how the system works internally**, **all available features**, and **how to use and test DataGuard AI**.

---

## 1. What Has Been Done

The full working prototype of **DataGuard AI** has been implemented inside `DataGuard_AI/` following the 4-member team architecture from the project plan:

| File / Folder | Owner Role (Plan) | What Was Built |
| :--- | :--- | :--- |
| `app.py` | Sree Santhosh (Lead/Integration) & Member 4 (UI) | Full Streamlit web dashboard, sidebar rule configuration, KPI strip, Plotly charts, 5 interactive tabs, and download controls. |
| `validation.py` | Barathi Priya (Data Validation) | Deterministic validation engine (`auto_detect_rules`, `run_validation`, `ValidationConfig`, `ValidationResult`) and transparent quality scoring. |
| `ai_explanation.py` | Preethi (Explanations / AI) | Deterministic rule-based explanations and remediation advice (`generate_rule_based_explanations`), plus optional privacy-safe Gemini API summaries (`generate_ai_summary`) with automatic offline fallback. |
| `report.py` | Swetha (Reporting) | Export generators for HTML (`build_html_report`), Markdown (`build_markdown_report`), JSON (`build_json_report`), and row-level issues CSV (`build_issues_csv`). |
| `sample_data/sample_employees.csv` | Nanthini Devi | Intentionally faulty 10-row synthetic employee dataset containing missing values, exact & key duplicates, invalid emails, bad phones, invalid dates, and out-of-range/non-numeric numbers. |
| `sample_data/sample_employees_clean.csv` | Nanthini Devi | Clean 8-row synthetic employee dataset used to verify a `100.0 / 100 (Grade A)` score. |
| `tests/test_validation.py` | Swetha & Nanthini Devi | Unit tests for email/phone/date/numeric validators, auto-detection, clean vs. faulty sample datasets, and whitespace handling. |
| `tests/test_explanations_and_report.py` | Swetha & Nanthini Devi | Unit tests for rule-based explanations, PII-free prompt sanitization, offline AI fallback, and CSV/Markdown/JSON/HTML report escaping. |
| `requirements.txt` & `.venv/` | Sree Santhosh (Setup) | Python 3.12 virtual environment with `pandas`, `streamlit`, `plotly`, `pytest`, `openpyxl`, and `google-genai` installed. |
| `.gitignore` | Security | Excludes `.venv/`, `.env`, `.streamlit/secrets.toml`, caches, and keys from Git. |

### Verification Status
- **Automated unit tests:** 7/7 tests in `tests/` passed via `pytest`.
- **UI smoke test:** Verified via `streamlit.testing.v1.AppTest` across the faulty sample dataset, offline AI summary fallback button, and clean sample dataset (`100.0/100`).

---

## 2. How It Works (Architecture & Data Flow)

```text
CSV / Excel File (or Sample CSV)
        │
        ▼
[1] Data Loading (app.py)
    - Reads file with dtype=object so raw strings (e.g. phone numbers, bad dates,
      leading zeros) are preserved accurately before validation.
        │
        ▼
[2] Rule Auto-Detection & Configuration (validation.py -> auto_detect_rules)
    - Infers default Email, Phone, Date, Numeric Range, and Duplicate Key columns
      from column names.
    - User can customize every rule and pillar weight in the Streamlit sidebar.
        │
        ▼
[3] Deterministic Validation Engine (validation.py -> run_validation)
    - Missing Check      : Flags NaN, null, and whitespace-only strings ("   ").
    - Duplicate Check    : Flags exact full-row duplicates and key-column duplicates.
    - Format/Range Check : Validates non-missing cells against Email, Phone, Date,
                           and Numeric Min/Max rules.
    - Scoring            : Computes Completeness, Uniqueness, Validity, and Overall Score.
        │
        ▼
[4] Explanations & Optional AI (ai_explanation.py)
    - Generates structured rule-based explanations (what happened, why it matters,
      suggested fix, affected row numbers) completely offline.
    - Optionally sends ONLY aggregate counts & column names (no raw row values/PII)
      to Gemini API for an executive summary.
        │
        ▼
[5] Dashboard & Export (app.py + report.py)
    - Displays KPIs, Plotly charts, preview tables, and filterable issues.
    - Exports HTML, Markdown, JSON, and CSV reports.
```

### How the Data Quality Score Is Calculated

The score is 100% transparent and computed deterministically in `validation.py`:

1. **Completeness (default weight 40%)**
   $$\text{Completeness} = 100 \times \left(1 - \frac{\text{Missing Cells}}{\text{Total Cells}}\right)$$
2. **Uniqueness (default weight 25%)**
   $$\text{Uniqueness} = 100 \times \left(1 - \frac{\text{Effective Duplicate Rows}}{\text{Total Rows}}\right)$$
   *(Effective duplicates = unique union of exact full-row duplicates and key-column duplicates.)*
3. **Validity (default weight 35%)**
   $$\text{Validity} = 100 \times \left(1 - \frac{\text{Invalid Format/Range Cells}}{\text{Checked Non-Missing Format Cells}}\right)$$
4. **Overall Score & Grade**
   $$\text{Overall Score} = w_c \cdot \text{Completeness} + w_u \cdot \text{Uniqueness} + w_v \cdot \text{Validity}$$
   *(Weights are normalized to sum to 1.0 if adjusted in the sidebar.)*
   - **Grade A:** `>= 90`
   - **Grade B:** `>= 75`
   - **Grade C:** `>= 60`
   - **Grade D:** `>= 40`
   - **Grade F:** `< 40`

### Built-in Validation Rules Reference

- **Missing values:** Null/NaN values (`pd.isna`) and empty/whitespace-only strings (`"   "`).
- **Duplicates:**
  - *Exact row duplicates:* Entire row matches an earlier row (after trimming whitespace).
  - *Key duplicates:* Selected key column(s) (e.g., `employee_id`) match an earlier row where at least one key is non-empty.
- **Email (`is_valid_email`):** Matches `local@domain.tld` and rejects consecutive dots (`..`).
- **Phone (`is_valid_phone`):** Allows `+`, digits, spaces, parentheses, `.`, and `-`; rejects letters, misplaced `+`, and requires **7 to 15 digits**.
- **Date (`is_valid_date`):** Parses with `pd.to_datetime(..., errors="raise", format="mixed")` and flags unparseable text or invalid calendar dates (such as `2021-13-45`).
- **Numeric range (`check_numeric_range`):** Parses numbers (stripping commas) and verifies `min_val <= value <= max_val`.

---

## 3. Features Included

1. **Multi-Source Input:** Built-in faulty and clean employee sample CSVs plus drag-and-drop upload for `.csv`, `.xlsx`, and `.xls` files.
2. **Smart Rule Auto-Detection & Customization:** Automatically detects common column types (`email`, `phone`, `date`, `age`, `salary`, `*_id`) and lets users override any rule or numeric min/max bound in the sidebar.
3. **Interactive KPI Strip & Score Transparency:** Shows Quality Score + Grade, Clean Rows, Missing Cells, Duplicate Rows, and Format/Range Errors, plus an expandable exact formula breakdown.
4. **Visual Analytics (`📊 Overview & Charts`):**
   - Plotly Quality Score Gauge
   - Quality Pillar Bar Chart (Completeness vs. Uniqueness vs. Validity)
   - Missing Values by Column Bar Chart
   - Detected Issues by Category Bar Chart
5. **Dataset Preview (`📄 Dataset Preview`):** 1-based row-indexed table preview and column schema summary (detected dtype, non-missing count, missing count, missing %).
6. **Deep Validation Explorer (`🔍 Validation Details`):**
   - Column-level missing-value table
   - Exact vs. key duplicate breakdown + preview of flagged duplicate rows
   - Format & range summary table with invalid percentages and sample bad values
   - Row-level Issue Explorer filterable by **Category** and **Severity**
7. **Explanations & Optional AI (`💡 Explanations & AI`):**
   - Clear rule-based explanation cards detailing *What happened*, *Why it matters*, *Suggested fix*, and *Affected rows*
   - Optional Gemini AI Executive Summary (`gemini-2.5-flash` or `gemini-2.5-pro`) with automatic offline fallback and strict privacy protection (no raw rows sent)
8. **Multi-Format Export (`⬇️ Download Report`):**
   - **HTML Report (`.html`):** Self-contained styled report (with XSS-safe HTML escaping) ready to open in a browser or print to PDF
   - **Markdown Report (`.md`):** Clean documentation-ready summary with live in-app preview
   - **JSON Report (`.json`):** Machine-readable full validation output + explanations
   - **Issues CSV (`.csv`):** Row-by-row issue log for spreadsheet cleanup

---

## 4. How to Use DataGuard AI

### Step 1: Launch the Application

Open a PowerShell terminal in `DataGuard_AI/`:

```powershell
cd C:\Users\SreesanthoshPandian\new\DataGuard_AI
.\.venv\Scripts\streamlit.exe run app.py
```

Streamlit will print a local URL (typically `http://localhost:8501`) and open it in your browser.

### Step 2: Load a Dataset (Sidebar → Section 1)

- Select **Sample: Faulty Employees CSV** to see how DataGuard AI catches all error categories.
- Select **Sample: Clean Employees CSV** to verify a clean `100.0/100 (Grade A)` run.
- Select **Upload CSV / Excel File** to validate your own `.csv`, `.xlsx`, or `.xls` dataset.

### Step 3: Configure Rules (Sidebar → Section 2)

- Review the auto-detected **Duplicate key**, **Email**, **Phone**, **Date**, and **Numeric range** columns.
- Expand **Range for `<column>`** to enable/adjust minimum or maximum limits.
- Optionally open **Score Weights** to tune how Completeness, Uniqueness, and Validity contribute to the overall score.

### Step 4: Inspect Results Across Tabs

1. Check the top KPIs and **How is the Data Quality Score calculated?** expander.
2. Explore **Overview & Charts** for high-level visual patterns.
3. Use **Validation Details** to pinpoint exact row numbers and filter issues by category or severity.
4. Read **Explanations & AI** for step-by-step cleanup guidance.
   - *(Optional)* Enter a Gemini API key in the sidebar (or set `$env:GEMINI_API_KEY` before starting Streamlit) and click **Generate Gemini AI Summary** for an executive summary.
5. Open **Download Report** to export the findings as HTML, Markdown, JSON, or CSV.

### Step 5: Run Automated Tests (For Developers)

From `DataGuard_AI/`:

```powershell
.\.venv\Scripts\python.exe -m pytest tests -v
```

---

## 5. AWS-Automated Source-to-Target Reconciliation Upgrade

DataGuard AI now includes a second workspace mode—**🔄 Source-to-Target Reconciliation & AWS**—inside the same Streamlit dashboard without any external BI tools.

### New Modules & AWS Artifacts
- [reconciliation.py](reconciliation.py): Deterministic reconciliation engine checking source/target record counts, exact matches, missing source records in target, extra target records, duplicates, field-level value mismatches, null mismatches, data type mismatches, and format inconsistencies (`auto_suggest_mappings`, `auto_suggest_primary_keys`, `reconcile_datasets`).
- [reconciliation_ui.py](reconciliation_ui.py): Streamlit UI for AWS config, S3 object browsing/fetching, primary key & column mapping editor, **Start Reconciliation** trigger with live progress status, record comparison charts, field mismatch explorer, reconciliation history, CloudWatch log viewer, and CSV/JSON/HTML exports.
- [aws_integration.py](aws_integration.py): Boto3 client wrapper with IAM credential-chain support, exponential-backoff retries (`with_retry`), SHA-256 idempotency (`compute_idempotency_key`), S3 dataset fetch & report upload, Step Functions start/status polling, and CloudWatch Logs integration.
- [aws/](aws/): Production deployment templates including `lambda_trigger.py` (recursion-safe S3 event trigger), `lambda_worker.py` (Step Functions worker), `step_functions_definition.json`, `iam_policy.json`, `s3_event_notification.json`, and [aws/AWS_DEPLOYMENT.md](aws/AWS_DEPLOYMENT.md).

### How to Test Reconciliation Locally (No AWS Account Required)
1. Launch `.\.venv\Scripts\streamlit.exe run app.py`.
2. In the sidebar under **Navigation**, select **🔄 Source-to-Target Reconciliation & AWS**.
3. Keep **Sample: Clean Source CSV** and **Sample: Target Employees CSV** selected.
4. Review the auto-suggested primary key (`employee_id`) and column mappings.
5. Click **🚀 Start Reconciliation** to inspect matched/unmatched summaries, field-level mismatches, charts, history, and downloadable CSV/JSON/HTML reports.

