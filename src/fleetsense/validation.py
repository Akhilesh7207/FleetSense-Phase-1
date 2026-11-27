"""Schema, range and logic checks. Failing rows are quarantined with a reason code.

Each raw monthly file is processed on its own and written to
  data/processed/clean/<month>.parquet       (valid trips)
  data/processed/quarantine/<month>.parquet  (rejected trips + reason_code)
A month that is already processed is skipped, so re-running never duplicates data.
"""
import re
from pathlib import Path

import duckdb

from fleetsense.config import (
    CLEAN_DIR,
    MAX_TRIP_MINUTES,
    MAX_ZONE_ID,
    MIN_ZONE_ID,
    QUARANTINE_DIR,
    RAW_DIR,
)

REQUIRED_COLUMNS = [
    "VendorID", "tpep_pickup_datetime", "tpep_dropoff_datetime", "passenger_count",
    "trip_distance", "RatecodeID", "PULocationID", "DOLocationID", "payment_type",
    "fare_amount", "extra", "mta_tax", "tip_amount", "tolls_amount",
    "improvement_surcharge", "total_amount", "congestion_surcharge", "Airport_fee",
]

# Order matters: a row gets the FIRST reason that applies.
REASON_CODES = {
    "MISSING_TIMESTAMP": "tpep_pickup_datetime IS NULL OR tpep_dropoff_datetime IS NULL",
    "PICKUP_OUTSIDE_FILE_MONTH": "strftime(tpep_pickup_datetime, '%Y-%m') <> '{month}'",
    "NON_POSITIVE_DURATION": "tpep_dropoff_datetime <= tpep_pickup_datetime",
    "DURATION_TOO_LONG": (
        f"date_diff('second', tpep_pickup_datetime, tpep_dropoff_datetime) > {MAX_TRIP_MINUTES * 60}"
    ),
    "NEGATIVE_AMOUNT": "fare_amount < 0 OR total_amount < 0",
    "MISSING_AMOUNT": "fare_amount IS NULL OR total_amount IS NULL",
    "INVALID_PICKUP_ZONE": (
        f"PULocationID IS NULL OR PULocationID NOT BETWEEN {MIN_ZONE_ID} AND {MAX_ZONE_ID}"
    ),
    "DUPLICATE_ROW": "_copy_number > 1",
}

MONTH_PATTERN = re.compile(r"(\d{4}-\d{2})\.parquet$")


def month_of(path: Path) -> str:
    match = MONTH_PATTERN.search(path.name)
    if not match:
        raise ValueError(f"Cannot read the month from file name: {path.name}")
    return match.group(1)


def check_schema(con: duckdb.DuckDBPyConnection, path: Path) -> None:
    """Stop early if a file is missing a column the pipeline depends on."""
    columns = {row[0] for row in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{path}')").fetchall()}
    missing = [c for c in REQUIRED_COLUMNS if c not in columns]
    if missing:
        raise ValueError(f"{path.name} is missing columns: {missing}")


def reason_code_sql(month: str) -> str:
    branches = " ".join(
        f"WHEN {condition.format(month=month)} THEN '{code}'"
        for code, condition in REASON_CODES.items()
    )
    return f"CASE {branches} ELSE NULL END"


def validated_sql(path: Path, month: str) -> str:
    """SELECT that returns every raw row plus a reason_code column (NULL = valid)."""
    key = ", ".join(REQUIRED_COLUMNS)
    return f"""
        WITH raw AS (
            SELECT
                *,
                row_number() OVER (PARTITION BY {key}) AS _copy_number
            FROM read_parquet('{path}')
        )
        SELECT * EXCLUDE (_copy_number), {reason_code_sql(month)} AS reason_code
        FROM raw
    """


def process_month(con: duckdb.DuckDBPyConnection, path: Path, force: bool = False) -> dict:
    month = month_of(path)
    clean_file = CLEAN_DIR / f"{month}.parquet"
    quarantine_file = QUARANTINE_DIR / f"{month}.parquet"
    if clean_file.exists() and quarantine_file.exists() and not force:
        return {"month": month, "status": "skipped (already processed)"}

    check_schema(con, path)
    CLEAN_DIR.mkdir(parents=True, exist_ok=True)
    QUARANTINE_DIR.mkdir(parents=True, exist_ok=True)

    con.execute(f"CREATE OR REPLACE TEMP TABLE _validated AS {validated_sql(path, month)}")
    con.execute(
        f"COPY (SELECT * EXCLUDE (reason_code) FROM _validated WHERE reason_code IS NULL) "
        f"TO '{clean_file}' (FORMAT parquet)"
    )
    con.execute(
        f"COPY (SELECT * FROM _validated WHERE reason_code IS NOT NULL) "
        f"TO '{quarantine_file}' (FORMAT parquet)"
    )
    raw, valid = con.execute(
        "SELECT count(*), count(*) FILTER (WHERE reason_code IS NULL) FROM _validated"
    ).fetchone()
    con.execute("DROP TABLE _validated")
    return {"month": month, "status": "processed", "raw_rows": raw, "valid_rows": valid,
            "quarantined_rows": raw - valid}


def process_all(raw_dir: Path = RAW_DIR, force: bool = False) -> list[dict]:
    con = duckdb.connect()
    files = sorted(raw_dir.glob("yellow_tripdata_*.parquet"))
    if not files:
        raise FileNotFoundError(f"No yellow_tripdata_*.parquet files in {raw_dir}")
    return [process_month(con, f, force=force) for f in files]
