# Learning guide – Week 3 metrics task

Read this top to bottom once, running each command yourself. It follows your 9-step format.

---

## STEP 1 – What we are doing
Your task: *"Metric definitions for trips, revenue, average fare, duration and utilisation proxy
written in the design doc and computed in one module."*
Plus the client's request: tag every trip **Business** or **Personal** and report demand and revenue for each tag.

## STEP 2 – Why it matters
If the dashboard, the report and the CR-1 analysis each write their own `SUM(...)`, they will
disagree (one includes refunds, another doesn't). Requirement 4 of the brief says metrics are
*"defined once and computed in one place"*. That place is `src/fleetsense/metrics.py`.

## STEP 3 – Tools to open
* VS Code → File → Open Folder → `FleetSense`
* Terminal: **Command Prompt** (VS Code: Terminal → New Terminal → the `v` arrow → Command Prompt)

## STEP 4 – Commands (run one at a time)

```bat
py -3.11 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python scripts\download_data.py --start 2025-10 --end 2026-09
python scripts\run_pipeline.py
python -m pytest
```

If `py -3.11` says not found, use `py -m venv .venv` (any Python 3.10+ works).

## STEP 5 – The code, file by file

| File | Purpose |
|---|---|
| `src/fleetsense/config.py` | One place for paths and rules (Business hours, 180-min limit, zone range). Change a rule here, everything follows. |
| `src/fleetsense/classification.py` | The Business / Personal rule, as a Python function and as SQL. |
| `src/fleetsense/validation.py` | Checks every raw row and sends bad rows to quarantine with a reason code. |
| `src/fleetsense/metrics.py` | Defines and computes all metrics. |
| `scripts/download_data.py` | Downloads the data. |
| `scripts/run_pipeline.py` | Runs validation, then writes the metric CSVs. |
| `tests/*.py` | Proves the numbers are right using tiny hand-made examples. |

## STEP 6 – The important functions explained

### `classify_trip(pickup)` – classification.py
```python
is_weekday = pickup.isoweekday() in BUSINESS_WEEKDAYS          # Mon=1 ... Fri=5
in_window = any(start <= pickup.hour < end for start, end in BUSINESS_HOUR_WINDOWS)
return BUSINESS if is_weekday and in_window else PERSONAL
```
* `isoweekday()` gives 1 for Monday … 7 for Sunday.
* `start <= hour < end` with windows (7,10) and (16,19) means hours 7, 8, 9, 16, 17, 18.
  So 09:59 is Business and 10:00 is Personal.

### `trip_type_sql(column)` – classification.py
Builds the same rule as SQL text (`CASE WHEN isodow(...) IN (1,2,3,4,5) AND ... THEN 'Business' ...`)
so DuckDB can tag 45 million trips in seconds. The test
`test_sql_and_python_rules_agree_for_every_hour_of_a_week` checks both versions give identical answers.

### `process_month(con, path)` – validation.py
1. `check_schema` – stops if a required column is missing.
2. `validated_sql` – reads the file and adds `reason_code` using `REASON_CODES`
   (first failing rule wins; NULL means the row is valid).
   `row_number() OVER (PARTITION BY all columns)` numbers identical rows 1, 2, 3 … so copies > 1 are `DUPLICATE_ROW`.
3. Writes valid rows to `clean/<month>.parquet` and bad rows to `quarantine/<month>.parquet`.
4. Skips a month already processed → re-running never duplicates data.

### `compute_metrics(con, group_by, start, end, zone_ids, trip_type)` – metrics.py
The only function anyone should call for numbers.
* `enriched` adds `trip_type`, `pickup_month`, `pickup_date`, `weekday`, `pickup_hour`, `duration_min` and zone names to each trip.
* `calendar` makes one row per clock hour in the period, tagged Business/Personal with the same rule.
* `n` (numerator) = trips, revenue, fare revenue, total minutes per group.
* `d` (denominator) = clock hours per group.
* The final SELECT turns these into:

| Column | Formula |
|---|---|
| `trips` | `COUNT(*)` |
| `revenue` | `SUM(total_amount)` |
| `fare_revenue` | `SUM(fare_amount)` |
| `average_fare` | `revenue / NULLIF(trips, 0)` |
| `avg_duration_min` | `SUM(duration_min) / NULLIF(trips, 0)` |
| `occupied_hours` | `SUM(duration_min) / 60` |
| `clock_hours` | hours in the calendar for that group |
| `utilisation_proxy` | `occupied_hours / clock_hours` |

`NULLIF(trips, 0)` turns 0 into NULL, so dividing by it gives an empty value instead of an error.
That is how zero-trip cases are handled.

### `business_share(df)` – metrics.py
Given the result grouped by `trip_type`, returns Business trips ÷ all trips and Business revenue ÷ all revenue.

## STEP 7 – Expected output
`python scripts\run_pipeline.py` should end with:

```
Business vs Personal
trip_type    trips      revenue  ...  average_fare  avg_duration_min  ...  utilisation_proxy
 Business 10706927 3.318077e+08  ...         30.99             19.09  ...            2175.39
 Personal 34220312 1.037150e+09  ...         30.31             17.59  ...            1394.40

Business share of trips:   23.8%
Business share of revenue: 24.2%
```
`python -m pytest` should end with `26 passed`.

## STEP 8 – Practice tasks
1. By hand: a trip on **Saturday 08:30** – Business or Personal? Check with
   `python -c "import sys; sys.path.insert(0,'src'); from datetime import datetime; from fleetsense.classification import classify_trip; print(classify_trip(datetime(2026,9,12,8,30)))"`
2. Open `data\processed\metrics\metrics_by_zone.csv` in Excel and sort by `revenue`. Which zone earns most?
3. Add one test to `tests/test_metrics.py`: a single 45-minute trip costing $12 → check `average_fare == 12` and `avg_duration_min == 45`.

## STEP 9 – Check before moving on
Send your mentor: the pytest result line, your answer to task 1, and the top zone from task 2.

## Questions you will likely be asked at the presentation
* *Why is utilisation a proxy?* The data has no vehicle IDs or shift hours, so we divide occupied
  hours by clock hours = "how many taxis are busy at the same time". It's a real number, not a guess, but it isn't a 0–1 rate.
* *Why not drop rows with missing passenger_count?* About 30 % of Sep 2026 rows have it missing,
  but their times and amounts are fine. Dropping them would hide a third of demand.
* *How do you avoid double counting?* Each file keeps only its own month's pickups; exact duplicate rows are quarantined; months are processed once.
