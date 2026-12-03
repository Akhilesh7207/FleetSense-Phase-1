"""All project settings live here so every module uses the same values."""
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
REFERENCE_DIR = DATA_DIR / "reference"
PROCESSED_DIR = DATA_DIR / "processed"
CLEAN_DIR = PROCESSED_DIR / "clean"
QUARANTINE_DIR = PROCESSED_DIR / "quarantine"
OUTPUT_DIR = PROCESSED_DIR / "metrics"
DEMO_DIR = DATA_DIR / "demo"
DEMO_RAW_DIR = DEMO_DIR / "raw"
DEMO_CLEAN_DIR = DEMO_DIR / "clean"
DEMO_OUTPUT_DIR = DEMO_DIR / "metrics"
ZONE_LOOKUP_FILE = REFERENCE_DIR / "taxi_zone_lookup.csv"


def normalize_data_mode(mode: str | None) -> str:
    """Return a supported data mode, preserving full data as the default."""
    normalized = (mode or "full").strip().lower()
    if normalized not in {"full", "demo"}:
        raise ValueError("FLEETSENSE_DATA_MODE must be 'full' or 'demo'.")
    return normalized


TLC_BASE_URL = "https://d37ci6vzurychx.cloudfront.net/trip-data"
ZONE_LOOKUP_URL = "https://d37ci6vzurychx.cloudfront.net/misc/taxi_zone_lookup.csv"

# Business / Personal rule from the client (Daniel Reyes-Whitfield):
# weekday (Mon-Fri) pickups between 07:00-10:00 or 16:00-19:00 are Business.
# Each window is [start_hour, end_hour): 07:00:00-09:59:59 counts, 10:00:00 does not.
BUSINESS_WEEKDAYS = (1, 2, 3, 4, 5)  # ISO weekday numbers: 1 = Monday ... 7 = Sunday
BUSINESS_HOUR_WINDOWS = ((7, 10), (16, 19))
BUSINESS = "Business"
PERSONAL = "Personal"

# Validation thresholds (see docs/decisions/decision_log.md)
MAX_TRIP_MINUTES = 180
MIN_ZONE_ID = 1
MAX_ZONE_ID = 265
