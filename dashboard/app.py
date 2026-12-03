"""FleetSense enterprise operations analytics dashboard."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, timedelta
import math
import os
from pathlib import Path
import sys

import duckdb
import pandas as pd
import plotly.express as px
import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from fleetsense.config import (  # noqa: E402
    CLEAN_DIR,
    DEMO_CLEAN_DIR,
    DEMO_OUTPUT_DIR,
    DEMO_RAW_DIR,
    OUTPUT_DIR,
    RAW_DIR,
    ZONE_LOOKUP_FILE,
    normalize_data_mode,
)
from fleetsense.metrics import (  # noqa: E402
    business_share,
    compute_metrics,
    connect,
    data_period,
)

TRIP_TYPES = ("Business", "Personal")
CLASSIFICATION_OPTIONS = ("All", *TRIP_TYPES)
ZONE_GROUPS = ("pickup_zone_id", "pickup_borough", "pickup_zone")
NAVY = "#14243A"
BLUE = "#2563EB"
TEAL = "#0D9488"
LIGHT_BACKGROUND = "#F5F7FB"
WHITE = "#FFFFFF"
DARK_TEXT = "#1E293B"
SECONDARY_TEXT = "#64748B"
METRIC_COLORS = {"Business": BLUE, "Personal": TEAL}
REVENUE_COLORS = {
    "Inclusive revenue": BLUE,
    "Exclusive revenue": TEAL,
}


@dataclass(frozen=True)
class DataQualitySummary:
    raw_records: int | None
    clean_records: int
    quarantined_records: int
    quarantine_reasons: pd.DataFrame
    quality_percent: float | None
    raw_count_issue: str | None

    @property
    def processed_records(self) -> int:
        return self.clean_records + self.quarantined_records


@dataclass(frozen=True)
class ExecutiveInsight:
    title: str
    headline: str
    evidence: str


@dataclass(frozen=True)
class BusinessRecommendation:
    title: str
    action: str
    evidence: str


@dataclass(frozen=True)
class DashboardDataPaths:
    clean_dir: Path
    output_dir: Path
    raw_dir: Path
    is_demo: bool


def _configured_data_mode() -> str:
    mode = os.getenv("FLEETSENSE_DATA_MODE")
    if not mode:
        try:
            mode = st.secrets.get("data_mode")
        except FileNotFoundError:
            mode = None
    return normalize_data_mode(mode)


def _data_paths_for_mode(mode: str) -> DashboardDataPaths:
    normalized_mode = normalize_data_mode(mode)
    if normalized_mode == "demo":
        return DashboardDataPaths(
            clean_dir=DEMO_CLEAN_DIR,
            output_dir=DEMO_OUTPUT_DIR,
            raw_dir=DEMO_RAW_DIR,
            is_demo=True,
        )
    return DashboardDataPaths(
        clean_dir=CLEAN_DIR,
        output_dir=OUTPUT_DIR,
        raw_dir=RAW_DIR,
        is_demo=False,
    )


@st.cache_resource(show_spinner="Connecting to FleetSense data...")
def _connection(data_mode: str) -> duckdb.DuckDBPyConnection:
    paths = _data_paths_for_mode(data_mode)
    return connect(clean_dir=paths.clean_dir)


@st.cache_data(show_spinner=False)
def _reporting_period(_con: duckdb.DuckDBPyConnection) -> tuple[date, date]:
    return data_period(_con)


@st.cache_data(show_spinner=False, ttl=900)
def _metrics(
    _con: duckdb.DuckDBPyConnection,
    group_by: tuple[str, ...],
    start: date,
    end: date,
    zone_ids: tuple[int, ...] | None,
    trip_type: str | None,
) -> pd.DataFrame:
    return compute_metrics(
        _con,
        group_by=list(group_by),
        start=start,
        end=end,
        zone_ids=list(zone_ids) if zone_ids is not None else None,
        trip_type=trip_type,
    )


@st.cache_data(show_spinner=False)
def _zone_lookup() -> pd.DataFrame:
    zones = pd.read_csv(ZONE_LOOKUP_FILE)
    required = {"LocationID", "Borough", "Zone"}
    missing = required.difference(zones.columns)
    if missing:
        raise ValueError(f"Taxi zone lookup is missing columns: {sorted(missing)}")
    if zones["LocationID"].isna().any() or zones["LocationID"].duplicated().any():
        raise ValueError("Taxi zone lookup LocationID values must be non-null and unique.")
    return zones.sort_values(["Borough", "Zone"]).reset_index(drop=True)


def _parse_nonnegative_count(value: object, label: str) -> int:
    try:
        numeric = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{label} must be a non-negative whole number.") from exc
    if not math.isfinite(numeric) or numeric < 0 or not numeric.is_integer():
        raise ValueError(f"{label} must be a non-negative whole number.")
    return int(numeric)


def _quality_summary_from_reports(
    metrics_report: pd.DataFrame,
    quarantine_report: pd.DataFrame,
    raw_records: object | None = None,
) -> DataQualitySummary:
    if "trips" not in metrics_report.columns or len(metrics_report) != 1:
        raise ValueError("metrics_overall.csv must contain exactly one row with a trips column.")
    if not {"reason_code", "rows"}.issubset(quarantine_report.columns):
        raise ValueError("quarantine_summary.csv must contain reason_code and rows columns.")

    clean_records = _parse_nonnegative_count(
        metrics_report.iloc[0]["trips"], "Clean record count"
    )
    reasons = quarantine_report[["reason_code", "rows"]].copy()
    if reasons["reason_code"].isna().any():
        raise ValueError("Quarantine reason codes cannot be empty.")
    reasons["rows"] = [
        _parse_nonnegative_count(value, f"Quarantine count for {reason}")
        for reason, value in zip(reasons["reason_code"], reasons["rows"])
    ]
    reasons["reason_code"] = reasons["reason_code"].astype(str)
    reasons = (
        reasons.groupby("reason_code", as_index=False)["rows"]
        .sum()
        .sort_values("rows", ascending=False)
        .reset_index(drop=True)
    )
    quarantined_records = int(reasons["rows"].sum())
    processed_records = clean_records + quarantined_records
    quality_percent = (
        clean_records / processed_records * 100 if processed_records else None
    )
    verified_raw_records = None
    raw_count_issue = None
    if raw_records is not None:
        raw_count = _parse_nonnegative_count(raw_records, "Raw input record count")
        if raw_count == processed_records:
            verified_raw_records = raw_count
        else:
            raw_count_issue = (
                "The raw input count does not reconcile with clean plus quarantined records."
            )
    else:
        raw_count_issue = "The raw input count was not available for verification."
    return DataQualitySummary(
        raw_records=verified_raw_records,
        clean_records=clean_records,
        quarantined_records=quarantined_records,
        quarantine_reasons=reasons,
        quality_percent=quality_percent,
        raw_count_issue=raw_count_issue,
    )


@st.cache_data(show_spinner=False, ttl=3600)
def _load_data_quality(
    _con: duckdb.DuckDBPyConnection,
    output_dir: Path = OUTPUT_DIR,
    raw_dir: Path = RAW_DIR,
    demo_mode: bool = False,
) -> DataQualitySummary:
    metrics_report = pd.read_csv(output_dir / "metrics_overall.csv")
    quarantine_report = pd.read_csv(output_dir / "quarantine_summary.csv")
    raw_count = None
    raw_count_issue = None
    if demo_mode:
        raw_count_issue = (
            "Demo mode excludes raw files; source raw-row reconciliation is not performed."
        )
    elif not (raw_files := sorted(raw_dir.glob("yellow_tripdata_*.parquet"))):
        raw_count_issue = "No raw monthly Parquet files were found."
    else:
        try:
            raw_count = _con.execute(
                "SELECT count(*) FROM read_parquet(?, union_by_name=true)",
                [[str(path) for path in raw_files]],
            ).fetchone()[0]
        except (duckdb.Error, OSError, ValueError) as exc:
            raw_count_issue = (
                f"Raw input count verification failed ({type(exc).__name__})."
            )

    summary = _quality_summary_from_reports(
        metrics_report,
        quarantine_report,
        raw_records=raw_count,
    )
    if raw_count_issue is not None:
        summary = replace(summary, raw_count_issue=raw_count_issue)
    return summary


def _end_exclusive(inclusive_end: date) -> date:
    """Convert the dashboard's inclusive end date to compute_metrics' convention."""
    return inclusive_end + timedelta(days=1)


def _selected_class_count(
    class_metrics: pd.DataFrame,
    classification: str,
    selected_classification: str,
) -> int:
    if selected_classification not in ("All", classification):
        return 0
    matches = class_metrics.loc[
        class_metrics["trip_type"] == classification, "trips"
    ]
    return int(matches.iloc[0]) if not matches.empty else 0


def _percentage_contribution(part: int, total: int) -> float | None:
    return part / total * 100 if total > 0 else None


def _reset_filters(start: date, end: date) -> None:
    st.session_state["start_date"] = start
    st.session_state["end_date"] = end
    st.session_state["pickup_zones"] = []
    st.session_state["trip_classification"] = "All"


def _hourly_profiles(
    hourly_by_type: pd.DataFrame,
    selected_classification: str = "All",
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Shape centrally computed hourly metrics into complete 0-23 chart series."""
    selected = hourly_by_type
    if selected_classification != "All":
        selected = selected.loc[
            selected["trip_type"] == selected_classification
        ]
    totals = (
        selected.groupby("pickup_hour", as_index=False)["trips"]
        .sum()
        .set_index("pickup_hour")
        .reindex(range(24), fill_value=0)
        .rename_axis("pickup_hour")
        .reset_index()
    )
    by_type = (
        hourly_by_type.pivot_table(
            index="pickup_hour",
            columns="trip_type",
            values="trips",
            aggfunc="sum",
            fill_value=0,
        )
        .reindex(index=range(24), fill_value=0)
        .reindex(columns=TRIP_TYPES, fill_value=0)
        .rename_axis("pickup_hour")
        .reset_index()
    )
    return totals, by_type


def _zone_labels(frame: pd.DataFrame) -> pd.DataFrame:
    result = frame.copy()
    result["zone_label"] = (
        result["pickup_zone"].fillna("Unknown").astype(str)
        + " ("
        + result["pickup_borough"].fillna("Unknown").astype(str)
        + ")"
    )
    return result


def _ranked_zone_table(zone_metrics: pd.DataFrame, limit: int = 15) -> pd.DataFrame:
    ranked = (
        zone_metrics.sort_values(
            ["trips", "revenue"], ascending=[False, False]
        )
        .head(limit)
        .reset_index(drop=True)
    )
    ranked.insert(0, "Rank", range(1, len(ranked) + 1))
    return ranked.rename(
        columns={
            "pickup_zone": "Pickup zone",
            "pickup_borough": "Borough",
            "trips": "Trips",
            "revenue": "Revenue",
            "average_fare": "Average fare",
        }
    )[["Rank", "Pickup zone", "Borough", "Trips", "Revenue", "Average fare"]]


def _executive_business_insights(
    total: pd.Series,
    class_metrics: pd.DataFrame,
    zone_metrics: pd.DataFrame,
    hourly_totals: pd.DataFrame,
    hourly_by_type: pd.DataFrame,
    selected_classification: str,
) -> tuple[list[ExecutiveInsight], list[BusinessRecommendation]]:
    insights: list[ExecutiveInsight] = []
    recommendations: list[BusinessRecommendation] = []

    if not class_metrics.empty and int(class_metrics["trips"].sum()) > 0:
        shares = business_share(class_metrics)
        business_trips = _selected_class_count(class_metrics, "Business", "All")
        personal_trips = _selected_class_count(class_metrics, "Personal", "All")
        rows_by_type = {
            str(row.trip_type): row
            for row in class_metrics.itertuples(index=False)
        }
        business_row = rows_by_type.get("Business")
        personal_row = rows_by_type.get("Personal")
        business_revenue = float(business_row.revenue) if business_row else 0.0
        personal_revenue = float(personal_row.revenue) if personal_row else 0.0
        business_trip_share = shares["business_trip_share"]
        business_revenue_share = shares["business_revenue_share"]
        personal_trip_share = (
            1.0 - business_trip_share
            if business_trip_share is not None
            else None
        )
        personal_revenue_share = (
            1.0 - business_revenue_share
            if business_revenue_share is not None
            else None
        )

        def share_text(value: float | None) -> str:
            return f"{value:.1%}" if value is not None else "N/A"

        insights.append(
            ExecutiveInsight(
                title="Business and Personal mix",
                headline=(
                    f"Business: {share_text(business_trip_share)} of trips / "
                    f"{share_text(business_revenue_share)} of revenue. "
                    f"Personal: {share_text(personal_trip_share)} of trips / "
                    f"{share_text(personal_revenue_share)} of revenue."
                ),
                evidence=(
                    f"Business: {business_trips:,} trips and "
                    f"${business_revenue:,.2f} revenue. Personal: "
                    f"{personal_trips:,} trips and ${personal_revenue:,.2f} revenue."
                ),
            )
        )

    class_peaks: list[str] = []
    class_peak_evidence: list[str] = []
    if not hourly_by_type.empty:
        for trip_type in TRIP_TYPES:
            class_hours = hourly_by_type.loc[
                (hourly_by_type["trip_type"] == trip_type)
                & (hourly_by_type["trips"] > 0)
            ]
            if class_hours.empty:
                continue
            peak = class_hours.sort_values(
                ["trips", "pickup_hour"], ascending=[False, True]
            ).iloc[0]
            hour = int(peak["pickup_hour"])
            trips = int(peak["trips"])
            class_peaks.append(f"{trip_type} at {hour:02d}:00")
            class_peak_evidence.append(f"{trip_type}: {trips:,} trips at {hour:02d}:00")
        if class_peaks:
            insights.append(
                ExecutiveInsight(
                    title="Peak demand by classification",
                    headline=" · ".join(class_peaks),
                    evidence=(
                        "; ".join(class_peak_evidence)
                        + " (both classes; selected dates and pickup zones)."
                    ),
                )
            )

    named_zones = pd.DataFrame()
    demand_leader = None
    revenue_leader = None
    if not zone_metrics.empty:
        active_zones = zone_metrics.loc[
            (zone_metrics["trips"] > 0) | (zone_metrics["revenue"] != 0)
        ]
        if not active_zones.empty:
            named_zones = _zone_labels(active_zones)
            demand_leader = named_zones.sort_values(
                ["trips", "pickup_zone_id"], ascending=[False, True]
            ).iloc[0]
            revenue_ranked = named_zones.sort_values(
                ["revenue", "pickup_zone_id"], ascending=[False, True]
            )
            revenue_leader = revenue_ranked.iloc[0]
            top_revenue_zones = revenue_ranked.head(3)
            insights.append(
                ExecutiveInsight(
                    title="Pickup-zone leaders",
                    headline=(
                        f"{demand_leader['zone_label']} leads demand with "
                        f"{int(demand_leader['trips']):,} trips; "
                        f"{revenue_leader['zone_label']} leads revenue at "
                        f"${float(revenue_leader['revenue']):,.2f}."
                    ),
                    evidence=(
                        "Rankings use the selected dates, pickup zones and "
                        f"{selected_classification} classification filter. "
                        "Top revenue zones: "
                        + "; ".join(
                            f"{row.zone_label}: ${float(row.revenue):,.2f}"
                            for row in top_revenue_zones.itertuples()
                        )
                        + "."
                    ),
                )
            )

    if int(total.get("trips", 0)) > 0:
        insights.append(
            ExecutiveInsight(
                title="CR-1 revenue composition",
                headline=(
                    f"Revenue difference: "
                    f"${float(total['revenue_difference']):,.2f}"
                ),
                evidence=(
                    f"Inclusive: ${float(total['inclusive_revenue']):,.2f} "
                    f"(SUM(total_amount)); exclusive: "
                    f"${float(total['exclusive_revenue']):,.2f} "
                    f"(SUM(fare_amount)). The difference is non-fare amount "
                    "and may include taxes, extras and recorded card tips; it is "
                    "not tolls alone."
                ),
            )
        )

    active_hours = hourly_totals.loc[hourly_totals["trips"] > 0]
    if not active_hours.empty:
        top_hours = active_hours.sort_values(
            ["trips", "pickup_hour"], ascending=[False, True]
        ).head(3)
        hour_labels = ", ".join(
            f"{int(row.pickup_hour):02d}:00" for row in top_hours.itertuples()
        )
        hour_evidence = "; ".join(
            f"{int(row.pickup_hour):02d}:00 — {int(row.trips):,} trips"
            for row in top_hours.itertuples()
        )
        recommendations.append(
            BusinessRecommendation(
                title="Schedule to observed peaks",
                action=f"Align pickup coverage with the busiest hours: {hour_labels}.",
                evidence=(
                    f"Top hours for the selected {selected_classification} view: "
                    f"{hour_evidence}."
                ),
            )
        )

    if not named_zones.empty:
        top_demand_zones = named_zones.sort_values(
            ["trips", "pickup_zone_id"], ascending=[False, True]
        ).head(3)
        recommendations.append(
            BusinessRecommendation(
                title="Prioritize high-demand zones",
                action="Focus dispatch planning on the highest-volume pickup zones.",
                evidence="; ".join(
                    f"{row.zone_label}: {int(row.trips):,} trips"
                    for row in top_demand_zones.itertuples()
                ),
            )
        )

        assert demand_leader is not None
        assert revenue_leader is not None
        if demand_leader["zone_label"] != revenue_leader["zone_label"]:
            recommendations.append(
                BusinessRecommendation(
                    title="Separate volume and revenue priorities",
                    action=(
                        f"Track demand at {demand_leader['zone_label']} separately "
                        f"from revenue at {revenue_leader['zone_label']}."
                    ),
                    evidence=(
                        f"{demand_leader['zone_label']} has the most trips "
                        f"({int(demand_leader['trips']):,}); "
                        f"{revenue_leader['zone_label']} has the highest revenue "
                        f"(${float(revenue_leader['revenue']):,.2f})."
                    ),
                )
            )

    return insights, recommendations[:3]


def _highlight_top_zones(row: pd.Series) -> list[str]:
    if row["Rank"] <= 3:
        style = "background-color: #E8F0FF; color: #14243A; font-weight: 600;"
        return [style] * len(row)
    return [""] * len(row)


def _compact(value: float, prefix: str = "") -> str:
    if not math.isfinite(value):
        return "N/A"
    sign = "-" if value < 0 else ""
    magnitude = abs(value)
    for scale, suffix in ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "K")):
        if magnitude >= scale:
            short_value = f"{magnitude / scale:.1f}".rstrip("0").rstrip(".")
            return f"{sign}{prefix}{short_value}{suffix}"
    if prefix:
        return f"{sign}{prefix}{magnitude:,.2f}"
    return f"{sign}{magnitude:,.0f}"


def _compact_count(value: int) -> str:
    return _compact(float(value))


def _compact_money(value: float) -> str:
    return _compact(float(value), prefix="$")


def _period_label(start: date, end: date) -> str:
    return f"{start:%b %d, %Y} – {end:%b %d, %Y}"


def _apply_styles() -> None:
    st.markdown(
        """
        <style>
        .stApp {
            background: #F5F7FB !important;
            color: #1E293B !important;
            color-scheme: light;
        }
        .block-container {
            max-width: 1540px;
            padding: 1.25rem clamp(1rem, 2vw, 2rem) 2rem;
        }
        .stApp h1, .stApp h2, .stApp h3, .stApp h4 {
            color: #14243A !important;
        }
        .stApp h2 { font-size: 1.45rem; margin: 1.35rem 0 .35rem; }
        .stApp h3 { font-size: 1.15rem; margin: 1.15rem 0 .3rem; }
        .stApp h4 { font-size: .98rem; margin: .9rem 0 .25rem; }
        .stApp [data-testid="stMarkdownContainer"] { color: #1E293B; }
        .stApp [data-testid="stCaptionContainer"] p {
            color: #64748B;
            font-size: .84rem;
            line-height: 1.45;
        }
        [data-testid="stSidebar"] {
            background: #14243A !important;
            color: #F8FAFC !important;
        }
        [data-testid="stSidebar"] h1,
        [data-testid="stSidebar"] h2,
        [data-testid="stSidebar"] h3,
        [data-testid="stSidebar"] h4,
        [data-testid="stSidebar"] label,
        [data-testid="stSidebar"] [data-testid="stMarkdownContainer"] p {
            color: #F8FAFC !important;
        }
        [data-testid="stSidebar"] [data-testid="stCaptionContainer"] p {
            color: #CBD5E1 !important;
        }
        [data-testid="stSidebar"] label {
            font-size: .88rem !important;
            font-weight: 600 !important;
            margin-bottom: .35rem !important;
        }
        [data-testid="stSidebar"] input,
        [data-testid="stSidebar"] [data-baseweb="select"] > div {
            background: #FFFFFF !important;
            color: #1E293B !important;
            border-color: #CBD5E1 !important;
        }
        [data-testid="stSidebar"] [data-baseweb="select"] span {
            color: #1E293B !important;
        }
        [data-testid="stSidebar"] [data-baseweb="tag"] {
            background: #DBEAFE !important;
            color: #14243A !important;
        }
        [data-testid="stSidebar"] button {
            color: #F8FAFC !important;
            background: #0D9488 !important;
            border: 1px solid #0D9488 !important;
            border-radius: 10px !important;
            font-weight: 700 !important;
            min-height: 2.7rem;
        }
        [data-testid="stSidebar"] button:hover {
            background: #0B766E !important;
            border-color: #0B766E !important;
        }
        [data-testid="stMetric"] {
            box-sizing: border-box;
            display: flex;
            flex-direction: column;
            justify-content: space-between;
            height: 158px;
            min-height: 158px;
            padding: 17px 19px;
            background: #FFFFFF;
            border: 1px solid #E2E8F0;
            border-radius: 14px;
            box-shadow: 0 3px 12px rgba(20, 36, 58, .055);
        }
        [data-testid="stMetricLabel"] {
            color: #64748B;
            font-size: .87rem;
            font-weight: 650;
            min-height: 1.3rem;
        }
        [data-testid="stMetricValue"] {
            color: #14243A;
            font-size: 1.65rem;
            font-variant-numeric: tabular-nums;
            line-height: 1.2;
        }
        [data-testid="stMetricDelta"] {
            min-height: 1.1rem;
            font-size: .76rem;
            line-height: 1.3;
            overflow-wrap: anywhere;
            white-space: normal;
        }
        [data-testid="stTabs"] [role="tab"] {
            color: #64748B !important;
            font-weight: 650;
            border-bottom: 3px solid transparent !important;
            border-radius: 8px 8px 0 0;
            font-size: .9rem;
            min-height: 3rem;
            padding: .72rem .95rem !important;
            white-space: nowrap;
        }
        [data-testid="stTabs"] [role="tablist"] {
            gap: .3rem;
        }
        [data-testid="stTabs"] [role="tab"]:hover {
            color: #14243A !important;
            background: #E8EEF7 !important;
        }
        [data-testid="stTabs"] [role="tab"][aria-selected="true"] {
            color: #14243A !important;
            background: #E8F0FF !important;
            border-bottom: 4px solid #2563EB !important;
            font-weight: 750;
        }
        [data-testid="stTabs"] [role="tab"]:focus-visible {
            outline: 2px solid #2563EB !important;
            outline-offset: 2px;
        }
        .fleet-hero {
            color: #FFFFFF; padding: 27px 32px; border-radius: 16px; margin: 8px 0 22px;
            background: #14243A; border-left: 5px solid #0D9488;
            box-shadow: 0 8px 20px rgba(20, 36, 58, .12);
        }
        .fleet-brand { color: #99F6E4; font-size: .82rem; font-weight: 750; letter-spacing: .12em; }
        .fleet-title { color: #FFFFFF; font-size: 2rem; font-weight: 760; margin: 6px 0 2px; }
        .fleet-subtitle { color: #CBD5E1; font-size: 1rem; margin-bottom: 17px; }
        .fleet-meta { display: flex; flex-wrap: wrap; gap: 9px; }
        .fleet-chip {
            border: 1px solid rgba(255,255,255,.22); border-radius: 9px;
            background: rgba(255,255,255,.07); color: #F8FAFC;
            padding: 8px 11px; font-size: .83rem;
        }
        .fleet-chip strong { color: #FFFFFF; margin-right: 5px; }
        .fleet-footer {
            margin-top: 28px; padding: 15px 4px; border-top: 1px solid #E2E8F0;
            color: #64748B; font-size: .8rem;
        }
        @media (max-width: 980px) {
            .block-container { padding-left: 1rem; padding-right: 1rem; }
            div[data-testid="stHorizontalBlock"] {
                flex-wrap: wrap !important;
                gap: .8rem !important;
            }
            div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] {
                flex: 1 1 calc(50% - .8rem) !important;
                min-width: calc(50% - .8rem) !important;
            }
        }
        @media (max-width: 640px) {
            .block-container { padding: .75rem .75rem 1.5rem; }
            div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] {
                flex: 1 1 100% !important;
                min-width: 100% !important;
            }
            .fleet-hero { padding: 22px 20px; }
            .fleet-title { font-size: 1.6rem; }
            [data-testid="stTabs"] [role="tablist"] {
                max-width: 100%;
                overflow-x: auto;
            }
            [data-testid="stTabs"] [role="tab"] {
                font-size: .8rem;
                padding: .65rem .7rem !important;
            }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _render_header(
    data_start: date,
    data_end: date,
    selected_start: date,
    selected_end: date,
) -> None:
    st.markdown(
        f"""
        <section class="fleet-hero">
          <div class="fleet-brand">FLEETSENSE · OAKHOLLOW STAFFING TRANSPORT</div>
          <div class="fleet-title">Operations Intelligence</div>
          <div class="fleet-subtitle">A clear view of trip demand, revenue and data quality.</div>
          <div class="fleet-meta">
            <span class="fleet-chip"><strong>Dataset coverage</strong>{_period_label(data_start, data_end)}</span>
            <span class="fleet-chip"><strong>Current view</strong>{_period_label(selected_start, selected_end)}</span>
            <span class="fleet-chip"><strong>Data source</strong>NYC TLC Yellow Taxi · validated Parquet · DuckDB</span>
          </div>
        </section>
        """,
        unsafe_allow_html=True,
    )


def _style_chart(figure, height: int = 390, left_margin: int = 24):
    figure.update_layout(
        height=height,
        autosize=True,
        margin={"l": left_margin, "r": 28, "t": 88, "b": 58},
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font={"family": "Arial, sans-serif", "color": DARK_TEXT, "size": 12},
        title_font={"color": NAVY, "size": 16},
        title={"x": 0.02, "xanchor": "left"},
        legend={
            "orientation": "h",
            "x": 1,
            "xanchor": "right",
            "y": 1.04,
            "yanchor": "bottom",
            "font": {"color": DARK_TEXT, "size": 11},
            "title": {"font": {"color": DARK_TEXT}},
        },
        hoverlabel={
            "bgcolor": NAVY,
            "font": {"color": "#FFFFFF", "size": 13},
            "align": "left",
        },
    )
    figure.update_xaxes(
        automargin=True,
        showgrid=True,
        gridcolor="#e8edf3",
        zeroline=False,
        title_font={"color": SECONDARY_TEXT, "size": 12},
        tickfont={"color": SECONDARY_TEXT, "size": 11},
    )
    figure.update_yaxes(
        automargin=True,
        showgrid=False,
        zeroline=False,
        title_font={"color": SECONDARY_TEXT, "size": 12},
        tickfont={"color": SECONDARY_TEXT, "size": 11},
    )
    return figure


def _show_chart(figure, alt_text: str) -> None:
    st.plotly_chart(
        figure,
        width="stretch",
        theme=None,
        alt=alt_text,
        config={"displaylogo": False, "responsive": True},
    )


def _render_quality_cards(
    summary: DataQualitySummary,
    demo_mode: bool = False,
) -> None:
    quality_value = (
        f"{summary.quality_percent:.2f}%"
        if summary.quality_percent is not None
        else "N/A"
    )
    raw_value = (
        _compact_count(summary.raw_records)
        if summary.raw_records is not None
        else "Unverified"
    )
    columns = st.columns(4)
    columns[0].metric(
        "Raw input records" if not demo_mode else "Raw input records (unverified)",
        raw_value,
        icon=":material/source:",
        help=(
            f"{summary.raw_records:,} rows in the raw Parquet files, verified against "
            "clean plus quarantined totals."
            if summary.raw_records is not None
            else "Hidden because the raw Parquet count could not be reconciled."
        ),
        border=True,
    )
    columns[1].metric(
        "Clean sample records" if demo_mode else "Clean records",
        _compact_count(summary.clean_records),
        icon=":material/check_circle:",
        help=(
            f"{summary.clean_records:,} sampled validated records."
            if demo_mode
            else f"{summary.clean_records:,} validated records in the clean dataset."
        ),
        border=True,
    )
    columns[2].metric(
        "Quarantined sample records" if demo_mode else "Quarantined records",
        _compact_count(summary.quarantined_records),
        icon=":material/report:",
        help=(
            f"{summary.quarantined_records:,} sampled records rejected by validation."
            if demo_mode
            else f"{summary.quarantined_records:,} records rejected by pipeline validation."
        ),
        border=True,
    )
    columns[3].metric(
        "Sample data quality" if demo_mode else "Overall data quality",
        quality_value,
        icon=":material/verified:",
        help=(
            "Sampled clean records divided by sampled clean plus quarantined records."
            if demo_mode
            else "Clean records divided by clean plus quarantined records, using the full pipeline report."
        ),
        border=True,
    )


def _render_executive_insights(
    total: pd.Series,
    class_metrics: pd.DataFrame,
    zone_metrics: pd.DataFrame,
    hourly_totals: pd.DataFrame,
    hourly_by_type: pd.DataFrame,
    selected_classification: str,
) -> None:
    insights, recommendations = _executive_business_insights(
        total,
        class_metrics,
        zone_metrics,
        hourly_totals,
        hourly_by_type,
        selected_classification,
    )
    st.markdown("### Executive Business Insights")
    st.caption(
        "Findings use the selected dates and pickup zones. Business/Personal mix "
        "and peak comparisons intentionally include both classes; zone rankings, "
        "recommendation timing and CR-1 follow the selected classification. "
        "No prior-period change is inferred."
    )

    if not insights:
        st.info("No executive insights are available for this filtered selection.")
    else:
        for offset in range(0, len(insights), 2):
            columns = st.columns(2)
            for column, insight in zip(columns, insights[offset : offset + 2]):
                with column:
                    with st.container(border=True):
                        st.markdown(f"#### {insight.title}")
                        st.write(insight.headline)
                        st.caption(insight.evidence)

    if recommendations:
        st.markdown("#### Evidence-based recommendations")
        columns = st.columns(len(recommendations))
        for column, recommendation in zip(columns, recommendations):
            with column:
                with st.container(border=True):
                    st.markdown(f"**{recommendation.title}**")
                    st.write(recommendation.action)
                    st.caption(f"Evidence: {recommendation.evidence}")
    elif insights:
        st.info(
            "There is not enough distinct demand or zone evidence to support "
            "a recommendation for this selection."
        )


def _trip_count_delta(
    count: int,
    share: float | None,
    demo_mode: bool,
) -> str:
    count_label = "sample trips" if demo_mode else "exact trips"
    result = f"{count:,} {count_label}"
    if share is not None:
        result += f" · {share:.1f}% of selected"
    return result


def main() -> None:
    st.set_page_config(
        page_title="FleetSense | Operations Intelligence",
        page_icon=":material/local_taxi:",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    _apply_styles()
    data_mode = _configured_data_mode()
    paths = _data_paths_for_mode(data_mode)
    st.session_state["fleet_data_mode"] = data_mode
    if paths.is_demo:
        st.warning(
            "**DEMO / SAMPLED DATA** — Displayed trip and revenue totals are "
            "sample totals, not population estimates. Quality and quarantine "
            "statistics are sample-derived; raw-data reconciliation is unavailable.",
            icon=":material/info:",
        )

    try:
        con = _connection(data_mode)
        data_start, data_end_exclusive = _reporting_period(con)
        zones = _zone_lookup()
    except (duckdb.Error, OSError, ValueError) as exc:
        st.error("Could not load FleetSense data. Confirm the clean Parquet files and taxi zone lookup are available.")
        st.exception(exc)
        return

    if zones.empty:
        st.error("The taxi zone lookup contains no zones.")
        return

    data_end = data_end_exclusive - timedelta(days=1)
    zone_names = {
        int(row.LocationID): f"{row.Zone} ({row.Borough}) · {int(row.LocationID)}"
        for row in zones.itertuples(index=False)
    }
    st.session_state.setdefault("start_date", data_start)
    st.session_state.setdefault("end_date", data_end)
    st.session_state.setdefault("pickup_zones", [])
    st.session_state.setdefault("trip_classification", "All")

    with st.sidebar:
        st.markdown("## FleetSense")
        st.caption("Operations analytics")
        st.markdown("### Filters")
        st.caption("Refine the reporting window and trip segments.")
        st.markdown("#### Reporting period")
        start_date = st.date_input(
            "Start date",
            min_value=data_start,
            max_value=data_end,
            key="start_date",
        )
        end_date = st.date_input(
            "End date (inclusive)",
            min_value=data_start,
            max_value=data_end,
            key="end_date",
            help="The selected end date is included in the report.",
        )
        st.markdown("#### Trip segments")
        selected_zone_ids = st.multiselect(
            "Pickup zones",
            options=zones["LocationID"].astype(int).tolist(),
            format_func=lambda zone_id: zone_names[int(zone_id)],
            placeholder="All pickup zones",
            help="Leave empty to include all pickup zones.",
            key="pickup_zones",
        )
        selected_classification = st.selectbox(
            "Trip classification",
            options=CLASSIFICATION_OPTIONS,
            help="This filter applies to KPIs, zone rankings, total hourly demand and CR-1.",
            key="trip_classification",
        )
        st.divider()
        st.button(
            "Clear filters",
            key="clear_filters",
            type="secondary",
            icon=":material/filter_alt_off:",
            width="stretch",
            on_click=_reset_filters,
            args=(data_start, data_end),
        )
        st.divider()
        st.caption(
            "Class comparisons show both Business and Personal trips by design. "
            + (
                "Data quality shows sample-derived totals in demo mode."
                if paths.is_demo
                else "Data quality shows full-period pipeline totals."
            )
        )

    if start_date > end_date:
        st.warning("Start date must be on or before the end date.")
        return

    _render_header(data_start, data_end, start_date, end_date)
    zone_ids = tuple(sorted(int(zone_id) for zone_id in selected_zone_ids)) or None
    trip_type = None if selected_classification == "All" else selected_classification
    start = start_date
    end = _end_exclusive(end_date)

    try:
        with st.spinner("Computing filtered operations metrics..."):
            overall = _metrics(con, (), start, end, zone_ids, trip_type)
            class_metrics = _metrics(
                con, ("trip_type",), start, end, zone_ids, None
            )
            zone_metrics = _metrics(
                con, ZONE_GROUPS, start, end, zone_ids, trip_type
            )
            hourly_by_type = _metrics(
                con, ("pickup_hour", "trip_type"), start, end, zone_ids, None
            )
    except (duckdb.Error, ValueError) as exc:
        st.error("Could not compute dashboard metrics for the selected filters.")
        st.exception(exc)
        return

    if overall.empty:
        st.error("The metrics layer returned no overall result for the selected filters.")
        return

    try:
        quality_summary = _load_data_quality(
            con,
            output_dir=paths.output_dir,
            raw_dir=paths.raw_dir,
            demo_mode=paths.is_demo,
        )
        quality_error = None
    except (OSError, ValueError) as exc:
        quality_summary = None
        quality_error = exc

    total = overall.iloc[0]
    business_trips = _selected_class_count(
        class_metrics, "Business", selected_classification
    )
    personal_trips = _selected_class_count(
        class_metrics, "Personal", selected_classification
    )
    business_share = _percentage_contribution(
        business_trips, int(total.trips)
    )
    personal_share = _percentage_contribution(
        personal_trips, int(total.trips)
    )
    hourly_totals, hourly_classes = _hourly_profiles(
        hourly_by_type, selected_classification
    )
    tabs = st.tabs(
        [
            "Executive Overview",
            "Zone Analytics",
            "Hourly Demand",
            "Revenue Intelligence",
            "Data Quality",
        ]
    )

    with tabs[0]:
        st.subheader("Executive Overview")
        st.caption(
            "A filtered snapshot of demand and revenue. Business and Personal cards "
            "show zero when the classification filter excludes that class. Their "
            "shares are calculated from the selected trip total."
        )
        kpis = st.columns(4)
        kpis[0].metric(
            "Total trips",
            _compact_count(int(total.trips)),
            delta=(
                f"{int(total.trips):,} sample trips"
                if paths.is_demo
                else f"{int(total.trips):,} exact trips"
            ),
            delta_color="off",
            delta_arrow="off",
            icon=":material/local_taxi:",
            help=f"{int(total.trips):,} trips in the current selection.",
            border=True,
        )
        kpis[1].metric(
            "Total revenue",
            _compact_money(float(total.revenue)),
            delta=(
                f"Sample total: ${float(total.revenue):,.2f}"
                if paths.is_demo
                else f"Exact: ${float(total.revenue):,.2f}"
            ),
            delta_color="off",
            delta_arrow="off",
            icon=":material/payments:",
            help=f"${float(total.revenue):,.2f} in the current selection.",
            border=True,
        )
        kpis[2].metric(
            "Business trips",
            _compact_count(business_trips),
            delta=_trip_count_delta(
                business_trips,
                business_share,
                paths.is_demo,
            ),
            delta_color="off",
            delta_arrow="off",
            icon=":material/business_center:",
            help=f"{business_trips:,} Business trips within the selected filters.",
            border=True,
        )
        kpis[3].metric(
            "Personal trips",
            _compact_count(personal_trips),
            delta=_trip_count_delta(
                personal_trips,
                personal_share,
                paths.is_demo,
            ),
            delta_color="off",
            delta_arrow="off",
            icon=":material/person:",
            help=f"{personal_trips:,} Personal trips within the selected filters.",
            border=True,
        )

        _render_executive_insights(
            total,
            class_metrics,
            zone_metrics,
            hourly_totals,
            hourly_by_type,
            selected_classification,
        )
        st.divider()
        st.markdown("### Business vs Personal")
        st.caption(
            "This comparison intentionally includes both classifications regardless "
            "of the classification selector; selected dates and pickup zones still apply."
        )
        if int(class_metrics["trips"].sum()) == 0:
            st.info("No trips match the selected date and pickup-zone filters.")
        else:
            class_plot = class_metrics.assign(
                trip_type=pd.Categorical(
                    class_metrics["trip_type"],
                    categories=TRIP_TYPES,
                    ordered=True,
                )
            ).sort_values("trip_type")
            charts = st.columns(2)
            with charts[0]:
                trips_chart = px.bar(
                    class_plot,
                    x="trip_type",
                    y="trips",
                    color="trip_type",
                    color_discrete_map=METRIC_COLORS,
                    labels={"trip_type": "Classification", "trips": "Trips"},
                    title="Trip demand by classification",
                    category_orders={"trip_type": list(TRIP_TYPES)},
                )
                trips_chart.update_traces(
                    hovertemplate="<b>%{x}</b><br>Trips: %{y:,.0f}<extra></extra>"
                )
                trips_chart.update_yaxes(title_text="Trip count", tickformat=",.0f")
                _show_chart(
                    _style_chart(trips_chart),
                    "Business and Personal trip counts for selected dates and zones.",
                )
            with charts[1]:
                revenue_chart = px.bar(
                    class_plot,
                    x="trip_type",
                    y="revenue",
                    color="trip_type",
                    color_discrete_map=METRIC_COLORS,
                    labels={"trip_type": "Classification", "revenue": "Revenue (USD)"},
                    title="Revenue by classification",
                    category_orders={"trip_type": list(TRIP_TYPES)},
                )
                revenue_chart.update_traces(
                    hovertemplate="<b>%{x}</b><br>Revenue: $%{y:,.2f}<extra></extra>"
                )
                revenue_chart.update_yaxes(title_text="Revenue (USD)", tickformat="$,.2s")
                _show_chart(
                    _style_chart(revenue_chart),
                    "Revenue by Business and Personal classification for selected dates and zones.",
                )

    with tabs[1]:
        st.subheader("Zone Analytics")
        st.caption(
            "Ranked pickup zones use the current date, zone and classification filters. "
            "Leave the zone filter empty to compare all zones."
        )
        if zone_metrics.empty:
            st.info("No pickup-zone results match the selected filters.")
        else:
            zone_plot = _zone_labels(zone_metrics)
            top_by_trips = zone_plot.nlargest(10, "trips").sort_values("trips")
            top_by_revenue = zone_plot.nlargest(10, "revenue").sort_values("revenue")
            charts = st.columns(2)
            with charts[0]:
                trips_by_zone = px.bar(
                    top_by_trips,
                    x="trips",
                    y="zone_label",
                    orientation="h",
                    color_discrete_sequence=[BLUE],
                    labels={"trips": "Trips", "zone_label": "Pickup zone"},
                    title="Top pickup zones by trips",
                )
                trips_by_zone.update_traces(
                    hovertemplate="<b>%{y}</b><br>Trips: %{x:,.0f}<extra></extra>"
                )
                trips_by_zone.update_xaxes(title_text="Trip count", tickformat=",.0f")
                trips_by_zone.update_yaxes(categoryorder="total ascending")
                _show_chart(
                    _style_chart(trips_by_zone, height=440, left_margin=170),
                    "Horizontal ranking of the ten pickup zones with the most trips.",
                )
            with charts[1]:
                revenue_by_zone = px.bar(
                    top_by_revenue,
                    x="revenue",
                    y="zone_label",
                    orientation="h",
                    color_discrete_sequence=[TEAL],
                    labels={"revenue": "Revenue (USD)", "zone_label": "Pickup zone"},
                    title="Top pickup zones by revenue",
                )
                revenue_by_zone.update_traces(
                    hovertemplate="<b>%{y}</b><br>Revenue: $%{x:,.2f}<extra></extra>"
                )
                revenue_by_zone.update_xaxes(
                    title_text="Revenue (USD)", tickformat="$,.2s"
                )
                revenue_by_zone.update_yaxes(categoryorder="total ascending")
                _show_chart(
                    _style_chart(revenue_by_zone, height=440, left_margin=170),
                    "Horizontal ranking of pickup zones by centrally calculated revenue.",
                )
            st.markdown("#### Pickup-zone leaderboard")
            st.caption(
                "Top 15 zones ranked by trip demand; the first three rows are highlighted. "
                "Revenue and average fare are returned by the centralized metrics layer."
            )
            zone_table = _ranked_zone_table(zone_metrics)
            st.dataframe(
                zone_table.style.apply(_highlight_top_zones, axis=1),
                hide_index=True,
                width="stretch",
                height=500,
                column_config={
                    "Rank": st.column_config.NumberColumn(
                        format="localized", width="small"
                    ),
                    "Pickup zone": st.column_config.TextColumn(width="large"),
                    "Borough": st.column_config.TextColumn(width="medium"),
                    "Trips": st.column_config.NumberColumn(format="localized"),
                    "Revenue": st.column_config.NumberColumn(format="$%.2f"),
                    "Average fare": st.column_config.NumberColumn(format="$%.2f"),
                },
            )

    with tabs[2]:
        st.subheader("Hourly Demand")
        st.caption(
            "The hourly total follows the classification filter. The Business vs Personal "
            "line comparison intentionally shows both classifications."
        )
        if int(total.trips) == 0:
            st.info("No hourly demand matches the selected date, zone and classification filters.")
        else:
            charts = st.columns(2)
            with charts[0]:
                hourly_chart = px.line(
                    hourly_totals,
                    x="pickup_hour",
                    y="trips",
                    markers=True,
                    labels={"pickup_hour": "Pickup hour", "trips": "Trips"},
                    title="Trips by pickup hour",
                    color_discrete_sequence=[BLUE],
                )
                hourly_chart.update_traces(
                    line={"width": 3},
                    marker={"size": 7},
                    hovertemplate="Pickup hour: %{x:02.0f}:00<br>Trips: %{y:,.0f}<extra></extra>",
                )
                hourly_chart.update_xaxes(
                    title_text="Pickup hour",
                    tickmode="array",
                    tickvals=list(range(24)),
                    ticktext=[f"{hour:02d}:00" for hour in range(24)],
                    range=[0, 23],
                )
                hourly_chart.update_yaxes(title_text="Trip count", tickformat=",.0f")
                _show_chart(
                    _style_chart(hourly_chart),
                    "Hourly trip demand from 00:00 through 23:00 for the selected classification.",
                )
            with charts[1]:
                hourly_class_chart = px.line(
                    hourly_classes,
                    x="pickup_hour",
                    y=list(TRIP_TYPES),
                    markers=True,
                    color_discrete_map=METRIC_COLORS,
                    labels={
                        "pickup_hour": "Pickup hour",
                        "value": "Trips",
                        "variable": "Classification",
                    },
                    title="Hourly demand by classification",
                )
                hourly_class_chart.update_traces(
                    line={"width": 3},
                    marker={"size": 7},
                    hovertemplate="%{fullData.name}<br>Pickup hour: %{x:02.0f}:00<br>Trips: %{y:,.0f}<extra></extra>",
                )
                hourly_class_chart.update_xaxes(
                    title_text="Pickup hour",
                    tickmode="array",
                    tickvals=list(range(24)),
                    ticktext=[f"{hour:02d}:00" for hour in range(24)],
                    range=[0, 23],
                )
                hourly_class_chart.update_yaxes(title_text="Trip count", tickformat=",.0f")
                _show_chart(
                    _style_chart(hourly_class_chart),
                    "Business and Personal demand by pickup hour for the selected dates and zones.",
                )

    with tabs[3]:
        st.subheader("Revenue Intelligence · CR-1")
        st.caption(
            "All figures use the selected dates, pickup zones and classification, "
            "and come directly from the centralized metrics layer."
        )
        revenue_cards = st.columns(3)
        revenue_cards[0].metric(
            "Inclusive revenue",
            _compact_money(float(total.inclusive_revenue)),
            icon=":material/receipt_long:",
            help=f"${float(total.inclusive_revenue):,.2f} · SUM(total_amount).",
            border=True,
        )
        revenue_cards[1].metric(
            "Exclusive revenue",
            _compact_money(float(total.exclusive_revenue)),
            icon=":material/price_check:",
            help=f"${float(total.exclusive_revenue):,.2f} · SUM(fare_amount).",
            border=True,
        )
        revenue_cards[2].metric(
            "Revenue difference",
            _compact_money(float(total.revenue_difference)),
            icon=":material/difference:",
            help=(
                f"${float(total.revenue_difference):,.2f} · inclusive revenue "
                "minus exclusive revenue."
            ),
            border=True,
        )
        st.info(
            "Revenue difference is the non-fare amount (inclusive minus exclusive). "
            "It may include taxes, extras and recorded card tips; it is not tolls alone."
        )
        if zone_metrics.empty:
            st.info("No per-zone CR-1 results match the selected filters.")
        else:
            zone_cr1 = _zone_labels(zone_metrics).sort_values(
                "inclusive_revenue", ascending=False
            )
            top_cr1 = zone_cr1.head(10)
            cr1_chart_data = top_cr1.melt(
                id_vars="zone_label",
                value_vars=["inclusive_revenue", "exclusive_revenue"],
                var_name="revenue_type",
                value_name="amount",
            )
            cr1_chart_data["revenue_type"] = cr1_chart_data["revenue_type"].replace(
                {
                    "inclusive_revenue": "Inclusive revenue",
                    "exclusive_revenue": "Exclusive revenue",
                }
            )
            cr1_chart = px.bar(
                cr1_chart_data,
                x="amount",
                y="zone_label",
                color="revenue_type",
                barmode="group",
                orientation="h",
                color_discrete_map=REVENUE_COLORS,
                labels={
                    "amount": "Revenue (USD)",
                    "zone_label": "Pickup zone",
                    "revenue_type": "Measure",
                },
                title="Inclusive vs exclusive revenue · top 10 zones",
            )
            cr1_chart.update_traces(
                hovertemplate="<b>%{y}</b><br>%{fullData.name}: $%{x:,.2f}<extra></extra>"
            )
            cr1_chart.update_xaxes(title_text="Revenue (USD)", tickformat="$,.2s")
            cr1_chart.update_yaxes(categoryorder="total ascending")
            _show_chart(
                _style_chart(cr1_chart, height=480, left_margin=170),
                "Per-zone comparison of inclusive and exclusive revenue for the top ten zones.",
            )
            st.markdown("#### Per-zone CR-1 detail")
            st.dataframe(
                zone_cr1[
                    [
                        "pickup_zone_id",
                        "pickup_borough",
                        "pickup_zone",
                        "inclusive_revenue",
                        "exclusive_revenue",
                        "revenue_difference",
                    ]
                ].rename(
                    columns={
                        "pickup_zone_id": "Zone ID",
                        "pickup_borough": "Borough",
                        "pickup_zone": "Pickup zone",
                        "inclusive_revenue": "Inclusive revenue",
                        "exclusive_revenue": "Exclusive revenue",
                        "revenue_difference": "Revenue difference",
                    }
                ),
                hide_index=True,
                width="stretch",
                column_config={
                    "Inclusive revenue": st.column_config.NumberColumn(format="$%.2f"),
                    "Exclusive revenue": st.column_config.NumberColumn(format="$%.2f"),
                    "Revenue difference": st.column_config.NumberColumn(format="$%.2f"),
                },
            )

    with tabs[4]:
        st.subheader("Data Quality")
        st.caption(
            (
                "Demo quality and quarantine statistics are derived from sampled "
                "records. Raw files are excluded, so source raw-row reconciliation "
                "is unavailable."
            )
            if paths.is_demo
            else (
                "Pipeline validation totals for the full dataset coverage, independent of "
                "dashboard date, zone and classification filters. Clean and quarantined counts "
                "come from the existing generated reports; raw input is displayed only when its "
                "Parquet count reconciles with those validated totals."
            )
        )
        if quality_summary is None:
            st.warning("The pipeline quality reports could not be loaded.")
            st.exception(quality_error)
        else:
            _render_quality_cards(quality_summary, demo_mode=paths.is_demo)
            if quality_summary.raw_count_issue:
                st.warning(
                    "Raw input records are shown as Unverified because "
                    f"{quality_summary.raw_count_issue}"
                )
            else:
                st.success(
                    f"Verified row reconciliation: {quality_summary.raw_records:,} raw = "
                    f"{quality_summary.clean_records:,} clean + "
                    f"{quality_summary.quarantined_records:,} quarantined."
                )
            st.caption(
                "Overall data quality is calculated as clean records divided by clean "
                "plus quarantined records."
            )
            if quality_summary.quarantine_reasons.empty:
                st.success("The quarantine report contains no rejected records.")
            else:
                st.markdown("#### Quarantine reasons")
                st.caption(
                    f"{quality_summary.quarantined_records:,} quarantined rows grouped "
                    "by the validation reason recorded by the pipeline."
                )
                reasons_chart = px.bar(
                    quality_summary.quarantine_reasons.sort_values("rows"),
                    x="rows",
                    y="reason_code",
                    orientation="h",
                    color_discrete_sequence=["#C27642"],
                    labels={"rows": "Quarantined records", "reason_code": "Reason"},
                    title="Rejected rows by reason",
                )
                reasons_chart.update_traces(
                    hovertemplate="<b>%{y}</b><br>Records: %{x:,.0f}<extra></extra>"
                )
                reasons_chart.update_xaxes(
                    title_text="Quarantined record count", tickformat=",.0f"
                )
                reasons_chart.update_yaxes(categoryorder="total ascending")
                _show_chart(
                    _style_chart(reasons_chart, height=380, left_margin=175),
                    "Quarantined record totals by validation reason from the generated report.",
                )
                st.dataframe(
                    quality_summary.quarantine_reasons.rename(
                        columns={
                            "reason_code": "Validation reason",
                            "rows": "Quarantined records",
                        }
                    ),
                    hide_index=True,
                    width="stretch",
                )
        st.caption(
            (
                "Report sources: data/demo/metrics/metrics_overall.csv and "
                "data/demo/metrics/quarantine_summary.csv (sample-derived)."
            )
            if paths.is_demo
            else (
                "Report sources: data/processed/metrics/metrics_overall.csv and "
                "data/processed/metrics/quarantine_summary.csv."
            )
        )

    st.markdown(
        f"""
        <div class="fleet-footer">
          FleetSense Operations Intelligence · Oakhollow Staffing Transport ·
          NYC TLC Yellow Taxi · Coverage {_period_label(data_start, data_end)} ·
          Metrics sourced from DuckDB over validated clean Parquet.
        </div>
        """,
        unsafe_allow_html=True,
    )


if __name__ == "__main__":
    main()
