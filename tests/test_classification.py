from datetime import datetime, timedelta

import duckdb
import pytest

from fleetsense.classification import classify_trip, trip_type_sql

# 2026-09-07 is a Monday, 2026-09-11 a Friday, 2026-09-12 a Saturday.
@pytest.mark.parametrize("pickup, expected", [
    ("2026-09-07 06:59:59", "Personal"),   # just before the morning window
    ("2026-09-07 07:00:00", "Business"),   # window start is included
    ("2026-09-07 09:59:59", "Business"),
    ("2026-09-07 10:00:00", "Personal"),   # window end is excluded
    ("2026-09-07 12:00:00", "Personal"),
    ("2026-09-07 15:59:59", "Personal"),
    ("2026-09-07 16:00:00", "Business"),
    ("2026-09-07 18:59:59", "Business"),
    ("2026-09-07 19:00:00", "Personal"),
    ("2026-09-11 08:30:00", "Business"),   # Friday is a weekday
    ("2026-09-12 08:30:00", "Personal"),   # Saturday
    ("2026-09-13 17:00:00", "Personal"),   # Sunday
])
def test_classify_trip_rule(pickup, expected):
    assert classify_trip(datetime.fromisoformat(pickup)) == expected


def test_missing_pickup_is_not_classified():
    assert classify_trip(None) is None


def test_sql_and_python_rules_agree_for_every_hour_of_a_week():
    start = datetime(2026, 9, 7)  # Monday
    stamps = [start + timedelta(minutes=30 * i) for i in range(7 * 48)]
    con = duckdb.connect()
    con.execute("CREATE TABLE t (ts TIMESTAMP)")
    con.executemany("INSERT INTO t VALUES (?)", [(s,) for s in stamps])
    sql_result = con.execute(f"SELECT ts, {trip_type_sql('ts')} FROM t ORDER BY ts").fetchall()
    assert all(label == classify_trip(ts) for ts, label in sql_result)
    assert sum(label == "Business" for _, label in sql_result) == 5 * 6 * 2  # 5 days x 6 h x 2 per h
