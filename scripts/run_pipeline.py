"""Validate raw files, then compute and save all metric tables.

Usage (from the project root):
    python scripts/run_pipeline.py          # process new months only
    python scripts/run_pipeline.py --force  # re-process every month
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import duckdb  # noqa: E402

from fleetsense.config import OUTPUT_DIR, QUARANTINE_DIR  # noqa: E402
from fleetsense.metrics import business_share, compute_metrics, connect, data_period  # noqa: E402
from fleetsense.validation import process_all  # noqa: E402

REPORTS = {
    "metrics_overall": [],
    "metrics_by_trip_type": ["trip_type"],
    "metrics_by_month_trip_type": ["pickup_month", "trip_type"],
    "metrics_by_weekday_hour": ["weekday", "pickup_hour"],
    "metrics_by_hour_trip_type": ["pickup_hour", "trip_type"],
    "metrics_by_zone": ["pickup_zone_id", "pickup_borough", "pickup_zone"],
    "metrics_by_zone_trip_type": ["pickup_zone_id", "pickup_borough", "pickup_zone", "trip_type"],
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="re-process months already done")
    args = parser.parse_args()

    print("Step 1/3  validating raw files")
    for result in process_all(force=args.force):
        print("   ", result)

    print("Step 2/3  quarantine summary")
    quarantine = duckdb.sql(
        f"SELECT reason_code, count(*) AS rows FROM read_parquet('{QUARANTINE_DIR}/*.parquet', "
        f"union_by_name=true) GROUP BY 1 ORDER BY 2 DESC"
    ).df()
    print(quarantine.to_string(index=False))

    print("Step 3/3  computing metrics")
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    quarantine.to_csv(OUTPUT_DIR / "quarantine_summary.csv", index=False)
    con = connect()
    start, end = data_period(con)
    print(f"    reporting period: {start} to {end} (end exclusive)")
    for name, group_by in REPORTS.items():
        compute_metrics(con, group_by=group_by).to_csv(OUTPUT_DIR / f"{name}.csv", index=False)
        print(f"    wrote {name}.csv")

    by_type = compute_metrics(con, group_by=["trip_type"])
    print("\nBusiness vs Personal")
    print(by_type.to_string(index=False))
    share = business_share(by_type)
    print(f"\nBusiness share of trips:   {share['business_trip_share']:.1%}")
    print(f"Business share of revenue: {share['business_revenue_share']:.1%}")


if __name__ == "__main__":
    main()
