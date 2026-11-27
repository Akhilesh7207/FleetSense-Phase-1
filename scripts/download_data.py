"""Download yellow-taxi monthly Parquet files and the zone lookup from NYC TLC.

Usage (from the project root):
    python scripts/download_data.py --start 2025-10 --end 2026-09

Files that already exist are skipped, so the script is safe to re-run.
"""
import argparse
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fleetsense.config import RAW_DIR, TLC_BASE_URL, ZONE_LOOKUP_FILE, ZONE_LOOKUP_URL  # noqa: E402


def months_between(start: str, end: str) -> list[str]:
    year, month = map(int, start.split("-"))
    end_year, end_month = map(int, end.split("-"))
    months = []
    while (year, month) <= (end_year, end_month):
        months.append(f"{year:04d}-{month:02d}")
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return months


def download(url: str, target: Path) -> None:
    if target.exists():
        print(f"skip  {target.name} (already downloaded)")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(target.suffix + ".part")
    print(f"get   {url}")
    urllib.request.urlretrieve(url, temp)
    temp.rename(target)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="2025-10", help="first month, YYYY-MM")
    parser.add_argument("--end", default="2026-09", help="last month, YYYY-MM")
    args = parser.parse_args()

    download(ZONE_LOOKUP_URL, ZONE_LOOKUP_FILE)
    for month in months_between(args.start, args.end):
        name = f"yellow_tripdata_{month}.parquet"
        download(f"{TLC_BASE_URL}/{name}", RAW_DIR / name)
    print("done")


if __name__ == "__main__":
    main()
