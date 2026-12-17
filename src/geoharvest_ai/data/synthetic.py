"""Deterministic synthetic Ladakh climate cube generator for offline Phase 1-5 testing."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import xarray as xr

from geoharvest_ai.contracts.schemas import SpatialUnit
from geoharvest_ai.data.cube import write_cube_zarr_v3

LADAKH_SUBREGIONS: tuple[str, ...] = ("Leh", "Nubra", "Zanskar", "Changthang")
LADAKH_ELEVATION_BANDS: tuple[tuple[int, int], ...] = (
    (3000, 4000),
    (4000, 5000),
    (5000, 6500),
)

_SUBREGION_SPECS: dict[str, dict[str, float]] = {
    "Leh": {
        "lat": 34.15,
        "lon": 77.58,
        "area_base": 2400.0,
        "temp_offset": 0.8,
        "rad_offset": 14.0,
    },
    "Nubra": {
        "lat": 34.68,
        "lon": 77.56,
        "area_base": 2100.0,
        "temp_offset": -0.6,
        "rad_offset": -4.0,
    },
    "Zanskar": {
        "lat": 33.48,
        "lon": 76.88,
        "area_base": 2300.0,
        "temp_offset": -1.4,
        "rad_offset": -10.0,
    },
    "Changthang": {
        "lat": 33.30,
        "lon": 78.60,
        "area_base": 3600.0,
        "temp_offset": -1.0,
        "rad_offset": 20.0,
    },
}

_BAND_AREA_FACTORS: dict[tuple[int, int], float] = {
    (3000, 4000): 0.85,
    (4000, 5000): 1.25,
    (5000, 6500): 1.05,
}


def build_default_ladakh_spatial_units() -> list[SpatialUnit]:
    """Return the canonical 12 Ladakh spatial units (4 sub-regions x 3 elevation bands)."""
    units: list[SpatialUnit] = []
    for subregion in LADAKH_SUBREGIONS:
        spec = _SUBREGION_SPECS[subregion]
        for band_idx, (low, high) in enumerate(LADAKH_ELEVATION_BANDS):
            units.append(
                SpatialUnit(
                    unit_id=f"{subregion}_{low}_{high}",
                    basin="Indus_Ladakh",
                    subregion=subregion,
                    elevation_band_m=(low, high),
                    area_km2=round(spec["area_base"] * _BAND_AREA_FACTORS[(low, high)], 1),
                    centroid_lat=round(spec["lat"] + 0.04 * (band_idx - 1), 4),
                    centroid_lon=round(spec["lon"] + 0.05 * (band_idx - 1), 4),
                    support_type="elevation_band",
                )
            )
    return units


def _ar1_series(rng: np.random.Generator, n: int, phi: float, scale: float = 1.0) -> np.ndarray:
    """Generate a deterministic zero-mean AR(1) time series."""
    series = np.zeros(n, dtype=np.float64)
    innov_scale = scale * np.sqrt(max(1e-8, 1.0 - phi**2))
    eps = rng.normal(0.0, innov_scale, size=n)
    for idx in range(n):
        prev = series[idx - 1] if idx > 0 else 0.0
        series[idx] = phi * prev + eps[idx]
    return series


def _lag(arr: np.ndarray, k: int) -> np.ndarray:
    """Shift a 1D or 2D (time, unit) array forward by ``k`` steps, padding with edge values."""
    if k <= 0:
        return arr.copy()
    out = np.empty_like(arr)
    out[:k] = arr[0]
    out[k:] = arr[:-k]
    return out


def generate_synthetic_ladakh_cube(
    path: Path | str,
    start: str = "1981-01-01",
    end: str = "2025-12-01",
    seed: int = 42,
) -> xr.Dataset:
    """Generate a physically structured synthetic Ladakh climate cube and write it in Zarr v3.

    Encodes elevation lapse rates (-6.5 C/km), distinct winter Western Disturbance vs.
    spring/summer radiative-melt regimes, cloud-occluded optical NDSI with persistent SAR,
    one physically coherent extreme snowfall event (2019-02-01 in Zanskar), and injected
    upstream sensor faults (hard physical bound violations on 2017-03-01 and an isolated
    incoherent temperature spike at Leh_3000_4000 on 2018-07-01).
    """
    rng = np.random.default_rng(seed)
    times_idx = pd.date_range(start=start, end=end, freq="MS")
    times_ns = times_idx.to_numpy(dtype="datetime64[ns]")
    n_time = len(times_ns)

    units = build_default_ladakh_spatial_units()
    n_units = len(units)
    unit_ids = [u.unit_id for u in units]
    unit_to_idx = {uid: idx for idx, uid in enumerate(unit_ids)}

    months = times_idx.month.to_numpy(dtype=np.int32)
    years_elapsed = (times_idx.year.to_numpy(dtype=np.float64) - times_idx.year[0]) / 45.0
    season_phase = 2.0 * np.pi * (months - 1) / 12.0
    summer_wave = -np.cos(season_phase)  # -1 in Jan, +1 in Jul
    winter_wave = np.cos(season_phase)  # +1 in Jan, -1 in Jul
    spring_summer_mask = np.isin(months, [4, 5, 6, 7, 8]).astype(np.float64)
    winter_mask = np.isin(months, [11, 12, 1, 2, 3]).astype(np.float64)

    # Large-scale atmospheric teleconnections (T,)
    nao_1d = _ar1_series(rng, n_time, phi=0.45, scale=1.0)
    enso_1d = 0.65 * np.sin(2.0 * np.pi * np.arange(n_time) / 44.0) + _ar1_series(
        rng, n_time, phi=0.75, scale=0.65
    )
    wd_base = (
        0.55 * winter_wave
        + 0.30 * nao_1d
        - 0.15 * enso_1d
        + _ar1_series(rng, n_time, phi=0.35, scale=0.85)
    )
    wd_1d = wd_base * (0.45 + 0.75 * winter_mask)

    # Subregion-coherent synoptic variability (T, 4)
    subregion_synoptic_temp = {
        sub: _ar1_series(rng, n_time, phi=0.35, scale=1.4) for sub in LADAKH_SUBREGIONS
    }
    subregion_synoptic_precip = {
        sub: _ar1_series(rng, n_time, phi=0.25, scale=1.0) for sub in LADAKH_SUBREGIONS
    }

    shape = (n_time, n_units)
    nao_index = np.broadcast_to(nao_1d[:, None], shape).copy()
    enso_index = np.broadcast_to(enso_1d[:, None], shape).copy()
    wd_index = np.broadcast_to(wd_1d[:, None], shape).copy()

    cloud_fraction = np.empty(shape, dtype=np.float64)
    solar_rad_wm2 = np.empty(shape, dtype=np.float64)
    wind_ms = np.empty(shape, dtype=np.float64)
    precip_mm = np.empty(shape, dtype=np.float64)
    air_temp_c = np.empty(shape, dtype=np.float64)
    lst_c = np.empty(shape, dtype=np.float64)
    rh_pct = np.empty(shape, dtype=np.float64)
    snow_cover_pct = np.empty(shape, dtype=np.float64)
    soil_moisture = np.empty(shape, dtype=np.float64)
    ndsi = np.empty(shape, dtype=np.float64)
    sar_wet_snow = np.empty(shape, dtype=np.float64)
    seas5_snow_anom = np.empty(shape, dtype=np.float64)

    wd_lag1 = _lag(wd_1d, 1)
    wd_lag2 = _lag(wd_1d, 2)

    for j, unit in enumerate(units):
        sub = str(unit.subregion)
        spec = _SUBREGION_SPECS[sub]
        elev_mid_km = 0.5 * (unit.elevation_band_m[0] + unit.elevation_band_m[1]) / 1000.0
        lapse_delta_c = -6.5 * (elev_mid_km - 3.5)
        is_wd_regime = sub in ("Zanskar", "Nubra")

        # Cloud fraction [0.03, 0.96] with realistic >0.8 winter/monsoon cloud episodes
        cloud_base = 0.42 if is_wd_regime else 0.28
        cloud_raw = (
            cloud_base
            + 0.24 * winter_wave * (1.1 if is_wd_regime else 0.5)
            + 0.14 * np.maximum(0.0, wd_1d)
            + 0.08 * np.sin(2.0 * np.pi * (months - 5) / 12.0) * (0.4 if is_wd_regime else 0.9)
            + 0.12 * subregion_synoptic_precip[sub]
            + rng.normal(0.0, 0.09, size=n_time)
        )
        cloud_j = np.clip(cloud_raw, 0.03, 0.96)
        cloud_fraction[:, j] = cloud_j

        # Solar radiation (W/m^2) >= 25
        rad_raw = (
            205.0
            + spec["rad_offset"]
            + 82.0 * summer_wave
            + 12.0 * (elev_mid_km - 3.5)
            - 78.0 * (cloud_j - 0.35)
            + rng.normal(0.0, 6.0, size=n_time)
        )
        solar_j = np.clip(rad_raw, 25.0, 380.0)
        solar_rad_wm2[:, j] = solar_j

        # Wind speed (m/s) >= 0.4
        wind_base = 5.4 if sub == "Changthang" else (4.2 if sub == "Leh" else 3.6)
        wind_raw = (
            wind_base
            + 1.1 * (elev_mid_km - 3.5)
            + 0.9 * np.sin(2.0 * np.pi * (months - 2) / 12.0)
            + rng.normal(0.0, 0.55, size=n_time)
        )
        wind_j = np.clip(wind_raw, 0.4, 22.0)
        wind_ms[:, j] = wind_j

        # Precipitation (mm/month) >= 0
        if is_wd_regime:
            precip_raw = (
                32.0
                + 28.0 * winter_mask
                + 16.0 * np.maximum(0.0, wd_1d)
                + 9.0 * np.maximum(0.0, wd_lag1)
                + 9.0 * (elev_mid_km - 3.5)
                + 13.0 * subregion_synoptic_precip[sub]
                + rng.normal(0.0, 6.5, size=n_time)
            )
        else:
            precip_raw = (
                11.0
                + 7.0 * spring_summer_mask
                + 5.0 * np.maximum(0.0, wd_1d) * winter_mask
                + 3.5 * (elev_mid_km - 3.5)
                + 4.0 * subregion_synoptic_precip[sub]
                + rng.normal(0.0, 3.0, size=n_time)
            )
        precip_j = np.clip(precip_raw, 0.0, 260.0)
        precip_mm[:, j] = precip_j

        # Air temperature (C) governed by -6.5 C/km lapse rate + regime-aware solar/wind coupling
        rad_centered = (solar_j - 205.0) / 80.0
        rad_centered_lag1 = _lag(rad_centered, 1)
        wind_centered = wind_j - wind_base
        rad_temp_weight = 2.8 if not is_wd_regime else 1.4
        wind_temp_weight = -0.85 if not is_wd_regime else -0.35
        temp_raw = (
            5.5
            + spec["temp_offset"]
            + lapse_delta_c
            + 12.0 * summer_wave
            + 1.3 * years_elapsed
            + rad_temp_weight * rad_centered
            + (1.4 * rad_centered_lag1 * spring_summer_mask if not is_wd_regime else 0.0)
            + wind_temp_weight * wind_centered
            - 0.025 * (precip_j - 20.0)
            + subregion_synoptic_temp[sub]
            + rng.normal(0.0, 0.45, size=n_time)
        )
        temp_j = np.clip(temp_raw, -45.0, 32.0)
        air_temp_c[:, j] = temp_j

        # Relative humidity (%) in [15, 95]
        rh_base = 48.0 if is_wd_regime else 34.0
        rh_raw = (
            rh_base
            + 26.0 * (cloud_j - 0.35)
            + 0.22 * precip_j
            - 0.35 * summer_wave * 8.0
            + rng.normal(0.0, 3.5, size=n_time)
        )
        rh_j = np.clip(rh_raw, 15.0, 95.0)
        rh_pct[:, j] = rh_j

        # Snow cover (%) in [0, 100] with distinct, unsaturated regional causal dynamics
        precip_lag1 = _lag(precip_j, 1)
        precip_lag1_anom = precip_lag1 - float(np.mean(precip_j))
        precip_anom = precip_j - float(np.mean(precip_j))
        temp_lag1_rel = _lag(temp_j - lapse_delta_c, 1)
        elev_snow_base = 24.0 + 16.0 * (elev_mid_km - 3.5)
        if is_wd_regime:
            snow_raw = (
                elev_snow_base
                + 20.0 * winter_wave
                + 10.5 * wd_lag1 * (0.45 + 0.75 * winter_mask)
                + 6.5 * wd_lag2 * (0.45 + 0.75 * winter_mask)
                + 0.42 * precip_lag1_anom
                + 0.14 * precip_anom
                - 0.75 * (temp_j - lapse_delta_c)
                + rng.normal(0.0, 2.8, size=n_time)
            )
        else:
            snow_raw = (
                elev_snow_base
                - 5.0
                + 18.0 * winter_wave
                + 2.2 * wd_lag1 * winter_mask
                + 0.10 * precip_lag1_anom
                - 8.5 * rad_centered * (0.5 + 0.8 * spring_summer_mask)
                - 6.5 * rad_centered_lag1 * (0.25 + 0.95 * spring_summer_mask)
                - 2.8 * wind_centered * (0.4 + 0.8 * spring_summer_mask)
                - 1.35 * (temp_j - lapse_delta_c) * (0.5 + 0.5 * spring_summer_mask)
                - 0.85 * temp_lag1_rel * (0.25 + 0.85 * spring_summer_mask)
                + rng.normal(0.0, 2.4, size=n_time)
            )
        snow_j = np.clip(snow_raw, 0.0, 96.0)
        snow_cover_pct[:, j] = snow_j

        # Land surface temperature (C): tightly physically coupled to air_temp_c + radiation - snow
        lst_rad_gain = 1.6 if not is_wd_regime else 1.1
        lst_raw = (
            temp_j
            + lst_rad_gain * rad_centered
            + (0.75 * rad_centered_lag1 * spring_summer_mask if not is_wd_regime else 0.0)
            - 0.025 * (snow_j - 40.0)
            - 0.25 * wind_centered
            + rng.normal(0.0, 0.45, size=n_time)
        )
        lst_j = np.clip(lst_raw, -52.0, 42.0)
        lst_c[:, j] = lst_j

        # Soil moisture (m^3/m^3) in [0.05, 0.48]
        snow_melt_proxy = np.maximum(0.0, _lag(snow_j, 1) - snow_j)
        sm_raw = (
            0.14
            + 0.0018 * precip_j
            + 0.0028 * snow_melt_proxy
            - 0.03 * rad_centered
            + rng.normal(0.0, 0.015, size=n_time)
        )
        soil_moisture[:, j] = np.clip(sm_raw, 0.05, 0.48)

        # Optical NDSI in [-0.6, 0.95], occluded (NaN) when cloud_fraction > 0.8
        ndsi_raw = np.clip(-0.25 + 0.011 * snow_j + rng.normal(0.0, 0.03, size=n_time), -0.6, 0.95)
        ndsi_raw[cloud_j > 0.8] = np.nan
        ndsi[:, j] = ndsi_raw

        # SAR wet snow [0, 1]: all-weather microwave signal (never masked by clouds)
        melt_temp_factor = np.exp(-0.5 * ((temp_j + 0.5) / 4.5) ** 2)
        sar_raw = 0.05 + 0.008 * snow_j * melt_temp_factor + rng.normal(0.0, 0.02, size=n_time)
        sar_wet_snow[:, j] = np.clip(sar_raw, 0.0, 1.0)

        # SEAS5 dynamical snow anomaly forecast proxy (noisy damped standardized snow signal)
        snow_centered = (snow_j - float(np.mean(snow_j))) / max(float(np.std(snow_j)), 1.0)
        seas5_snow_anom[:, j] = 0.62 * snow_centered + rng.normal(0.0, 0.55, size=n_time)

    # Record audit trail for injected physical extreme event and upstream sensor faults
    synthetic_audit: dict[str, Any] = {
        "seed": seed,
        "extreme_events": [],
        "sensor_faults": [],
    }

    date_to_idx = {ts.date().isoformat(): i for i, ts in enumerate(times_idx)}

    # 1. Physically coherent extreme snowfall event: 2019-02-01 across all 3 Zanskar bands
    extreme_date = "2019-02-01"
    if extreme_date in date_to_idx:
        t_ext = date_to_idx[extreme_date]
        zanskar_units = [u.unit_id for u in units if u.subregion == "Zanskar"]
        for uid in zanskar_units:
            j = unit_to_idx[uid]
            cloud_fraction[t_ext, j] = 0.78
            solar_rad_wm2[t_ext, j] = max(35.0, solar_rad_wm2[t_ext, j] - 28.0)
            precip_mm[t_ext, j] = min(240.0, precip_mm[t_ext, j] + 75.0)
            air_temp_c[t_ext, j] = max(-42.0, air_temp_c[t_ext, j] - 4.0)
            lst_c[t_ext, j] = max(-48.0, lst_c[t_ext, j] - 4.0)
            snow_cover_pct[t_ext, j] = min(99.0, max(snow_cover_pct[t_ext, j] + 24.0, 92.0))
            rh_pct[t_ext, j] = min(95.0, rh_pct[t_ext, j] + 14.0)
            ndsi[t_ext, j] = min(0.95, -0.25 + 0.011 * snow_cover_pct[t_ext, j])
        synthetic_audit["extreme_events"].append(
            {
                "event_id": "zanskar_extreme_snowfall_2019_02",
                "date": extreme_date,
                "subregion": "Zanskar",
                "unit_ids": zanskar_units,
                "expected_flagged": False,
            }
        )

    # 2a. Hard physical bound sensor faults on 2017-03-01
    bound_fault_date = "2017-03-01"
    if bound_fault_date in date_to_idx:
        t_bf = date_to_idx[bound_fault_date]
        j_nubra = unit_to_idx["Nubra_3000_4000"]
        j_chang = unit_to_idx["Changthang_4000_5000"]
        snow_cover_pct[t_bf, j_nubra] = 142.0
        rh_pct[t_bf, j_chang] = -15.0
        synthetic_audit["sensor_faults"].extend(
            [
                {
                    "fault_id": "hard_bound_snow_cover_nubra",
                    "fault_type": "hard_physical_bound",
                    "date": bound_fault_date,
                    "unit_id": "Nubra_3000_4000",
                    "variable": "snow_cover_pct",
                    "injected_value": 142.0,
                    "expected_flagged": True,
                },
                {
                    "fault_id": "hard_bound_rh_changthang",
                    "fault_type": "hard_physical_bound",
                    "date": bound_fault_date,
                    "unit_id": "Changthang_4000_5000",
                    "variable": "rh_pct",
                    "injected_value": -15.0,
                    "expected_flagged": True,
                },
            ]
        )

    # 2b. Isolated incoherent sensor spike on 2018-07-01 at Leh_3000_4000
    # Kept inside hard physical bounds [-65, 55] so cross-variable coherence QC catches it.
    spike_date = "2018-07-01"
    if spike_date in date_to_idx:
        t_sp = date_to_idx[spike_date]
        j_leh = unit_to_idx["Leh_3000_4000"]
        spiked_temp = min(52.0, float(air_temp_c[t_sp, j_leh]) + 28.0)
        air_temp_c[t_sp, j_leh] = spiked_temp
        synthetic_audit["sensor_faults"].append(
            {
                "fault_id": "incoherent_temp_spike_leh",
                "fault_type": "incoherent_sensor_spike",
                "date": spike_date,
                "unit_id": "Leh_3000_4000",
                "variable": "air_temp_c",
                "injected_delta_c": 28.0,
                "injected_value": round(spiked_temp, 3),
                "expected_flagged": True,
            }
        )

    ds = xr.Dataset(
        data_vars={
            "snow_cover_pct": (("time", "unit_id"), snow_cover_pct),
            "lst_c": (("time", "unit_id"), lst_c),
            "air_temp_c": (("time", "unit_id"), air_temp_c),
            "precip_mm": (("time", "unit_id"), precip_mm),
            "solar_rad_wm2": (("time", "unit_id"), solar_rad_wm2),
            "wind_ms": (("time", "unit_id"), wind_ms),
            "rh_pct": (("time", "unit_id"), rh_pct),
            "soil_moisture": (("time", "unit_id"), soil_moisture),
            "ndsi": (("time", "unit_id"), ndsi),
            "cloud_fraction": (("time", "unit_id"), cloud_fraction),
            "sar_wet_snow": (("time", "unit_id"), sar_wet_snow),
            "seas5_snow_anom": (("time", "unit_id"), seas5_snow_anom),
            "nao_index": (("time", "unit_id"), nao_index),
            "enso_index": (("time", "unit_id"), enso_index),
            "wd_index": (("time", "unit_id"), wd_index),
        },
        coords={
            "time": times_ns,
            "unit_id": np.asarray(unit_ids, dtype=str),
            "subregion": ("unit_id", np.asarray([str(u.subregion) for u in units], dtype=str)),
            "basin": ("unit_id", np.asarray([u.basin for u in units], dtype=str)),
            "elev_low_m": (
                "unit_id",
                np.asarray([u.elevation_band_m[0] for u in units], dtype=np.int32),
            ),
            "elev_high_m": (
                "unit_id",
                np.asarray([u.elevation_band_m[1] for u in units], dtype=np.int32),
            ),
            "area_km2": ("unit_id", np.asarray([u.area_km2 for u in units], dtype=np.float64)),
            "centroid_lat": (
                "unit_id",
                np.asarray([u.centroid_lat for u in units], dtype=np.float64),
            ),
            "centroid_lon": (
                "unit_id",
                np.asarray([u.centroid_lon for u in units], dtype=np.float64),
            ),
        },
        attrs={
            "title": "Synthetic Ladakh Multi-Modal Climate Cube",
            "basin": "Indus_Ladakh",
            "synthetic_audit": synthetic_audit,
        },
    )

    write_cube_zarr_v3(ds, path, chunks={"time": min(120, n_time), "unit_id": n_units})
    return ds


__all__ = [
    "LADAKH_ELEVATION_BANDS",
    "LADAKH_SUBREGIONS",
    "build_default_ladakh_spatial_units",
    "generate_synthetic_ladakh_cube",
]
