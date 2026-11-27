# FleetSense – Phase 1: Data Foundation and Operations Analytics

Demand and revenue analytics for Oakhollow Staffing Transport (simulated client),
built on NYC TLC yellow-taxi trip records (Oct 2025 – Sep 2026).

## Folder structure

```
FleetSense/
  data/raw/                 monthly TLC Parquet files (downloaded, not in Git)
  data/reference/           taxi_zone_lookup.csv
  data/processed/clean/     valid trips, one Parquet per month (created by the pipeline)
  data/processed/quarantine/ rejected trips with reason_code
  data/processed/metrics/   metric tables as CSV
  docs/design_document.md   data source, validation rules, metric definitions, results
  docs/decisions/decision_log.md  decisions, open questions, anomalies
  scripts/download_data.py  downloads the 12 months + zone lookup
  scripts/run_pipeline.py   validates data and writes all metric tables
  src/fleetsense/config.py          settings (paths, Business-hour rule, thresholds)
  src/fleetsense/classification.py  Business / Personal rule
  src/fleetsense/validation.py      checks + quarantine
  src/fleetsense/metrics.py         ALL metric definitions, computed in one place
  tests/                    pytest tests (hand-calculated expected values)
```

## Setup (Windows, Command Prompt)

```bat
cd path\to\FleetSense
py -3.11 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

(Mac/Linux: `python3 -m venv .venv` then `source .venv/bin/activate`.)

## Run

```bat
python scripts\download_data.py --start 2025-10 --end 2026-09
python scripts\run_pipeline.py
python -m pytest
```

* Download is about 800 MB; files already in `data\raw` are skipped.
* The pipeline takes 1–3 minutes and ends with the Business vs Personal table.
* Running it again only processes new months. Use `--force` to rebuild everything.

## Using the metrics in other code (dashboard, notebooks)

```python
from datetime import date
from fleetsense.metrics import connect, compute_metrics

con = connect()
compute_metrics(con, group_by=["trip_type"])
compute_metrics(con, group_by=["pickup_hour"], start=date(2026, 9, 1), end=date(2026, 10, 1),
                zone_ids=[132, 138], trip_type="Business")
```

Add `src` to the Python path first (`set PYTHONPATH=src` in Command Prompt) when running from the project root.
