import pandas as pd
import pytest

from conftest import make_trip
from fleetsense import validation


@pytest.fixture
def raw_month(tmp_path, monkeypatch):
    monkeypatch.setattr(validation, "CLEAN_DIR", tmp_path / "clean")
    monkeypatch.setattr(validation, "QUARANTINE_DIR", tmp_path / "quarantine")
    good = make_trip("2026-09-07 08:00:00", 20)
    rows = [
        good,
        dict(good),                                              # exact duplicate
        make_trip("2026-09-07 09:00:00", 0),                     # zero duration
        make_trip("2026-09-07 09:00:00", -5),                    # drop-off before pickup
        make_trip("2026-09-07 09:00:00", 200),                   # longer than 3 h
        make_trip("2026-09-07 09:00:00", 15, total=-10.0, fare=-8.0),  # refund
        make_trip("2026-08-31 23:50:00", 15),                    # belongs to another month
        make_trip("2026-09-07 09:00:00", 15, zone=999),          # invalid zone
        make_trip("2026-09-07 10:00:00", 15, total=None),        # missing amount
    ]
    path = tmp_path / "yellow_tripdata_2026-09.parquet"
    pd.DataFrame(rows).to_parquet(path)
    return path, tmp_path


def test_rows_get_the_right_reason_code(raw_month):
    import duckdb
    path, tmp = raw_month
    result = validation.process_month(duckdb.connect(), path)
    assert result["raw_rows"] == 9 and result["valid_rows"] == 1
    reasons = sorted(pd.read_parquet(tmp / "quarantine" / "2026-09.parquet")["reason_code"])
    assert reasons == sorted([
        "DUPLICATE_ROW", "NON_POSITIVE_DURATION", "NON_POSITIVE_DURATION", "DURATION_TOO_LONG",
        "NEGATIVE_AMOUNT", "PICKUP_OUTSIDE_FILE_MONTH", "INVALID_PICKUP_ZONE", "MISSING_AMOUNT",
    ])


def test_rerun_skips_month_already_processed(raw_month):
    import duckdb
    path, _ = raw_month
    con = duckdb.connect()
    validation.process_month(con, path)
    assert validation.process_month(con, path)["status"].startswith("skipped")


def test_missing_column_is_reported(tmp_path, monkeypatch):
    import duckdb
    monkeypatch.setattr(validation, "CLEAN_DIR", tmp_path / "clean")
    monkeypatch.setattr(validation, "QUARANTINE_DIR", tmp_path / "quarantine")
    path = tmp_path / "yellow_tripdata_2026-09.parquet"
    pd.DataFrame([make_trip("2026-09-07 08:00:00", 20)]).drop(columns=["fare_amount"]).to_parquet(path)
    with pytest.raises(ValueError, match="fare_amount"):
        validation.process_month(duckdb.connect(), path)
