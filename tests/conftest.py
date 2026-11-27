from datetime import datetime

import duckdb
import pandas as pd
import pytest


def make_trip(pickup, minutes, total=10.0, fare=8.0, zone=1, **extra):
    pickup = datetime.fromisoformat(pickup)
    row = {
        "VendorID": 1, "tpep_pickup_datetime": pickup,
        "tpep_dropoff_datetime": pickup + pd.Timedelta(minutes=minutes),
        "passenger_count": 1, "trip_distance": 1.0, "RatecodeID": 1,
        "PULocationID": zone, "DOLocationID": 2, "payment_type": 1,
        "fare_amount": fare, "extra": 0.0, "mta_tax": 0.5, "tip_amount": 0.0,
        "tolls_amount": 0.0, "improvement_surcharge": 1.0, "total_amount": total,
        "congestion_surcharge": 0.0, "Airport_fee": 0.0,
    }
    row.update(extra)
    return row


@pytest.fixture
def con_with(tmp_path):
    """Return a function that loads a list of trips into DuckDB as the `trips` view."""
    def _build(rows):
        con = duckdb.connect()
        df = pd.DataFrame(rows)
        con.register("trips_df", df)
        con.execute("CREATE VIEW trips AS SELECT * FROM trips_df")
        con.execute(
            "CREATE VIEW zones AS SELECT * FROM (VALUES (1, 'Manhattan', 'Zone A', 'Yellow Zone'), "
            "(2, 'Queens', 'Zone B', 'Boro Zone')) z(LocationID, Borough, Zone, service_zone)"
        )
        return con
    return _build
