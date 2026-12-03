"""Create a reproducible, sampled dashboard dataset without changing full data.

Usage:
    python scripts/prepare_demo_data.py
    python scripts/prepare_demo_data.py --sample-percent 1 --seed 20261203
"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import re
import tempfile

import duckdb
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
import sys

sys.path.insert(0, str(PROJECT_ROOT / "src"))

from fleetsense.classification import trip_type_sql  # noqa: E402
from fleetsense.config import (  # noqa: E402
    CLEAN_DIR,
    DEMO_DIR,
    OUTPUT_DIR,
    QUARANTINE_DIR,
    RAW_DIR,
    ZONE_LOOKUP_FILE,
)
from fleetsense.metrics import compute_metrics, connect, data_period  # noqa: E402

DEFAULT_SAMPLE_PERCENT = 1.0
DEFAULT_SEED = 20261203
HASH_BUCKETS = 1_000_000
MONTH_PATTERN = re.compile(r"^\d{4}-\d{2}\.parquet$")
REPORTS = {
    "metrics_overall": [],
    "metrics_by_trip_type": ["trip_type"],
    "metrics_by_month_trip_type": ["pickup_month", "trip_type"],
    "metrics_by_weekday_hour": ["weekday", "pickup_hour"],
    "metrics_by_hour_trip_type": ["pickup_hour", "trip_type"],
    "metrics_by_zone": ["pickup_zone_id", "pickup_borough", "pickup_zone"],
    "metrics_by_zone_trip_type": [
        "pickup_zone_id",
        "pickup_borough",
        "pickup_zone",
        "trip_type",
    ],
}


def _sql_path(path: Path) -> str:
    return "'" + path.resolve().as_posix().replace("'", "''") + "'"


def _check_destination_isolated(
    demo_dir: Path,
    protected_dirs: tuple[Path, ...],
) -> None:
    destination = demo_dir.resolve()
    for protected_dir in protected_dirs:
        protected = protected_dir.resolve()
        if (
            destination == protected
            or destination in protected.parents
            or protected in destination.parents
        ):
            raise ValueError(
                f"Demo output directory must be isolated from protected path: {protected}"
            )


def _atomic_copy(
    con: duckdb.DuckDBPyConnection,
    query: str,
    destination: Path,
) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.",
        suffix=".tmp",
        dir=destination.parent,
    )
    os.close(handle)
    temporary_path = Path(temporary_name)
    temporary_path.unlink()
    try:
        con.execute(
            f"COPY ({query}) TO {_sql_path(temporary_path)} "
            "(FORMAT PARQUET, COMPRESSION ZSTD)"
        )
        temporary_path.replace(destination)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()


def _atomic_csv(frame: pd.DataFrame, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.",
        suffix=".tmp",
        dir=destination.parent,
    )
    os.close(handle)
    temporary_path = Path(temporary_name)
    try:
        frame.to_csv(temporary_path, index=False)
        temporary_path.replace(destination)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()


def _atomic_json(payload: dict, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.",
        suffix=".tmp",
        dir=destination.parent,
    )
    os.close(handle)
    temporary_path = Path(temporary_name)
    try:
        temporary_path.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        temporary_path.replace(destination)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()


def _sample_query(
    source: Path,
    sample_percent: float,
    seed: int,
    *,
    quarantine: bool,
) -> str:
    threshold = math.floor(sample_percent / 100 * HASH_BUCKETS)
    if sample_percent > 0 and threshold == 0:
        threshold = 1
    source_sql = _sql_path(source)
    salt = f"{'quarantine' if quarantine else 'clean'}:{source.name}"
    row_hash = f"hash(file_row_number, {seed}, '{salt}')"
    if quarantine:
        return f"""
            SELECT * EXCLUDE (file_row_number, sample_bucket, reason_rank)
            FROM (
                SELECT *,
                       {row_hash} % {HASH_BUCKETS} AS sample_bucket,
                       row_number() OVER (
                           PARTITION BY reason_code
                           ORDER BY {row_hash}
                       ) AS reason_rank
                FROM read_parquet({source_sql}, file_row_number=true)
            )
            WHERE sample_bucket < {threshold} OR reason_rank = 1
            ORDER BY file_row_number
        """
    return f"""
        SELECT * EXCLUDE (file_row_number, sample_bucket, zone_rank)
        FROM (
            SELECT *,
                   {row_hash} % {HASH_BUCKETS} AS sample_bucket,
                   row_number() OVER (
                       PARTITION BY PULocationID
                       ORDER BY {row_hash}
                   ) AS zone_rank
            FROM read_parquet({source_sql}, file_row_number=true)
        )
        WHERE sample_bucket < {threshold} OR zone_rank = 1
        ORDER BY file_row_number
    """


def _schema(con: duckdb.DuckDBPyConnection, path: Path) -> list[tuple[str, str]]:
    return [
        (row[0], row[1])
        for row in con.execute(
            f"DESCRIBE SELECT * FROM read_parquet({_sql_path(path)})"
        ).fetchall()
    ]


def _validate_clean_coverage(
    con: duckdb.DuckDBPyConnection,
    source_files: list[Path],
    demo_files: list[Path],
) -> dict:
    source_paths = ", ".join(_sql_path(path) for path in source_files)
    demo_paths = ", ".join(_sql_path(path) for path in demo_files)
    type_sql = trip_type_sql("tpep_pickup_datetime")
    source_view = (
        "read_parquet([" + source_paths + "], union_by_name=true)"
    )
    demo_view = "read_parquet([" + demo_paths + "], union_by_name=true)"

    def grouped_values(relation: str, expression: str) -> set[tuple]:
        return set(
            con.execute(
                f"SELECT DISTINCT {expression} FROM {relation}"
            ).fetchall()
        )

    source_zones = grouped_values(source_view, "PULocationID")
    demo_zones = grouped_values(demo_view, "PULocationID")
    if source_zones != demo_zones:
        missing = sorted(source_zones - demo_zones)
        raise ValueError(
            "Demo sample lost pickup-zone coverage; increase --sample-percent. "
            f"Missing zone IDs: {missing[:20]}"
        )

    source_types = grouped_values(source_view, type_sql)
    demo_types = grouped_values(demo_view, type_sql)
    if source_types != demo_types or {("Business",), ("Personal",)} - demo_types:
        raise ValueError(
            "Demo sample must retain both Business and Personal trips; "
            "increase --sample-percent."
        )

    source_hours = grouped_values(source_view, "hour(tpep_pickup_datetime)")
    demo_hours = grouped_values(demo_view, "hour(tpep_pickup_datetime)")
    if source_hours != demo_hours:
        raise ValueError(
            "Demo sample lost hourly demand coverage; increase --sample-percent."
        )

    source_months = grouped_values(
        source_view, "strftime(tpep_pickup_datetime, '%Y-%m')"
    )
    demo_months = grouped_values(
        demo_view, "strftime(tpep_pickup_datetime, '%Y-%m')"
    )
    if source_months != demo_months:
        raise ValueError(
            "Demo sample lost monthly coverage; increase --sample-percent."
        )

    rows_by_month = con.execute(
        f"""
        SELECT strftime(tpep_pickup_datetime, '%Y-%m') AS month, count(*) AS rows
        FROM {demo_view}
        GROUP BY 1
        ORDER BY 1
        """
    ).fetchall()
    class_counts = con.execute(
        f"""
        SELECT {type_sql} AS trip_type, count(*) AS rows
        FROM {demo_view}
        GROUP BY 1
        ORDER BY 1
        """
    ).fetchall()
    zone_count = len(demo_zones)
    hour_count = len(demo_hours)
    date_range = con.execute(
        f"""
        SELECT min(CAST(tpep_pickup_datetime AS DATE)),
               max(CAST(tpep_pickup_datetime AS DATE)),
               count(DISTINCT CAST(tpep_pickup_datetime AS DATE))
        FROM {demo_view}
        """
    ).fetchone()
    return {
        "sample_rows_by_month": {
            month: rows for month, rows in rows_by_month
        },
        "sample_rows_by_trip_type": {
            trip_type: rows for trip_type, rows in class_counts
        },
        "pickup_zone_count": zone_count,
        "pickup_hour_count": hour_count,
        "pickup_date_min": str(date_range[0]),
        "pickup_date_max": str(date_range[1]),
        "pickup_date_count": date_range[2],
    }


def generate_demo_data(
    *,
    clean_source_dir: Path = CLEAN_DIR,
    quarantine_source_dir: Path = QUARANTINE_DIR,
    demo_dir: Path = DEMO_DIR,
    zone_file: Path = ZONE_LOOKUP_FILE,
    full_output_dir: Path = OUTPUT_DIR,
    raw_source_dir: Path = RAW_DIR,
    sample_percent: float = DEFAULT_SAMPLE_PERCENT,
    seed: int = DEFAULT_SEED,
) -> dict:
    """Build demo Parquet and reports in an isolated output directory."""
    if not 0 < sample_percent <= 100:
        raise ValueError("sample_percent must be greater than 0 and at most 100.")
    if not clean_source_dir.is_dir():
        raise FileNotFoundError(f"Clean source directory not found: {clean_source_dir}")
    if not quarantine_source_dir.is_dir():
        raise FileNotFoundError(
            f"Quarantine source directory not found: {quarantine_source_dir}"
        )
    if not zone_file.is_file():
        raise FileNotFoundError(f"Taxi zone lookup not found: {zone_file}")

    _check_destination_isolated(
        demo_dir,
        (
            clean_source_dir,
            quarantine_source_dir,
            full_output_dir,
            raw_source_dir,
        ),
    )
    clean_sources = sorted(
        path
        for path in clean_source_dir.glob("*.parquet")
        if MONTH_PATTERN.fullmatch(path.name)
    )
    quarantine_sources = sorted(
        path
        for path in quarantine_source_dir.glob("*.parquet")
        if MONTH_PATTERN.fullmatch(path.name)
    )
    if not clean_sources or not quarantine_sources:
        raise FileNotFoundError(
            "Monthly clean and quarantine Parquet sources are both required."
        )

    demo_clean_dir = demo_dir / "clean"
    demo_output_dir = demo_dir / "metrics"
    demo_clean_dir.mkdir(parents=True, exist_ok=True)
    demo_output_dir.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect()
    try:
        clean_outputs: list[Path] = []
        clean_source_schemas: dict[str, list[tuple[str, str]]] = {}
        for source in clean_sources:
            destination = demo_clean_dir / source.name
            source_schema = _schema(con, source)
            _atomic_copy(
                con,
                _sample_query(source, sample_percent, seed, quarantine=False),
                destination,
            )
            if _schema(con, destination) != source_schema:
                raise ValueError(
                    f"Demo schema does not match source schema for {source.name}."
                )
            clean_source_schemas[source.name] = source_schema
            clean_outputs.append(destination)

        coverage = _validate_clean_coverage(con, clean_sources, clean_outputs)
        metrics_connection = connect(
            clean_dir=demo_clean_dir,
            zone_file=zone_file,
        )
        try:
            metrics_connection.execute("SET threads=1")
            period_start, period_end = data_period(metrics_connection)
            for report_name, group_by in REPORTS.items():
                report = compute_metrics(
                    metrics_connection,
                    group_by=group_by,
                )
                _atomic_csv(report, demo_output_dir / f"{report_name}.csv")
        finally:
            metrics_connection.close()

        with tempfile.TemporaryDirectory(prefix="fleetsense-demo-quarantine-") as temp:
            quarantine_paths: list[Path] = []
            for source in quarantine_sources:
                destination = Path(temp) / source.name
                _atomic_copy(
                    con,
                    _sample_query(
                        source,
                        sample_percent,
                        seed,
                        quarantine=True,
                    ),
                    destination,
                )
                quarantine_paths.append(destination)
            quarantine_sql_paths = ", ".join(
                _sql_path(path) for path in quarantine_paths
            )
            quarantine_report = con.execute(
                f"""
                SELECT reason_code, count(*) AS rows
                FROM read_parquet([{quarantine_sql_paths}], union_by_name=true)
                GROUP BY reason_code
                ORDER BY rows DESC, reason_code
                """
            ).df()
        _atomic_csv(
            quarantine_report,
            demo_output_dir / "quarantine_summary.csv",
        )

        manifest = {
            "dataset": "FleetSense demo sample",
            "sampling_method": (
                "Deterministic DuckDB hash threshold per monthly file; "
                "quarantine sampling guarantees at least one sampled row per reason "
                "code present in each month."
            ),
            "sample_percent": sample_percent,
            "seed": seed,
            "duckdb_version": duckdb.__version__,
            "reporting_period_start": str(period_start),
            "reporting_period_end_exclusive": str(period_end),
            "clean_source_schemas": {
                name: [{"name": column, "type": data_type} for column, data_type in schema]
                for name, schema in clean_source_schemas.items()
            },
            **coverage,
            "quarantine_rows_by_reason": {
                str(row.reason_code): int(row.rows)
                for row in quarantine_report.itertuples(index=False)
            },
            "raw_data_included": False,
            "quarantine_parquet_included_in_deployment": False,
        }
        _atomic_json(manifest, demo_dir / "manifest.json")
        return manifest
    finally:
        con.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sample-percent",
        type=float,
        default=DEFAULT_SAMPLE_PERCENT,
        help="percentage of rows selected per monthly file (default: 1)",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help=f"deterministic sampling seed (default: {DEFAULT_SEED})",
    )
    args = parser.parse_args()
    manifest = generate_demo_data(
        sample_percent=args.sample_percent,
        seed=args.seed,
    )
    print(
        f"Created {manifest['pickup_date_count']} demo coverage dates "
        f"from {manifest['sample_rows_by_month']}."
    )
    print(
        f"Demo output: {DEMO_DIR} "
        f"({sum(manifest['sample_rows_by_trip_type'].values()):,} clean rows)."
    )


if __name__ == "__main__":
    main()
