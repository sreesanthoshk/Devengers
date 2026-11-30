"""Rule-based and optional Gemini AI explanations for DataGuard AI."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import os
from typing import TYPE_CHECKING, Any

from validation import FormatCheckSummary, ValidationResult

if TYPE_CHECKING:
    from reconciliation import ReconciliationResult

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash"
GEMINI_FALLBACK_MODELS = (
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.7-flash",
)


@dataclass
class ExplanationItem:
    """Actionable explanation and remediation suggestion for a validation finding."""

    title: str
    severity: str  # High | Medium | Low | Info
    category: str  # Summary | Missing | Duplicate | Email | Phone | Date | Numeric Range
    what_happened: str
    why_it_matters: str
    suggested_fix: str
    affected_rows: list[int] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Convert explanation item to a serializable dictionary."""
        return asdict(self)


def _format_row_preview(rows: list[int], limit: int = 10) -> str:
    if not rows:
        return "None"
    shown = ", ".join(f"#{r}" for r in rows[:limit])
    if len(rows) > limit:
        return f"{shown} (+{len(rows) - limit} more)"
    return shown


def _rule_remediation_for_format(summary: FormatCheckSummary) -> tuple[str, str]:
    if summary.rule_type == "email":
        return (
            "Invalid email addresses break automated notifications, user lookups, "
            "and CRM/identity deduplication.",
            "Trim whitespace, fix missing domains or repeated '@' symbols, and "
            "verify bounced/typo domains with the source owner.",
        )
    if summary.rule_type == "phone":
        return (
            "Malformed phone numbers prevent SMS/voice outreach and fail downstream "
            "telco or CRM validation.",
            "Strip alphabetic characters, check for truncated digits, and normalize "
            "numbers into a consistent format such as E.164 (e.g., +15550101001).",
        )
    if summary.rule_type == "date":
        return (
            "Unparseable or mixed-format dates cause sorting errors, broken time-series "
            "charts, and ETL pipeline failures.",
            "Replace placeholder text with valid calendar dates and standardize all "
            "values to ISO-8601 (YYYY-MM-DD).",
        )
    return (
        "Out-of-range or non-numeric values skew averages, totals, and ML/analytics "
        "models.",
        "Inspect flagged rows for negative signs, unit mismatches, or text entries, "
        "and correct or quarantine invalid records before analysis.",
    )


def generate_rule_based_explanations(
    result: ValidationResult,
) -> list[ExplanationItem]:
    """Generate deterministic, clear explanations and fixes from validation results."""
    explanations: list[ExplanationItem] = []

    if not result.issues:
        explanations.append(
            ExplanationItem(
                title="All configured data quality checks passed",
                severity="Info",
                category="Summary",
                what_happened=(
                    f"Analyzed {result.row_count} rows across {result.column_count} columns "
                    f"with a Data Quality Score of {result.score.overall_score}/100 "
                    f"(Grade {result.score.grade})."
                ),
                why_it_matters=(
                    "High completeness, uniqueness, and format validity mean the dataset "
                    "is ready for downstream reporting or modeling."
                ),
                suggested_fix="No remediation required. Archive the validation report for auditability.",
                affected_rows=[],
            )
        )
        return explanations

    # 1. Missing values
    cols_with_missing = [m for m in result.missing_summary if m["missing_count"] > 0]
    if cols_with_missing:
        col_details = ", ".join(
            f"{m['column']} ({m['missing_count']} / {m['missing_pct']}%)"
            for m in cols_with_missing
        )
        affected_missing_rows = sorted(
            {r for m in cols_with_missing for r in m["row_numbers"]}
        )
        severity = "High" if result.missing_rate_pct >= 10.0 else "Medium"
        explanations.append(
            ExplanationItem(
                title=f"Missing values detected in {len(cols_with_missing)} column(s)",
                severity=severity,
                category="Missing",
                what_happened=(
                    f"Found {result.total_missing_cells} missing/empty cell(s) "
                    f"({result.missing_rate_pct}% of all cells): {col_details}."
                ),
                why_it_matters=(
                    "Null or blank fields can silently drop records in joins, distort "
                    "group-by counts, and cause downstream scripts to fail."
                ),
                suggested_fix=(
                    "Fill required fields from the source system, apply a documented "
                    "default/imputation rule for optional fields, or exclude incomplete rows."
                ),
                affected_rows=affected_missing_rows,
            )
        )

    # 2. Duplicates
    if result.effective_duplicate_count > 0:
        dup_rows = sorted(
            set(result.exact_duplicate_rows) | set(result.key_duplicate_rows)
        )
        parts = []
        if result.exact_duplicate_rows:
            parts.append(f"{len(result.exact_duplicate_rows)} exact row duplicate(s)")
        if result.key_duplicate_rows:
            key_label = ", ".join(result.duplicate_keys_used)
            parts.append(
                f"{len(result.key_duplicate_rows)} key duplicate(s) on [{key_label}]"
            )
        explanations.append(
            ExplanationItem(
                title=f"Duplicate records detected ({result.effective_duplicate_count} row(s))",
                severity="High",
                category="Duplicate",
                what_happened=(
                    f"Detected {' and '.join(parts)} at row(s) "
                    f"{_format_row_preview(dup_rows)}."
                ),
                why_it_matters=(
                    "Duplicate entities inflate KPIs (headcount, revenue, totals) and "
                    "create conflicting records during updates."
                ),
                suggested_fix=(
                    "Confirm whether repeated rows are accidental double-imports or "
                    "conflicting updates, keep the authoritative record, and enforce a "
                    "unique key constraint."
                ),
                affected_rows=dup_rows,
            )
        )

    # 3. Format & numeric range checks
    category_map = {
        "email": "Email",
        "phone": "Phone",
        "date": "Date",
        "numeric_range": "Numeric Range",
    }
    for summary in result.format_summaries:
        if summary.invalid_count == 0:
            continue
        why, fix = _rule_remediation_for_format(summary)
        examples = (
            ", ".join(f"`{v}`" for v in summary.sample_invalid_values)
            if summary.sample_invalid_values
            else "N/A"
        )
        explanations.append(
            ExplanationItem(
                title=(
                    f"{summary.invalid_count} invalid {summary.rule_type.replace('_', ' ')} "
                    f"value(s) in '{summary.column}'"
                ),
                severity="High",
                category=category_map.get(summary.rule_type, "Format"),
                what_happened=(
                    f"{summary.invalid_count} of {summary.checked_count} non-missing "
                    f"values ({summary.invalid_rate_pct}%) in '{summary.column}' failed "
                    f"rule ({summary.rule_description}). Sample invalid values: {examples}."
                ),
                why_it_matters=why,
                suggested_fix=fix,
                affected_rows=summary.invalid_row_numbers,
            )
        )

    return explanations


def format_explanations_as_markdown(explanations: list[ExplanationItem]) -> str:
    """Format rule-based explanation items into readable Markdown."""
    blocks: list[str] = []
    for item in explanations:
        row_text = (
            f"\n- **Affected rows:** {_format_row_preview(item.affected_rows)}"
            if item.affected_rows
            else ""
        )
        blocks.append(
            f"### [{item.severity}] {item.title}\n"
            f"- **What happened:** {item.what_happened}\n"
            f"- **Why it matters:** {item.why_it_matters}\n"
            f"- **Suggested fix:** {item.suggested_fix}"
            f"{row_text}"
        )
    return "\n\n".join(blocks)


def build_sanitized_prompt_context(
    result: ValidationResult, dataset_name: str = "uploaded_dataset"
) -> str:
    """Build a privacy-safe prompt containing only aggregate statistics (no raw PII)."""
    missing_lines = [
        f"- {m['column']}: {m['missing_count']} missing ({m['missing_pct']}%)"
        for m in result.missing_summary
        if m["missing_count"] > 0
    ]
    format_lines = [
        f"- {s.column} ({s.rule_type}): {s.invalid_count}/{s.checked_count} invalid "
        f"({s.invalid_rate_pct}%), rule: {s.rule_description}"
        for s in result.format_summaries
        if s.invalid_count > 0
    ]

    sections = [
        f"Dataset: {dataset_name}",
        f"Rows: {result.row_count}, Columns: {result.column_count}, Clean rows: {result.clean_row_count}",
        (
            f"Scores -> Overall: {result.score.overall_score}/100 (Grade {result.score.grade}), "
            f"Completeness: {result.score.completeness_score}/100, "
            f"Uniqueness: {result.score.uniqueness_score}/100, "
            f"Validity: {result.score.validity_score}/100"
        ),
        f"Duplicate rows detected: {result.effective_duplicate_count} (keys: {result.duplicate_keys_used or 'full row'})",
        "Missing values by column:\n" + ("\n".join(missing_lines) if missing_lines else "- None"),
        "Format/range failures:\n" + ("\n".join(format_lines) if format_lines else "- None"),
    ]
    return "\n\n".join(sections)


def _call_gemini(
    prompt: str,
    api_key: str | None,
    model: str | None,
    fallback_text: str,
) -> dict[str, Any]:
    """Invoke Google Gemini API with uniform error handling and safe offline fallback."""
    resolved_key = (api_key or os.environ.get("GEMINI_API_KEY", "")).strip()
    resolved_model = (model or DEFAULT_GEMINI_MODEL).strip()

    if not resolved_key:
        return {
            "used_ai": False,
            "status": "offline_fallback",
            "message": (
                "Gemini API key not configured (GEMINI_API_KEY). "
                "Using deterministic rule-based explanations (works offline)."
            ),
            "narrative": fallback_text,
        }

    try:
        from google import genai
    except ImportError:
        return {
            "used_ai": False,
            "status": "sdk_missing",
            "message": (
                "The 'google-genai' package is not installed. Using deterministic "
                "rule-based explanations."
            ),
            "narrative": fallback_text,
        }

    try:
        client = genai.Client(api_key=resolved_key)
        candidate_models = [resolved_model] + [
            m for m in GEMINI_FALLBACK_MODELS if m != resolved_model
        ]
        last_exc: Exception | None = None
        for active_model in candidate_models:
            try:
                response = client.models.generate_content(
                    model=active_model, contents=prompt
                )
                text = (getattr(response, "text", None) or "").strip()
                if not text:
                    raise ValueError("Empty response received from Google Gemini API.")
                return {
                    "used_ai": True,
                    "status": "success",
                    "message": (
                        f"Advisory AI summary generated with Google Gemini ({active_model}) "
                        "using anonymized aggregate metrics only."
                    ),
                    "narrative": text,
                }
            except Exception as exc:  # noqa: BLE001 - try fallback model on 404/503/429
                last_exc = exc
                err_text = str(exc)
                if any(
                    tok in err_text
                    for tok in ("404", "NOT_FOUND", "503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED")
                ):
                    continue
                raise

        if last_exc is not None:
            raise last_exc
        raise RuntimeError("No Gemini model succeeded.")
    except Exception as exc:  # noqa: BLE001 - graceful fallback for any API/network error
        detail = str(exc).splitlines()[0][:140]
        return {
            "used_ai": False,
            "status": "error_fallback",
            "message": (
                f"Google Gemini API request failed ({type(exc).__name__}: {detail}). "
                "Fell back to deterministic rule-based explanations."
            ),
            "narrative": fallback_text,
        }


def generate_ai_summary(
    result: ValidationResult,
    api_key: str | None = None,
    model: str | None = None,
    dataset_name: str = "uploaded_dataset",
) -> dict[str, Any]:
    """Generate an optional advisory summary via Google Gemini with safe offline fallback."""
    explanations = generate_rule_based_explanations(result)
    fallback_text = format_explanations_as_markdown(explanations)

    prompt = (
        "You are DataGuard AI, a data quality assistant. Based strictly on the "
        "aggregated validation metrics below (no raw rows are included for privacy), "
        "write a concise executive summary with:\n"
        "1. Overall dataset health assessment\n"
        "2. Top 3 prioritized data cleanup actions\n"
        "3. One preventive rule recommendation for future imports.\n"
        "Keep the response under 220 words and treat all counts as exact.\n\n"
        f"{build_sanitized_prompt_context(result, dataset_name=dataset_name)}"
    )
    return _call_gemini(prompt, api_key, model, fallback_text)


def generate_reconciliation_explanations(
    recon: "ReconciliationResult",
) -> list[ExplanationItem]:
    """Generate deterministic rule-based explanations for source-to-target reconciliation."""
    items: list[ExplanationItem] = []

    if (
        recon.missing_in_target_count == 0
        and recon.extra_in_target_count == 0
        and recon.source_duplicate_count == 0
        and recon.target_duplicate_count == 0
        and recon.total_field_mismatches == 0
    ):
        items.append(
            ExplanationItem(
                title="Source and Target datasets are 100% reconciled",
                severity="Info",
                category="Summary",
                what_happened=(
                    f"All {recon.exact_match_count} records matched across primary keys "
                    f"[{', '.join(recon.primary_keys_used)}] with zero field, null, type, or format discrepancies."
                ),
                why_it_matters="Target data is completely synchronized with the source system.",
                suggested_fix="No remediation required. Archive the S3 reconciliation report.",
            )
        )
        return items

    if recon.missing_in_target_count > 0:
        rows = [int(r["source_row"]) for r in recon.missing_in_target if "source_row" in r]
        items.append(
            ExplanationItem(
                title=f"{recon.missing_in_target_count} source record(s) missing in target",
                severity="High",
                category="Missing",
                what_happened=(
                    f"{recon.missing_in_target_count} primary key(s) present in source were not "
                    "found in the target dataset."
                ),
                why_it_matters="Indicates dropped ETL records, failed CDC loads, or overly strict target filters.",
                suggested_fix="Re-run or replay the failed ingestion batch for the missing primary keys and verify target write constraints.",
                affected_rows=rows,
            )
        )

    if recon.extra_in_target_count > 0:
        rows = [int(r["target_row"]) for r in recon.extra_in_target if "target_row" in r]
        items.append(
            ExplanationItem(
                title=f"{recon.extra_in_target_count} unexpected extra record(s) in target",
                severity="Medium",
                category="Duplicate",
                what_happened=(
                    f"{recon.extra_in_target_count} primary key(s) exist in target without a matching source record."
                ),
                why_it_matters="Can be caused by stale records not soft-deleted, manual target edits, or mixed environment loads.",
                suggested_fix="Verify whether extra keys are legacy/orphan rows or out-of-band inserts and archive or delete as appropriate.",
                affected_rows=rows,
            )
        )

    if recon.source_duplicate_count > 0 or recon.target_duplicate_count > 0:
        items.append(
            ExplanationItem(
                title="Duplicate primary keys or rows detected",
                severity="High",
                category="Duplicate",
                what_happened=(
                    f"Detected {recon.source_duplicate_count} duplicate row(s) in source and "
                    f"{recon.target_duplicate_count} in target."
                ),
                why_it_matters="Duplicate keys cause ambiguous joins, double-counting, and non-deterministic target updates.",
                suggested_fix="Deduplicate before reconciliation using deterministic tie-breakers (e.g., latest updated timestamp) and enforce primary-key uniqueness.",
                affected_rows=sorted(set(recon.source_duplicate_rows) | set(recon.target_duplicate_rows)),
            )
        )

    if recon.value_mismatch_count > 0:
        items.append(
            ExplanationItem(
                title=f"{recon.value_mismatch_count} field value mismatch(es)",
                severity="High",
                category="Value Mismatch",
                what_happened=(
                    f"Matched primary keys had {recon.value_mismatch_count} differing cell value(s) across mapped columns."
                ),
                why_it_matters="Indicates transformation logic bugs, stale target caches, or partial updates.",
                suggested_fix="Inspect the Field Mismatch Explorer by column and compare ETL transformation rules against source values.",
            )
        )

    if recon.null_mismatch_count > 0:
        items.append(
            ExplanationItem(
                title=f"{recon.null_mismatch_count} null / blank mismatch(es)",
                severity="Medium",
                category="Null Mismatch",
                what_happened=(
                    f"Found {recon.null_mismatch_count} cell(s) populated on one side and null/empty on the other "
                    f"(total nulls: Source {recon.source_total_nulls}, Target {recon.target_total_nulls})."
                ),
                why_it_matters="Silent nulling in ETL pipelines breaks downstream aggregations and business rules.",
                suggested_fix="Check column mapping defaults, COALESCE logic, and empty-string vs NULL handling.",
            )
        )

    if recon.value_type_mismatch_count > 0 or recon.column_type_mismatch_count > 0:
        items.append(
            ExplanationItem(
                title=f"Data type mismatches detected ({recon.value_type_mismatch_count} cell(s))",
                severity="High",
                category="Data Type Mismatch",
                what_happened=(
                    f"Found {recon.value_type_mismatch_count} cell-level type mismatch(es) and "
                    f"{recon.column_type_mismatch_count} incompatible column schema type(s)."
                ),
                why_it_matters="String-encoded numbers or malformed dates fail strict warehouse schemas and numeric aggregations.",
                suggested_fix="Enforce explicit schema casting on extract/load and reject non-conforming values into a quarantine table.",
            )
        )

    if recon.format_inconsistency_count > 0:
        items.append(
            ExplanationItem(
                title=f"{recon.format_inconsistency_count} format inconsistency issue(s)",
                severity="Low",
                category="Format Inconsistency",
                what_happened=(
                    f"Found {recon.format_inconsistency_count} semantically equivalent value(s) with different formatting "
                    "(such as date separators, phone formatting, or email casing)."
                ),
                why_it_matters="Mixed formats cause false-positive join failures and inconsistent downstream display.",
                suggested_fix="Standardize dates to ISO-8601 (YYYY-MM-DD), phones to E.164, and emails to lowercase in the ETL transform step.",
            )
        )

    return items


def build_sanitized_reconciliation_prompt(
    recon: "ReconciliationResult",
    run_metadata: dict[str, Any] | None = None,
) -> str:
    """Build a privacy-safe reconciliation prompt with aggregate metrics only (no raw row data)."""
    meta = run_metadata or {}
    col_lines = [
        (
            f"- {c.source_column}->{c.target_column} (types {c.source_inferred_type}/{c.target_inferred_type}, "
            f"nulls S/T={c.source_nulls}/{c.target_nulls}): "
            f"value={c.value_mismatches}, null={c.null_mismatches}, "
            f"type={c.type_mismatches}, format={c.format_inconsistencies}"
        )
        for c in recon.column_summaries
        if c.total_mismatches > 0 or not c.type_compatible or c.source_nulls != c.target_nulls
    ]

    sections = [
        f"Run ID: {meta.get('run_id', 'local')}",
        f"Source: {meta.get('source_name', 'source')} ({recon.source_row_count} rows) | Target: {meta.get('target_name', 'target')} ({recon.target_row_count} rows)",
        f"Primary keys: {recon.primary_keys_used}",
        (
            f"Reconciliation Summary -> Matched keys: {recon.matched_key_count}, "
            f"Exact matches: {recon.exact_match_count} ({recon.match_rate_pct}%), "
            f"Missing in target: {recon.missing_in_target_count}, Extra in target: {recon.extra_in_target_count}, "
            f"Duplicates (S/T): {recon.source_duplicate_count}/{recon.target_duplicate_count}"
        ),
        (
            f"Mismatch Totals ({recon.total_field_mismatches}) -> Value: {recon.value_mismatch_count}, "
            f"Null: {recon.null_mismatch_count}, Type: {recon.value_type_mismatch_count}, "
            f"Format: {recon.format_inconsistency_count}"
        ),
        "Affected Column Breakdown:\n" + ("\n".join(col_lines) if col_lines else "- None"),
    ]
    return "\n\n".join(sections)


def generate_reconciliation_ai_summary(
    recon: "ReconciliationResult",
    api_key: str | None = None,
    model: str | None = None,
    run_metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate an optional Google Gemini advisory summary for reconciliation results."""
    explanations = generate_reconciliation_explanations(recon)
    fallback_text = format_explanations_as_markdown(explanations)

    prompt = (
        "You are DataGuard AI, a data reconciliation specialist. Based strictly on the "
        "aggregated source-to-target reconciliation metrics below (no raw rows or PII are included), "
        "write a concise executive summary with:\n"
        "1. Overall reconciliation & pipeline health status\n"
        "2. Top 3 prioritized remediation steps for missing/extra/mismatched data\n"
        "3. One preventive ETL or schema check recommendation.\n"
        "Keep the response under 230 words and treat all counts as exact.\n\n"
        f"{build_sanitized_reconciliation_prompt(recon, run_metadata=run_metadata)}"
    )
    return _call_gemini(prompt, api_key, model, fallback_text)
