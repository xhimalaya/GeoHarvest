"""Precipitation Phase & Label Verification Physics Module (Objective 1 — EQ006 & Section 2.3).

Implements altitude-, humidity-, and wet-bulb-aware rain-snow phase probability
(Jennings et al. 2018 Nature Communications) and separates solid snowfall from
wind-driven snow depth redistribution.
"""

from __future__ import annotations

from typing import Dict
import numpy as np
from numpy.typing import ArrayLike

from research.third_pole.physics.thermodynamics import psychrometric_wet_bulb_temperature


def snowfall_phase_probability(
    temp_c: ArrayLike,
    rh_percent: ArrayLike,
    pressure_hpa: ArrayLike,
    wet_bulb_c: ArrayLike | None = None,
) -> np.ndarray:
    """Compute snowfall probability P_snow in [0, 1] accounting for T_a, RH, T_w, and pressure (EQ006).

    Combines the Jennings et al. (2018, Nat. Commun.) Northern Hemisphere bivariate/trivariate
    surface pressure + humidity logistic phase formulation with wet-bulb constraint:
        P_snow = 1 / (1 + exp(-10.04 + 1.41 * T_a + 0.09 * RH))
    adjusted for reduced barometric pressure in high mountains (< 700 hPa shifts the 50%
    rain-snow threshold ~0.4–0.9 degC warmer due to enhanced vapour diffusivity and reduced
    air density heat transfer).
    """
    t_a = np.asarray(temp_c, dtype=np.float64)
    rh = np.clip(np.asarray(rh_percent, dtype=np.float64), 0.0, 100.0)
    p = np.asarray(pressure_hpa, dtype=np.float64)

    if wet_bulb_c is None:
        t_w = psychrometric_wet_bulb_temperature(t_a, rh, p)
    else:
        t_w = np.asarray(wet_bulb_c, dtype=np.float64)

    # High-altitude pressure shift relative to 850 hPa mountain baseline (~ -0.0022 K^-1 per hPa drop)
    pressure_term = 0.0025 * (p - 850.0)
    # Blend Jennings (T_a, RH, p_s) exponent with explicit wet-bulb melting control around T_w = +0.5 degC
    logit_jennings = -10.04 + 1.41 * t_a + 0.09 * rh + pressure_term
    logit_wetbulb = 1.85 * (t_w - 0.45)
    combined_logit = np.clip(0.65 * logit_jennings + 0.35 * logit_wetbulb, -40.0, 40.0)
    return 1.0 / (1.0 + np.exp(combined_logit))


def partition_precipitation_phase(
    total_precip_mm_h: ArrayLike,
    temp_c: ArrayLike,
    rh_percent: ArrayLike,
    pressure_hpa: ArrayLike,
) -> Dict[str, np.ndarray]:
    """Split total precipitation intensity into solid snowfall rate P_solid and liquid rainfall P_liquid."""
    p_tot = np.maximum(np.asarray(total_precip_mm_h, dtype=np.float64), 0.0)
    p_snow = snowfall_phase_probability(temp_c, rh_percent, pressure_hpa)
    p_solid = p_tot * p_snow
    p_liquid = p_tot * (1.0 - p_snow)
    return {
        "p_snow_prob": p_snow,
        "p_solid_mm_h": p_solid,
        "p_liquid_mm_h": p_liquid,
    }


def verify_snowfall_ground_truth_label(
    measured_precip_mm_h: float,
    snow_depth_change_cm_h: float,
    wind_speed_ms: float,
    temp_c: float,
    rh_percent: float,
    pressure_hpa: float,
    moisture_convergence: float = 0.0,
) -> Dict[str, object]:
    """Enforce Section 2.3 snowfall label hygiene: separate true snowfall from wind-drifted snow depth."""
    p_snow = float(snowfall_phase_probability(temp_c, rh_percent, pressure_hpa))
    t_w = float(psychrometric_wet_bulb_temperature(temp_c, rh_percent, pressure_hpa))

    if measured_precip_mm_h >= 0.2 and p_snow >= 0.5:
        classification = "heavy_snowfall" if measured_precip_mm_h >= 2.5 else "snowfall"
        is_valid_snowfall = True
        reason = "Confirmed precipitation flux with solid phase probability >= 0.50."
    elif measured_precip_mm_h >= 0.2 and p_snow < 0.5:
        classification = "heavy_rainfall" if measured_precip_mm_h >= 10.0 else "rainfall"
        is_valid_snowfall = False
        reason = "Liquid precipitation dominates (P_snow < 0.50)."
    elif measured_precip_mm_h < 0.2 and snow_depth_change_cm_h > 0.5 and wind_speed_ms >= 6.5 and moisture_convergence <= 0.0:
        classification = "wind_snow_redistribution_artifact"
        is_valid_snowfall = False
        reason = "Snow depth rise occurred under strong wind without gauge precipitation or moisture convergence (D_s > 0)."
    else:
        classification = "non_event"
        is_valid_snowfall = False
        reason = "Below measurable precipitation threshold."

    return {
        "classification": classification,
        "is_valid_snowfall_label": is_valid_snowfall,
        "p_snow_probability": p_snow,
        "wet_bulb_temp_c": t_w,
        "rationale": reason,
    }
