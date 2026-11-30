# DataGuard AI

**Unified Data Quality, Automated Validation & Source-to-Target Reconciliation Platform**  
*Detect Errors. Improve Quality. Trust Your Data.*

DataGuard AI is a Python & Streamlit web platform for single-dataset data quality validation **and** AWS-integrated source-to-target reconciliation (Amazon S3, AWS Lambda, AWS Step Functions, Amazon CloudWatch, and Boto3).

> - See [DOCUMENTATION.md](DOCUMENTATION.md) for the full architecture overview, scoring formulas, feature guide, and step-by-step usage instructions.
> - See [DEMO_GUIDE.md](DEMO_GUIDE.md) for the 4-minute hackathon demo script and slide deck outline.
> - See [aws/AWS_DEPLOYMENT.md](aws/AWS_DEPLOYMENT.md) for deploying S3 event notifications, Lambda functions, IAM policies, and Step Functions.
> - See [deliverables/](deliverables/) for submission deliverables: [DESIGN_DOCUMENT.md](deliverables/DESIGN_DOCUMENT.md), [DETAILED_METRICS.md](deliverables/DETAILED_METRICS.md), [metrics_summary.json](deliverables/metrics_summary.json), and generated reports in [deliverables/outputs/](deliverables/outputs/).

---

## Project Structure

```text
DataGuard_AI/
├── app.py                              # Unified Streamlit dashboard (Data Quality + Reconciliation)
├── validation.py                       # Deterministic data validation & quality scoring engine
├── reconciliation.py                   # Source-to-target reconciliation engine
├── reconciliation_ui.py                # Streamlit UI for reconciliation, S3 fetch, history & CloudWatch
├── ai_explanation.py                   # Rule-based explanations + optional Gemini AI summary
├── report.py                           # HTML, Markdown, JSON, and CSV reports (validation & reconciliation)
├── aws_integration.py                  # Boto3 S3, Step Functions, CloudWatch, retry & idempotency layer
├── aws/
│   ├── lambda_trigger.py               # Recursion-safe S3 event trigger Lambda
│   ├── lambda_worker.py                # Step Functions validation/reconciliation worker Lambda
│   ├── step_functions_definition.json  # ASL state machine definition with retries
│   ├── iam_policy.json                 # Least-privilege IAM policy template
│   ├── s3_event_notification.json      # Prefix-filtered S3 event notifications
│   └── AWS_DEPLOYMENT.md               # Step-by-step AWS deployment guide
├── requirements.txt                    # Python dependencies (including boto3/botocore)
├── .gitignore                          # Excludes .venv, secrets, and local artifacts
├── sample_data/
│   ├── sample_employees.csv            # Intentionally faulty synthetic dataset
│   ├── sample_employees_clean.csv      # Clean synthetic dataset (100/100 score)
│   └── sample_target_employees.csv     # Synthetic target dataset for reconciliation demos
└── tests/
    ├── test_validation.py              # Validation & scoring unit tests
    ├── test_explanations_and_report.py # Explanations, privacy, & export tests
    ├── test_reconciliation.py          # Source-to-target reconciliation & report tests
    └── test_aws_integration.py         # Mocked Boto3, Step Functions, retry, & Lambda tests
```

---

## Setup & Running Locally

From inside `DataGuard_AI/`:

```powershell
# 1. Activate the virtual environment (already created)
.\.venv\Scripts\Activate.ps1

# (Or if setting up from scratch)
# python -m venv .venv
# .\.venv\Scripts\Activate.ps1
# pip install -r requirements.txt

# 2. Run the unit test suite
pytest -v

# 3. Launch the Streamlit dashboard
streamlit run app.py
```

---

## Optional Gemini AI Integration

DataGuard AI works **100% offline** in both **Data Quality Validation** and **Source-to-Target Reconciliation** modes using deterministic Python rules and rule-based explanations.

To enable optional executive AI summaries via Google Gemini:
1. Set `GEMINI_API_KEY` in `.env` / PowerShell (or enter your key in the sidebar **✨ Optional Gemini AI Summary** panel at runtime):
   ```powershell
   $env:GEMINI_API_KEY = "your-gemini-api-key"
   ```
2. Open the **💡 Explanations & AI** tab in either workspace mode and click **Generate Gemini ... Summary**.

> **Privacy Safeguard:** Only anonymized aggregate counts, column names, and quality/reconciliation metrics are sent to Google Gemini—never raw dataset rows or PII. Never commit API keys or `.env` files to Git.
