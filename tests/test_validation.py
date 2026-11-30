"""Unit tests for the DataGuard AI deterministic validation engine."""

from __future__ import annotations

from pathlib import Path
import sys

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from validation import (  # noqa: E402
    ValidationConfig,
    auto_detect_rules,
    check_numeric_range,
    is_valid_date,
    is_valid_email,
    is_valid_phone,
    run_validation,
)

SAMPLE_DIR = Path(__file__).resolve().parents[1] / "sample_data"


def test_field_format_validators() -> None:
    assert is_valid_email("alice@example.com")
    assert not is_valid_email("alice@invalid")
    assert not is_valid_email("alice..bob@example.com")

    assert is_valid_phone("+1-555-010-1001")
    assert is_valid_phone("(555) 234-5678")
    assert not is_valid_phone("12345")
    assert not is_valid_phone("555-abc-7890")
    assert not is_valid_phone("99999999999999999")

    assert is_valid_date("2024-02-18")
    assert is_valid_date("2024/02/18")
    assert not is_valid_date("not-a-date")
    assert not is_valid_date("2021-13-45")

    assert check_numeric_range("25", 18, 100)[0]
    assert not check_numeric_range("15", 18, 100)[0]
    assert not check_numeric_range("thirty", 18, 100)[0]


def test_clean_sample_dataset_scores_100() -> None:
    df = pd.read_csv(SAMPLE_DIR / "sample_employees_clean.csv", dtype=object)
    result = run_validation(df)

    assert result.row_count == 8
    assert result.total_missing_cells == 0
    assert result.effective_duplicate_count == 0
    assert result.total_format_invalid == 0
    assert len(result.issues) == 0
    assert result.clean_row_count == 8
    assert result.score.overall_score == 100.0
    assert result.score.grade == "A"


def test_faulty_sample_dataset_detects_all_issue_types() -> None:
    df = pd.read_csv(SAMPLE_DIR / "sample_employees.csv", dtype=object)
    cfg = auto_detect_rules(df)
    assert "employee_id" in cfg.duplicate_keys
    assert "email" in cfg.email_columns
    assert "phone" in cfg.phone_columns
    assert "join_date" in cfg.date_columns
    assert "age" in cfg.numeric_ranges
    assert "salary" in cfg.numeric_ranges

    result = run_validation(df, cfg)
    categories = {issue.category for issue in result.issues}
    assert {"Missing", "Duplicate", "Email", "Phone", "Date", "Numeric Range"} <= categories
    assert result.total_missing_cells == 3
    assert len(result.exact_duplicate_rows) == 1
    assert result.effective_duplicate_count == 2  # row 6 exact dup + row 9 key dup E007
    assert result.score.overall_score < 90.0


def test_whitespace_only_cells_and_custom_config() -> None:
    df = pd.DataFrame(
        {
            "id": ["1", "1", "2"],
            "contact_email": ["ok@test.com", "   ", "bad_email"],
            "amount": ["10", "-5", "20"],
        }
    )
    cfg = ValidationConfig(
        duplicate_keys=["id"],
        email_columns=["contact_email"],
        numeric_ranges={"amount": (0.0, 100.0)},
    )
    result = run_validation(df, cfg)
    assert result.total_missing_cells == 1
    assert result.key_duplicate_rows == [2]
    assert result.total_format_invalid == 2  # bad_email + -5
