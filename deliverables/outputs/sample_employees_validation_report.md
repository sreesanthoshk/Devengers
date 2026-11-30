# DataGuard AI Validation Report — `sample_employees.csv`

*Generated: 2026-11-27 14:25 UTC*

## 1. Executive Summary & Data Quality Score

- **Overall Score:** **84.9 / 100** (Grade **B**)
- **Completeness:** 96.2 / 100 (weight 40%)
- **Uniqueness:** 80.0 / 100 (weight 25%)
- **Validity:** 75.5 / 100 (weight 35%)
- **Dataset Size:** 10 rows × 8 columns (80 cells)
- **Clean Rows:** 2 / 10
- **Total Issues Found:** 17

## 2. Missing Value Summary

| Column | Missing Count | Missing % |
| --- | ---: | ---: |
| employee_id | 0 | 0.0% |
| full_name | 1 | 10.0% |
| email | 1 | 10.0% |
| phone | 0 | 0.0% |
| department | 1 | 10.0% |
| join_date | 0 | 0.0% |
| age | 0 | 0.0% |
| salary | 0 | 0.0% |

## 3. Duplicate Check

- **Exact row duplicates:** 1 (rows: [6])
- **Key duplicates (employee_id):** 2 (rows: [6, 9])

## 4. Format & Numeric Range Validation

| Column | Rule | Checked | Invalid | Invalid % | Sample Invalid Values |
| --- | --- | ---: | ---: | ---: | --- |
| email | Valid email format (user@domain.tld) | 9 | 3 | 33.33% | liam.oconnor@invalid, maya.chen@@company.com, zara.mansoor@company |
| phone | Valid phone number (7-15 digits, valid phone characters) | 10 | 3 | 30.0% | 12345, 555-abc-7890, 99999999999999999 |
| join_date | Parseable calendar date | 10 | 2 | 20.0% | not-a-date, 2021-13-45 |
| age | Numeric value >= 18 and <= 100 | 10 | 3 | 30.0% | 15, 145, thirty |
| salary | Numeric value >= 0 | 10 | 1 | 10.0% | -4500 |

## 5. Explanations & Suggested Fixes

### [Medium] Missing values detected in 3 column(s)
- **What happened:** Found 3 missing/empty cell(s) (3.75% of all cells): full_name (1 / 10.0%), email (1 / 10.0%), department (1 / 10.0%).
- **Why it matters:** Null or blank fields can silently drop records in joins, distort group-by counts, and cause downstream scripts to fail.
- **Suggested fix:** Fill required fields from the source system, apply a documented default/imputation rule for optional fields, or exclude incomplete rows.

### [High] Duplicate records detected (2 row(s))
- **What happened:** Detected 1 exact row duplicate(s) and 2 key duplicate(s) on [employee_id] at row(s) #6, #9.
- **Why it matters:** Duplicate entities inflate KPIs (headcount, revenue, totals) and create conflicting records during updates.
- **Suggested fix:** Confirm whether repeated rows are accidental double-imports or conflicting updates, keep the authoritative record, and enforce a unique key constraint.

### [High] 3 invalid email value(s) in 'email'
- **What happened:** 3 of 9 non-missing values (33.33%) in 'email' failed rule (Valid email format (user@domain.tld)). Sample invalid values: `liam.oconnor@invalid`, `maya.chen@@company.com`, `zara.mansoor@company`.
- **Why it matters:** Invalid email addresses break automated notifications, user lookups, and CRM/identity deduplication.
- **Suggested fix:** Trim whitespace, fix missing domains or repeated '@' symbols, and verify bounced/typo domains with the source owner.

### [High] 3 invalid phone value(s) in 'phone'
- **What happened:** 3 of 10 non-missing values (30.0%) in 'phone' failed rule (Valid phone number (7-15 digits, valid phone characters)). Sample invalid values: `12345`, `555-abc-7890`, `99999999999999999`.
- **Why it matters:** Malformed phone numbers prevent SMS/voice outreach and fail downstream telco or CRM validation.
- **Suggested fix:** Strip alphabetic characters, check for truncated digits, and normalize numbers into a consistent format such as E.164 (e.g., +15550101001).

### [High] 2 invalid date value(s) in 'join_date'
- **What happened:** 2 of 10 non-missing values (20.0%) in 'join_date' failed rule (Parseable calendar date). Sample invalid values: `not-a-date`, `2021-13-45`.
- **Why it matters:** Unparseable or mixed-format dates cause sorting errors, broken time-series charts, and ETL pipeline failures.
- **Suggested fix:** Replace placeholder text with valid calendar dates and standardize all values to ISO-8601 (YYYY-MM-DD).

### [High] 3 invalid numeric range value(s) in 'age'
- **What happened:** 3 of 10 non-missing values (30.0%) in 'age' failed rule (Numeric value >= 18 and <= 100). Sample invalid values: `15`, `145`, `thirty`.
- **Why it matters:** Out-of-range or non-numeric values skew averages, totals, and ML/analytics models.
- **Suggested fix:** Inspect flagged rows for negative signs, unit mismatches, or text entries, and correct or quarantine invalid records before analysis.

### [High] 1 invalid numeric range value(s) in 'salary'
- **What happened:** 1 of 10 non-missing values (10.0%) in 'salary' failed rule (Numeric value >= 0). Sample invalid values: `-4500`.
- **Why it matters:** Out-of-range or non-numeric values skew averages, totals, and ML/analytics models.
- **Suggested fix:** Inspect flagged rows for negative signs, unit mismatches, or text entries, and correct or quarantine invalid records before analysis.
