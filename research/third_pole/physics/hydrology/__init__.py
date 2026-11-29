"""Hydrology & Flash Flood Physics Module (Objective 1 — EQ007, EQ009, EQ010, EQ012).

Implements catchment water storage conservation (both hard and soft error-tolerant
formulations per Frame et al. 2023 Hydrol. Process.), surface overland runoff generation,
open-channel hydraulic continuity Q = A*v, and flash-flood rising-limb diagnostics.
"""

from __future__ import annotations

from typing import Dict
import numpy as np
from numpy.typing import ArrayLike


def channel_discharge_continuity(
    cross_section_area_m2: ArrayLike,
    mean_velocity_ms: ArrayLike,
) -> np.ndarray:
    """Compute volumetric stream discharge Q = A * v in m^3/s (EQ009)."""
    area = np.maximum(np.asarray(cross_section_area_m2, dtype=np.float64), 0.0)
    vel = np.maximum(np.asarray(mean_velocity_ms, dtype=np.float64), 0.0)
    return area * vel


def discharge_rate_of_increase(
    q_current_m3s: ArrayLike,
    q_previous_m3s: ArrayLike,
    dt_hours: float = 1.0,
) -> np.ndarray:
    """Compute rate of discharge increase R_Q = (Q_t - Q_{t - dt}) / dt in m^3/(s * h) (EQ010)."""
    if dt_hours <= 0.0:
        raise ValueError("dt_hours must be strictly positive.")
    qt = np.asarray(q_current_m3s, dtype=np.float64)
    qp = np.asarray(q_previous_m3s, dtype=np.float64)
    return (qt - qp) / dt_hours


def surface_overland_runoff(
    liquid_rain_mm_h: ArrayLike,
    snowmelt_mm_h: ArrayLike,
    soil_saturation_frac: ArrayLike,
    k_sat_mm_h: ArrayLike,
    slope_deg: ArrayLike,
    frozen_ground_flag: ArrayLike = 0.0,
) -> Dict[str, np.ndarray]:
    """Partition liquid water supply (P_liq + M) into soil infiltration and surface runoff Q_surf (EQ012).

    Captures three cold-arid Himalayan flash-flood mechanisms:
      1. Hortonian infiltration excess when intense cloudburst rain > K_sat (steep bare granite/colluvium)
      2. Dunne saturation excess as S_root -> 1.0
      3. Impermeable frozen-soil runoff amplification when T_soil < 0 degC
    """
    p_liq = np.maximum(np.asarray(liquid_rain_mm_h, dtype=np.float64), 0.0)
    melt = np.maximum(np.asarray(snowmelt_mm_h, dtype=np.float64), 0.0)
    s_root = np.clip(np.asarray(soil_saturation_frac, dtype=np.float64), 0.0, 1.0)
    ksat = np.maximum(np.asarray(k_sat_mm_h, dtype=np.float64), 0.01)
    slope = np.clip(np.asarray(slope_deg, dtype=np.float64), 0.0, 85.0)
    frozen = np.clip(np.asarray(frozen_ground_flag, dtype=np.float64), 0.0, 1.0)

    water_input = p_liq + melt
    # Steep slopes reduce ponding contact time; frozen ground reduces effective permeability by ~90%
    slope_factor = np.cos(np.deg2rad(np.minimum(slope, 75.0)))
    frozen_reduction = 1.0 - 0.90 * frozen
    infiltration_capacity = ksat * (1.0 - s_root ** 1.5) * slope_factor * frozen_reduction
    actual_infiltration = np.minimum(water_input, infiltration_capacity)
    q_surf = np.maximum(0.0, water_input - actual_infiltration)

    return {
        "water_input_mm_h": water_input,
        "infiltration_capacity_mm_h": infiltration_capacity,
        "actual_infiltration_mm_h": actual_infiltration,
        "q_surf_mm_h": q_surf,
    }


def catchment_water_balance_residual(
    ds_dt_mm_h: ArrayLike,
    precip_mm_h: ArrayLike,
    q_in_mm_h: ArrayLike,
    et_mm_h: ArrayLike,
    q_out_mm_h: ArrayLike,
    soft_uncertainty_margin_mm_h: float = 1.0,
) -> Dict[str, np.ndarray]:
    """Evaluate catchment water balance dS/dt = P + Q_in - ET - Q_out (EQ007).

    Returns both:
      - hard_l2_loss: strict mass conservation residual^2
      - soft_epsilon_insensitive_loss: max(0, |residual| - margin)^2 acknowledging
        satellite precipitation undercatch, ungauged groundwater exchange, and measurement noise
        (Section 5.2; Frame et al. 2023 Hydrol. Process.).
    """
    ds = np.asarray(ds_dt_mm_h, dtype=np.float64)
    rhs = (
        np.asarray(precip_mm_h, dtype=np.float64)
        + np.asarray(q_in_mm_h, dtype=np.float64)
        - np.asarray(et_mm_h, dtype=np.float64)
        - np.asarray(q_out_mm_h, dtype=np.float64)
    )
    residual = ds - rhs
    soft_loss = np.maximum(0.0, np.abs(residual) - soft_uncertainty_margin_mm_h) ** 2
    return {
        "net_flux_mm_h": rhs,
        "mass_residual_mm_h": residual,
        "hard_l2_loss": residual ** 2,
        "soft_epsilon_insensitive_loss": soft_loss,
    }


def diagnose_flash_flood_potential(
    liquid_rain_mm_h: float,
    snowmelt_mm_h: float,
    soil_saturation_frac: float,
    k_sat_mm_h: float,
    slope_deg: float,
    drainage_area_km2: float,
    q_current_m3s: float,
    q_previous_m3s: float,
    dt_hours: float = 1.0,
    flood_threshold_m3s: float | None = None,
    frozen_ground: bool = False,
) -> Dict[str, object]:
    """Evaluate physical flash-flood generation potential and distinguish from routine diurnal snowmelt."""
    runoff = surface_overland_runoff(
        liquid_rain_mm_h=liquid_rain_mm_h,
        snowmelt_mm_h=snowmelt_mm_h,
        soil_saturation_frac=soil_saturation_frac,
        k_sat_mm_h=k_sat_mm_h,
        slope_deg=slope_deg,
        frozen_ground_flag=1.0 if frozen_ground else 0.0,
    )
    q_surf_mm_h = float(runoff["q_surf_mm_h"])
    # 1 mm/h over 1 km^2 = 1000 m^3 / 3600 s = 0.27778 m^3/s unattenuated equilibrium discharge
    unrouted_peak_supply_m3s = q_surf_mm_h * drainage_area_km2 * (1000.0 / 3600.0)
    r_q = float(discharge_rate_of_increase(q_current_m3s, q_previous_m3s, dt_hours))

    exceeds_stage = flood_threshold_m3s is not None and q_current_m3s >= flood_threshold_m3s
    rapid_rise = r_q >= max(5.0, 0.25 * max(q_previous_m3s, 1.0))

    if (exceeds_stage and rapid_rise) or (q_surf_mm_h >= 8.0 and rapid_rise):
        regime = "flash_flood_active_or_imminent"
    elif liquid_rain_mm_h < 0.5 and snowmelt_mm_h > 0.5 and not exceeds_stage:
        regime = "normal_diurnal_or_seasonal_snowmelt"
    elif q_surf_mm_h >= 3.0:
        regime = "elevated_runoff_watch"
    else:
        regime = "baseline_baseflow"

    return {
        "q_surf_mm_h": q_surf_mm_h,
        "infiltration_capacity_mm_h": float(runoff["infiltration_capacity_mm_h"]),
        "unrouted_runoff_supply_m3s": float(unrouted_peak_supply_m3s),
        "discharge_rate_of_change_m3s_h": r_q,
        "hydrological_regime": regime,
        "is_flash_flood_candidate": regime == "flash_flood_active_or_imminent",
    }
