# Decision Log

| # | Date | Decision | Why | Status |
|---|---|---|---|---|
| D1 | 27 Nov 2026 | Use TLC yellow-taxi data, Oct 2025 – Sep 2026 | Brief names TLC trip records; FR1 needs 12 consecutive months; these are the latest 12 published | Done |
| D2 | 27 Nov 2026 | Revenue = `SUM(total_amount)`; also report `fare_revenue = SUM(fare_amount)` | `total_amount` is what the passenger paid; `fare_amount` keeps the meter fare visible for CR-1 | Confirm with team |
| D3 | 27 Nov 2026 | Average fare = revenue / trips (empty when 0 trips) | Matches the task definition; avoids divide-by-zero | Done |
| D4 | 27 Nov 2026 | Quarantine trips > 180 min or with drop-off ≤ pickup | 99.9 % of Sep 2026 trips last under 105 min; longer ones are meter errors | Done |
| D5 | 27 Nov 2026 | Quarantine negative `fare_amount` / `total_amount` | They are refunds or voids, not trips | Done |
| D6 | 27 Nov 2026 | Utilisation proxy = occupied hours / clock hours (avg taxis busy at once) | No vehicle IDs or availability hours in the data; no fleet size is invented | **Needs mentor approval** |
| D7 | 27 Nov 2026 | Business window = [07:00, 10:00) and [16:00, 19:00), Mon–Fri, by pickup time | Client rule; boundary choice written down so it is testable | **Confirm boundaries with client** |
| D8 | 27 Nov 2026 | Public holidays count as weekdays | Client rule mentions weekdays only | **Confirm with client** |
| D9 | 27 Nov 2026 | Keep rows with `payment_type = 0` and empty `passenger_count` / `RatecodeID` | ~30 % of Sep 2026 rows; amounts and timestamps are valid, so dropping them would understate demand | Done |

## Anomalies found

| # | What | How it was handled |
|---|---|---|
| A1 | Oct 2025 (213k rows) and Nov 2025 (269k rows) have negative `fare_amount` but non-negative `total_amount`; from Dec 2025 this drops to ~20 rows a month | Quarantined as `NEGATIVE_AMOUNT`. Oct/Nov valid trips are therefore ~5–6 % lower than other months. Team to decide if this should be flagged on the dashboard |
| A2 | 214 pickups dated outside their file's month (some from 2008/2009) | Quarantined as `PICKUP_OUTSIDE_FILE_MONTH` |
| A3 | 607,993 trips with drop-off at or before pickup | Quarantined as `NON_POSITIVE_DURATION` |
| A4 | `total_amount` does not always equal the sum of listed charge columns (e.g. ±2.50, −3.25) | Not changed; revenue uses `total_amount` as published. Relevant for CR-1 (tolls/surcharges) |
| A5 | Newark Airport (zone 1): 5,791 of 6,203 valid pickups last under 1 minute | Kept (they pass the rules); flagged for the seasonality/zone owner |
