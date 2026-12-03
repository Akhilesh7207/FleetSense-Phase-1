"""The ONE place where FleetSense metrics are defined and computed.

Every report, chart and dashboard must call `compute_metrics()` instead of
writing its own SUM/COUNT, so a metric always means the same thing everywhere.
Definitions and formulas are documented in docs/design_document.md (section 4).

Units: money in USD, duration in minutes, occupied time in hours.
"""
from datetime import date

import duckdb
import pandas as pd

from fleetsense.classification import trip_type_sql
from fleetsense.config import CLEAN_DIR, ZONE_LOOKUP_FILE

# Columns you can group by. Calendar columns also exist for every clock hour,
# which is what the utilisation-proxy denominator needs.
CALENDAR_DIMENSIONS = ["trip_type", "pickup_month", "pickup_date", "weekday", "pickup_hour"]
ZONE_DIMENSIONS = ["pickup_zone_id", "pickup_borough", "pickup_zone"]
DIMENSIONS = CALENDAR_DIMENSIONS + ZONE_DIMENSIONS

# name -> SQL aggregate over valid trips (one row = one trip)
BASE_AGGREGATES = {
    "trips": "count(*)",
    "revenue": "coalesce(sum(total_amount), 0)",
    "fare_revenue": "coalesce(sum(fare_amount), 0)",
    "total_duration_min": "coalesce(sum(duration_min), 0)",
}

METRIC_COLUMNS = [
    "trips", "revenue", "fare_revenue", "inclusive_revenue", "exclusive_revenue",
    "revenue_difference", "average_fare", "avg_duration_min", "occupied_hours",
    "clock_hours", "utilisation_proxy",
]


def _enriched_trips_sql(source: str) -> str:
    """Valid trips plus the derived columns every metric uses."""
    return f"""
        SELECT
            t.*,
            {trip_type_sql('t.tpep_pickup_datetime')}             AS trip_type,
            strftime(t.tpep_pickup_datetime, '%Y-%m')              AS pickup_month,
            CAST(t.tpep_pickup_datetime AS DATE)                   AS pickup_date,
            isodow(t.tpep_pickup_datetime)                         AS weekday,
            hour(t.tpep_pickup_datetime)                           AS pickup_hour,
            date_diff('second', t.tpep_pickup_datetime,
                      t.tpep_dropoff_datetime) / 60.0              AS duration_min,
            t.PULocationID                                         AS pickup_zone_id,
            z.Borough                                              AS pickup_borough,
            z.Zone                                                 AS pickup_zone
        FROM {source} t
        LEFT JOIN zones z ON z.LocationID = t.PULocationID
    """


def _calendar_sql(start: date, end: date) -> str:
    """One row per clock hour in [start, end), tagged with the same rule as trips."""
    return f"""
        SELECT
            {trip_type_sql('ts')}          AS trip_type,
            strftime(ts, '%Y-%m')          AS pickup_month,
            CAST(ts AS DATE)               AS pickup_date,
            isodow(ts)                     AS weekday,
            hour(ts)                       AS pickup_hour
        FROM (SELECT unnest(generate_series(TIMESTAMP '{start}', TIMESTAMP '{end}' - INTERVAL 1 HOUR,
                                            INTERVAL 1 HOUR)) AS ts)
    """


def connect(clean_dir=CLEAN_DIR, zone_file=ZONE_LOOKUP_FILE) -> duckdb.DuckDBPyConnection:
    """Open DuckDB with `trips` (valid trips) and `zones` (zone lookup) views."""
    con = duckdb.connect()
    con.execute(
        f"CREATE VIEW trips AS SELECT * FROM read_parquet('{clean_dir}/*.parquet', union_by_name=true)"
    )
    con.execute(f"CREATE VIEW zones AS SELECT * FROM read_csv_auto('{zone_file}')")
    return con


def data_period(con: duckdb.DuckDBPyConnection, source: str = "trips") -> tuple[date, date]:
    """First day of the first month and first day after the last month in the data."""
    first, last = con.execute(
        f"SELECT date_trunc('month', min(tpep_pickup_datetime)), "
        f"date_trunc('month', max(tpep_pickup_datetime)) + INTERVAL 1 MONTH FROM {source}"
    ).fetchone()
    if first is None:
        raise ValueError("No trips found, so the reporting period cannot be derived.")
    return first.date(), last.date()


def compute_metrics(
    con: duckdb.DuckDBPyConnection,
    group_by: list[str] | None = None,
    start: date | None = None,
    end: date | None = None,
    zone_ids: list[int] | None = None,
    trip_type: str | None = None,
    source: str = "trips",
) -> pd.DataFrame:
    """Compute all metrics for valid trips, optionally grouped and filtered.

    start/end : pickup date window, start inclusive, end exclusive.
                Defaults to the full months present in the data.
    zone_ids  : keep only trips picked up in these TLC zone IDs.
    trip_type : 'Business' or 'Personal'.
    """
    group_by = list(group_by or [])
    unknown = [g for g in group_by if g not in DIMENSIONS]
    if unknown:
        raise ValueError(f"Unknown group_by columns {unknown}. Choose from {DIMENSIONS}")
    if start is None or end is None:
        data_start, data_end = data_period(con, source)
        start, end = start or data_start, end or data_end
    if start >= end:
        raise ValueError("start must be before end")

    trip_filters = [f"tpep_pickup_datetime >= TIMESTAMP '{start}'",
                    f"tpep_pickup_datetime < TIMESTAMP '{end}'"]
    calendar_filters = ["TRUE"]
    if zone_ids:
        trip_filters.append(f"pickup_zone_id IN ({', '.join(str(int(z)) for z in zone_ids)})")
    if trip_type:
        safe_type = trip_type.replace("'", "")
        trip_filters.append(f"trip_type = '{safe_type}'")
        calendar_filters.append(f"trip_type = '{safe_type}'")

    calendar_keys = [g for g in group_by if g in CALENDAR_DIMENSIONS]
    select_keys = ", ".join(group_by)
    aggregates = ", ".join(f"{sql} AS {name}" for name, sql in BASE_AGGREGATES.items())

    numerator = (
        f"SELECT {select_keys + ', ' if group_by else ''}{aggregates} "
        f"FROM enriched WHERE {' AND '.join(trip_filters)}"
        f"{' GROUP BY ' + select_keys if group_by else ''}"
    )
    cal_select = ", ".join(calendar_keys)
    denominator = (
        f"SELECT {cal_select + ', ' if calendar_keys else ''}count(*) AS clock_hours "
        f"FROM calendar WHERE {' AND '.join(calendar_filters)}"
        f"{' GROUP BY ' + cal_select if calendar_keys else ''}"
    )

    if group_by and len(calendar_keys) == len(group_by):
        # Drive from the calendar so periods with zero trips still appear with trips = 0.
        keys = ", ".join(f"d.{k}" for k in group_by)
        join = " AND ".join(f"n.{k} = d.{k}" for k in group_by)
        body = f"SELECT {keys}, n.* EXCLUDE ({select_keys}), d.clock_hours FROM d LEFT JOIN n ON {join}"
    elif calendar_keys:
        join = " AND ".join(f"n.{k} = d.{k}" for k in calendar_keys)
        body = f"SELECT n.*, d.clock_hours FROM n LEFT JOIN d ON {join}"
    else:
        body = "SELECT n.*, d.clock_hours FROM n CROSS JOIN d"

    sql = f"""
        WITH enriched AS ({_enriched_trips_sql(source)}),
             calendar AS ({_calendar_sql(start, end)}),
             n AS ({numerator}),
             d AS ({denominator}),
             joined AS ({body})
        SELECT
            {select_keys + ',' if group_by else ''}
            coalesce(trips, 0)                                   AS trips,
            round(coalesce(revenue, 0), 2)                       AS revenue,
            round(coalesce(fare_revenue, 0), 2)                  AS fare_revenue,
            round(coalesce(revenue, 0), 2)                       AS inclusive_revenue,
            round(coalesce(fare_revenue, 0), 2)                  AS exclusive_revenue,
            round(coalesce(revenue, 0) - coalesce(fare_revenue, 0), 2)
                                                                 AS revenue_difference,
            round(revenue / nullif(trips, 0), 2)                 AS average_fare,
            round(total_duration_min / nullif(trips, 0), 2)      AS avg_duration_min,
            round(coalesce(total_duration_min, 0) / 60.0, 2)     AS occupied_hours,
            clock_hours,
            round(coalesce(total_duration_min, 0) / 60.0
                  / nullif(clock_hours, 0), 2)                   AS utilisation_proxy
        FROM joined
        {'ORDER BY ' + select_keys if group_by else ''}
    """
    return con.execute(sql).df()


def business_share(by_trip_type: pd.DataFrame) -> dict:
    """Share of trips and revenue that comes from Business travel (0-1, None if no data)."""
    totals = by_trip_type[["trips", "revenue"]].sum()
    business = by_trip_type.loc[by_trip_type["trip_type"] == "Business", ["trips", "revenue"]].sum()
    return {
        "business_trip_share": None if totals["trips"] == 0 else business["trips"] / totals["trips"],
        "business_revenue_share": None if totals["revenue"] == 0 else business["revenue"] / totals["revenue"],
    }
