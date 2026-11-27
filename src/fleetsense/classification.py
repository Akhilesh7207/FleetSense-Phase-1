"""Business / Personal trip tagging.

The rule is written once (in config.py) and turned into:
  * a Python function, used for single values and unit tests
  * a DuckDB SQL expression, used on millions of rows
Both are tested against each other so they can never disagree.
"""
from datetime import datetime

from fleetsense.config import (
    BUSINESS,
    BUSINESS_HOUR_WINDOWS,
    BUSINESS_WEEKDAYS,
    PERSONAL,
)


def classify_trip(pickup: datetime | None) -> str | None:
    """Return 'Business' or 'Personal' for one pickup timestamp (None if missing)."""
    if pickup is None:
        return None
    is_weekday = pickup.isoweekday() in BUSINESS_WEEKDAYS
    in_window = any(start <= pickup.hour < end for start, end in BUSINESS_HOUR_WINDOWS)
    return BUSINESS if is_weekday and in_window else PERSONAL


def trip_type_sql(ts_column: str = "tpep_pickup_datetime") -> str:
    """DuckDB SQL CASE expression that applies the same rule to a timestamp column."""
    weekdays = ", ".join(str(d) for d in BUSINESS_WEEKDAYS)
    windows = " OR ".join(
        f"(hour({ts_column}) >= {start} AND hour({ts_column}) < {end})"
        for start, end in BUSINESS_HOUR_WINDOWS
    )
    return (
        f"CASE WHEN {ts_column} IS NULL THEN NULL "
        f"WHEN isodow({ts_column}) IN ({weekdays}) AND ({windows}) THEN '{BUSINESS}' "
        f"ELSE '{PERSONAL}' END"
    )
