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
  data/demo/                sampled Cloud dataset and demo-specific reports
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

## Operations dashboard

From the project root, launch the Streamlit dashboard with the project virtual
environment:

```bat
.\.venv\Scripts\python.exe -m streamlit run dashboard\app.py
```

The dashboard reads validated clean Parquet through DuckDB and reuses the
centralized metrics layer. Its data-quality tab uses the generated
`data\processed\metrics\metrics_overall.csv` and
`data\processed\metrics\quarantine_summary.csv` reports; those quality totals
represent the full pipeline reporting period and are independent of dashboard
filters.

### Generate a demo dataset

The Community Cloud demo uses a reproducible 1% sample of each monthly clean
Parquet file and a separately sampled quarantine population. The original
`data/raw`, `data/processed/clean`, `data/processed/quarantine`, and
`data/processed/metrics` data are read-only inputs to preparation and are never
replaced by the demo generator.

```bat
python scripts\prepare_demo_data.py --sample-percent 1 --seed 20261203
```

Generated clean Parquet, demo-specific metrics and quality reports, and a
sampling manifest are written beneath `data/demo/`. No raw or quarantine
Parquet files are included in that deployment directory. Use a larger
`--sample-percent` if the preparation script reports that required monthly,
classification, hourly, or pickup-zone coverage was lost.

### Select full-data or demo mode

Full data is the local default. Start the dashboard normally to use
`data/processed/clean/` and the full reports:

```bat
.\.venv\Scripts\python.exe -m streamlit run dashboard\app.py
```

To run the sampled demo locally, set the mode before starting Streamlit:

```bat
set FLEETSENSE_DATA_MODE=demo
.\.venv\Scripts\python.exe -m streamlit run dashboard\app.py
```

The app also accepts the Streamlit secret `data_mode = "demo"`. The
Community Cloud setup is described below. Ensure the generated `data/demo/`
files are present in the deployed repository. The demo mode reads only its
demo clean data and reports; it does not scan `data/raw/`. With raw inputs
excluded, raw reconciliation is explicitly unverified.

### Deploy on Streamlit Community Cloud

1. Push the application source, root `requirements.txt`, and curated
   `data/demo/` files to the GitHub repository. Do not include `data/raw/` or
   `data/processed/`; the deployed demo does not need the full local datasets.
2. Create a Community Cloud app from that repository and set the main file to
   `dashboard/app.py`.
3. Select Python 3.11 in the deployment settings to match the documented local
   setup and the supported Python floor of the pinned dependencies.
4. In the app's Secrets settings, set:

   ```toml
   data_mode = "demo"
   ```

   Keep `.streamlit/secrets.toml` local and untracked. The `data_mode` setting
   selects the curated demo data; do not put credentials in the repository.

### Demo limitations

The demo is a sampled visualization dataset, not a population estimate.
Displayed trip counts and revenue are sums over sampled rows; averages,
shares, and pickup-zone rankings can differ from full-data results, especially
for low-volume zones. Data-quality and quarantine figures are sample-derived.
Do not use the demo's sampled totals or generated utilization-proxy report
values as full-dataset business measures. Local full-data mode and the existing
pipeline remain unchanged.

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
