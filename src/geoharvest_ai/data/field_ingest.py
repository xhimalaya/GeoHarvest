"""Deterministic, stateless field & physical observation ingestion, standardization, and QC.

Supports all 8 Ladakh/Third Pole field instrument categories across CSV, TXT (delimited or
line-by-line notes), and labelled free-text paste inputs. Pure Python + Pydantic v2 only
(zero LLM calls, zero mutable global state, strict CF/SI unit & ISO-8601 UTC normalization).
"""

from __future__ import annotations

import csv
import io
import math
import re
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field

from geoharvest_ai.neurons.sensor_qc import PHYSICAL_BOUNDS

InstrumentType = Literal[
    "aws",
    "snow_survey",
    "water_sensor",
    "air_quality",
    "ceilometer",
    "radiation_sensor",
    "ground_thermal",
    "gps",
]

FieldInputFormat = Literal["auto", "csv", "txt", "labelled_text"]
DetectedFormat = Literal["csv", "txt", "labelled_text"]
ObservationQCStatus = Literal["valid", "warning", "invalid"]

IGNORE_COLUMN_SENTINEL = "__ignore__"


class ParameterSpec(BaseModel):
    """Canonical physical parameter specification aligned with CF/SI conventions."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    canonical_name: str = Field(min_length=1)
    instrument_types: tuple[InstrumentType, ...]
    canonical_unit: str = Field(min_length=1)
    valid_range: tuple[float | None, float | None]
    is_categorical: bool = False
    is_coordinate: bool = False


def _bound(
    name: str, fallback: tuple[float | None, float | None]
) -> tuple[float | None, float | None]:
    """Reuse Phase 1/2 PHYSICAL_BOUNDS lower/upper constraints where available."""
    base = PHYSICAL_BOUNDS.get(name)
    if base is None:
        return fallback
    low = base[0] if base[0] is not None else fallback[0]
    high = base[1] if base[1] is not None else fallback[1]
    return (low, high)


CANONICAL_PARAMETERS: Mapping[str, ParameterSpec] = {
    # 1. aws
    "air_temp_c": ParameterSpec(
        canonical_name="air_temp_c",
        instrument_types=("aws",),
        canonical_unit="°C",
        valid_range=_bound("air_temp_c", (-65.0, 55.0)),
    ),
    "rh_pct": ParameterSpec(
        canonical_name="rh_pct",
        instrument_types=("aws",),
        canonical_unit="%",
        valid_range=_bound("rh_pct", (0.0, 100.0)),
    ),
    "pressure_hpa": ParameterSpec(
        canonical_name="pressure_hpa",
        instrument_types=("aws",),
        canonical_unit="hPa",
        valid_range=(300.0, 1100.0),
    ),
    "wind_ms": ParameterSpec(
        canonical_name="wind_ms",
        instrument_types=("aws",),
        canonical_unit="m/s",
        valid_range=_bound("wind_ms", (0.0, 60.0)),
    ),
    "precip_mm": ParameterSpec(
        canonical_name="precip_mm",
        instrument_types=("aws",),
        canonical_unit="mm",
        valid_range=_bound("precip_mm", (0.0, 1500.0)),
    ),
    # 2. snow_survey
    "snow_depth_cm": ParameterSpec(
        canonical_name="snow_depth_cm",
        instrument_types=("snow_survey",),
        canonical_unit="cm",
        valid_range=(0.0, 1500.0),
    ),
    "snow_presence": ParameterSpec(
        canonical_name="snow_presence",
        instrument_types=("snow_survey",),
        canonical_unit="category",
        valid_range=(0.0, 1.0),
        is_categorical=True,
    ),
    "snow_cover_pct": ParameterSpec(
        canonical_name="snow_cover_pct",
        instrument_types=("snow_survey",),
        canonical_unit="%",
        valid_range=_bound("snow_cover_pct", (0.0, 100.0)),
    ),
    # 3. water_sensor
    "stream_discharge_m3s": ParameterSpec(
        canonical_name="stream_discharge_m3s",
        instrument_types=("water_sensor",),
        canonical_unit="m³/s",
        valid_range=(0.0, 50000.0),
    ),
    "water_level_m": ParameterSpec(
        canonical_name="water_level_m",
        instrument_types=("water_sensor",),
        canonical_unit="m",
        valid_range=(0.0, 100.0),
    ),
    "water_temp_c": ParameterSpec(
        canonical_name="water_temp_c",
        instrument_types=("water_sensor",),
        canonical_unit="°C",
        valid_range=(-2.0, 50.0),
    ),
    # 4. air_quality
    "pm25_ugm3": ParameterSpec(
        canonical_name="pm25_ugm3",
        instrument_types=("air_quality",),
        canonical_unit="µg/m³",
        valid_range=(0.0, 2000.0),
    ),
    # 5. ceilometer
    "cloud_base_height_m": ParameterSpec(
        canonical_name="cloud_base_height_m",
        instrument_types=("ceilometer",),
        canonical_unit="m",
        valid_range=(0.0, 20000.0),
    ),
    # 6. radiation_sensor
    "solar_rad_wm2": ParameterSpec(
        canonical_name="solar_rad_wm2",
        instrument_types=("radiation_sensor",),
        canonical_unit="W/m²",
        valid_range=_bound("solar_rad_wm2", (0.0, 1400.0)),
    ),
    # 7. ground_thermal
    "lst_c": ParameterSpec(
        canonical_name="lst_c",
        instrument_types=("ground_thermal",),
        canonical_unit="°C",
        valid_range=_bound("lst_c", (-75.0, 70.0)),
    ),
    "soil_temp_c": ParameterSpec(
        canonical_name="soil_temp_c",
        instrument_types=("ground_thermal",),
        canonical_unit="°C",
        valid_range=(-50.0, 65.0),
    ),
    # 8. gps
    "latitude": ParameterSpec(
        canonical_name="latitude",
        instrument_types=("gps",),
        canonical_unit="deg",
        valid_range=(-90.0, 90.0),
        is_coordinate=True,
    ),
    "longitude": ParameterSpec(
        canonical_name="longitude",
        instrument_types=("gps",),
        canonical_unit="deg",
        valid_range=(-180.0, 180.0),
        is_coordinate=True,
    ),
    "elevation_m": ParameterSpec(
        canonical_name="elevation_m",
        instrument_types=("gps",),
        canonical_unit="m",
        valid_range=(-500.0, 9000.0),
        is_coordinate=True,
    ),
}

INSTRUMENT_PARAMETERS: Mapping[InstrumentType, tuple[str, ...]] = {
    "aws": ("air_temp_c", "rh_pct", "pressure_hpa", "wind_ms", "precip_mm"),
    "snow_survey": ("snow_depth_cm", "snow_presence", "snow_cover_pct"),
    "water_sensor": ("stream_discharge_m3s", "water_level_m", "water_temp_c"),
    "air_quality": ("pm25_ugm3",),
    "ceilometer": ("cloud_base_height_m",),
    "radiation_sensor": ("solar_rad_wm2",),
    "ground_thermal": ("lst_c", "soil_temp_c"),
    "gps": ("latitude", "longitude", "elevation_m"),
}

# Canonical metadata roles
_METADATA_ALIASES: Mapping[str, str] = {
    "timestamp": "timestamp",
    "datetime": "timestamp",
    "date_time": "timestamp",
    "obs_time": "timestamp",
    "observed_at": "timestamp",
    "observed_at_utc": "timestamp",
    "utc_time": "timestamp",
    "time_utc": "timestamp",
    "dt": "timestamp",
    "time": "time_part",
    "date": "date_part",
    "obs_date": "date_part",
    "station": "station_id",
    "station_id": "station_id",
    "station_name": "station_id",
    "site": "station_id",
    "site_id": "station_id",
    "site_name": "station_id",
    "location": "station_id",
    "aws_id": "station_id",
    "sensor_id": "station_id",
    "gauge_id": "station_id",
    "subregion": "subregion",
    "sub_region": "subregion",
    "region": "subregion",
    "valley": "subregion",
    "basin": "subregion",
}

# Ambiguous base names that MUST be flagged unless overridden via column_overrides
AMBIGUOUS_ALIASES: Mapping[str, tuple[str, ...]] = {
    "temp": ("air_temp_c", "lst_c", "water_temp_c", "soil_temp_c"),
    "temperature": ("air_temp_c", "lst_c", "water_temp_c", "soil_temp_c"),
    "t": ("air_temp_c", "lst_c", "water_temp_c", "soil_temp_c"),
    "depth": ("snow_depth_cm", "water_level_m"),
    "height": ("cloud_base_height_m", "elevation_m", "water_level_m"),
    "level": ("water_level_m", "cloud_base_height_m"),
}

# Unambiguous parameter aliases (normalized snake_case -> (canonical_param, implied_unit_or_None))
_PARAMETER_ALIASES: Mapping[str, tuple[str, str | None]] = {
    # air_temp_c
    "air_temp_c": ("air_temp_c", "°C"),
    "air_temperature_c": ("air_temp_c", "°C"),
    "t_air_c": ("air_temp_c", "°C"),
    "t2m_c": ("air_temp_c", "°C"),
    "air_temp": ("air_temp_c", None),
    "air_temperature": ("air_temp_c", None),
    "t_air": ("air_temp_c", None),
    "t2m": ("air_temp_c", None),
    "ta": ("air_temp_c", None),
    "temp_air": ("air_temp_c", None),
    "ambient_temp": ("air_temp_c", None),
    "ambient_temperature": ("air_temp_c", None),
    "temperature_2m": ("air_temp_c", None),
    # rh_pct
    "rh_pct": ("rh_pct", "%"),
    "relative_humidity_pct": ("rh_pct", "%"),
    "humidity_pct": ("rh_pct", "%"),
    "rh": ("rh_pct", None),
    "relative_humidity": ("rh_pct", None),
    "rel_humidity": ("rh_pct", None),
    "humidity": ("rh_pct", None),
    # pressure_hpa
    "pressure_hpa": ("pressure_hpa", "hPa"),
    "pres_hpa": ("pressure_hpa", "hPa"),
    "barometric_pressure_hpa": ("pressure_hpa", "hPa"),
    "surface_pressure_pa": ("pressure_hpa", "Pa"),
    "pres_pa": ("pressure_hpa", "Pa"),
    "pressure_pa": ("pressure_hpa", "Pa"),
    "pressure_kpa": ("pressure_hpa", "kPa"),
    "pressure_mb": ("pressure_hpa", "mb"),
    "pressure": ("pressure_hpa", None),
    "pres": ("pressure_hpa", None),
    "air_pressure": ("pressure_hpa", None),
    "barometric_pressure": ("pressure_hpa", None),
    "surface_pressure": ("pressure_hpa", None),
    "station_pressure": ("pressure_hpa", None),
    "atm_pressure": ("pressure_hpa", None),
    # wind_ms
    "wind_ms": ("wind_ms", "m/s"),
    "ws_ms": ("wind_ms", "m/s"),
    "wind_speed_ms": ("wind_ms", "m/s"),
    "wind_speed_kmh": ("wind_ms", "km/h"),
    "wind_speed_kph": ("wind_ms", "km/h"),
    "wind_kmh": ("wind_ms", "km/h"),
    "wind_kph": ("wind_ms", "km/h"),
    "wind_mph": ("wind_ms", "mph"),
    "wind_kt": ("wind_ms", "kt"),
    "wind_knots": ("wind_ms", "knots"),
    "wind_speed": ("wind_ms", None),
    "windspeed": ("wind_ms", None),
    "wind": ("wind_ms", None),
    "ws": ("wind_ms", None),
    "wspd": ("wind_ms", None),
    # precip_mm
    "precip_mm": ("precip_mm", "mm"),
    "precipitation_mm": ("precip_mm", "mm"),
    "rain_mm": ("precip_mm", "mm"),
    "rainfall_mm": ("precip_mm", "mm"),
    "precip": ("precip_mm", None),
    "precipitation": ("precip_mm", None),
    "rain": ("precip_mm", None),
    "rainfall": ("precip_mm", None),
    "prcp": ("precip_mm", None),
    # snow_depth_cm
    "snow_depth_cm": ("snow_depth_cm", "cm"),
    "snow_depth_mm": ("snow_depth_cm", "mm"),
    "snow_depth_m": ("snow_depth_cm", "m"),
    "snow_depth_in": ("snow_depth_cm", "in"),
    "snow_depth": ("snow_depth_cm", None),
    "snowdepth": ("snow_depth_cm", None),
    "sdepth": ("snow_depth_cm", None),
    "hs": ("snow_depth_cm", None),
    # snow_presence
    "snow_presence": ("snow_presence", "category"),
    "snow_present": ("snow_presence", "category"),
    "snow_state": ("snow_presence", "category"),
    "snow_flag": ("snow_presence", "category"),
    "snow_obs": ("snow_presence", "category"),
    # snow_cover_pct
    "snow_cover_pct": ("snow_cover_pct", "%"),
    "scf_pct": ("snow_cover_pct", "%"),
    "snow_cover": ("snow_cover_pct", None),
    "snow_cover_fraction": ("snow_cover_pct", "fraction"),
    "scf": ("snow_cover_pct", None),
    "fsc": ("snow_cover_pct", None),
    # stream_discharge_m3s
    "stream_discharge_m3s": ("stream_discharge_m3s", "m³/s"),
    "discharge_m3s": ("stream_discharge_m3s", "m³/s"),
    "streamflow_m3s": ("stream_discharge_m3s", "m³/s"),
    "flow_m3s": ("stream_discharge_m3s", "m³/s"),
    "stream_discharge": ("stream_discharge_m3s", None),
    "discharge": ("stream_discharge_m3s", None),
    "streamflow": ("stream_discharge_m3s", None),
    "stream_flow": ("stream_discharge_m3s", None),
    "flow_rate": ("stream_discharge_m3s", None),
    "q_stream": ("stream_discharge_m3s", None),
    # water_level_m
    "water_level_m": ("water_level_m", "m"),
    "water_level_cm": ("water_level_m", "cm"),
    "water_level_ft": ("water_level_m", "ft"),
    "stage_m": ("water_level_m", "m"),
    "water_level": ("water_level_m", None),
    "waterlevel": ("water_level_m", None),
    "river_stage": ("water_level_m", None),
    "gauge_height": ("water_level_m", None),
    "stage": ("water_level_m", None),
    # water_temp_c
    "water_temp_c": ("water_temp_c", "°C"),
    "stream_temp_c": ("water_temp_c", "°C"),
    "water_temperature_c": ("water_temp_c", "°C"),
    "water_temp": ("water_temp_c", None),
    "water_temperature": ("water_temp_c", None),
    "stream_temp": ("water_temp_c", None),
    "stream_temperature": ("water_temp_c", None),
    "twater": ("water_temp_c", None),
    "t_water": ("water_temp_c", None),
    # pm25_ugm3
    "pm25_ugm3": ("pm25_ugm3", "µg/m³"),
    "pm2_5_ugm3": ("pm25_ugm3", "µg/m³"),
    "pm25": ("pm25_ugm3", None),
    "pm2_5": ("pm25_ugm3", None),
    "pm_25": ("pm25_ugm3", None),
    "pm_2_5": ("pm25_ugm3", None),
    "fine_particulate": ("pm25_ugm3", None),
    # cloud_base_height_m
    "cloud_base_height_m": ("cloud_base_height_m", "m"),
    "cloud_base_height_ft": ("cloud_base_height_m", "ft"),
    "cloud_base_height_km": ("cloud_base_height_m", "km"),
    "cbh_m": ("cloud_base_height_m", "m"),
    "cbh_ft": ("cloud_base_height_m", "ft"),
    "cbh_km": ("cloud_base_height_m", "km"),
    "cloud_base_height": ("cloud_base_height_m", None),
    "cloud_base": ("cloud_base_height_m", None),
    "cbh": ("cloud_base_height_m", None),
    "ceilometer_cbh": ("cloud_base_height_m", None),
    "ceilometer_cbh_m": ("cloud_base_height_m", "m"),
    # solar_rad_wm2
    "solar_rad_wm2": ("solar_rad_wm2", "W/m²"),
    "solar_radiation_wm2": ("solar_rad_wm2", "W/m²"),
    "sw_in_wm2": ("solar_rad_wm2", "W/m²"),
    "solar_rad_kwm2": ("solar_rad_wm2", "kW/m²"),
    "solar_rad": ("solar_rad_wm2", None),
    "solar_radiation": ("solar_rad_wm2", None),
    "shortwave_radiation": ("solar_rad_wm2", None),
    "sw_in": ("solar_rad_wm2", None),
    "ghi": ("solar_rad_wm2", None),
    "irradiance": ("solar_rad_wm2", None),
    "pyranometer": ("solar_rad_wm2", None),
    "radiation": ("solar_rad_wm2", None),
    # lst_c
    "lst_c": ("lst_c", "°C"),
    "surface_temp_c": ("lst_c", "°C"),
    "skin_temp_c": ("lst_c", "°C"),
    "rad_surf_temp_c": ("lst_c", "°C"),
    "lst": ("lst_c", None),
    "land_surface_temp": ("lst_c", None),
    "land_surface_temperature": ("lst_c", None),
    "surface_temp": ("lst_c", None),
    "surface_temperature": ("lst_c", None),
    "skin_temp": ("lst_c", None),
    "skin_temperature": ("lst_c", None),
    "ground_surface_temp": ("lst_c", None),
    # soil_temp_c
    "soil_temp_c": ("soil_temp_c", "°C"),
    "soil_temperature_c": ("soil_temp_c", "°C"),
    "t_soil_c": ("soil_temp_c", "°C"),
    "soil_temp": ("soil_temp_c", None),
    "soil_temperature": ("soil_temp_c", None),
    "ground_temp": ("soil_temp_c", None),
    "ground_temperature": ("soil_temp_c", None),
    "t_soil": ("soil_temp_c", None),
    "tsoil": ("soil_temp_c", None),
    # gps
    "latitude": ("latitude", "deg"),
    "lat": ("latitude", "deg"),
    "lat_deg": ("latitude", "deg"),
    "longitude": ("longitude", "deg"),
    "lon": ("longitude", "deg"),
    "lng": ("longitude", "deg"),
    "long": ("longitude", "deg"),
    "lon_deg": ("longitude", "deg"),
    "elevation_m": ("elevation_m", "m"),
    "elev_m": ("elevation_m", "m"),
    "altitude_m": ("elevation_m", "m"),
    "alt_m": ("elevation_m", "m"),
    "elevation_ft": ("elevation_m", "ft"),
    "elev_ft": ("elevation_m", "ft"),
    "altitude_ft": ("elevation_m", "ft"),
    "elevation_km": ("elevation_m", "km"),
    "elevation": ("elevation_m", None),
    "elev": ("elevation_m", None),
    "altitude": ("elevation_m", None),
    "alt": ("elevation_m", None),
    "masl": ("elevation_m", "m"),
}

# Suffixes stripped cleanly from headers like `t_air_k`, `snow_depth_in`, `solar_rad_kw_m2`
_HEADER_UNIT_SUFFIXES: tuple[tuple[str, str], ...] = (
    ("_deg_c", "°C"),
    ("_degc", "°C"),
    ("_deg_f", "°F"),
    ("_degf", "°F"),
    ("_km_h", "km/h"),
    ("_kmh", "km/h"),
    ("_kph", "km/h"),
    ("_m_s", "m/s"),
    ("_ms", "m/s"),
    ("_mph", "mph"),
    ("_knots", "knots"),
    ("_kt", "kt"),
    ("_hpa", "hPa"),
    ("_kpa", "kPa"),
    ("_mbar", "mb"),
    ("_mb", "mb"),
    ("_pa", "Pa"),
    ("_kw_m2", "kW/m²"),
    ("_kwm2", "kW/m²"),
    ("_w_m2", "W/m²"),
    ("_wm2", "W/m²"),
    ("_ug_m3", "µg/m³"),
    ("_ugm3", "µg/m³"),
    ("_mg_m3", "mg/m³"),
    ("_m3_s", "m³/s"),
    ("_m3s", "m³/s"),
    ("_l_s", "L/s"),
    ("_cfs", "cfs"),
    ("_pct", "%"),
    ("_percent", "%"),
    ("_cm", "cm"),
    ("_mm", "mm"),
    ("_km", "km"),
    ("_ft", "ft"),
    ("_in", "in"),
    ("_m", "m"),
    ("_c", "°C"),
    ("_f", "°F"),
    ("_k", "K"),
)

_SNOW_PRESENCE_MAP: Mapping[str, tuple[float, str]] = {
    "0": (0.0, "none"),
    "0.0": (0.0, "none"),
    "none": (0.0, "none"),
    "no": (0.0, "none"),
    "false": (0.0, "none"),
    "absent": (0.0, "none"),
    "snow-free": (0.0, "none"),
    "snow_free": (0.0, "none"),
    "snowfree": (0.0, "none"),
    "bare": (0.0, "none"),
    "clear": (0.0, "none"),
    "0.5": (0.5, "patchy"),
    "patchy": (0.5, "patchy"),
    "partial": (0.5, "patchy"),
    "intermittent": (0.5, "patchy"),
    "scattered": (0.5, "patchy"),
    "1": (1.0, "continuous"),
    "1.0": (1.0, "continuous"),
    "continuous": (1.0, "continuous"),
    "yes": (1.0, "continuous"),
    "true": (1.0, "continuous"),
    "present": (1.0, "continuous"),
    "full": (1.0, "continuous"),
    "snow": (1.0, "continuous"),
    "snow-covered": (1.0, "continuous"),
    "snow_covered": (1.0, "continuous"),
}

_TIMEZONE_ALIASES: Mapping[str, str] = {
    "IST": "Asia/Kolkata",
    "INDIA": "Asia/Kolkata",
    "ASIA/KOLKATA": "Asia/Kolkata",
    "ASIA/CALCUTTA": "Asia/Kolkata",
    "UTC": "UTC",
    "GMT": "UTC",
    "Z": "UTC",
    "PKT": "Asia/Karachi",
    "NPT": "Asia/Kathmandu",
    "CST_CHINA": "Asia/Shanghai",
}

_LADAKH_SUBREGION_KEYWORDS: Mapping[str, tuple[str, ...]] = {
    "Leh": (
        "leh",
        "khardung",
        "stok",
        "choglamsar",
        "phiyang",
        "khaltsi",
        "shey",
        "hemis",
        "nimmu",
    ),
    "Nubra": ("nubra", "diskit", "hunder", "panamik", "turtuk", "siachen", "sumur"),
    "Zanskar": ("zanskar", "padum", "drang", "pensi", "rangdum", "sankoo", "kargil", "dras"),
    "Changthang": (
        "changthang",
        "hanle",
        "nyoma",
        "pangong",
        "tangtse",
        "chushul",
        "korzok",
        "tso",
    ),
}

_LADAKH_SUBREGION_CENTROIDS: Mapping[str, tuple[float, float]] = {
    "Leh": (34.15, 77.58),
    "Nubra": (34.68, 77.56),
    "Zanskar": (33.48, 76.88),
    "Changthang": (33.30, 78.60),
}

_HEADER_UNIT_RE = re.compile(r"^(?P<base>.+?)\s*[\(\[](?P<unit>[^\)\]]+)[\)\]]\s*$")
_NUM_AND_UNIT_RE = re.compile(
    r"^\s*(?P<num>[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(?P<unit>.*?)\s*$"
)
_OFFSET_TZ_RE = re.compile(r"^(?:UTC|GMT)?\s*([+-])(\d{1,2}):?(\d{2})$", re.IGNORECASE)
_TIMESTAMP_LIKE_RE = re.compile(
    r"^\s*\d{4}[-/]\d{1,2}[-/]\d{1,2}(?:[T\s]\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:\s*(?:Z|[+-]\d{2}:?\d{2}|IST|UTC|GMT))?)?\s*$",
    re.IGNORECASE,
)
_DMY_TIMESTAMP_RE = re.compile(
    r"^\s*\d{1,2}[-/]\d{1,2}[-/]\d{4}(?:[T\s]\d{1,2}:\d{2}(?::\d{2})?(?:\s*(?:Z|[+-]\d{2}:?\d{2}|IST|UTC|GMT))?)?\s*$",
    re.IGNORECASE,
)
_TRAILING_TZ_TOKEN_RE = re.compile(
    r"^(?P<body>.+?)\s+(?P<tz>UTC|GMT|IST|PKT|NPT|Z)$", re.IGNORECASE
)


# ---------------------------------------------------------------------------
# Strict Pydantic v2 Wire Models (extra="forbid", frozen=True)
# ---------------------------------------------------------------------------


class FieldParseRequest(BaseModel):
    """Stateless dry-run request to parse and validate physical field observations."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    content: str = Field(min_length=1)
    input_format: FieldInputFormat = "auto"
    instrument_type: InstrumentType | None = None
    default_timezone: str = Field(default="Asia/Kolkata", min_length=1)
    timezone_confirmed: bool = False
    default_station_id: str | None = None
    subregion_hint: str | None = None
    column_overrides: dict[str, str] = Field(default_factory=dict)
    unit_overrides: dict[str, str] = Field(default_factory=dict)


class ParsedFieldObservation(BaseModel):
    """One standardized physical observation emitted by the deterministic parser."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    row_index: int = Field(ge=1)
    station_id: str = Field(min_length=1)
    observed_at_raw: str
    observed_at_utc: str = Field(min_length=1)
    timezone_assumed: bool = False
    parameter: str = Field(min_length=1)
    source_column: str = Field(min_length=1)
    raw_value: str
    raw_unit: str | None = None
    standard_value: float | None = None
    standard_unit: str = Field(min_length=1)
    categorical_value: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    elevation_m: float | None = None
    subregion: str | None = None
    qc_status: ObservationQCStatus = "valid"
    qc_flags: list[str] = Field(default_factory=list)
    is_duplicate: bool = False


class AmbiguousColumnDiagnostic(BaseModel):
    """Diagnostic describing an ambiguous or unrecognized column header."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    raw_column: str
    reason: Literal["ambiguous_match", "unrecognized_header"]
    candidate_parameters: list[str] = Field(default_factory=list)
    resolved_to: str | None = None


class MissingUnitDiagnostic(BaseModel):
    """Diagnostic describing a numeric column/key lacking explicit measurement units."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    raw_column: str
    parameter: str
    assumed_unit: str
    row_count: int = Field(ge=1)
    warning: str


class InvalidMeasurementDiagnostic(BaseModel):
    """Diagnostic describing a hard physical bound violation or unparseable measurement."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    row_index: int = Field(ge=1)
    station_id: str
    observed_at_utc: str
    parameter: str
    raw_value: str
    standard_value: float | None = None
    standard_unit: str
    reason: str


class DuplicateObservationDiagnostic(BaseModel):
    """Diagnostic describing a duplicate (station_id, observed_at_utc, parameter) entry."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    row_index: int = Field(ge=1)
    station_id: str
    observed_at_utc: str
    parameter: str
    source: Literal["within_batch", "existing_store"]


class ParameterSummaryStats(BaseModel):
    """Deterministic summary statistics for one canonical physical parameter."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    parameter: str
    unit: str
    count: int = Field(ge=0)
    valid_count: int = Field(ge=0)
    flagged_count: int = Field(ge=0)
    min: float | None = None
    max: float | None = None
    mean: float | None = None
    std: float | None = None
    date_range_utc: tuple[str, str] | None = None
    stations: list[str] = Field(default_factory=list)


class FieldParseReport(BaseModel):
    """Full dry-run parse, standardization, QC, and ambiguity audit report."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    detected_format: DetectedFormat
    instrument_type: InstrumentType
    default_timezone: str
    timezone_confirmed: bool
    timezone_assumed_requires_confirmation: bool
    column_mappings: dict[str, str] = Field(default_factory=dict)
    detected_units: dict[str, str] = Field(default_factory=dict)
    unit_conversions: list[str] = Field(default_factory=list)
    observations: list[ParsedFieldObservation] = Field(default_factory=list)
    ambiguous_columns: list[AmbiguousColumnDiagnostic] = Field(default_factory=list)
    missing_units: list[MissingUnitDiagnostic] = Field(default_factory=list)
    invalid_measurements: list[InvalidMeasurementDiagnostic] = Field(default_factory=list)
    duplicate_observations: list[DuplicateObservationDiagnostic] = Field(default_factory=list)
    blocking_errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    summary_stats: dict[str, ParameterSummaryStats] = Field(default_factory=dict)
    total_rows: int = Field(ge=0)
    valid_count: int = Field(ge=0)
    warning_count: int = Field(ge=0)
    invalid_count: int = Field(ge=0)
    duplicate_count: int = Field(ge=0)
    stations: list[str] = Field(default_factory=list)
    date_start_utc: str | None = None
    date_end_utc: str | None = None


# ---------------------------------------------------------------------------
# Deterministic Timezone & Unit Standardization Helpers
# ---------------------------------------------------------------------------


def resolve_timezone(tz_name: str) -> tzinfo:
    """Resolve an IANA timezone name, standard alias (IST/UTC), or numeric UTC offset."""
    cleaned = tz_name.strip()
    if not cleaned:
        raise ValueError("Timezone must be a non-empty string")
    upper = cleaned.upper()
    if upper in _TIMEZONE_ALIASES:
        canonical = _TIMEZONE_ALIASES[upper]
        return UTC if canonical == "UTC" else ZoneInfo(canonical)

    m = _OFFSET_TZ_RE.match(cleaned)
    if m:
        sign = 1 if m.group(1) == "+" else -1
        hours = int(m.group(2))
        minutes = int(m.group(3))
        if hours > 14 or minutes >= 60:
            raise ValueError(f"Invalid UTC offset timezone: {tz_name!r}")
        return timezone(timedelta(hours=sign * hours, minutes=sign * minutes))

    try:
        return ZoneInfo(cleaned)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Unsupported timezone: {tz_name!r}") from exc


def normalize_timestamp_utc(raw_ts: str, default_timezone: str) -> tuple[str, bool]:
    """Parse a timestamp string and convert it deterministically to ISO-8601 UTC (`...Z`).

    Returns ``(iso_utc_str, timezone_assumed)`` where ``timezone_assumed=True`` iff the
    input string lacked an explicit timezone or offset.
    """
    text = raw_ts.strip()
    if not text:
        raise ValueError("Empty timestamp")

    # Check for explicit trailing timezone abbreviation like `2025-01-15 09:00 IST`
    explicit_tz: tzinfo | None = None
    m_tz = _TRAILING_TZ_TOKEN_RE.match(text)
    if m_tz:
        text = m_tz.group("body").strip()
        explicit_tz = resolve_timezone(m_tz.group("tz"))

    # Handle trailing Z for Python ISO parsing
    iso_candidate = f"{text[:-1]}+00:00" if text.endswith(("Z", "z")) else text

    dt: datetime | None = None
    try:
        dt = datetime.fromisoformat(iso_candidate)
    except ValueError:
        for fmt in (
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%Y/%m/%d %H:%M:%S",
            "%Y/%m/%d %H:%M",
            "%Y-%m-%d",
            "%Y/%m/%d",
            "%d-%m-%Y %H:%M:%S",
            "%d-%m-%Y %H:%M",
            "%d/%m/%Y %H:%M:%S",
            "%d/%m/%Y %H:%M",
            "%d-%m-%Y",
            "%d/%m/%Y",
        ):
            try:
                dt = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue

    if dt is None:
        raise ValueError(f"Unrecognized timestamp format: {raw_ts!r}")

    timezone_assumed = False
    if dt.tzinfo is not None:
        dt_utc = dt.astimezone(UTC)
    elif explicit_tz is not None:
        dt_utc = dt.replace(tzinfo=explicit_tz).astimezone(UTC)
    else:
        tz = resolve_timezone(default_timezone)
        dt_utc = dt.replace(tzinfo=tz).astimezone(UTC)
        timezone_assumed = True

    dt_utc = dt_utc.replace(microsecond=0)
    return dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), timezone_assumed


def _norm_unit_token(raw_unit: str) -> str:
    """Normalize a raw unit string into a canonical lookup key."""
    u = raw_unit.strip()
    u = u.replace("º", "°").replace("μ", "µ").replace("²", "2").replace("³", "3")
    u = u.replace("^", "").replace(" ", "").lower()
    return u


def convert_to_canonical_unit(
    parameter: str,
    value: float,
    raw_unit: str | None,
) -> tuple[float, str, bool]:
    """Deterministically convert ``value`` from ``raw_unit`` to the parameter's canonical SI unit.

    Returns ``(converted_value, canonical_unit, was_converted)``.
    Raises ``ValueError`` if ``raw_unit`` is incompatible with ``parameter``.
    """
    spec = CANONICAL_PARAMETERS[parameter]
    canon = spec.canonical_unit
    if raw_unit is None or not raw_unit.strip():
        return round(float(value), 6), canon, False

    tok = _norm_unit_token(raw_unit)

    # Temperature (°C)
    if parameter in ("air_temp_c", "water_temp_c", "lst_c", "soil_temp_c"):
        if tok in ("°c", "c", "degc", "deg_c", "celsius"):
            return round(float(value), 6), canon, False
        if tok in ("k", "kelvin", "degk"):
            return round(float(value) - 273.15, 6), canon, True
        if tok in ("°f", "f", "degf", "deg_f", "fahrenheit"):
            return round((float(value) - 32.0) * 5.0 / 9.0, 6), canon, True
        raise ValueError(f"Unsupported temperature unit {raw_unit!r} for {parameter}")

    # Wind speed (m/s)
    if parameter == "wind_ms":
        if tok in ("m/s", "ms-1", "ms", "mps"):
            return round(float(value), 6), canon, False
        if tok in ("km/h", "km/hr", "kmh", "kph", "kmh-1"):
            return round(float(value) / 3.6, 6), canon, True
        if tok in ("mph", "mi/h", "mi/hr"):
            return round(float(value) * 0.44704, 6), canon, True
        if tok in ("kt", "kts", "kn", "knot", "knots"):
            return round(float(value) * 0.514444, 6), canon, True
        if tok in ("cm/s", "cms-1"):
            return round(float(value) / 100.0, 6), canon, True
        raise ValueError(f"Unsupported wind speed unit {raw_unit!r} for {parameter}")

    # Pressure (hPa)
    if parameter == "pressure_hpa":
        if tok in ("hpa", "mb", "mbar"):
            return round(float(value), 6), canon, tok != "hpa"
        if tok in ("pa", "pascal", "pascals"):
            return round(float(value) / 100.0, 6), canon, True
        if tok in ("kpa",):
            return round(float(value) * 10.0, 6), canon, True
        if tok in ("bar",):
            return round(float(value) * 1000.0, 6), canon, True
        if tok in ("mmhg", "torr"):
            return round(float(value) * 1.3332236842, 6), canon, True
        if tok in ("atm",):
            return round(float(value) * 1013.25, 6), canon, True
        raise ValueError(f"Unsupported pressure unit {raw_unit!r} for {parameter}")

    # Snow depth (cm)
    if parameter == "snow_depth_cm":
        if tok in ("cm", "centimeter", "centimeters", "centimetre", "centimetres"):
            return round(float(value), 6), canon, False
        if tok in ("mm", "millimeter", "millimeters", "millimetre", "millimetres"):
            return round(float(value) / 10.0, 6), canon, True
        if tok in ("m", "meter", "meters", "metre", "metres"):
            return round(float(value) * 100.0, 6), canon, True
        if tok in ("in", "inch", "inches"):
            return round(float(value) * 2.54, 6), canon, True
        if tok in ("ft", "foot", "feet"):
            return round(float(value) * 30.48, 6), canon, True
        raise ValueError(f"Unsupported snow depth unit {raw_unit!r} for {parameter}")

    # Height / Elevation / Water level (m)
    if parameter in ("cloud_base_height_m", "elevation_m", "water_level_m"):
        if tok in ("m", "meter", "meters", "metre", "metres", "masl", "m_asl"):
            return round(float(value), 6), canon, False
        if tok in ("km", "kilometer", "kilometers", "kilometre", "kilometres"):
            return round(float(value) * 1000.0, 6), canon, True
        if tok in ("cm",):
            return round(float(value) / 100.0, 6), canon, True
        if tok in ("mm",):
            return round(float(value) / 1000.0, 6), canon, True
        if tok in ("ft", "foot", "feet"):
            return round(float(value) * 0.3048, 6), canon, True
        if tok in ("in", "inch", "inches"):
            return round(float(value) * 0.0254, 6), canon, True
        raise ValueError(f"Unsupported length/height unit {raw_unit!r} for {parameter}")

    # Precipitation (mm)
    if parameter == "precip_mm":
        if tok in ("mm", "mm/day", "mm/d", "mm/h", "mm/hr", "mm/month", "mm/mo"):
            return round(float(value), 6), canon, False
        if tok in ("cm",):
            return round(float(value) * 10.0, 6), canon, True
        if tok in ("m",):
            return round(float(value) * 1000.0, 6), canon, True
        if tok in ("in", "inch", "inches"):
            return round(float(value) * 25.4, 6), canon, True
        raise ValueError(f"Unsupported precipitation unit {raw_unit!r} for {parameter}")

    # Radiation (W/m²)
    if parameter == "solar_rad_wm2":
        if tok in ("w/m2", "wm-2", "wm2", "watts/m2"):
            return round(float(value), 6), canon, False
        if tok in ("kw/m2", "kwm-2", "kwm2"):
            return round(float(value) * 1000.0, 6), canon, True
        if tok in ("mj/m2/day", "mj/m2/d"):
            return round(float(value) * (1_000_000.0 / 86400.0), 6), canon, True
        raise ValueError(f"Unsupported radiation unit {raw_unit!r} for {parameter}")

    # Percentage (rh_pct, snow_cover_pct)
    if parameter in ("rh_pct", "snow_cover_pct"):
        if tok in ("%", "pct", "percent", "percentage"):
            return round(float(value), 6), canon, False
        if tok in ("fraction", "frac", "0-1"):
            return round(float(value) * 100.0, 6), canon, True
        raise ValueError(f"Unsupported percentage unit {raw_unit!r} for {parameter}")

    # Stream discharge (m³/s)
    if parameter == "stream_discharge_m3s":
        if tok in ("m3/s", "m3s-1", "m3s", "cms", "cumecs", "cumec"):
            return round(float(value), 6), canon, False
        if tok in ("l/s", "lps", "ls-1"):
            return round(float(value) / 1000.0, 6), canon, True
        if tok in ("ft3/s", "cfs"):
            return round(float(value) * 0.0283168466, 6), canon, True
        raise ValueError(f"Unsupported discharge unit {raw_unit!r} for {parameter}")

    # PM2.5 (µg/m³)
    if parameter == "pm25_ugm3":
        if tok in ("ug/m3", "µg/m3", "ugm-3", "µgm-3", "ugm3", "µgm3"):
            return round(float(value), 6), canon, False
        if tok in ("mg/m3", "mgm-3", "mgm3"):
            return round(float(value) * 1000.0, 6), canon, True
        raise ValueError(f"Unsupported PM2.5 unit {raw_unit!r} for {parameter}")

    # Coordinates (latitude, longitude)
    if parameter in ("latitude", "longitude"):
        if tok in ("deg", "degree", "degrees", "°", "dd"):
            return round(float(value), 6), canon, False
        raise ValueError(f"Unsupported coordinate unit {raw_unit!r} for {parameter}")

    return round(float(value), 6), canon, False


def infer_ladakh_subregion(
    station_id: str | None = None,
    latitude: float | None = None,
    longitude: float | None = None,
    subregion_hint: str | None = None,
) -> str | None:
    """Deterministically infer Ladakh sub-region from explicit hint, station name, or lat/lon."""
    if subregion_hint and subregion_hint.strip():
        return subregion_hint.strip()

    if station_id:
        low = station_id.strip().lower()
        for sub, keywords in _LADAKH_SUBREGION_KEYWORDS.items():
            if any(kw in low for kw in keywords):
                return sub

    if (
        latitude is not None
        and longitude is not None
        and 31.5 <= latitude <= 37.5
        and 72.0 <= longitude <= 81.5
    ):
        best_sub: str | None = None
        best_dist = float("inf")
        for sub, (clat, clon) in _LADAKH_SUBREGION_CENTROIDS.items():
            dist = (latitude - clat) ** 2 + (longitude - clon) ** 2
            if dist < best_dist:
                best_dist = dist
                best_sub = sub
        return best_sub

    return None


# ---------------------------------------------------------------------------
# Header / Key Resolution & Input Parsing Helpers
# ---------------------------------------------------------------------------


def _normalize_key(raw: str) -> str:
    cleaned = raw.strip().lower()
    cleaned = re.sub(r"[\s\-/\.]+", "_", cleaned)
    cleaned = re.sub(r"[^a-z0-9_]", "", cleaned)
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    return cleaned


def _resolve_header(
    raw_header: str,
    column_overrides: Mapping[str, str],
    unit_overrides: Mapping[str, str],
) -> tuple[str | None, str | None, AmbiguousColumnDiagnostic | None]:
    """Resolve one raw column header / key into ``(role_or_param, header_unit, diagnostic)``."""
    stripped = raw_header.strip()
    header_unit: str | None = None
    base_raw = stripped

    m_unit = _HEADER_UNIT_RE.match(stripped)
    if m_unit:
        base_raw = m_unit.group("base").strip()
        header_unit = m_unit.group("unit").strip()

    norm_full = _normalize_key(stripped)
    norm_base = _normalize_key(base_raw)

    # Check user overrides first (by exact header, normalized header, or normalized base)
    override_target: str | None = None
    for key_candidate in (stripped, norm_full, base_raw, norm_base):
        if key_candidate in column_overrides:
            override_target = column_overrides[key_candidate].strip()
            break

    override_unit: str | None = None
    for key_candidate in (stripped, norm_full, base_raw, norm_base):
        if key_candidate in unit_overrides and unit_overrides[key_candidate].strip():
            override_unit = unit_overrides[key_candidate].strip()
            break

    if override_target is not None:
        if override_target == IGNORE_COLUMN_SENTINEL or override_target == "":
            return IGNORE_COLUMN_SENTINEL, None, None
        if override_target in CANONICAL_PARAMETERS:
            eff_unit = override_unit or header_unit
            if eff_unit is None:
                # Check if raw header still carried a recognizable unit suffix
                _, suffix_unit = _strip_unit_suffix(norm_base)
                eff_unit = suffix_unit
            return override_target, eff_unit, None
        if override_target in ("timestamp", "station_id", "subregion", "date_part", "time_part"):
            return override_target, None, None

    # Metadata columns
    if norm_base in _METADATA_ALIASES:
        return _METADATA_ALIASES[norm_base], None, None

    # Exact canonical or unambiguous alias match (checking full header before base)
    if norm_full in _PARAMETER_ALIASES:
        param, implied = _PARAMETER_ALIASES[norm_full]
        eff_unit = override_unit or header_unit or implied
        return param, eff_unit, None

    if norm_base in _PARAMETER_ALIASES:
        param, implied = _PARAMETER_ALIASES[norm_base]
        eff_unit = override_unit or header_unit or implied
        return param, eff_unit, None

    # Check unit suffix on base (e.g., `t_air_k`, `temp_f`, `snow_depth_ft`, `cbh_km`)
    stem, suffix_unit = _strip_unit_suffix(norm_base)
    if stem and suffix_unit is not None:
        if stem in _PARAMETER_ALIASES:
            param, _ = _PARAMETER_ALIASES[stem]
            return param, override_unit or header_unit or suffix_unit, None
        if stem in AMBIGUOUS_ALIASES:
            diag = AmbiguousColumnDiagnostic(
                raw_column=stripped,
                reason="ambiguous_match",
                candidate_parameters=list(AMBIGUOUS_ALIASES[stem]),
                resolved_to=None,
            )
            return None, override_unit or header_unit or suffix_unit, diag

    # Explicit ambiguity (e.g., bare `temp`, `temperature`, `depth`, `height`)
    if norm_base in AMBIGUOUS_ALIASES:
        diag = AmbiguousColumnDiagnostic(
            raw_column=stripped,
            reason="ambiguous_match",
            candidate_parameters=list(AMBIGUOUS_ALIASES[norm_base]),
            resolved_to=None,
        )
        return None, override_unit or header_unit, diag

    # Unrecognized header
    diag = AmbiguousColumnDiagnostic(
        raw_column=stripped,
        reason="unrecognized_header",
        candidate_parameters=[],
        resolved_to=None,
    )
    return None, override_unit or header_unit, diag


def _strip_unit_suffix(norm_name: str) -> tuple[str | None, str | None]:
    for suffix, unit in _HEADER_UNIT_SUFFIXES:
        if norm_name.endswith(suffix) and len(norm_name) > len(suffix):
            return norm_name[: -len(suffix)], unit
    return None, None


def _detect_input_format(content: str, requested: FieldInputFormat) -> DetectedFormat:
    if requested != "auto":
        return requested

    lines = [
        ln.strip()
        for ln in content.splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    if not lines:
        return "csv"

    first = lines[0]
    # Labelled free-text heuristic: contains `key=value` assignments or leading timestamp + kv pairs
    if "=" in first:
        return "labelled_text"
    if re.search(r"[A-Za-z_][A-Za-z0-9_\s]*:\s*[-+]?\d", first) and not first.startswith("{"):
        return "labelled_text"
    if "\t" in first or ";" in first or "|" in first:
        return "txt"
    if "," in first:
        return "csv"
    if re.search(r"\s{2,}", first):
        return "txt"
    return "txt"


def _parse_csv_rows(content: str) -> tuple[list[str], list[tuple[int, dict[str, str]]]]:
    cleaned = content.lstrip("\ufeff")
    raw_lines = cleaned.splitlines()
    data_lines: list[tuple[int, str]] = [
        (idx, line)
        for idx, line in enumerate(raw_lines, start=1)
        if line.strip() and not line.strip().startswith("#")
    ]
    if not data_lines:
        return [], []

    header_text = data_lines[0][1]
    headers = [h.strip() for h in next(csv.reader([header_text]))]
    rows: list[tuple[int, dict[str, str]]] = []
    for line_no, text in data_lines[1:]:
        vals = next(csv.reader([text]))
        if not any(v.strip() for v in vals):
            continue
        row_dict: dict[str, str] = {}
        for col_idx, header in enumerate(headers):
            if not header:
                continue
            row_dict[header] = vals[col_idx].strip() if col_idx < len(vals) else ""
        rows.append((line_no, row_dict))
    return [h for h in headers if h], rows


def _parse_txt_table_rows(content: str) -> tuple[list[str], list[tuple[int, dict[str, str]]]]:
    cleaned = content.lstrip("\ufeff")
    raw_lines = cleaned.splitlines()
    data_lines: list[tuple[int, str]] = [
        (idx, line)
        for idx, line in enumerate(raw_lines, start=1)
        if line.strip() and not line.strip().startswith("#")
    ]
    if not data_lines:
        return [], []

    first = data_lines[0][1]
    delimiter: str | None = None
    for cand in ("\t", ";", "|", ","):
        if cand in first:
            delimiter = cand
            break

    if delimiter is not None:
        buf = io.StringIO("\n".join(line for _, line in data_lines))
        parsed = list(csv.reader(buf, delimiter=delimiter))
        headers = [h.strip() for h in parsed[0]]
        rows: list[tuple[int, dict[str, str]]] = []
        for (line_no, _), vals in zip(data_lines[1:], parsed[1:], strict=False):
            if not any(v.strip() for v in vals):
                continue
            row_dict = {
                headers[i]: (vals[i].strip() if i < len(vals) else "")
                for i in range(len(headers))
                if headers[i]
            }
            rows.append((line_no, row_dict))
        return [h for h in headers if h], rows

    # Whitespace-delimited table
    split_re = re.compile(r"\s{2,}") if re.search(r"\s{2,}", first) else re.compile(r"\s+")
    headers = [h.strip() for h in split_re.split(first.strip()) if h.strip()]
    rows = []
    for line_no, text in data_lines[1:]:
        vals = [v.strip() for v in split_re.split(text.strip()) if v.strip()]
        if not vals:
            continue
        row_dict = {
            headers[i]: (vals[i] if i < len(vals) else "")
            for i in range(len(headers))
            if headers[i]
        }
        rows.append((line_no, row_dict))
    return headers, rows


def _split_labelled_clause(clause: str) -> tuple[str | None, str]:
    """Split one labelled clause like ``wind speed=18 km/h`` or ``RH: 70%`` into ``(key, val)``."""
    text = clause.strip()
    if not text:
        return None, ""
    if _TIMESTAMP_LIKE_RE.match(text) or _DMY_TIMESTAMP_RE.match(text):
        return "timestamp", text
    if "=" in text:
        k, v = text.split("=", 1)
        return k.strip(), v.strip()
    if ":" in text:
        k, v = text.split(":", 1)
        # Guard against splitting bare timestamps containing HH:MM
        if k.strip() and not k.strip()[0].isdigit():
            return k.strip(), v.strip()
    return None, text


def _parse_labelled_text_rows(content: str) -> tuple[list[str], list[tuple[int, dict[str, str]]]]:
    cleaned = content.lstrip("\ufeff")
    headers_seen: list[str] = []
    rows: list[tuple[int, dict[str, str]]] = []
    carried_context: dict[str, str] = {}

    for line_no, raw_line in enumerate(cleaned.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        # Split clauses on comma or semicolon
        clauses = [c.strip() for c in re.split(r"[,;]+", line) if c.strip()]
        row_dict: dict[str, str] = {}
        has_measurement_like = False

        for clause in clauses:
            k, v = _split_labelled_clause(clause)
            if k is None:
                continue
            row_dict[k] = v
            if k not in headers_seen:
                headers_seen.append(k)
            norm_k = _normalize_key(k)
            if norm_k not in _METADATA_ALIASES:
                has_measurement_like = True

        if not row_dict:
            continue

        if not has_measurement_like:
            # Context-only line (e.g. `station=Leh` before subsequent measurement lines)
            carried_context.update(row_dict)
            continue

        merged = {**carried_context, **row_dict}
        for k in merged:
            if k not in headers_seen:
                headers_seen.append(k)
        rows.append((line_no, merged))

    return headers_seen, rows


def _is_labelled_txt(content: str) -> bool:
    lines = [
        ln.strip()
        for ln in content.splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    if not lines:
        return False
    return any("=" in ln for ln in lines[:5])


def _infer_instrument_type(
    parameters: Iterable[str], requested: InstrumentType | None
) -> InstrumentType:
    if requested is not None:
        return requested
    counts: dict[InstrumentType, int] = {inst: 0 for inst in INSTRUMENT_PARAMETERS}
    for p in parameters:
        spec = CANONICAL_PARAMETERS.get(p)
        if spec:
            for inst in spec.instrument_types:
                counts[inst] += 1
    best_inst: InstrumentType = "aws"
    best_count = 0
    for inst, count in counts.items():
        if count > best_count:
            best_count = count
            best_inst = inst
    return best_inst


# ---------------------------------------------------------------------------
# Main Stateless Dry-Run Parser
# ---------------------------------------------------------------------------


def parse_field_data(
    request: FieldParseRequest,
    *,
    existing_keys: set[tuple[str, str, str]] | None = None,
) -> FieldParseReport:
    """Deterministically parse, standardize, and QC field observations without persistence."""
    # Validate default timezone up front
    resolve_timezone(request.default_timezone)

    detected_format = _detect_input_format(request.content, request.input_format)
    if detected_format == "labelled_text":
        headers, raw_rows = _parse_labelled_text_rows(request.content)
    elif detected_format == "txt":
        if _is_labelled_txt(request.content):
            headers, raw_rows = _parse_labelled_text_rows(request.content)
        else:
            headers, raw_rows = _parse_txt_table_rows(request.content)
    else:
        headers, raw_rows = _parse_csv_rows(request.content)

    column_mappings: dict[str, str] = {}
    header_units: dict[str, str | None] = {}
    ambiguous_columns: list[AmbiguousColumnDiagnostic] = []
    blocking_errors: list[str] = []
    warnings: list[str] = []

    for h in headers:
        role_or_param, h_unit, diag = _resolve_header(
            h, request.column_overrides, request.unit_overrides
        )
        if diag is not None:
            ambiguous_columns.append(diag)
            continue
        if role_or_param is None or role_or_param == IGNORE_COLUMN_SENTINEL:
            continue
        column_mappings[h] = role_or_param
        header_units[h] = h_unit

    mapped_params = [
        target for target in column_mappings.values() if target in CANONICAL_PARAMETERS
    ]
    effective_instrument = _infer_instrument_type(mapped_params, request.instrument_type)

    # Emit GPS coordinates as observations for GPS instruments or GPS-only files
    non_coord_params = [
        p for p in mapped_params if not CANONICAL_PARAMETERS[p].is_coordinate
    ]
    emit_coords_as_obs = effective_instrument == "gps" or len(non_coord_params) == 0

    existing_lookup = existing_keys or set()
    batch_seen: set[tuple[str, str, str]] = set()

    observations: list[ParsedFieldObservation] = []
    invalid_measurements: list[InvalidMeasurementDiagnostic] = []
    duplicate_observations: list[DuplicateObservationDiagnostic] = []
    missing_unit_counts: dict[tuple[str, str, str], int] = {}
    detected_units: dict[str, str] = {}
    unit_conversions: list[str] = []
    conversion_seen: set[str] = set()
    any_tz_assumed = False
    tz_conversion_noted = False

    for row_idx, row_dict in raw_rows:
        # 1. Extract timestamp
        raw_ts = ""
        date_part = ""
        time_part = ""
        station_val = request.default_station_id or ""
        subregion_val = request.subregion_hint or ""

        for col, role in column_mappings.items():
            val = row_dict.get(col, "").strip()
            if not val:
                continue
            if role == "timestamp" and not raw_ts:
                raw_ts = val
            elif role == "date_part" and not date_part:
                date_part = val
            elif role == "time_part" and not time_part:
                time_part = val
            elif role == "station_id" and not station_val:
                station_val = val
            elif role == "subregion" and not subregion_val:
                subregion_val = val

        if not raw_ts:
            if date_part and time_part:
                raw_ts = f"{date_part} {time_part}"
            elif date_part:
                raw_ts = date_part
            elif time_part:
                raw_ts = time_part

        if not raw_ts:
            blocking_errors.append(f"Row {row_idx}: missing timestamp")
            continue

        try:
            obs_utc, tz_assumed = normalize_timestamp_utc(raw_ts, request.default_timezone)
        except ValueError as exc:
            blocking_errors.append(f"Row {row_idx}: {exc}")
            continue

        if tz_assumed:
            any_tz_assumed = True
            if not tz_conversion_noted:
                tz_conversion_noted = True
                warnings.append(
                    f"Normalized offset-naive timestamp '{raw_ts}' "
                    f"({request.default_timezone}) -> '{obs_utc}'"
                )

        station_id = station_val.strip() or "UNKNOWN_STATION"

        # 2. Extract and validate row-level geolocation (latitude, longitude, elevation_m)
        row_lat: float | None = None
        row_lon: float | None = None
        row_elev: float | None = None

        for col, role in column_mappings.items():
            if role not in ("latitude", "longitude", "elevation_m"):
                continue
            raw_cell = row_dict.get(col, "").strip()
            if not raw_cell:
                continue
            parsed_num, inline_unit = _extract_number_and_unit(raw_cell)
            if parsed_num is None:
                invalid_measurements.append(
                    InvalidMeasurementDiagnostic(
                        row_index=row_idx,
                        station_id=station_id,
                        observed_at_utc=obs_utc,
                        parameter=role,
                        raw_value=raw_cell,
                        standard_value=None,
                        standard_unit=CANONICAL_PARAMETERS[role].canonical_unit,
                        reason=f"Non-numeric coordinate value: {raw_cell!r}",
                    )
                )
                continue
            eff_unit = _pick_unit(
                col, role, inline_unit, header_units.get(col), request.unit_overrides
            )
            if eff_unit is None and role == "elevation_m" and not emit_coords_as_obs:
                key_mu = (col, role, CANONICAL_PARAMETERS[role].canonical_unit)
                missing_unit_counts[key_mu] = missing_unit_counts.get(key_mu, 0) + 1
            try:
                std_val, canon_unit, converted = convert_to_canonical_unit(
                    role, parsed_num, eff_unit
                )
            except ValueError as exc:
                invalid_measurements.append(
                    InvalidMeasurementDiagnostic(
                        row_index=row_idx,
                        station_id=station_id,
                        observed_at_utc=obs_utc,
                        parameter=role,
                        raw_value=raw_cell,
                        standard_value=None,
                        standard_unit=CANONICAL_PARAMETERS[role].canonical_unit,
                        reason=str(exc),
                    )
                )
                continue

            if converted and eff_unit:
                note = f"{col}: {parsed_num:g} {eff_unit} -> {std_val:g} {canon_unit}"
                if note not in conversion_seen:
                    conversion_seen.add(note)
                    unit_conversions.append(note)
            detected_units[col] = eff_unit or canon_unit

            bound_err = _check_physical_bounds(role, std_val)
            if bound_err is not None and not emit_coords_as_obs:
                invalid_measurements.append(
                    InvalidMeasurementDiagnostic(
                        row_index=row_idx,
                        station_id=station_id,
                        observed_at_utc=obs_utc,
                        parameter=role,
                        raw_value=raw_cell,
                        standard_value=std_val,
                        standard_unit=canon_unit,
                        reason=bound_err,
                    )
                )
            elif bound_err is None:
                if role == "latitude":
                    row_lat = std_val
                elif role == "longitude":
                    row_lon = std_val
                elif role == "elevation_m":
                    row_elev = std_val

        inferred_subregion = infer_ladakh_subregion(
            station_id=station_id,
            latitude=row_lat,
            longitude=row_lon,
            subregion_hint=subregion_val or None,
        )

        # 3. Emit standardized observations for every mapped physical parameter on this row
        for col, role in column_mappings.items():
            if role not in CANONICAL_PARAMETERS:
                continue
            spec = CANONICAL_PARAMETERS[role]
            if spec.is_coordinate and not emit_coords_as_obs:
                continue

            raw_cell = row_dict.get(col, "").strip()
            if not raw_cell or raw_cell.lower() in ("na", "nan", "null", "none_missing", "-"):
                continue
            if not spec.is_categorical and raw_cell.lower() == "none":
                continue

            qc_flags: list[str] = []
            qc_status: ObservationQCStatus = "valid"
            std_val_out: float | None = None
            cat_val_out: str | None = None
            raw_unit_out: str | None = None

            if spec.is_categorical:
                # snow_presence categorical or 0/1
                norm_cat = raw_cell.strip().lower()
                mapped_cat = _SNOW_PRESENCE_MAP.get(norm_cat)
                if mapped_cat is None:
                    qc_status = "invalid"
                    qc_flags.append("invalid_snow_presence_category")
                    invalid_measurements.append(
                        InvalidMeasurementDiagnostic(
                            row_index=row_idx,
                            station_id=station_id,
                            observed_at_utc=obs_utc,
                            parameter=role,
                            raw_value=raw_cell,
                            standard_value=None,
                            standard_unit=spec.canonical_unit,
                            reason=(
                                f"Unrecognized snow_presence value {raw_cell!r}; "
                                "expected 0/1 or 'none' | 'patchy' | 'continuous'"
                            ),
                        )
                    )
                else:
                    std_val_out, cat_val_out = mapped_cat
                    raw_unit_out = "category"
                    detected_units[col] = "category"
            else:
                parsed_num, inline_unit = _extract_number_and_unit(raw_cell)
                if parsed_num is None or not math.isfinite(parsed_num):
                    qc_status = "invalid"
                    qc_flags.append("non_numeric_value")
                    invalid_measurements.append(
                        InvalidMeasurementDiagnostic(
                            row_index=row_idx,
                            station_id=station_id,
                            observed_at_utc=obs_utc,
                            parameter=role,
                            raw_value=raw_cell,
                            standard_value=None,
                            standard_unit=spec.canonical_unit,
                            reason=f"Non-numeric measurement: {raw_cell!r}",
                        )
                    )
                else:
                    eff_unit = _pick_unit(
                        col, role, inline_unit, header_units.get(col), request.unit_overrides
                    )
                    raw_unit_out = eff_unit
                    if eff_unit is None and role not in ("latitude", "longitude"):
                        key_mu = (col, role, spec.canonical_unit)
                        missing_unit_counts[key_mu] = missing_unit_counts.get(key_mu, 0) + 1
                        qc_flags.append("missing_unit_assumed_canonical")
                        qc_status = "warning"
                        detected_units.setdefault(col, f"{spec.canonical_unit} (assumed)")
                    elif eff_unit is not None:
                        detected_units[col] = eff_unit
                    else:
                        detected_units.setdefault(col, spec.canonical_unit)

                    try:
                        std_val_out, canon_unit, converted = convert_to_canonical_unit(
                            role, parsed_num, eff_unit
                        )
                    except ValueError as exc:
                        qc_status = "invalid"
                        qc_flags.append("incompatible_unit")
                        invalid_measurements.append(
                            InvalidMeasurementDiagnostic(
                                row_index=row_idx,
                                station_id=station_id,
                                observed_at_utc=obs_utc,
                                parameter=role,
                                raw_value=raw_cell,
                                standard_value=None,
                                standard_unit=spec.canonical_unit,
                                reason=str(exc),
                            )
                        )
                    else:
                        if converted and eff_unit:
                            note = (
                                f"{col}: {parsed_num:g} {eff_unit} -> "
                                f"{std_val_out:g} {canon_unit}"
                            )
                            if note not in conversion_seen:
                                conversion_seen.add(note)
                                unit_conversions.append(note)

                        bound_err = _check_physical_bounds(role, std_val_out)
                        if bound_err is not None:
                            qc_status = "invalid"
                            qc_flags.append("physical_bound_violation")
                            invalid_measurements.append(
                                InvalidMeasurementDiagnostic(
                                    row_index=row_idx,
                                    station_id=station_id,
                                    observed_at_utc=obs_utc,
                                    parameter=role,
                                    raw_value=raw_cell,
                                    standard_value=std_val_out,
                                    standard_unit=spec.canonical_unit,
                                    reason=bound_err,
                                )
                            )

            # Duplicate check on (station_id, observed_at_utc, parameter)
            dedup_key = (station_id.lower(), obs_utc, role)
            is_dup = False
            if dedup_key in batch_seen:
                is_dup = True
                qc_flags.append("duplicate_observation_within_batch")
                if qc_status == "valid":
                    qc_status = "warning"
                duplicate_observations.append(
                    DuplicateObservationDiagnostic(
                        row_index=row_idx,
                        station_id=station_id,
                        observed_at_utc=obs_utc,
                        parameter=role,
                        source="within_batch",
                    )
                )
            elif dedup_key in existing_lookup:
                is_dup = True
                qc_flags.append("duplicate_observation_existing_store")
                if qc_status == "valid":
                    qc_status = "warning"
                duplicate_observations.append(
                    DuplicateObservationDiagnostic(
                        row_index=row_idx,
                        station_id=station_id,
                        observed_at_utc=obs_utc,
                        parameter=role,
                        source="existing_store",
                    )
                )
            else:
                batch_seen.add(dedup_key)

            observations.append(
                ParsedFieldObservation(
                    row_index=row_idx,
                    station_id=station_id,
                    observed_at_raw=raw_ts,
                    observed_at_utc=obs_utc,
                    timezone_assumed=tz_assumed,
                    parameter=role,
                    source_column=col,
                    raw_value=raw_cell,
                    raw_unit=raw_unit_out,
                    standard_value=std_val_out,
                    standard_unit=spec.canonical_unit,
                    categorical_value=cat_val_out,
                    latitude=row_lat,
                    longitude=row_lon,
                    elevation_m=row_elev,
                    subregion=inferred_subregion,
                    qc_status=qc_status,
                    qc_flags=qc_flags,
                    is_duplicate=is_dup,
                )
            )

    missing_units = [
        MissingUnitDiagnostic(
            raw_column=col,
            parameter=param,
            assumed_unit=assumed,
            row_count=count,
            warning=(
                f"No unit detected for column '{col}' ({param}); "
                f"assumed canonical unit '{assumed}'."
            ),
        )
        for (col, param, assumed), count in sorted(missing_unit_counts.items())
    ]

    tz_requires_confirm = any_tz_assumed and not request.timezone_confirmed
    if tz_requires_confirm:
        warnings.append("timezone_assumed_requires_confirmation")

    if ambiguous_columns:
        ambig_names = ", ".join(d.raw_column for d in ambiguous_columns)
        warnings.append(
            f"Ambiguous or unrecognized columns detected ({ambig_names}); "
            "assign column_overrides before committing."
        )

    if not observations and not blocking_errors:
        blocking_errors.append("No recognizable physical observations were parsed from input.")

    # Compute per-parameter summary stats
    summary_stats = _compute_summary_stats(observations)
    stations = sorted({obs.station_id for obs in observations})
    all_utc = sorted(obs.observed_at_utc for obs in observations)
    valid_count = sum(1 for obs in observations if obs.qc_status == "valid")
    warning_count = sum(1 for obs in observations if obs.qc_status == "warning")
    invalid_count = max(
        sum(1 for obs in observations if obs.qc_status == "invalid"),
        len(invalid_measurements),
    )
    duplicate_count = sum(1 for obs in observations if obs.is_duplicate)

    return FieldParseReport(
        detected_format=detected_format,
        instrument_type=effective_instrument,
        default_timezone=request.default_timezone,
        timezone_confirmed=request.timezone_confirmed,
        timezone_assumed_requires_confirmation=tz_requires_confirm,
        column_mappings=column_mappings,
        detected_units=detected_units,
        unit_conversions=unit_conversions,
        observations=observations,
        ambiguous_columns=ambiguous_columns,
        missing_units=missing_units,
        invalid_measurements=invalid_measurements,
        duplicate_observations=duplicate_observations,
        blocking_errors=blocking_errors,
        warnings=warnings,
        summary_stats=summary_stats,
        total_rows=len(observations),
        valid_count=valid_count,
        warning_count=warning_count,
        invalid_count=invalid_count,
        duplicate_count=duplicate_count,
        stations=stations,
        date_start_utc=all_utc[0] if all_utc else None,
        date_end_utc=all_utc[-1] if all_utc else None,
    )


def _extract_number_and_unit(raw_cell: str) -> tuple[float | None, str | None]:
    m = _NUM_AND_UNIT_RE.match(raw_cell)
    if not m:
        return None, None
    try:
        num = float(m.group("num"))
    except ValueError:
        return None, None
    unit = m.group("unit").strip() or None
    return num, unit


def _pick_unit(
    raw_col: str,
    parameter: str,
    inline_unit: str | None,
    header_unit: str | None,
    unit_overrides: Mapping[str, str],
) -> str | None:
    norm_col = _normalize_key(raw_col)
    for k in (raw_col, norm_col, parameter):
        if k in unit_overrides and unit_overrides[k].strip():
            return unit_overrides[k].strip()
    if inline_unit:
        return inline_unit
    return header_unit


def _check_physical_bounds(parameter: str, value: float) -> str | None:
    if not math.isfinite(value):
        return f"Non-finite value for {parameter}"
    low, high = CANONICAL_PARAMETERS[parameter].valid_range
    if low is not None and value < low:
        return f"{parameter}={value:g} below physical lower bound ({low:g})"
    if high is not None and value > high:
        return f"{parameter}={value:g} above physical upper bound ({high:g})"
    return None


def _compute_summary_stats(
    observations: list[ParsedFieldObservation],
) -> dict[str, ParameterSummaryStats]:
    grouped: dict[str, list[ParsedFieldObservation]] = {}
    for obs in observations:
        grouped.setdefault(obs.parameter, []).append(obs)

    stats: dict[str, ParameterSummaryStats] = {}
    for param in sorted(grouped):
        items = grouped[param]
        spec = CANONICAL_PARAMETERS[param]
        valid_cnt = sum(1 for o in items if o.qc_status == "valid")
        flagged_cnt = len(items) - valid_cnt
        numeric_vals = [
            float(o.standard_value)
            for o in items
            if o.qc_status != "invalid"
            and not o.is_duplicate
            and o.standard_value is not None
            and math.isfinite(o.standard_value)
        ]
        mn: float | None = None
        mx: float | None = None
        mean_r: float | None = None
        std_r: float | None = None
        if numeric_vals:
            mn = round(min(numeric_vals), 6)
            mx = round(max(numeric_vals), 6)
            mean_v = sum(numeric_vals) / len(numeric_vals)
            var = sum((x - mean_v) ** 2 for x in numeric_vals) / len(numeric_vals)
            mean_r = round(mean_v, 6)
            std_r = round(math.sqrt(var), 6)

        times = sorted(o.observed_at_utc for o in items)
        date_range = (times[0], times[-1]) if times else None
        station_list = sorted({o.station_id for o in items})
        stats[param] = ParameterSummaryStats(
            parameter=param,
            unit=spec.canonical_unit,
            count=len(items),
            valid_count=valid_cnt,
            flagged_count=flagged_cnt,
            min=mn,
            max=mx,
            mean=mean_r,
            std=std_r,
            date_range_utc=date_range,
            stations=station_list,
        )
    return stats


__all__ = [
    "AMBIGUOUS_ALIASES",
    "CANONICAL_PARAMETERS",
    "IGNORE_COLUMN_SENTINEL",
    "INSTRUMENT_PARAMETERS",
    "AmbiguousColumnDiagnostic",
    "DetectedFormat",
    "DuplicateObservationDiagnostic",
    "FieldInputFormat",
    "FieldParseReport",
    "FieldParseRequest",
    "InstrumentType",
    "InvalidMeasurementDiagnostic",
    "MissingUnitDiagnostic",
    "ObservationQCStatus",
    "ParameterSpec",
    "ParameterSummaryStats",
    "ParsedFieldObservation",
    "convert_to_canonical_unit",
    "infer_ladakh_subregion",
    "normalize_timestamp_utc",
    "parse_field_data",
    "resolve_timezone",
]
