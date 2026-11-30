"""Deterministic CSV/tabular data validation engine for DataGuard AI."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re
from typing import Any

import pandas as pd

EMAIL_REGEX = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
PHONE_ALLOWED_CHARS_REGEX = re.compile(r"^[+\d\s().-]+$")


@dataclass
class ValidationConfig:
    """Configuration for deterministic data quality checks and score weights."""

    duplicate_keys: list[str] = field(default_factory=list)
    email_columns: list[str] = field(default_factory=list)
    phone_columns: list[str] = field(default_factory=list)
    date_columns: list[str] = field(default_factory=list)
    numeric_ranges: dict[str, tuple[float | None, float | None]] = field(
        default_factory=dict
    )
    weights: dict[str, float] = field(
        default_factory=lambda: {
            "completeness": 0.40,
            "uniqueness": 0.25,
            "validity": 0.35,
        }
    )


@dataclass
class IssueRecord:
    """Single detected validation issue at cell or row level."""

    row_number: int  # 1-based data row number
    column: str
    category: str  # Missing | Duplicate | Email | Phone | Date | Numeric Range
    severity: str  # High | Medium | Low
    value: str
    message: str


@dataclass
class FormatCheckSummary:
    """Validation summary for one configured field-format or numeric-range rule."""

    column: str
    rule_type: str  # email | phone | date | numeric_range
    rule_description: str
    checked_count: int
    valid_count: int
    invalid_count: int
    invalid_rate_pct: float
    sample_invalid_values: list[str] = field(default_factory=list)
    invalid_row_numbers: list[int] = field(default_factory=list)


@dataclass
class ScoreBreakdown:
    """Transparent calculation breakdown for the overall Data Quality Score."""

    overall_score: float
    grade: str
    completeness_score: float
    uniqueness_score: float
    validity_score: float
    weights: dict[str, float]
    formula_details: dict[str, Any]


@dataclass
class ValidationResult:
    """Complete output from running DataGuard AI validation checks."""

    row_count: int
    column_count: int
    total_cells: int
    columns: list[str]
    dtypes: dict[str, str]
    missing_summary: list[dict[str, Any]]
    total_missing_cells: int
    missing_rate_pct: float
    exact_duplicate_rows: list[int]
    key_duplicate_rows: list[int]
    duplicate_keys_used: list[str]
    effective_duplicate_count: int
    format_summaries: list[FormatCheckSummary]
    total_format_checked: int
    total_format_invalid: int
    issues: list[IssueRecord]
    score: ScoreBreakdown
    clean_row_count: int

    def to_dict(self) -> dict[str, Any]:
        """Convert the validation result into a JSON-serializable dictionary."""
        return asdict(self)


def is_missing_value(value: Any) -> bool:
    """Return True for null, NaN, or empty/whitespace-only string values."""
    if pd.isna(value):
        return True
    if isinstance(value, str) and value.strip() == "":
        return True
    return False


def missing_mask_series(series: pd.Series) -> pd.Series:
    """Vectorized missing/empty/whitespace check across a Pandas Series."""
    isna = series.isna()
    empty_str = series.fillna("").astype(str).str.strip().eq("")
    return isna | empty_str


def _format_value_preview(value: Any, max_len: int = 40) -> str:
    if is_missing_value(value):
        return "<missing>"
    text = str(value).strip()
    return text if len(text) <= max_len else f"{text[: max_len - 3]}..."


def is_valid_email(value: Any) -> bool:
    """Check whether a non-missing value is a syntactically valid email address."""
    if is_missing_value(value):
        return True
    text = str(value).strip()
    if ".." in text:
        return False
    return bool(EMAIL_REGEX.match(text))


def is_valid_phone(value: Any) -> bool:
    """Check whether a non-missing value is a plausible phone number (7-15 digits)."""
    if is_missing_value(value):
        return True
    text = str(value).strip()
    if not PHONE_ALLOWED_CHARS_REGEX.match(text):
        return False
    if "+" in text[1:]:
        return False
    digits = re.sub(r"\D", "", text)
    return 7 <= len(digits) <= 15


def is_valid_date(value: Any) -> bool:
    """Check whether a non-missing value can be parsed as a calendar date."""
    if is_missing_value(value):
        return True
    text = str(value).strip()
    if not text:
        return False
    try:
        parsed = pd.to_datetime(text, errors="raise", format="mixed")
        return not pd.isna(parsed)
    except (ValueError, TypeError, OverflowError):
        return False


def check_numeric_range(
    value: Any, min_val: float | None, max_val: float | None
) -> tuple[bool, str]:
    """Validate that a non-missing value is numeric and within [min_val, max_val]."""
    if is_missing_value(value):
        return True, ""
    try:
        num = float(str(value).strip().replace(",", ""))
    except (ValueError, TypeError):
        return False, "Value is not a valid number"
    if pd.isna(num):
        return False, "Value is not a valid number"
    if min_val is not None and num < min_val:
        return False, f"Value {num:g} is below minimum {min_val:g}"
    if max_val is not None and num > max_val:
        return False, f"Value {num:g} exceeds maximum {max_val:g}"
    return True, ""


def auto_detect_rules(df: pd.DataFrame) -> ValidationConfig:
    """Infer sensible default validation rules from column names and dtypes."""
    email_cols: list[str] = []
    phone_cols: list[str] = []
    date_cols: list[str] = []
    numeric_ranges: dict[str, tuple[float | None, float | None]] = {}
    duplicate_keys: list[str] = []

    for col in df.columns:
        lower = str(col).strip().lower()
        if any(tok in lower for tok in ("email", "e-mail", "e_mail")):
            email_cols.append(col)
        elif any(tok in lower for tok in ("phone", "mobile", "tel", "contact_no")):
            phone_cols.append(col)
        elif any(
            tok in lower
            for tok in ("date", "dob", "birth", "joined", "hire", "created", "updated")
        ):
            date_cols.append(col)
        elif lower == "age" or lower.endswith("_age"):
            numeric_ranges[col] = (18.0, 100.0)
        elif any(
            tok in lower
            for tok in (
                "salary",
                "wage",
                "income",
                "price",
                "amount",
                "cost",
                "revenue",
                "experience",
            )
        ):
            numeric_ranges[col] = (0.0, None)

        if lower == "id" or lower.endswith("_id"):
            duplicate_keys.append(col)

    if not duplicate_keys and email_cols:
        duplicate_keys = [email_cols[0]]

    return ValidationConfig(
        duplicate_keys=duplicate_keys,
        email_columns=email_cols,
        phone_columns=phone_cols,
        date_columns=date_cols,
        numeric_ranges=numeric_ranges,
    )


def _score_to_grade(score: float) -> str:
    if score >= 90:
        return "A"
    if score >= 75:
        return "B"
    if score >= 60:
        return "C"
    if score >= 40:
        return "D"
    return "F"


def _normalize_weights(weights: dict[str, float]) -> dict[str, float]:
    keys = ("completeness", "uniqueness", "validity")
    raw = {k: max(0.0, float(weights.get(k, 0.0))) for k in keys}
    total = sum(raw.values())
    if total <= 0:
        return {"completeness": 0.40, "uniqueness": 0.25, "validity": 0.35}
    return {k: raw[k] / total for k in keys}


def _evaluate_missing(
    df: pd.DataFrame,
) -> tuple[list[dict[str, Any]], int, list[IssueRecord]]:
    row_count = len(df)
    summary: list[dict[str, Any]] = []
    issues: list[IssueRecord] = []
    total_missing = 0

    for col in df.columns:
        missing_mask = missing_mask_series(df[col])
        count = int(missing_mask.sum())
        total_missing += count
        pct = round((count / row_count) * 100, 2) if row_count > 0 else 0.0
        row_nums = [int(idx) + 1 for idx in df.index[missing_mask].tolist()]
        summary.append(
            {
                "column": str(col),
                "missing_count": count,
                "missing_pct": pct,
                "non_missing_count": row_count - count,
                "row_numbers": row_nums,
            }
        )
        for row_num in row_nums:
            issues.append(
                IssueRecord(
                    row_number=row_num,
                    column=str(col),
                    category="Missing",
                    severity="Medium",
                    value="<missing>",
                    message=f"Missing or empty value in column '{col}'.",
                )
            )
    return summary, total_missing, issues


def _evaluate_duplicates(
    df: pd.DataFrame, duplicate_keys: list[str]
) -> tuple[list[int], list[int], list[str], int, list[IssueRecord]]:
    if df.empty:
        return [], [], [], 0, []

    normalized_df = pd.DataFrame(
        {
            col: df[col]
            .where(~missing_mask_series(df[col]), "")
            .astype(str)
            .str.strip()
            for col in df.columns
        },
        index=df.index,
    )
    exact_mask = normalized_df.duplicated(keep="first")
    exact_rows = [int(idx) + 1 for idx in df.index[exact_mask].tolist()]

    valid_keys = [k for k in duplicate_keys if k in df.columns]
    key_rows: list[int] = []
    if valid_keys:
        # Only flag rows where at least one key column is non-missing
        has_key = ~normalized_df[valid_keys].eq("").all(axis=1)
        key_mask = normalized_df.duplicated(subset=valid_keys, keep="first") & has_key
        key_rows = [int(idx) + 1 for idx in df.index[key_mask].tolist()]

    effective_rows = sorted(set(exact_rows) | set(key_rows))
    issues: list[IssueRecord] = []

    for row_num in exact_rows:
        issues.append(
            IssueRecord(
                row_number=row_num,
                column="ALL",
                category="Duplicate",
                severity="High",
                value=f"Row #{row_num}",
                message="Exact duplicate of an earlier row.",
            )
        )

    exact_set = set(exact_rows)
    for row_num in key_rows:
        if row_num in exact_set:
            continue
        key_vals = ", ".join(
            f"{k}={_format_value_preview(df.iloc[row_num - 1][k])}"
            for k in valid_keys
        )
        issues.append(
            IssueRecord(
                row_number=row_num,
                column=", ".join(valid_keys),
                category="Duplicate",
                severity="High",
                value=key_vals,
                message=f"Duplicate key value(s) on [{', '.join(valid_keys)}].",
            )
        )

    return exact_rows, key_rows, valid_keys, len(effective_rows), issues


def _evaluate_vectorized_rule(
    df: pd.DataFrame,
    column: str,
    rule_type: str,
    rule_description: str,
    category: str,
    non_missing_mask: pd.Series,
    invalid_mask: pd.Series,
    reason_fn: Any,
) -> tuple[FormatCheckSummary, list[IssueRecord]]:
    checked = int(non_missing_mask.sum())
    bad_indices = df.index[invalid_mask].tolist()
    invalid_rows = [int(idx) + 1 for idx in bad_indices]
    sample_bad: list[str] = []
    issues: list[IssueRecord] = []

    col_values = df[column].tolist()
    for idx in bad_indices:
        val = col_values[idx]
        row_num = int(idx) + 1
        preview = _format_value_preview(val)
        if len(sample_bad) < 5 and preview not in sample_bad:
            sample_bad.append(preview)
        issues.append(
            IssueRecord(
                row_number=row_num,
                column=str(column),
                category=category,
                severity="High",
                value=preview,
                message=reason_fn(val),
            )
        )

    invalid_count = len(invalid_rows)
    valid_count = checked - invalid_count
    rate = round((invalid_count / checked) * 100, 2) if checked > 0 else 0.0
    summary = FormatCheckSummary(
        column=str(column),
        rule_type=rule_type,
        rule_description=rule_description,
        checked_count=checked,
        valid_count=valid_count,
        invalid_count=invalid_count,
        invalid_rate_pct=rate,
        sample_invalid_values=sample_bad,
        invalid_row_numbers=invalid_rows,
    )
    return summary, issues


def _evaluate_column_predicate(
    df: pd.DataFrame,
    column: str,
    rule_type: str,
    rule_description: str,
    category: str,
    predicate_fn: Any,
) -> tuple[FormatCheckSummary, list[IssueRecord]]:
    """Run vectorized rule checks for built-in rule types or fallback predicate."""
    series = df[column]
    non_missing = ~missing_mask_series(series)
    text = series.where(non_missing, "").astype(str).str.strip()

    if rule_type == "email":
        valid = text.str.match(EMAIL_REGEX) & ~text.str.contains(r"\.\.", regex=True)
        return _evaluate_vectorized_rule(
            df,
            column,
            rule_type,
            rule_description,
            category,
            non_missing,
            non_missing & ~valid,
            lambda _v, c=column: f"Invalid email format in '{c}'.",
        )

    if rule_type == "phone":
        digits_len = text.str.replace(r"\D", "", regex=True).str.len()
        valid = (
            text.str.match(PHONE_ALLOWED_CHARS_REGEX)
            & ~text.str.slice(1).str.contains("+", regex=False)
            & digits_len.between(7, 15)
        )
        return _evaluate_vectorized_rule(
            df,
            column,
            rule_type,
            rule_description,
            category,
            non_missing,
            non_missing & ~valid,
            lambda _v, c=column: f"Invalid phone number in '{c}' (expected 7-15 digits).",
        )

    if rule_type == "date":
        parsed = pd.to_datetime(text.where(non_missing), errors="coerce", format="mixed")
        return _evaluate_vectorized_rule(
            df,
            column,
            rule_type,
            rule_description,
            category,
            non_missing,
            non_missing & parsed.isna(),
            lambda _v, c=column: f"Unparseable date value in '{c}'.",
        )

    # Generic / numeric_range fallback evaluating only non-missing cells
    checked = int(non_missing.sum())
    invalid_rows: list[int] = []
    sample_bad: list[str] = []
    issues: list[IssueRecord] = []

    for idx in df.index[non_missing].tolist():
        val = series.iloc[idx]
        ok, reason = predicate_fn(val)
        if not ok:
            row_num = int(idx) + 1
            preview = _format_value_preview(val)
            invalid_rows.append(row_num)
            if len(sample_bad) < 5 and preview not in sample_bad:
                sample_bad.append(preview)
            issues.append(
                IssueRecord(
                    row_number=row_num,
                    column=str(column),
                    category=category,
                    severity="High",
                    value=preview,
                    message=reason,
                )
            )

    invalid_count = len(invalid_rows)
    valid_count = checked - invalid_count
    rate = round((invalid_count / checked) * 100, 2) if checked > 0 else 0.0
    summary = FormatCheckSummary(
        column=str(column),
        rule_type=rule_type,
        rule_description=rule_description,
        checked_count=checked,
        valid_count=valid_count,
        invalid_count=invalid_count,
        invalid_rate_pct=rate,
        sample_invalid_values=sample_bad,
        invalid_row_numbers=invalid_rows,
    )
    return summary, issues


def run_validation(
    df: pd.DataFrame, config: ValidationConfig | None = None
) -> ValidationResult:
    """Run all configured validation checks on a DataFrame and score its quality."""
    clean_df = df.reset_index(drop=True)
    cfg = config if config is not None else auto_detect_rules(clean_df)

    row_count = len(clean_df)
    column_count = len(clean_df.columns)
    total_cells = row_count * column_count
    columns = [str(c) for c in clean_df.columns]
    dtypes = {str(c): str(clean_df[c].dtype) for c in clean_df.columns}

    missing_summary, total_missing_cells, missing_issues = _evaluate_missing(clean_df)
    missing_rate_pct = (
        round((total_missing_cells / total_cells) * 100, 2) if total_cells > 0 else 0.0
    )

    (
        exact_dups,
        key_dups,
        keys_used,
        effective_dup_count,
        dup_issues,
    ) = _evaluate_duplicates(clean_df, cfg.duplicate_keys)

    format_summaries: list[FormatCheckSummary] = []
    format_issues: list[IssueRecord] = []

    for col in cfg.email_columns:
        if col in clean_df.columns:
            summary, issues = _evaluate_column_predicate(
                clean_df,
                col,
                "email",
                "Valid email format (user@domain.tld)",
                "Email",
                lambda v, c=col: (
                    is_valid_email(v),
                    f"Invalid email format in '{c}'.",
                ),
            )
            format_summaries.append(summary)
            format_issues.extend(issues)

    for col in cfg.phone_columns:
        if col in clean_df.columns:
            summary, issues = _evaluate_column_predicate(
                clean_df,
                col,
                "phone",
                "Valid phone number (7-15 digits, valid phone characters)",
                "Phone",
                lambda v, c=col: (
                    is_valid_phone(v),
                    f"Invalid phone number in '{c}' (expected 7-15 digits).",
                ),
            )
            format_summaries.append(summary)
            format_issues.extend(issues)

    for col in cfg.date_columns:
        if col in clean_df.columns:
            summary, issues = _evaluate_column_predicate(
                clean_df,
                col,
                "date",
                "Parseable calendar date",
                "Date",
                lambda v, c=col: (
                    is_valid_date(v),
                    f"Unparseable date value in '{c}'.",
                ),
            )
            format_summaries.append(summary)
            format_issues.extend(issues)

    for col, (min_val, max_val) in cfg.numeric_ranges.items():
        if col in clean_df.columns:
            bounds = []
            if min_val is not None:
                bounds.append(f">= {min_val:g}")
            if max_val is not None:
                bounds.append(f"<= {max_val:g}")
            desc = f"Numeric value {' and '.join(bounds)}" if bounds else "Valid number"
            summary, issues = _evaluate_column_predicate(
                clean_df,
                col,
                "numeric_range",
                desc,
                "Numeric Range",
                lambda v, lo=min_val, hi=max_val: check_numeric_range(v, lo, hi),
            )
            format_summaries.append(summary)
            format_issues.extend(issues)

    total_format_checked = sum(s.checked_count for s in format_summaries)
    total_format_invalid = sum(s.invalid_count for s in format_summaries)

    completeness = (
        100.0 * (1.0 - total_missing_cells / total_cells) if total_cells > 0 else 100.0
    )
    uniqueness = (
        100.0 * (1.0 - effective_dup_count / row_count) if row_count > 0 else 100.0
    )
    validity = (
        100.0 * (1.0 - total_format_invalid / total_format_checked)
        if total_format_checked > 0
        else 100.0
    )

    weights = _normalize_weights(cfg.weights)
    overall = (
        completeness * weights["completeness"]
        + uniqueness * weights["uniqueness"]
        + validity * weights["validity"]
    )
    overall_rounded = round(max(0.0, min(100.0, overall)), 1)

    score = ScoreBreakdown(
        overall_score=overall_rounded,
        grade=_score_to_grade(overall_rounded),
        completeness_score=round(completeness, 1),
        uniqueness_score=round(uniqueness, 1),
        validity_score=round(validity, 1),
        weights={k: round(v, 4) for k, v in weights.items()},
        formula_details={
            "total_cells": total_cells,
            "missing_cells": total_missing_cells,
            "total_rows": row_count,
            "duplicate_rows": effective_dup_count,
            "checked_format_cells": total_format_checked,
            "invalid_format_cells": total_format_invalid,
        },
    )

    all_issues = sorted(
        missing_issues + dup_issues + format_issues,
        key=lambda item: (item.row_number, item.category, item.column),
    )
    bad_rows = {issue.row_number for issue in all_issues}
    clean_row_count = max(0, row_count - len(bad_rows))

    return ValidationResult(
        row_count=row_count,
        column_count=column_count,
        total_cells=total_cells,
        columns=columns,
        dtypes=dtypes,
        missing_summary=missing_summary,
        total_missing_cells=total_missing_cells,
        missing_rate_pct=missing_rate_pct,
        exact_duplicate_rows=exact_dups,
        key_duplicate_rows=key_dups,
        duplicate_keys_used=keys_used,
        effective_duplicate_count=effective_dup_count,
        format_summaries=format_summaries,
        total_format_checked=total_format_checked,
        total_format_invalid=total_format_invalid,
        issues=all_issues,
        score=score,
        clean_row_count=clean_row_count,
    )
