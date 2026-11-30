"""Unit tests for rule-based explanations, AI fallback, and report generation."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ai_explanation import (  # noqa: E402
    build_sanitized_prompt_context,
    build_sanitized_reconciliation_prompt,
    generate_ai_summary,
    generate_reconciliation_ai_summary,
    generate_reconciliation_explanations,
    generate_rule_based_explanations,
)
from reconciliation import reconcile_datasets  # noqa: E402
from report import (  # noqa: E402
    build_html_report,
    build_issues_csv,
    build_json_report,
    build_markdown_report,
)
from validation import run_validation  # noqa: E402

SAMPLE_DIR = Path(__file__).resolve().parents[1] / "sample_data"


def test_explanations_and_offline_ai_fallback(monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    df = pd.read_csv(SAMPLE_DIR / "sample_employees.csv", dtype=object)
    result = run_validation(df)

    explanations = generate_rule_based_explanations(result)
    assert len(explanations) >= 4
    assert any(item.category == "Missing" for item in explanations)
    assert any(item.category == "Duplicate" for item in explanations)

    # Privacy check: sanitized prompt must not leak raw PII values
    prompt_context = build_sanitized_prompt_context(result, dataset_name="sample_employees.csv")
    assert "Aarav Sharma" not in prompt_context
    assert "aarav.sharma@company.com" not in prompt_context

    ai_summary = generate_ai_summary(result, api_key=None, dataset_name="sample_employees.csv")
    assert ai_summary["used_ai"] is False
    assert ai_summary["status"] == "offline_fallback"
    assert "Missing" in ai_summary["narrative"]


def test_clean_dataset_explanation() -> None:
    df = pd.read_csv(SAMPLE_DIR / "sample_employees_clean.csv", dtype=object)
    result = run_validation(df)
    explanations = generate_rule_based_explanations(result)
    assert len(explanations) == 1
    assert explanations[0].severity == "Info"


def test_report_exports_and_html_escaping() -> None:
    df = pd.DataFrame(
        {
            "id": ["1", "2"],
            "email": ["<script>alert(1)</script>", "good@example.com"],
        }
    )
    result = run_validation(df)
    explanations = generate_rule_based_explanations(result)

    csv_text = build_issues_csv(result)
    assert "Row #,Column,Category,Severity,Observed Value,Details" in csv_text
    assert "<script>alert(1)</script>" in csv_text

    md_text = build_markdown_report(result, explanations, dataset_name="test.csv")
    assert "# DataGuard AI Validation Report" in md_text
    assert "Overall Score" in md_text

    json_text = build_json_report(result, explanations, dataset_name="test.csv")
    parsed = json.loads(json_text)
    assert parsed["dataset_name"] == "test.csv"
    assert parsed["validation_result"]["row_count"] == 2

    html_text = build_html_report(result, explanations, dataset_name="test.csv")
    assert "<script>alert(1)</script>" not in html_text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_text


def test_gemini_mocked_ai_call(monkeypatch) -> None:
    df = pd.read_csv(SAMPLE_DIR / "sample_employees.csv", dtype=object)
    result = run_validation(df)

    class FakeModels:
        def generate_content(self, **kwargs):
            return SimpleNamespace(text="Gemini executive summary OK.")

    class FakeClient:
        def __init__(self, api_key: str):
            self.api_key = api_key
            self.models = FakeModels()

    from google import genai

    monkeypatch.setattr(genai, "Client", FakeClient)
    res = generate_ai_summary(
        result, api_key="gem-test-key", model="gemini-3.5-flash"
    )
    assert res["used_ai"] is True
    assert "Gemini executive summary OK." in res["narrative"]


def test_reconciliation_explanations_and_gemini_ai_summary(monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    src_df = pd.read_csv(SAMPLE_DIR / "sample_employees_clean.csv", dtype=object)
    tgt_df = pd.read_csv(SAMPLE_DIR / "sample_target_employees.csv", dtype=object)
    recon = reconcile_datasets(src_df, tgt_df)

    items = generate_reconciliation_explanations(recon)
    assert len(items) >= 4

    prompt = build_sanitized_reconciliation_prompt(
        recon, run_metadata={"run_id": "dg-test", "source_name": "src.csv", "target_name": "tgt.csv"}
    )
    assert "Aarav Sharma" not in prompt
    assert "aarav.sharma@company.com" not in prompt
    assert "Lucas Meyer" not in prompt

    offline_gemini = generate_reconciliation_ai_summary(recon)
    assert offline_gemini["used_ai"] is False
    assert offline_gemini["status"] == "offline_fallback"
    assert "missing in target" in offline_gemini["narrative"].lower()
