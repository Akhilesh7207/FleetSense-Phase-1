# FleetSense Phase 1 – Design Document

Client: Oakhollow Staffing Transport (simulated) · Release v1.0.0 · Phase 1: 7 Nov – 7 Dec 2026

> This file covers the sections owned by the metrics task (sections 3–5).
> Teammates add their sections (warehouse model, seasonality, CR-1, dashboard) to the same file.

## 1. Data source

| Item | Value |
|---|---|
| Publisher | NYC Taxi & Limousine Commission (TLC), named in the brief |
| Dataset | Yellow taxi trip records, monthly Parquet (`yellow_tripdata_YYYY-MM.parquet`) |
| Period used | Oct 2025 – Sep 2026 (12 consecutive months, the latest published) |
| Zone lookup | `taxi_zone_lookup.csv` (LocationID → Borough, Zone) |
| Download URL | `https://d37ci6vzurychx.cloudfront.net/trip-data/` |
| Timestamps | Local New York time, as recorded by the taxi meter |

What the data does **not** contain: vehicle / medallion / driver IDs, shift times or vehicle
availability hours. This limits how utilisation can be measured (see 4.5).

## 2. Columns used by the metrics

| Column | Meaning | Used for |
|---|---|---|
| `tpep_pickup_datetime` | Meter start | period, hour, weekday, Business/Personal tag |
| `tpep_dropoff_datetime` | Meter stop | duration |
| `PULocationID` | Pickup TLC zone (1–265) | zone breakdowns |
| `fare_amount` | Time-and-distance meter fare | fare revenue |
| `total_amount` | Total charged to the passenger (fare + extras + taxes + tolls + surcharges + card tips; cash tips are not recorded) | revenue |

## 3. Valid trip (applies to every metric)

A trip is counted only if it passed validation (`src/fleetsense/validation.py`).
Rows failing a check are written to `data/processed/quarantine/` with the first matching reason code:

| Reason code | Rule |
|---|---|
| `MISSING_TIMESTAMP` | pickup or drop-off is empty |
| `PICKUP_OUTSIDE_FILE_MONTH` | pickup month differs from the file's month (e.g. 2009 dates) |
| `NON_POSITIVE_DURATION` | drop-off ≤ pickup |
| `DURATION_TOO_LONG` | trip longer than 180 minutes |
| `NEGATIVE_AMOUNT` | `fare_amount` < 0 or `total_amount` < 0 (refunds/voids) |
| `MISSING_AMOUNT` | `fare_amount` or `total_amount` empty |
| `INVALID_PICKUP_ZONE` | `PULocationID` empty or outside 1–265 |
| `DUPLICATE_ROW` | an identical earlier row exists in the same file (first copy is kept) |

Because each file only keeps pickups from its own month, and each month is written once,
a trip can never be counted twice across files.

## 4. Metric definitions

All metrics are computed in **one function**, `compute_metrics()` in `src/fleetsense/metrics.py`.
Every report and the dashboard must call it instead of writing their own sums.
It accepts the same filters everywhere: date window, pickup zones, trip type, and group-by columns
(`trip_type`, `pickup_month`, `pickup_date`, `weekday`, `pickup_hour`, `pickup_zone_id`, `pickup_borough`, `pickup_zone`).

Units: money in **USD**, duration in **minutes**, occupied time in **hours**. Money is rounded to 2 decimals at the end only.

### 4.1 Trips
`trips = COUNT(valid trips)` in the selected period, zones and trip type.
Zero-trip groups (e.g. an hour with no pickups) are shown as 0, not left out.

### 4.2 Revenue
`revenue = SUM(total_amount)` over valid trips (USD) — everything the passenger was charged.
A secondary column `fare_revenue = SUM(fare_amount)` is also reported (meter fare only, no tolls,
surcharges, taxes or tips). Missing amounts count as 0 in the sum; empty groups show 0.

### 4.3 Average fare
`average_fare = revenue / trips` (USD per trip).
If `trips = 0` the result is empty (NULL/NaN), never a divide-by-zero error and never 0.

### 4.4 Trip duration
`duration_min = (tpep_dropoff_datetime − tpep_pickup_datetime) in seconds / 60` for each trip.
Reported as `avg_duration_min = SUM(duration_min) / trips`, empty if `trips = 0`.
Invalid durations (≤ 0 or > 180 min) never reach this step (section 3).

### 4.5 Utilisation proxy (needs mentor approval)
The data has no vehicle IDs or available vehicle-hours, so true utilisation
(occupied hours ÷ available vehicle-hours) **cannot** be computed and no fleet size is assumed.

Proposed proxy — **average number of taxis carrying a passenger at any moment**:

```
occupied_hours    = SUM(duration_min) / 60
clock_hours       = number of calendar hours in the selected period that match the group
utilisation_proxy = occupied_hours / clock_hours
```

* `clock_hours` comes from the calendar, not from the trips, so it is a known number, not an estimate.
  Example: one Monday has 24 clock hours, 6 of them Business (07–10 and 16–19).
* For hour, weekday, month or trip-type groups, `clock_hours` counts only the hours in that group,
  so Business and Personal are compared fairly.
* For zone groups, `clock_hours` is all hours in the period.
* A trip's whole duration is credited to its pickup hour (a 09:50 trip lasting 30 min counts in 09:00).
* If the client later provides available vehicle-hours, replace `clock_hours` with that number
  and the result becomes a real 0–1 utilisation rate. Only `metrics.py` needs to change.

## 5. Business / Personal classification (client request)

Rule from Daniel Reyes-Whitfield, Head of Fleet Operations:
a trip is **Business** if it **starts on a weekday (Mon–Fri)** and its **pickup time is 07:00–09:59:59 or 16:00–18:59:59**.
Every other trip is **Personal**.

* Based on pickup hour and weekday only (`tpep_pickup_datetime`).
* Window start included, window end excluded: 07:00:00 and 16:00:00 are Business; 10:00:00 and 19:00:00 are Personal.
* Public holidays are treated as normal weekdays (awaiting client confirmation).
* Implemented once in `src/fleetsense/classification.py`; constants live in `config.py`.
  A test checks the Python and SQL versions agree for every half-hour of a week.

## 6. Results for Oct 2025 – Sep 2026 (from `scripts/run_pipeline.py`)

| Trip type | Trips | Revenue (USD) | Average fare | Avg duration (min) | Utilisation proxy (taxis busy at once) |
|---|---|---|---|---|---|
| Business | 10,706,927 | 331,807,704.85 | 30.99 | 19.09 | 2,175.39 |
| Personal | 34,220,312 | 1,037,150,347.96 | 30.31 | 17.59 | 1,394.40 |
| **All** | **44,927,239** | **1,368,958,052.83** | **30.47** | **17.95** | **1,534.02** |

Business travel is **23.8 % of trips** and **24.2 % of revenue**, while Business hours are only
1,566 of 8,760 clock hours (17.9 %). During Business hours about 2,175 taxis are carrying a
passenger at any moment, against about 1,394 in other hours.

Full tables: `data/processed/metrics/*.csv`.

## 7. Testing

`python -m pytest` runs 26 tests that compare results with hand calculations:
classification boundaries, revenue, average fare, duration, utilisation proxy, zone revenue,
zero-trip groups, filters, missing values, duplicates and invalid timestamps.
