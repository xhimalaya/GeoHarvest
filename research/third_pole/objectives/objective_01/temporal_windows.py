"""Multi-Scale Historical Event Reconstruction Engine (Objective 1 — Section 7).

Constructs the 11 nested pre-/during-/post-event temporal windows (-180d down to -1h,
during, and post-event) for any historical event, pairs matched non-event control
periods, specifies derived statistical/physical operators, and enforces strict
forecast-issue-time (T_0) anti-leakage checks.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Dict, List

from research.third_pole.schemas import DataSourceSchema, HistoricalEventSchema


@dataclass(frozen=True)
class ReconstructionWindowSpec:
    window_id: str
    label: str
    offset_start: timedelta
    offset_end: timedelta
    scientific_investigation: str
    recommended_cadence: str


# Exact 11-window specification from Section 7 of the Thesis Research Framework
MULTI_SCALE_WINDOW_SPECS: List[ReconstructionWindowSpec] = [
    ReconstructionWindowSpec(
        "W01_180D", "180 days before", timedelta(days=-180), timedelta(days=-90),
        "Long-term seasonal anomalies (winter/spring snowpack SWE buildup, ENSO/WD background)", "daily",
    ),
    ReconstructionWindowSpec(
        "W02_90D", "90 days before", timedelta(days=-90), timedelta(days=-30),
        "Regional climatic conditions (plateau heating, snowline retreat, soil thermal memory)", "daily",
    ),
    ReconstructionWindowSpec(
        "W03_30D", "30 days before", timedelta(days=-30), timedelta(days=-15),
        "Atmospheric and hydrological anomalies (SPI_30d, antecedent snowmelt, freezing-level trend)", "6-hourly / daily",
    ),
    ReconstructionWindowSpec(
        "W04_15D", "15 days before", timedelta(days=-15), timedelta(days=-7),
        "Weather regime development (subtropical jet shifts, monsoon trough / blocking ridges)", "3-hourly / 6-hourly",
    ),
    ReconstructionWindowSpec(
        "W05_7D", "7 days before", timedelta(days=-7), timedelta(hours=-72),
        "Synoptic weather systems & 7-day Antecedent Precipitation Index (API_7d, Z500 trough)", "hourly / 3-hourly",
    ),
    ReconstructionWindowSpec(
        "W06_72H", "72 hours before", timedelta(hours=-72), timedelta(hours=-24),
        "Moisture transport corridors (IVT / F_q), pressure falls, and soil saturation priming", "hourly",
    ),
    ReconstructionWindowSpec(
        "W07_24H", "24 hours before", timedelta(hours=-24), timedelta(hours=-6),
        "Local environmental precursors (TCWV surge, CAPE buildup, moisture flux convergence)", "hourly / 30-min",
    ),
    ReconstructionWindowSpec(
        "W08_6H", "6 hours before", timedelta(hours=-6), timedelta(hours=-1),
        "Immediate physical precursors (CIN erosion, terrain uplift w_terrain, cloud-top cooling)", "hourly / 30-min",
    ),
    ReconstructionWindowSpec(
        "W09_1H", "1 hour before", timedelta(hours=-1), timedelta(hours=0),
        "Event initiation conditions (wet-bulb phase P_snow, convective burst onset, initial stage)", "30-min / hourly",
    ),
    ReconstructionWindowSpec(
        "W10_DURING", "During event", timedelta(hours=0), timedelta(hours=0),
        "Event evolution, peak intensity, overland runoff Q_surf, and hydrograph rising limb R_Q", "30-min / hourly",
    ),
    ReconstructionWindowSpec(
        "W11_AFTER", "After event (+72h)", timedelta(hours=0), timedelta(hours=72),
        "Environmental response, hydrograph recession, snow-cover / lake scar validation", "hourly / daily",
    ),
]

DERIVED_FEATURE_OPERATORS: List[str] = [
    "climatological_anomaly",
    "rate_of_change",
    "temporal_variability_std_iqr",
    "cumulative_integral",
    "lagged_cross_correlation",
    "spatial_catchment_distribution",
]


def build_event_reconstruction_schedule(event: HistoricalEventSchema) -> List[Dict[str, object]]:
    """Materialize concrete UTC start/end timestamps across all 11 investigation windows for `event`."""
    t_onset = event.start_time
    t_end = event.end_time
    schedule: List[Dict[str, object]] = []

    for spec in MULTI_SCALE_WINDOW_SPECS:
        if spec.window_id == "W10_DURING":
            w_start = t_onset
            w_end = max(t_end, t_onset + timedelta(hours=1))
        elif spec.window_id == "W11_AFTER":
            w_start = t_end
            w_end = t_end + spec.offset_end
        else:
            w_start = t_onset + spec.offset_start
            w_end = t_onset + spec.offset_end

        schedule.append(
            {
                "window_id": spec.window_id,
                "label": spec.label,
                "start_utc": w_start.isoformat(),
                "end_utc": w_end.isoformat(),
                "duration_hours": round((w_end - w_start).total_seconds() / 3600.0, 2),
                "scientific_investigation": spec.scientific_investigation,
                "recommended_cadence": spec.recommended_cadence,
                "feature_operators": DERIVED_FEATURE_OPERATORS,
            }
        )
    return schedule


def validate_no_future_leakage(
    source: DataSourceSchema,
    data_valid_time: datetime,
    forecast_issue_time: datetime,
    mode: str = "operational_forecast_eval",
) -> bool:
    """Enforce Section 6 anti-leakage law.

    - In `historical_reconstruction` mode (Objective 1 diagnostic case studies), reanalysis
      at any timestamp is permitted to understand physical event genesis.
    - In `operational_forecast_eval` mode (Objective 4/5/6 real-world forecasting), any observation
      or reanalysis valid AFTER `forecast_issue_time` (`data_valid_time > forecast_issue_time`)
      is strictly REJECTED unless `source.origin_class == 'forecast'` and its initialization
      was `<= forecast_issue_time`, or `source.origin_class == 'static_reference'`.
    """
    if mode == "historical_reconstruction":
        return True
    if source.origin_class == "static_reference":
        return True
    if data_valid_time <= forecast_issue_time:
        return source.issue_time_forecast_safe or source.origin_class in {
            "in_situ", "satellite_observation", "satellite_derived", "reanalysis", "blended_estimate"
        }
    # For valid times strictly in the future (t > T_0), ONLY archived/live forecast models are allowed
    return source.origin_class == "forecast" and source.issue_time_forecast_safe
