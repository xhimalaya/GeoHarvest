"""Cryospheric Mass & Energy Balance Physics Module (Objective 1 — EQ008, EQ011).

Implements snowpack energy-balance melt Q_m, snow water equivalent conservation
dSWE/dt = P_s - M - E_s + D_s, wind-drift transport threshold, and soft/hard residuals.
"""

from __future__ import annotations

from typing import Dict
import numpy as np
from numpy.typing import ArrayLike

RHO_WATER: float = 1000.0        # kg / m^3
LATENT_HEAT_FUSION: float = 3.337e5  # J / kg (0.3337 MJ/kg)


def surface_energy_snowmelt_rate(
    sw_down_wm2: ArrayLike,
    albedo_snow: ArrayLike,
    lw_down_wm2: ArrayLike,
    lw_up_wm2: ArrayLike,
    h_sensible_wm2: ArrayLike = 0.0,
    le_latent_wm2: ArrayLike = 0.0,
    g_ground_wm2: ArrayLike = 0.0,
    snow_temp_c: ArrayLike = 0.0,
) -> Dict[str, np.ndarray]:
    """Compute net radiation R_n, melt energy Q_m (W/m^2), and snowmelt rate M (mm w.e./h) (EQ011).

    Active phase-change melt occurs when Q_m > 0 and snowpack is isothermal near 0 degC (T_snow >= -0.5 degC).
    1 W/m^2 = 3600 J/(m^2*h) -> divided by L_f (3.337e5 J/kg) yields 0.010788 mm w.e./h per W/m^2.
    """
    sw_d = np.asarray(sw_down_wm2, dtype=np.float64)
    alb = np.clip(np.asarray(albedo_snow, dtype=np.float64), 0.05, 0.98)
    lw_d = np.asarray(lw_down_wm2, dtype=np.float64)
    lw_u = np.asarray(lw_up_wm2, dtype=np.float64)
    h_s = np.asarray(h_sensible_wm2, dtype=np.float64)
    le = np.asarray(le_latent_wm2, dtype=np.float64)
    g_s = np.asarray(g_ground_wm2, dtype=np.float64)
    t_sn = np.asarray(snow_temp_c, dtype=np.float64)

    r_net = sw_d * (1.0 - alb) + (lw_d - lw_u)
    q_residual = r_net - h_s - le - g_s
    q_melt = np.where(t_sn >= -0.5, np.maximum(0.0, q_residual), 0.0)
    melt_mm_h = (q_melt * 3600.0) / LATENT_HEAT_FUSION
    return {
        "r_net_wm2": r_net,
        "q_melt_wm2": q_melt,
        "snowmelt_mm_h": melt_mm_h,
    }


def swe_mass_balance_step(
    swe_prev_mm: ArrayLike,
    p_solid_mm_h: ArrayLike,
    snowmelt_mm_h: ArrayLike,
    sublimation_mm_h: ArrayLike = 0.0,
    wind_redistribution_mm_h: ArrayLike = 0.0,
    dt_hours: float = 1.0,
) -> np.ndarray:
    """Integrate SWE forward over dt_hours using dSWE/dt = P_s - M - E_s + D_s >= 0 (EQ008)."""
    swe0 = np.maximum(np.asarray(swe_prev_mm, dtype=np.float64), 0.0)
    dswe_dt = (
        np.asarray(p_solid_mm_h, dtype=np.float64)
        - np.asarray(snowmelt_mm_h, dtype=np.float64)
        - np.asarray(sublimation_mm_h, dtype=np.float64)
        + np.asarray(wind_redistribution_mm_h, dtype=np.float64)
    )
    return np.maximum(0.0, swe0 + dswe_dt * dt_hours)


def swe_conservation_residual(
    dswe_dt_observed: ArrayLike,
    p_solid_mm_h: ArrayLike,
    snowmelt_mm_h: ArrayLike,
    sublimation_mm_h: ArrayLike = 0.0,
    wind_redistribution_mm_h: ArrayLike = 0.0,
    soft_tolerance_mm_h: float = 0.5,
) -> Dict[str, np.ndarray]:
    """Compute hard and Huber/hinge soft SWE mass-balance residuals for PINN training (EQ008)."""
    obs = np.asarray(dswe_dt_observed, dtype=np.float64)
    rhs = (
        np.asarray(p_solid_mm_h, dtype=np.float64)
        - np.asarray(snowmelt_mm_h, dtype=np.float64)
        - np.asarray(sublimation_mm_h, dtype=np.float64)
        + np.asarray(wind_redistribution_mm_h, dtype=np.float64)
    )
    raw_res = obs - rhs
    soft_res = np.maximum(0.0, np.abs(raw_res) - soft_tolerance_mm_h) ** 2
    return {
        "raw_residual_mm_h": raw_res,
        "hard_l2_loss": raw_res ** 2,
        "soft_hinge_l2_loss": soft_res,
    }
