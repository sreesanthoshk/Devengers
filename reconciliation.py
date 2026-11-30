"""Source-to-target data reconciliation engine for DataGuard AI."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re
from typing import Any

import numpy as np
import pandas as pd

from validation import (
    is_missing_value,
    is_valid_date,
    is_valid_email,
    is_valid_phone,
    missing_mask_series,
)

DATE_PATTERN_HINT = re.compile(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}$|^\d{1,2}[-/]\d{1,2}[-/]\d{4}$")


@dataclass
class ReconciliationConfig:
    """Configuration for source-to-target dataset reconciliation."""

    primary_keys: list[str] = field(default_factory=list)
    column_mappings: dict[str, str] = field(default_factory=dict)  # source_col -> target_col
    trim_whitespace: bool = True
    ignore_case: bool = False
    numeric_tolerance: float = 0.0


@dataclass
class FieldMismatchRecord:
    """Single field-level discrepancy between a matched source and target record."""

    key_value: str
    source_row: int
    target_row: int
    source_column: str
    target_column: str
    source_value: str
    target_value: str
    mismatch_type: str  # Value Mismatch | Null Mismatch | Data Type Mismatch | Format Inconsistency
    details: str


@dataclass
class ColumnReconciliationSummary:
    """Per-column comparison summary across matched records and nulls/types."""

    source_column: str
    target_column: str
    source_inferred_type: str
    target_inferred_type: str
    type_compatible: bool
    source_nulls: int
    target_nulls: int
    value_mismatches: int
    null_mismatches: int
    type_mismatches: int
    format_inconsistencies: int

    @property
    def total_mismatches(self) -> int:
        return (
            self.value_mismatches
            + self.null_mismatches
            + self.type_mismatches
            + self.format_inconsistencies
        )


@dataclass
class ReconciliationResult:
    """Complete structured output from source-to-target reconciliation."""

    source_row_count: int
    target_row_count: int
    source_column_count: int
    target_column_count: int
    primary_keys_used: list[str]
    column_mappings: dict[str, str]
    matched_key_count: int
    exact_match_count: int
    records_with_mismatches_count: int
    match_rate_pct: float
    missing_in_target_count: int
    extra_in_target_count: int
    source_duplicate_count: int
    target_duplicate_count: int
    source_duplicate_rows: list[int]
    target_duplicate_rows: list[int]
    source_total_nulls: int
    target_total_nulls: int
    null_mismatch_count: int
    column_type_mismatch_count: int
    value_type_mismatch_count: int
    format_inconsistency_count: int
    value_mismatch_count: int
    total_field_mismatches: int
    missing_in_target: list[dict[str, Any]]
    extra_in_target: list[dict[str, Any]]
    field_mismatches: list[FieldMismatchRecord]
    column_summaries: list[ColumnReconciliationSummary]
    unmapped_source_columns: list[str]
    unmapped_target_columns: list[str]

    def to_dict(self) -> dict[str, Any]:
        """Convert reconciliation result into a JSON-serializable dictionary."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ReconciliationResult":
        """Reconstruct a ReconciliationResult from a serialized dictionary."""
        field_mismatches = [
            FieldMismatchRecord(**m) if isinstance(m, dict) else m
            for m in data.get("field_mismatches", [])
        ]
        column_summaries = [
            ColumnReconciliationSummary(**c) if isinstance(c, dict) else c
            for c in data.get("column_summaries", [])
        ]
        payload = {
            **data,
            "field_mismatches": field_mismatches,
            "column_summaries": column_summaries,
        }
        return cls(**payload)


def auto_suggest_mappings(
    source_df: pd.DataFrame, target_df: pd.DataFrame
) -> dict[str, str]:
    """Suggest source-to-target column mappings by exact then case-insensitive name match."""
    target_cols = [str(c) for c in target_df.columns]
    target_lookup = {c.strip().lower(): c for c in target_cols}
    mappings: dict[str, str] = {}

    for src in [str(c) for c in source_df.columns]:
        if src in target_cols:
            mappings[src] = src
        else:
            norm = src.strip().lower()
            if norm in target_lookup:
                mappings[src] = target_lookup[norm]
    return mappings


def auto_suggest_primary_keys(
    source_df: pd.DataFrame, target_df: pd.DataFrame
) -> list[str]:
    """Infer likely primary key columns shared between source and target."""
    mappings = auto_suggest_mappings(source_df, target_df)
    candidates = [
        src
        for src in mappings
        if src.strip().lower() == "id" or src.strip().lower().endswith("_id")
    ]
    if candidates:
        return [candidates[0]]
    for src in mappings:
        if "email" in src.strip().lower():
            return [src]
    return [next(iter(mappings))] if mappings else []


def _parse_float(value: Any) -> float | None:
    if is_missing_value(value):
        return None
    text = str(value).strip().replace(",", "")
    try:
        num = float(text)
        return None if pd.isna(num) else num
    except (ValueError, TypeError):
        return None


def _is_boolean_str(value: Any) -> bool:
    return str(value).strip().lower() in {"true", "false", "yes", "no"}


def _infer_value_kind(value: Any) -> str:
    if is_missing_value(value):
        return "null"
    if _parse_float(value) is not None:
        return "numeric"
    text = str(value).strip()
    if _is_boolean_str(text):
        return "boolean"
    if DATE_PATTERN_HINT.match(text) and is_valid_date(text):
        return "date"
    return "string"


def infer_column_type(series: pd.Series) -> str:
    """Infer dominant logical data type for a Series ('numeric', 'date', 'boolean', 'string', 'empty')."""
    non_null_series = series[~missing_mask_series(series)]
    if non_null_series.empty:
        return "empty"

    # Sample up to 2,000 non-null values for O(1) type inference on huge datasets
    if len(non_null_series) > 2000:
        non_null_series = non_null_series.iloc[:2000]

    kinds = [_infer_value_kind(v) for v in non_null_series.tolist()]
    counts: dict[str, int] = {}
    for k in kinds:
        counts[k] = counts.get(k, 0) + 1

    total = len(kinds)
    for candidate in ("numeric", "date", "boolean"):
        if counts.get(candidate, 0) / total >= 0.70:
            return candidate
    return "string"


def _detect_column_semantic_role(col_name: str) -> str:
    lower = col_name.strip().lower()
    if any(tok in lower for tok in ("email", "e-mail", "e_mail")):
        return "email"
    if any(tok in lower for tok in ("phone", "mobile", "tel", "contact_no")):
        return "phone"
    if any(
        tok in lower
        for tok in ("date", "dob", "birth", "joined", "hire", "created", "updated")
    ):
        return "date"
    return "generic"


def _format_preview(value: Any) -> str:
    if is_missing_value(value):
        return "<null>"
    return str(value).strip()


def _normalize_key_tuple(
    row: pd.Series, cols: list[str], trim_whitespace: bool, ignore_case: bool
) -> tuple[str, ...]:
    parts: list[str] = []
    for col in cols:
        val = row.get(col)
        if is_missing_value(val):
            parts.append("")
        else:
            s = str(val)
            if trim_whitespace:
                s = s.strip()
            if ignore_case:
                s = s.lower()
            parts.append(s)
    return tuple(parts)


def _format_key_label(key_cols: list[str], key_tuple: tuple[str, ...]) -> str:
    if len(key_cols) == 1:
        return f"{key_cols[0]}={key_tuple[0] or '<null>'}"
    return ", ".join(f"{c}={v or '<null>'}" for c, v in zip(key_cols, key_tuple))


def _build_normalized_columns(
    df: pd.DataFrame, cols: list[str], trim_whitespace: bool, ignore_case: bool
) -> pd.DataFrame:
    data: dict[str, pd.Series] = {}
    for col in cols:
        s = df[col]
        miss = missing_mask_series(s)
        norm = s.where(~miss, "").astype(str)
        if trim_whitespace:
            norm = norm.str.strip()
        if ignore_case:
            norm = norm.str.lower()
        data[col] = norm.where(~miss, "")
    return pd.DataFrame(data, index=df.index)


def _find_duplicate_rows(
    df: pd.DataFrame, key_cols: list[str], trim_whitespace: bool, ignore_case: bool
) -> list[int]:
    if df.empty:
        return []
    normalized = _build_normalized_columns(
        df, list(df.columns), trim_whitespace=True, ignore_case=False
    )
    exact_mask = normalized.duplicated(keep="first")
    dup_rows = {int(idx) + 1 for idx in df.index[exact_mask].tolist()}

    valid_keys = [c for c in key_cols if c in df.columns]
    if valid_keys:
        key_df = _build_normalized_columns(
            df, valid_keys, trim_whitespace=trim_whitespace, ignore_case=ignore_case
        )
        non_empty = ~key_df.eq("").all(axis=1)
        key_dup_mask = key_df.duplicated(keep="first") & non_empty
        dup_rows.update(int(idx) + 1 for idx in df.index[key_dup_mask].tolist())

    return sorted(dup_rows)


def _compare_values(
    src_val: Any,
    tgt_val: Any,
    src_col: str,
    src_col_type: str,
    tgt_col_type: str,
    config: ReconciliationConfig,
) -> tuple[bool, str, str]:
    """Compare a single source/target cell pair.

    Returns (is_equal, mismatch_type, details).
    """
    src_missing = is_missing_value(src_val)
    tgt_missing = is_missing_value(tgt_val)

    if src_missing and tgt_missing:
        return True, "", ""
    if src_missing != tgt_missing:
        side = "source" if src_missing else "target"
        return False, "Null Mismatch", f"Value is null/empty in {side} only."

    src_raw = str(src_val)
    tgt_raw = str(tgt_val)
    src_str = src_raw.strip() if config.trim_whitespace else src_raw
    tgt_str = tgt_raw.strip() if config.trim_whitespace else tgt_raw

    if src_str == tgt_str:
        return True, "", ""

    if config.ignore_case and src_str.lower() == tgt_str.lower():
        return True, "", ""

    # Check semantic roles (phone, email, date) before generic numeric parsing
    role = _detect_column_semantic_role(src_col)
    if role == "phone":
        src_digits = re.sub(r"\D", "", src_str)
        tgt_digits = re.sub(r"\D", "", tgt_str)
        if is_valid_phone(src_str) and is_valid_phone(tgt_str) and src_digits == tgt_digits:
            return (
                False,
                "Format Inconsistency",
                f"Same phone digits formatted differently ('{src_str}' vs '{tgt_str}').",
            )
        if is_valid_phone(src_str) != is_valid_phone(tgt_str):
            return (
                False,
                "Format Inconsistency",
                f"Phone format valid on one side only ('{src_str}' vs '{tgt_str}').",
            )
        return (
            False,
            "Value Mismatch",
            f"Phone numbers differ ('{src_str}' vs '{tgt_str}').",
        )

    if role == "email":
        if src_str.lower() == tgt_str.lower():
            return (
                False,
                "Format Inconsistency",
                f"Email differs only in letter casing ('{src_str}' vs '{tgt_str}').",
            )
        if is_valid_email(src_str) != is_valid_email(tgt_str):
            return (
                False,
                "Format Inconsistency",
                f"Email syntax valid on one side only ('{src_str}' vs '{tgt_str}').",
            )
        return (
            False,
            "Value Mismatch",
            f"Emails differ ('{src_str}' vs '{tgt_str}').",
        )

    if role == "date" or src_col_type == "date" or tgt_col_type == "date":
        src_date_ok = is_valid_date(src_str)
        tgt_date_ok = is_valid_date(tgt_str)
        if src_date_ok != tgt_date_ok:
            return (
                False,
                "Data Type Mismatch",
                f"One value is a valid date and the other is not ('{src_str}' vs '{tgt_str}').",
            )
        if src_date_ok and tgt_date_ok:
            src_dt = pd.to_datetime(src_str, format="mixed").normalize()
            tgt_dt = pd.to_datetime(tgt_str, format="mixed").normalize()
            if src_dt == tgt_dt:
                return (
                    False,
                    "Format Inconsistency",
                    f"Same calendar date formatted differently ('{src_str}' vs '{tgt_str}').",
                )
            return (
                False,
                "Value Mismatch",
                f"Dates differ ({src_dt.date()} vs {tgt_dt.date()}).",
            )

    # Check numeric comparison & data type mismatch
    src_num = _parse_float(src_str)
    tgt_num = _parse_float(tgt_str)
    if (src_num is not None) != (tgt_num is not None):
        return (
            False,
            "Data Type Mismatch",
            f"One value is numeric while the other is non-numeric ('{src_str}' vs '{tgt_str}').",
        )
    if src_num is not None and tgt_num is not None:
        if abs(src_num - tgt_num) <= config.numeric_tolerance:
            if src_str != tgt_str:
                return (
                    False,
                    "Format Inconsistency",
                    f"Numeric values are equal but formatted differently ('{src_str}' vs '{tgt_str}').",
                )
            return True, "", ""
        return (
            False,
            "Value Mismatch",
            f"Numeric values differ ({src_num:g} vs {tgt_num:g}).",
        )

    # Whitespace-only difference when trim_whitespace is disabled
    if src_str.strip() == tgt_str.strip():
        return (
            False,
            "Format Inconsistency",
            "Values differ only in leading/trailing whitespace.",
        )

    return (
        False,
        "Value Mismatch",
        f"Source '{src_str}' differs from target '{tgt_str}'.",
    )


def reconcile_datasets(
    source_df: pd.DataFrame,
    target_df: pd.DataFrame,
    config: ReconciliationConfig | None = None,
) -> ReconciliationResult:
    """Run full source-to-target validation and reconciliation checks."""
    src_df = source_df.reset_index(drop=True).copy()
    tgt_df = target_df.reset_index(drop=True).copy()

    cfg = config if config is not None else ReconciliationConfig()
    mappings = (
        dict(cfg.column_mappings)
        if cfg.column_mappings
        else auto_suggest_mappings(src_df, tgt_df)
    )
    # Keep only valid mapped columns present in both DataFrames
    valid_mappings = {
        s: t for s, t in mappings.items() if s in src_df.columns and t in tgt_df.columns
    }

    primary_keys = [
        k for k in (cfg.primary_keys or auto_suggest_primary_keys(src_df, tgt_df))
        if k in valid_mappings
    ]

    # Duplicate checks
    target_key_cols = [valid_mappings[k] for k in primary_keys]
    src_dup_rows = _find_duplicate_rows(
        src_df, primary_keys, cfg.trim_whitespace, cfg.ignore_case
    )
    tgt_dup_rows = _find_duplicate_rows(
        tgt_df, target_key_cols, cfg.trim_whitespace, cfg.ignore_case
    )

    # Total nulls across full datasets (vectorized)
    src_null_counts = {col: int(missing_mask_series(src_df[col]).sum()) for col in src_df.columns}
    tgt_null_counts = {col: int(missing_mask_series(tgt_df[col]).sum()) for col in tgt_df.columns}
    src_total_nulls = sum(src_null_counts.values())
    tgt_total_nulls = sum(tgt_null_counts.values())

    # Index records by primary key using fast column-list zipping (or positional index)
    src_index_map: dict[tuple[str, ...], int] = {}
    tgt_index_map: dict[tuple[str, ...], int] = {}

    if primary_keys:
        src_key_df = _build_normalized_columns(
            src_df, primary_keys, cfg.trim_whitespace, cfg.ignore_case
        )
        tgt_key_df = _build_normalized_columns(
            tgt_df, target_key_cols, cfg.trim_whitespace, cfg.ignore_case
        )
        for idx, key_t in enumerate(zip(*(src_key_df[c].tolist() for c in primary_keys))):
            if key_t not in src_index_map:
                src_index_map[key_t] = idx
        for idx, key_t in enumerate(zip(*(tgt_key_df[c].tolist() for c in target_key_cols))):
            if key_t not in tgt_index_map:
                tgt_index_map[key_t] = idx
        effective_keys = primary_keys
    else:
        for idx in range(len(src_df)):
            src_index_map[(str(idx + 1),)] = idx
        for idx in range(len(tgt_df)):
            tgt_index_map[(str(idx + 1),)] = idx
        effective_keys = ["__row_position__"]

    tgt_key_set = set(tgt_index_map.keys())
    src_key_set = set(src_index_map.keys())
    matched_keys = [k for k in src_index_map if k in tgt_key_set]
    missing_keys = [k for k in src_index_map if k not in tgt_key_set]
    extra_keys = [k for k in tgt_index_map if k not in src_key_set]

    missing_in_target: list[dict[str, Any]] = []
    if missing_keys:
        missing_pos = [src_index_map[k] for k in missing_keys]
        missing_records = src_df.iloc[missing_pos].to_dict("records")
        for k, row_idx, rec in zip(missing_keys, missing_pos, missing_records):
            row_dict = {str(c): _format_preview(v) for c, v in rec.items()}
            missing_in_target.append(
                {
                    "key": _format_key_label(effective_keys, k),
                    "source_row": row_idx + 1,
                    **row_dict,
                }
            )

    extra_in_target: list[dict[str, Any]] = []
    if extra_keys:
        extra_pos = [tgt_index_map[k] for k in extra_keys]
        extra_records = tgt_df.iloc[extra_pos].to_dict("records")
        for k, row_idx, rec in zip(extra_keys, extra_pos, extra_records):
            row_dict = {str(c): _format_preview(v) for c, v in rec.items()}
            extra_in_target.append(
                {
                    "key": _format_key_label(effective_keys, k),
                    "target_row": row_idx + 1,
                    **row_dict,
                }
            )

    # Infer column types & check column-level nulls/types
    src_col_types = {
        s: infer_column_type(src_df[s]) for s in valid_mappings
    }
    tgt_col_types = {
        t: infer_column_type(tgt_df[t]) for t in valid_mappings.values()
    }

    col_counters: dict[str, dict[str, int]] = {
        s: {
            "Value Mismatch": 0,
            "Null Mismatch": 0,
            "Data Type Mismatch": 0,
            "Format Inconsistency": 0,
        }
        for s in valid_mappings
    }

    field_mismatches: list[FieldMismatchRecord] = []
    records_with_mismatch: set[tuple[str, ...]] = set()

    # Compare every mapped field on matched records using vectorized pre-filtering
    compare_pairs = [
        (s, t)
        for s, t in valid_mappings.items()
        if not (primary_keys and s in primary_keys and t == valid_mappings[s])
    ]

    if matched_keys and compare_pairs:
        src_matched_pos = [src_index_map[k] for k in matched_keys]
        tgt_matched_pos = [tgt_index_map[k] for k in matched_keys]
        key_labels = [_format_key_label(effective_keys, k) for k in matched_keys]

        for s_col, t_col in compare_pairs:
            s_series = src_df[s_col].iloc[src_matched_pos].reset_index(drop=True)
            t_series = tgt_df[t_col].iloc[tgt_matched_pos].reset_index(drop=True)

            s_miss = missing_mask_series(s_series)
            t_miss = missing_mask_series(t_series)
            s_norm = s_series.where(~s_miss, "").astype(str)
            t_norm = t_series.where(~t_miss, "").astype(str)
            if cfg.trim_whitespace:
                s_norm = s_norm.str.strip()
                t_norm = t_norm.str.strip()
            if cfg.ignore_case:
                s_cmp = s_norm.str.lower()
                t_cmp = t_norm.str.lower()
            else:
                s_cmp = s_norm
                t_cmp = t_norm

            diff_mask = (s_miss != t_miss) | (~s_miss & ~t_miss & (s_cmp != t_cmp))
            diff_positions = np.flatnonzero(diff_mask.to_numpy())
            if len(diff_positions) == 0:
                continue

            s_vals = s_series.tolist()
            t_vals = t_series.tolist()
            s_type = src_col_types[s_col]
            t_type = tgt_col_types[t_col]

            for pos in diff_positions:
                src_val = s_vals[pos]
                tgt_val = t_vals[pos]
                equal, m_type, details = _compare_values(
                    src_val, tgt_val, s_col, s_type, t_type, cfg
                )
                if not equal:
                    records_with_mismatch.add(matched_keys[pos])
                    col_counters[s_col][m_type] += 1
                    field_mismatches.append(
                        FieldMismatchRecord(
                            key_value=key_labels[pos],
                            source_row=src_matched_pos[pos] + 1,
                            target_row=tgt_matched_pos[pos] + 1,
                            source_column=s_col,
                            target_column=t_col,
                            source_value=_format_preview(src_val),
                            target_value=_format_preview(tgt_val),
                            mismatch_type=m_type,
                            details=details,
                        )
                    )

    column_summaries: list[ColumnReconciliationSummary] = []
    col_type_mismatch_count = 0
    for s_col, t_col in valid_mappings.items():
        s_type = src_col_types[s_col]
        t_type = tgt_col_types[t_col]
        compatible = s_type == t_type or "empty" in (s_type, t_type)
        if not compatible:
            col_type_mismatch_count += 1
        counts = col_counters[s_col]
        column_summaries.append(
            ColumnReconciliationSummary(
                source_column=s_col,
                target_column=t_col,
                source_inferred_type=s_type,
                target_inferred_type=t_type,
                type_compatible=compatible,
                source_nulls=src_null_counts[s_col],
                target_nulls=tgt_null_counts[t_col],
                value_mismatches=counts["Value Mismatch"],
                null_mismatches=counts["Null Mismatch"],
                type_mismatches=counts["Data Type Mismatch"],
                format_inconsistencies=counts["Format Inconsistency"],
            )
        )

    matched_count = len(matched_keys)
    records_with_mismatches_count = len(records_with_mismatch)
    exact_match_count = matched_count - records_with_mismatches_count
    denom = max(len(src_index_map), len(tgt_index_map))
    match_rate_pct = round((exact_match_count / denom) * 100, 2) if denom > 0 else 100.0

    null_mismatch_count = sum(
        1 for m in field_mismatches if m.mismatch_type == "Null Mismatch"
    )
    value_type_mismatch_count = sum(
        1 for m in field_mismatches if m.mismatch_type == "Data Type Mismatch"
    )
    format_inconsistency_count = sum(
        1 for m in field_mismatches if m.mismatch_type == "Format Inconsistency"
    )
    value_mismatch_count = sum(
        1 for m in field_mismatches if m.mismatch_type == "Value Mismatch"
    )

    unmapped_src = [str(c) for c in src_df.columns if str(c) not in valid_mappings]
    mapped_targets = set(valid_mappings.values())
    unmapped_tgt = [str(c) for c in tgt_df.columns if str(c) not in mapped_targets]

    return ReconciliationResult(
        source_row_count=len(src_df),
        target_row_count=len(tgt_df),
        source_column_count=len(src_df.columns),
        target_column_count=len(tgt_df.columns),
        primary_keys_used=effective_keys,
        column_mappings=valid_mappings,
        matched_key_count=matched_count,
        exact_match_count=exact_match_count,
        records_with_mismatches_count=records_with_mismatches_count,
        match_rate_pct=match_rate_pct,
        missing_in_target_count=len(missing_in_target),
        extra_in_target_count=len(extra_in_target),
        source_duplicate_count=len(src_dup_rows),
        target_duplicate_count=len(tgt_dup_rows),
        source_duplicate_rows=src_dup_rows,
        target_duplicate_rows=tgt_dup_rows,
        source_total_nulls=src_total_nulls,
        target_total_nulls=tgt_total_nulls,
        null_mismatch_count=null_mismatch_count,
        column_type_mismatch_count=col_type_mismatch_count,
        value_type_mismatch_count=value_type_mismatch_count,
        format_inconsistency_count=format_inconsistency_count,
        value_mismatch_count=value_mismatch_count,
        total_field_mismatches=len(field_mismatches),
        missing_in_target=missing_in_target,
        extra_in_target=extra_in_target,
        field_mismatches=field_mismatches,
        column_summaries=column_summaries,
        unmapped_source_columns=unmapped_src,
        unmapped_target_columns=unmapped_tgt,
    )
