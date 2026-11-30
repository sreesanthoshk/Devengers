"""Downloadable report generators (CSV, JSON, Markdown, HTML) for DataGuard AI."""

from __future__ import annotations

from datetime import datetime, timezone
import html
import json
from typing import Any

import pandas as pd

from ai_explanation import ExplanationItem
from reconciliation import ReconciliationResult
from validation import ValidationResult


def build_issues_dataframe(result: ValidationResult) -> pd.DataFrame:
    """Convert all detected ValidationResult issues into a tabular DataFrame."""
    columns = ["Row #", "Column", "Category", "Severity", "Observed Value", "Details"]
    if not result.issues:
        return pd.DataFrame(columns=columns)
    rows = [
        {
            "Row #": issue.row_number,
            "Column": issue.column,
            "Category": issue.category,
            "Severity": issue.severity,
            "Observed Value": issue.value,
            "Details": issue.message,
        }
        for issue in result.issues
    ]
    return pd.DataFrame(rows, columns=columns)


def build_issues_csv(result: ValidationResult) -> str:
    """Export row-level validation issues as UTF-8 CSV text."""
    return build_issues_dataframe(result).to_csv(index=False)


def build_json_report(
    result: ValidationResult,
    explanations: list[ExplanationItem],
    dataset_name: str = "dataset.csv",
    ai_summary: dict[str, Any] | None = None,
) -> str:
    """Export the complete validation report as formatted JSON."""
    payload = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "dataset_name": dataset_name,
        "validation_result": result.to_dict(),
        "explanations": [item.to_dict() for item in explanations],
        "ai_summary": ai_summary,
    }
    return json.dumps(payload, indent=2)


def build_markdown_report(
    result: ValidationResult,
    explanations: list[ExplanationItem],
    dataset_name: str = "dataset.csv",
    ai_summary: dict[str, Any] | None = None,
) -> str:
    """Build a human-readable Markdown validation report."""
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        f"# DataGuard AI Validation Report — `{dataset_name}`",
        "",
        f"*Generated: {timestamp}*",
        "",
        "## 1. Executive Summary & Data Quality Score",
        "",
        f"- **Overall Score:** **{result.score.overall_score} / 100** (Grade **{result.score.grade}**)",
        f"- **Completeness:** {result.score.completeness_score} / 100 (weight {result.score.weights['completeness']:.0%})",
        f"- **Uniqueness:** {result.score.uniqueness_score} / 100 (weight {result.score.weights['uniqueness']:.0%})",
        f"- **Validity:** {result.score.validity_score} / 100 (weight {result.score.weights['validity']:.0%})",
        f"- **Dataset Size:** {result.row_count} rows × {result.column_count} columns ({result.total_cells} cells)",
        f"- **Clean Rows:** {result.clean_row_count} / {result.row_count}",
        f"- **Total Issues Found:** {len(result.issues)}",
        "",
        "## 2. Missing Value Summary",
        "",
        "| Column | Missing Count | Missing % |",
        "| --- | ---: | ---: |",
    ]

    for row in result.missing_summary:
        lines.append(
            f"| {row['column']} | {row['missing_count']} | {row['missing_pct']}% |"
        )

    lines.extend(["", "## 3. Duplicate Check", ""])
    lines.append(
        f"- **Exact row duplicates:** {len(result.exact_duplicate_rows)} "
        f"(rows: {result.exact_duplicate_rows or 'None'})"
    )
    if result.duplicate_keys_used:
        lines.append(
            f"- **Key duplicates ({', '.join(result.duplicate_keys_used)}):** "
            f"{len(result.key_duplicate_rows)} (rows: {result.key_duplicate_rows or 'None'})"
        )
    else:
        lines.append("- **Key duplicates:** No duplicate key columns configured.")

    lines.extend(["", "## 4. Format & Numeric Range Validation", ""])
    if result.format_summaries:
        lines.extend(
            [
                "| Column | Rule | Checked | Invalid | Invalid % | Sample Invalid Values |",
                "| --- | --- | ---: | ---: | ---: | --- |",
            ]
        )
        for s in result.format_summaries:
            samples = ", ".join(s.sample_invalid_values) if s.sample_invalid_values else "—"
            lines.append(
                f"| {s.column} | {s.rule_description} | {s.checked_count} | "
                f"{s.invalid_count} | {s.invalid_rate_pct}% | {samples} |"
            )
    else:
        lines.append("_No format or numeric range rules were configured._")

    lines.extend(["", "## 5. Explanations & Suggested Fixes", ""])
    for item in explanations:
        lines.extend(
            [
                f"### [{item.severity}] {item.title}",
                f"- **What happened:** {item.what_happened}",
                f"- **Why it matters:** {item.why_it_matters}",
                f"- **Suggested fix:** {item.suggested_fix}",
                "",
            ]
        )

    if ai_summary and ai_summary.get("used_ai"):
        lines.extend(
            [
                "## 6. Advisory AI Summary",
                "",
                f"> {ai_summary.get('message', '')}",
                "",
                ai_summary.get("narrative", ""),
                "",
            ]
        )

    return "\n".join(lines).strip() + "\n"


def build_html_report(
    result: ValidationResult,
    explanations: list[ExplanationItem],
    dataset_name: str = "dataset.csv",
    ai_summary: dict[str, Any] | None = None,
) -> str:
    """Build a self-contained, XSS-safe HTML validation report for browser review or PDF print."""
    esc = html.escape
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    missing_rows_html = "\n".join(
        f"<tr><td>{esc(str(r['column']))}</td><td>{r['missing_count']}</td><td>{r['missing_pct']}%</td></tr>"
        for r in result.missing_summary
    )

    if result.format_summaries:
        format_rows_html = "\n".join(
            "<tr>"
            f"<td>{esc(s.column)}</td>"
            f"<td>{esc(s.rule_description)}</td>"
            f"<td>{s.checked_count}</td>"
            f"<td>{s.invalid_count}</td>"
            f"<td>{s.invalid_rate_pct}%</td>"
            f"<td>{esc(', '.join(s.sample_invalid_values) or '—')}</td>"
            "</tr>"
            for s in result.format_summaries
        )
        format_section = (
            "<table><thead><tr><th>Column</th><th>Rule</th><th>Checked</th>"
            "<th>Invalid</th><th>Invalid %</th><th>Samples</th></tr></thead>"
            f"<tbody>{format_rows_html}</tbody></table>"
        )
    else:
        format_section = "<p>No format or numeric range rules were configured.</p>"

    explanations_html = "\n".join(
        "<div class='card'>"
        f"<div class='badge {esc(item.severity.lower())}'>{esc(item.severity)}</div>"
        f"<h3>{esc(item.title)}</h3>"
        f"<p><strong>What happened:</strong> {esc(item.what_happened)}</p>"
        f"<p><strong>Why it matters:</strong> {esc(item.why_it_matters)}</p>"
        f"<p><strong>Suggested fix:</strong> {esc(item.suggested_fix)}</p>"
        "</div>"
        for item in explanations
    )

    issue_rows_html = "\n".join(
        "<tr>"
        f"<td>{i.row_number}</td>"
        f"<td>{esc(i.column)}</td>"
        f"<td>{esc(i.category)}</td>"
        f"<td>{esc(i.severity)}</td>"
        f"<td><code>{esc(i.value)}</code></td>"
        f"<td>{esc(i.message)}</td>"
        "</tr>"
        for i in result.issues[:250]
    )
    issues_section = (
        "<table><thead><tr><th>Row #</th><th>Column</th><th>Category</th>"
        "<th>Severity</th><th>Value</th><th>Details</th></tr></thead>"
        f"<tbody>{issue_rows_html}</tbody></table>"
        if result.issues
        else "<p>No row-level issues detected.</p>"
    )

    ai_block = ""
    if ai_summary and ai_summary.get("used_ai"):
        ai_block = (
            "<section><h2>Advisory AI Summary</h2>"
            f"<p class='muted'>{esc(str(ai_summary.get('message', '')))}</p>"
            f"<pre class='ai-box'>{esc(str(ai_summary.get('narrative', '')))}</pre></section>"
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>DataGuard AI Report - {esc(dataset_name)}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 32px auto; max-width: 1000px; color: #1e293b; line-height: 1.5; padding: 0 16px; }}
  h1, h2 {{ color: #0f2942; }}
  .muted {{ color: #64748b; font-size: 0.92rem; }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; margin: 20px 0; }}
  .kpi {{ background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 8px; padding: 14px; }}
  .kpi .label {{ font-size: 0.8rem; text-transform: uppercase; color: #475569; }}
  .kpi .val {{ font-size: 1.6rem; font-weight: 700; color: #0f2942; margin-top: 4px; }}
  table {{ width: 100%; border-collapse: collapse; margin: 12px 0 24px; font-size: 0.92rem; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 8px 10px; text-align: left; }}
  th {{ background: #0f2942; color: #ffffff; }}
  tr:nth-child(even) {{ background: #f8fafc; }}
  .card {{ border: 1px solid #cbd5e1; border-radius: 8px; padding: 14px 16px; margin-bottom: 12px; background: #ffffff; }}
  .badge {{ display: inline-block; padding: 2px 8px; border-radius: 4px; font-size: 0.75rem; font-weight: 700; color: #fff; margin-bottom: 6px; }}
  .badge.high {{ background: #dc2626; }}
  .badge.medium {{ background: #d97706; }}
  .badge.low {{ background: #2563eb; }}
  .badge.info {{ background: #16a34a; }}
  .ai-box {{ white-space: pre-wrap; background: #f1f5f9; padding: 14px; border-radius: 8px; font-family: inherit; }}
</style>
</head>
<body>
  <h1>DataGuard AI — Validation Report</h1>
  <p class="muted">Dataset: <strong>{esc(dataset_name)}</strong> &bull; Generated: {esc(timestamp)}</p>

  <div class="kpi-grid">
    <div class="kpi"><div class="label">Quality Score</div><div class="val">{result.score.overall_score}/100 ({esc(result.score.grade)})</div></div>
    <div class="kpi"><div class="label">Completeness</div><div class="val">{result.score.completeness_score}%</div></div>
    <div class="kpi"><div class="label">Uniqueness</div><div class="val">{result.score.uniqueness_score}%</div></div>
    <div class="kpi"><div class="label">Validity</div><div class="val">{result.score.validity_score}%</div></div>
    <div class="kpi"><div class="label">Clean Rows</div><div class="val">{result.clean_row_count}/{result.row_count}</div></div>
    <div class="kpi"><div class="label">Issues Found</div><div class="val">{len(result.issues)}</div></div>
  </div>

  <section>
    <h2>Missing Values by Column</h2>
    <table>
      <thead><tr><th>Column</th><th>Missing Count</th><th>Missing %</th></tr></thead>
      <tbody>{missing_rows_html}</tbody>
    </table>
  </section>

  <section>
    <h2>Duplicate Check</h2>
    <p>Exact row duplicates: <strong>{len(result.exact_duplicate_rows)}</strong> |
    Key duplicates ({esc(', '.join(result.duplicate_keys_used) or 'None')}): <strong>{len(result.key_duplicate_rows)}</strong></p>
  </section>

  <section>
    <h2>Format &amp; Numeric Range Checks</h2>
    {format_section}
  </section>

  <section>
    <h2>Explanations &amp; Suggested Fixes</h2>
    {explanations_html}
  </section>

  {ai_block}

  <section>
    <h2>Issue Details (up to 250 shown)</h2>
    {issues_section}
  </section>
</body>
</html>
"""


def build_reconciliation_mismatches_dataframe(
    recon: ReconciliationResult,
) -> pd.DataFrame:
    """Convert field-level reconciliation mismatches into a DataFrame."""
    columns = [
        "Key",
        "Source Row",
        "Target Row",
        "Source Column",
        "Target Column",
        "Mismatch Type",
        "Source Value",
        "Target Value",
        "Details",
    ]
    if not recon.field_mismatches:
        return pd.DataFrame(columns=columns)
    rows = [
        {
            "Key": m.key_value,
            "Source Row": m.source_row,
            "Target Row": m.target_row,
            "Source Column": m.source_column,
            "Target Column": m.target_column,
            "Mismatch Type": m.mismatch_type,
            "Source Value": m.source_value,
            "Target Value": m.target_value,
            "Details": m.details,
        }
        for m in recon.field_mismatches
    ]
    return pd.DataFrame(rows, columns=columns)


def build_reconciliation_csv(recon: ReconciliationResult) -> str:
    """Export unified reconciliation discrepancies (mismatches, missing, extra) as CSV."""
    columns = [
        "Record Status",
        "Key",
        "Source Row",
        "Target Row",
        "Source Column",
        "Target Column",
        "Mismatch Type",
        "Source Value",
        "Target Value",
        "Details",
    ]
    rows: list[dict[str, Any]] = []
    for rec in recon.missing_in_target:
        rows.append(
            {
                "Record Status": "Missing in Target",
                "Key": rec["key"],
                "Source Row": rec["source_row"],
                "Target Row": "",
                "Source Column": "ALL",
                "Target Column": "ALL",
                "Mismatch Type": "Missing Record",
                "Source Value": "Present",
                "Target Value": "<missing>",
                "Details": "Source primary key was not found in target dataset.",
            }
        )
    for rec in recon.extra_in_target:
        rows.append(
            {
                "Record Status": "Extra in Target",
                "Key": rec["key"],
                "Source Row": "",
                "Target Row": rec["target_row"],
                "Source Column": "ALL",
                "Target Column": "ALL",
                "Mismatch Type": "Extra Record",
                "Source Value": "<missing>",
                "Target Value": "Present",
                "Details": "Target primary key does not exist in source dataset.",
            }
        )
    for m in recon.field_mismatches:
        rows.append(
            {
                "Record Status": "Matched Key Discrepancy",
                "Key": m.key_value,
                "Source Row": m.source_row,
                "Target Row": m.target_row,
                "Source Column": m.source_column,
                "Target Column": m.target_column,
                "Mismatch Type": m.mismatch_type,
                "Source Value": m.source_value,
                "Target Value": m.target_value,
                "Details": m.details,
            }
        )
    return pd.DataFrame(rows, columns=columns).to_csv(index=False)


def build_reconciliation_json(
    recon: ReconciliationResult,
    run_metadata: dict[str, Any] | None = None,
) -> str:
    """Export full source-to-target reconciliation report as formatted JSON."""
    payload = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "run_metadata": run_metadata or {},
        "reconciliation_result": recon.to_dict(),
    }
    return json.dumps(payload, indent=2)


def build_reconciliation_html(
    recon: ReconciliationResult,
    run_metadata: dict[str, Any] | None = None,
) -> str:
    """Build a self-contained, XSS-safe HTML source-to-target reconciliation report."""
    esc = html.escape
    meta = run_metadata or {}
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    src_label = esc(str(meta.get("source_name", "source")))
    tgt_label = esc(str(meta.get("target_name", "target")))
    run_id = esc(str(meta.get("run_id", "local-run")))

    col_rows_html = "\n".join(
        "<tr>"
        f"<td>{esc(c.source_column)}</td>"
        f"<td>{esc(c.target_column)}</td>"
        f"<td>{esc(c.source_inferred_type)}</td>"
        f"<td>{esc(c.target_inferred_type)}</td>"
        f"<td>{'Yes' if c.type_compatible else 'No'}</td>"
        f"<td>{c.source_nulls} / {c.target_nulls}</td>"
        f"<td>{c.value_mismatches}</td>"
        f"<td>{c.null_mismatches}</td>"
        f"<td>{c.type_mismatches}</td>"
        f"<td>{c.format_inconsistencies}</td>"
        "</tr>"
        for c in recon.column_summaries
    )

    mismatch_rows_html = "\n".join(
        "<tr>"
        f"<td><code>{esc(m.key_value)}</code></td>"
        f"<td>{m.source_row} / {m.target_row}</td>"
        f"<td>{esc(m.source_column)} &rarr; {esc(m.target_column)}</td>"
        f"<td>{esc(m.mismatch_type)}</td>"
        f"<td><code>{esc(m.source_value)}</code></td>"
        f"<td><code>{esc(m.target_value)}</code></td>"
        f"<td>{esc(m.details)}</td>"
        "</tr>"
        for m in recon.field_mismatches[:300]
    )
    mismatch_section = (
        "<table><thead><tr><th>Key</th><th>Rows (S/T)</th><th>Column</th>"
        "<th>Mismatch Type</th><th>Source Value</th><th>Target Value</th><th>Details</th></tr></thead>"
        f"<tbody>{mismatch_rows_html}</tbody></table>"
        if recon.field_mismatches
        else "<p>Zero field-level mismatches detected across matched records.</p>"
    )

    missing_keys_html = ", ".join(
        f"<code>{esc(str(r['key']))}</code>" for r in recon.missing_in_target[:50]
    ) or "None"
    extra_keys_html = ", ".join(
        f"<code>{esc(str(r['key']))}</code>" for r in recon.extra_in_target[:50]
    ) or "None"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>DataGuard AI Reconciliation Report - {run_id}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 32px auto; max-width: 1080px; color: #1e293b; line-height: 1.5; padding: 0 16px; }}
  h1, h2 {{ color: #0f2942; }}
  .muted {{ color: #64748b; font-size: 0.92rem; }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(165px, 1fr)); gap: 12px; margin: 20px 0; }}
  .kpi {{ background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 8px; padding: 14px; }}
  .kpi .label {{ font-size: 0.78rem; text-transform: uppercase; color: #475569; }}
  .kpi .val {{ font-size: 1.45rem; font-weight: 700; color: #0f2942; margin-top: 4px; }}
  table {{ width: 100%; border-collapse: collapse; margin: 12px 0 24px; font-size: 0.9rem; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 7px 9px; text-align: left; }}
  th {{ background: #0f2942; color: #ffffff; }}
  tr:nth-child(even) {{ background: #f8fafc; }}
  code {{ background: #f1f5f9; padding: 1px 4px; border-radius: 4px; }}
</style>
</head>
<body>
  <h1>DataGuard AI — Source-to-Target Reconciliation Report</h1>
  <p class="muted">Run ID: <strong>{run_id}</strong> &bull; Source: <strong>{src_label}</strong> &bull; Target: <strong>{tgt_label}</strong> &bull; Generated: {esc(timestamp)}</p>

  <div class="kpi-grid">
    <div class="kpi"><div class="label">Source Records</div><div class="val">{recon.source_row_count}</div></div>
    <div class="kpi"><div class="label">Target Records</div><div class="val">{recon.target_row_count}</div></div>
    <div class="kpi"><div class="label">Exact Matches</div><div class="val">{recon.exact_match_count} ({recon.match_rate_pct}%)</div></div>
    <div class="kpi"><div class="label">Missing in Target</div><div class="val">{recon.missing_in_target_count}</div></div>
    <div class="kpi"><div class="label">Extra in Target</div><div class="val">{recon.extra_in_target_count}</div></div>
    <div class="kpi"><div class="label">Field Mismatches</div><div class="val">{recon.total_field_mismatches}</div></div>
    <div class="kpi"><div class="label">Duplicates (S / T)</div><div class="val">{recon.source_duplicate_count} / {recon.target_duplicate_count}</div></div>
    <div class="kpi"><div class="label">Type / Format Issues</div><div class="val">{recon.value_type_mismatch_count} / {recon.format_inconsistency_count}</div></div>
  </div>

  <section>
    <h2>Unmatched &amp; Duplicate Summary</h2>
    <p><strong>Primary Keys:</strong> {esc(', '.join(recon.primary_keys_used))}</p>
    <p><strong>Missing Source Records in Target ({recon.missing_in_target_count}):</strong> {missing_keys_html}</p>
    <p><strong>Extra Target Records ({recon.extra_in_target_count}):</strong> {extra_keys_html}</p>
    <p><strong>Duplicate Rows:</strong> Source {recon.source_duplicate_rows or 'None'} | Target {recon.target_duplicate_rows or 'None'}</p>
  </section>

  <section>
    <h2>Column Mapping, Nulls &amp; Data Type Comparison</h2>
    <table>
      <thead>
        <tr>
          <th>Source Col</th><th>Target Col</th><th>Source Type</th><th>Target Type</th>
          <th>Compatible</th><th>Nulls (S/T)</th><th>Value</th><th>Null</th><th>Type</th><th>Format</th>
        </tr>
      </thead>
      <tbody>{col_rows_html}</tbody>
    </table>
  </section>

  <section>
    <h2>Field-Level Mismatches (up to 300 shown)</h2>
    {mismatch_section}
  </section>
</body>
</html>
"""
