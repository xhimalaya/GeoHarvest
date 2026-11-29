"""Atmospheric Dynamics & Orographic Transport Module (Objective 1 — EQ003, EQ004, EQ005).

Implements horizontal moisture transport F_q, moisture flux convergence MFC,
terrain-induced uplift w_terrain, and physical wind-role disambiguation (Section 4.1).
"""

from __future__ import annotations

from typing import Dict, Tuple
import numpy as np
from numpy.typing import ArrayLike

from research.third_pole.physics.thermodynamics import moist_air_density


def wind_components_from_speed_dir(
    wind_speed_ms: ArrayLike,
    wind_dir_deg: ArrayLike,
) -> Tuple[np.ndarray, np.ndarray]:
    """Convert meteorological wind speed (m/s) and 'from' direction (deg) to (u, v) in m/s."""
    spd = np.asarray(wind_speed_ms, dtype=np.float64)
    rad = np.deg2rad(np.asarray(wind_dir_deg, dtype=np.float64))
    u = -spd * np.sin(rad)
    v = -spd * np.cos(rad)
    return u, v


def moisture_transport_vector(
    u_ms: ArrayLike,
    v_ms: ArrayLike,
    specific_humidity_kgkg: ArrayLike,
    temp_c: ArrayLike,
    pressure_hpa: ArrayLike,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compute horizontal moisture flux F_q = rho * q * V in kg/(m^2 * s) (EQ003).

    Returns:
        (F_qx, F_qy, F_q_magnitude)
    """
    u = np.asarray(u_ms, dtype=np.float64)
    v = np.asarray(v_ms, dtype=np.float64)
    q = np.asarray(specific_humidity_kgkg, dtype=np.float64)
    rho = moist_air_density(temp_c, pressure_hpa, q)
    fq_x = rho * q * u
    fq_y = rho * q * v
    fq_mag = np.hypot(fq_x, fq_y)
    return fq_x, fq_y, fq_mag


def moisture_flux_convergence_grid(
    fq_x: np.ndarray,
    fq_y: np.ndarray,
    dx_m: float,
    dy_m: float,
) -> np.ndarray:
    """Compute horizontal moisture flux convergence MFC = -div_h(F_q) in kg/(m^3 * s) (EQ004).

    Positive MFC (> 0) indicates net vapour accumulation supporting cloud/precipitation;
    negative MFC (< 0) indicates moisture divergence / drying.
    """
    if fq_x.ndim != 2 or fq_y.ndim != 2 or fq_x.shape != fq_y.shape:
        raise ValueError("fq_x and fq_y must be 2D arrays of matching shape (ny, nx).")
    dfqx_dx = np.gradient(fq_x, dx_m, axis=1)
    dfqy_dy = np.gradient(fq_y, dy_m, axis=0)
    return -(dfqx_dx + dfqy_dy)


def terrain_induced_uplift(
    u_ms: ArrayLike,
    v_ms: ArrayLike,
    dh_dx: ArrayLike,
    dh_dy: ArrayLike,
) -> np.ndarray:
    """Compute kinematic terrain-forced vertical motion w_terrain (m/s) (EQ005).

    Formula:
        w_terrain ≈ u * (dh/dx) + v * (dh/dy)
    """
    u = np.asarray(u_ms, dtype=np.float64)
    v = np.asarray(v_ms, dtype=np.float64)
    gx = np.asarray(dh_dx, dtype=np.float64)
    gy = np.asarray(dh_dy, dtype=np.float64)
    return u * gx + v * gy


def terrain_uplift_from_slope_aspect(
    wind_speed_ms: ArrayLike,
    wind_dir_deg: ArrayLike,
    slope_deg: ArrayLike,
    aspect_deg: ArrayLike,
) -> np.ndarray:
    """Compute w_terrain (m/s) directly from meteorological wind (spd, from-azimuth) and DEM (slope, aspect).

    When wind blows FROM the downslope aspect direction (wind_dir == aspect), air is forced
    directly upslope -> maximum positive uplift w_terrain = +V * tan(slope).
    When wind blows FROM upslope toward downslope, w_terrain < 0 (katabatic / foehn descent).
    """
    spd = np.asarray(wind_speed_ms, dtype=np.float64)
    w_dir = np.deg2rad(np.asarray(wind_dir_deg, dtype=np.float64))
    slope = np.deg2rad(np.clip(np.asarray(slope_deg, dtype=np.float64), 0.0, 85.0))
    aspect = np.deg2rad(np.asarray(aspect_deg, dtype=np.float64))
    # Alignment cosine: +1 when wind blows from downslope aspect (upslope flow), -1 when downslope
    upslope_alignment = np.cos(w_dir - aspect)
    return spd * np.tan(slope) * upslope_alignment


def diagnose_wind_physical_role(
    wind_speed_ms: float,
    wind_dir_deg: float,
    specific_humidity_kgkg: float,
    temp_c: float,
    pressure_hpa: float,
    slope_deg: float,
    aspect_deg: float,
    moisture_convergence: float = 0.0,
) -> Dict[str, object]:
    """Disambiguate the physical role of wind rather than applying naive speed thresholds (Section 4.1).

    Evaluates whether wind is:
      1. Driving moist upslope orographic lifting ('moist_orographic_uplift')
      2. Causing downslope foehn/subsidence drying ('downslope_foehn_subsidence')
      3. Scouring/redistributing existing dry snow without moisture supply ('dry_blowing_snow_redistribution')
      4. Advecting moisture horizontally across flat terrain ('horizontal_moisture_advection')
      5. Weak/quiescent ('quiescent_local_regime')
    """
    u, v = wind_components_from_speed_dir(wind_speed_ms, wind_dir_deg)
    _, _, fq_mag = moisture_transport_vector(u, v, specific_humidity_kgkg, temp_c, pressure_hpa)
    w_terr = float(terrain_uplift_from_slope_aspect(wind_speed_ms, wind_dir_deg, slope_deg, aspect_deg))

    if wind_speed_ms < 2.0:
        regime = "quiescent_local_regime"
    elif w_terr >= 0.08 and (fq_mag >= 0.015 or moisture_convergence > 0.0):
        regime = "moist_orographic_uplift"
    elif w_terr <= -0.08:
        regime = "downslope_foehn_subsidence"
    elif wind_speed_ms >= 7.0 and specific_humidity_kgkg < 0.0025 and moisture_convergence <= 0.0:
        regime = "dry_blowing_snow_redistribution"
    else:
        regime = "horizontal_moisture_advection"

    return {
        "u_ms": float(u),
        "v_ms": float(v),
        "moisture_flux_kg_m2_s": float(fq_mag),
        "w_terrain_ms": w_terr,
        "moisture_convergence": float(moisture_convergence),
        "physical_wind_regime": regime,
        "supports_precipitation_genesis": regime == "moist_orographic_uplift" or (moisture_convergence > 0 and fq_mag >= 0.015),
        "snow_drift_false_alarm_risk": regime == "dry_blowing_snow_redistribution",
    }
