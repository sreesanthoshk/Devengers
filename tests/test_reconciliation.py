"""Unit tests for the DataGuard AI source-to-target reconciliation engine and reports."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import time

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reconciliation import (  # noqa: E402
    ReconciliationConfig,
    ReconciliationResult,
    auto_suggest_mappings,
    auto_suggest_primary_keys,
    reconcile_datasets,
)
from report import (  # noqa: E402
    build_reconciliation_csv,
    build_reconciliation_html,
    build_reconciliation_json,
)

SAMPLE_DIR = Path(__file__).resolve().parents[1] / "sample_data"


def test_sample_source_to_target_reconciliation_checks() -> None:
    src_df = pd.read_csv(SAMPLE_DIR / "sample_employees_clean.csv", dtype=object)
    tgt_df = pd.read_csv(SAMPLE_DIR / "sample_target_employees.csv", dtype=object)

    pks = auto_suggest_primary_keys(src_df, tgt_df)
    mappings = auto_suggest_mappings(src_df, tgt_df)
    assert pks == ["employee_id"]
    assert "salary" in mappings

    recon = reconcile_datasets(
        src_df,
        tgt_df,
        ReconciliationConfig(primary_keys=pks, column_mappings=mappings),
    )

    assert recon.source_row_count == 8
    assert recon.target_row_count == 9
    assert recon.missing_in_target_count == 1  # E005 missing
    assert recon.extra_in_target_count == 1  # E009 extra
    assert recon.target_duplicate_count == 1  # E007 duplicated
    assert recon.matched_key_count == 7

    mismatch_types = {m.mismatch_type for m in recon.field_mismatches}
    assert {
        "Value Mismatch",
        "Null Mismatch",
        "Data Type Mismatch",
        "Format Inconsistency",
    } <= mismatch_types

    assert recon.null_mismatch_count >= 1  # E003 department null in target
    assert recon.value_type_mismatch_count >= 1  # E004 age '35' vs 'thirty-five'
    assert recon.format_inconsistency_count >= 2  # E001 phone + E002 join_date


def test_custom_column_mapping_and_exact_match() -> None:
    src_df = pd.DataFrame(
        {
            "emp_code": ["101", "102"],
            "full_name": ["Alice", "Bob"],
            "pay": ["5000", "6000"],
        }
    )
    tgt_df = pd.DataFrame(
        {
            "worker_id": ["101", "102"],
            "employee_name": ["Alice", "Bob"],
            "compensation": ["5000", "6000"],
        }
    )
    cfg = ReconciliationConfig(
        primary_keys=["emp_code"],
        column_mappings={
            "emp_code": "worker_id",
            "full_name": "employee_name",
            "pay": "compensation",
        },
    )
    recon = reconcile_datasets(src_df, tgt_df, cfg)
    assert recon.exact_match_count == 2
    assert recon.match_rate_pct == 100.0
    assert recon.total_field_mismatches == 0


def test_reconciliation_reports_csv_json_html_and_xss_safety() -> None:
    src_df = pd.DataFrame({"id": ["1"], "note": ["<script>alert(1)</script>"]})
    tgt_df = pd.DataFrame({"id": ["1"], "note": ["clean"]})

    recon = reconcile_datasets(src_df, tgt_df)
    meta = {"run_id": "dg-test-1", "source_name": "src.csv", "target_name": "tgt.csv"}

    csv_text = build_reconciliation_csv(recon)
    assert "Record Status,Key,Source Row,Target Row" in csv_text
    assert "Value Mismatch" in csv_text

    json_text = build_reconciliation_json(recon, run_metadata=meta)
    parsed = json.loads(json_text)
    assert parsed["run_metadata"]["run_id"] == "dg-test-1"
    assert parsed["reconciliation_result"]["total_field_mismatches"] == 1

    html_text = build_reconciliation_html(recon, run_metadata=meta)
    assert "<script>alert(1)</script>" not in html_text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_text


def test_reconciliation_result_from_dict_roundtrip_and_scale() -> None:
    n_rows = 10_000
    ids = [f"E{i:05d}" for i in range(n_rows)]
    src_df = pd.DataFrame(
        {
            "employee_id": ids,
            "email": [f"user{i}@example.com" for i in range(n_rows)],
            "salary": [str(50000 + i) for i in range(n_rows)],
        }
    )
    tgt_df = src_df.copy()
    tgt_df.loc[42, "salary"] = "999999"

    start = time.perf_counter()
    recon = reconcile_datasets(
        src_df,
        tgt_df,
        ReconciliationConfig(primary_keys=["employee_id"]),
    )
    elapsed = time.perf_counter() - start

    assert recon.source_row_count == n_rows
    assert recon.exact_match_count == n_rows - 1
    assert recon.total_field_mismatches == 1
    assert elapsed < 3.0

    roundtrip = ReconciliationResult.from_dict(recon.to_dict())
    assert roundtrip.exact_match_count == recon.exact_match_count
    assert roundtrip.field_mismatches[0].key_value == "employee_id=E00042"
