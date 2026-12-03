from datetime import date

import pytest

from conftest import make_trip
from fleetsense.metrics import business_share, compute_metrics

# Reporting window: Monday 7 Sep 2026 only (24 clock hours, 6 of them Business).
DAY = {"start": date(2026, 9, 7), "end": date(2026, 9, 8)}


def sample_trips():
    return [
        make_trip("2026-09-07 08:00:00", 30, total=20.0, fare=15.0, zone=1),  # Business
        make_trip("2026-09-07 08:30:00", 30, total=10.0, fare=8.0, zone=2),   # Business
        make_trip("2026-09-07 12:00:00", 60, total=30.0, fare=25.0, zone=1),  # Personal
    ]


def test_overall_metrics_match_hand_calculation(con_with):
    m = compute_metrics(con_with(sample_trips()), **DAY).iloc[0]
    assert m.trips == 3
    assert m.revenue == 60.0                      # 20 + 10 + 30
    assert m.fare_revenue == 48.0                 # 15 + 8 + 25
    assert m.inclusive_revenue == 60.0
    assert m.exclusive_revenue == 48.0
    assert m.revenue_difference == 12.0
    assert m.average_fare == 20.0                 # 60 / 3
    assert m.avg_duration_min == 40.0             # (30 + 30 + 60) / 3
    assert m.occupied_hours == 2.0                # 120 min
    assert m.clock_hours == 24
    assert m.utilisation_proxy == pytest.approx(2 / 24, abs=0.005)


def test_metrics_by_trip_type(con_with):
    df = compute_metrics(con_with(sample_trips()), group_by=["trip_type"], **DAY).set_index("trip_type")
    assert df.loc["Business", "trips"] == 2
    assert df.loc["Business", "revenue"] == 30.0
    assert df.loc["Business", "average_fare"] == 15.0
    assert df.loc["Business", "clock_hours"] == 6         # 07-10 and 16-19
    assert df.loc["Business", "utilisation_proxy"] == pytest.approx(1 / 6, abs=0.005)
    assert df.loc["Personal", "trips"] == 1
    assert df.loc["Personal", "clock_hours"] == 18
    assert df["trips"].sum() == 3                          # no double counting


def test_business_share(con_with):
    df = compute_metrics(con_with(sample_trips()), group_by=["trip_type"], **DAY)
    share = business_share(df)
    assert share["business_trip_share"] == pytest.approx(2 / 3)
    assert share["business_revenue_share"] == pytest.approx(0.5)


def test_zone_revenue(con_with):
    df = compute_metrics(con_with(sample_trips()), group_by=["pickup_zone_id", "pickup_zone"], **DAY)
    by_zone = df.set_index("pickup_zone_id")
    assert by_zone.loc[1, "revenue"] == 50.0
    assert by_zone.loc[2, "revenue"] == 10.0
    assert by_zone.loc[1, "inclusive_revenue"] == 50.0
    assert by_zone.loc[1, "exclusive_revenue"] == 40.0
    assert by_zone.loc[1, "revenue_difference"] == 10.0
    assert by_zone.loc[2, "inclusive_revenue"] == 10.0
    assert by_zone.loc[2, "exclusive_revenue"] == 8.0
    assert by_zone.loc[2, "revenue_difference"] == 2.0
    assert by_zone.loc[1, "pickup_zone"] == "Zone A"
    assert df["revenue"].sum() == 60.0


def test_cr1_metrics_follow_business_and_personal_filters(con_with):
    con = con_with(sample_trips())

    business = compute_metrics(con, trip_type="Business", **DAY).iloc[0]
    assert business.inclusive_revenue == 30.0
    assert business.exclusive_revenue == 23.0
    assert business.revenue_difference == 7.0

    personal = compute_metrics(con, trip_type="Personal", **DAY).iloc[0]
    assert personal.inclusive_revenue == 30.0
    assert personal.exclusive_revenue == 25.0
    assert personal.revenue_difference == 5.0


def test_cr1_metrics_follow_date_filter(con_with):
    rows = sample_trips() + [
        make_trip("2026-09-08 08:00:00", 10, total=99.0, fare=70.0)
    ]
    m = compute_metrics(con_with(rows), **DAY).iloc[0]

    assert m.inclusive_revenue == 60.0
    assert m.exclusive_revenue == 48.0
    assert m.revenue_difference == 12.0


def test_cr1_metrics_coalesce_null_amounts_to_zero(con_with):
    rows = [
        make_trip("2026-09-07 08:00:00", 30, total=None, fare=7.0),
        make_trip("2026-09-07 12:00:00", 30, total=5.0, fare=None),
    ]
    m = compute_metrics(con_with(rows), **DAY).iloc[0]

    assert m.inclusive_revenue == 5.0
    assert m.exclusive_revenue == 7.0
    assert m.revenue_difference == -2.0


def test_hours_with_no_trips_show_zero_not_missing(con_with):
    df = compute_metrics(con_with(sample_trips()), group_by=["pickup_hour"], **DAY)
    assert len(df) == 24
    empty = df.set_index("pickup_hour").loc[3]
    assert empty.trips == 0 and empty.revenue == 0
    assert empty.average_fare != empty.average_fare  # NaN: average of zero trips is undefined


def test_filters_that_match_nothing_return_zero_trips(con_with):
    m = compute_metrics(con_with(sample_trips()), zone_ids=[99], **DAY).iloc[0]
    assert m.trips == 0 and m.revenue == 0 and m.occupied_hours == 0
    assert m.inclusive_revenue == 0
    assert m.exclusive_revenue == 0
    assert m.revenue_difference == 0
    assert m.average_fare != m.average_fare  # NaN, not a divide-by-zero error


def test_date_and_trip_type_filters(con_with):
    rows = sample_trips() + [make_trip("2026-09-08 08:00:00", 10, total=99.0)]
    con = con_with(rows)
    assert compute_metrics(con, **DAY).iloc[0].trips == 3          # 8 Sep excluded
    m = compute_metrics(con, trip_type="Personal", **DAY).iloc[0]
    assert m.trips == 1 and m.clock_hours == 18


def test_missing_optional_amount_does_not_break_revenue(con_with):
    rows = sample_trips() + [make_trip("2026-09-07 13:00:00", 10, total=None, fare=None)]
    m = compute_metrics(con_with(rows), **DAY).iloc[0]
    assert m.trips == 4 and m.revenue == 60.0


def test_unknown_group_by_is_rejected(con_with):
    with pytest.raises(ValueError):
        compute_metrics(con_with(sample_trips()), group_by=["driver_id"], **DAY)
