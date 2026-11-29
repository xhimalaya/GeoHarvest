"""Atmospheric Thermodynamics Physics Module (Objective 1 — EQ001, EQ002, Psychrometrics).

Implements vectorized, unit-explicit thermodynamic relations calibrated for
high-altitude Third Pole environments (Ladakh surface pressures ~450–700 hPa).
"""

from __future__ import annotations

import numpy as np
from numpy.typing import ArrayLike

# Fundamental physical constants (CODATA / WMO)
KELVIN_OFFSET: float = 273.15
R_DRY_AIR: float = 287.058       # J / (kg * K)
R_WATER_VAPOUR: float = 461.52   # J / (kg * K)
EPSILON: float = R_DRY_AIR / R_WATER_VAPOUR  # ~0.62199
CP_DRY_AIR: float = 1004.67      # J / (kg * K)
L_VAPORIZATION_0C: float = 2.501e6   # J / kg at 0 degC
L_SUBLIMATION_0C: float = 2.834e6    # J / kg over ice
E0_HPA: float = 6.112            # Reference saturation vapour pressure at 0 degC (hPa)


def saturation_vapour_pressure_liquid(temp_c: ArrayLike) -> np.ndarray:
    """Compute equilibrium saturation vapour pressure over liquid water (hPa).

    Uses the WMO / Bolton (1980) formulation valid across [-45, +50] degC
    (including supercooled cloud liquid water in convective towers).
    """
    t = np.asarray(temp_c, dtype=np.float64)
    return E0_HPA * np.exp((17.67 * t) / (t + 243.5))


def saturation_vapour_pressure_ice(temp_c: ArrayLike) -> np.ndarray:
    """Compute equilibrium saturation vapour pressure over pure ice (hPa) (EQ002).

    Uses the Magnus-Tetens ice formulation valid down to -65 degC across Ladakh winters.
    """
    t = np.asarray(temp_c, dtype=np.float64)
    return 6.1078 * np.exp((21.8745584 * t) / (t + 265.5))


def clausius_clapeyron_slope(temp_c: ArrayLike, over_ice: bool = False) -> np.ndarray:
    """Compute Clausius-Clapeyron derivative de_s/dT in hPa/K (EQ001 & EQ002).

    Formula:
        de_s / dT = (L * e_s) / (R_v * T^2)
    """
    t_c = np.asarray(temp_c, dtype=np.float64)
    t_k = t_c + KELVIN_OFFSET
    if over_ice:
        e_s = saturation_vapour_pressure_ice(t_c)
        latent = L_SUBLIMATION_0C
    else:
        e_s = saturation_vapour_pressure_liquid(t_c)
        latent = L_VAPORIZATION_0C
    return (latent * e_s) / (R_WATER_VAPOUR * (t_k ** 2))


def specific_humidity_from_rh(
    temp_c: ArrayLike,
    rh_percent: ArrayLike,
    pressure_hpa: ArrayLike,
    over_ice_below_freezing: bool = False,
) -> np.ndarray:
    """Convert air temperature (degC), relative humidity (%), and pressure (hPa) to q (kg/kg)."""
    t_c = np.asarray(temp_c, dtype=np.float64)
    rh = np.clip(np.asarray(rh_percent, dtype=np.float64), 0.0, 105.0) / 100.0
    p = np.asarray(pressure_hpa, dtype=np.float64)

    e_liq = saturation_vapour_pressure_liquid(t_c)
    if over_ice_below_freezing:
        e_ice = saturation_vapour_pressure_ice(t_c)
        e_s = np.where(t_c < 0.0, e_ice, e_liq)
    else:
        e_s = e_liq

    e = np.minimum(rh * e_s, 0.99 * p)
    return (EPSILON * e) / (p - (1.0 - EPSILON) * e)


def dewpoint_from_temp_rh(temp_c: ArrayLike, rh_percent: ArrayLike) -> np.ndarray:
    """Compute isobaric dew-point temperature T_d (degC) from T_a (degC) and RH (%)."""
    t_c = np.asarray(temp_c, dtype=np.float64)
    rh = np.clip(np.asarray(rh_percent, dtype=np.float64), 1e-3, 100.0) / 100.0
    e = rh * saturation_vapour_pressure_liquid(t_c)
    ln_ratio = np.log(np.maximum(e / E0_HPA, 1e-12))
    return (243.5 * ln_ratio) / (17.67 - ln_ratio)


def moist_air_density(
    temp_c: ArrayLike,
    pressure_hpa: ArrayLike,
    specific_humidity: ArrayLike = 0.0,
) -> np.ndarray:
    """Compute moist air density rho (kg/m^3) accounting for virtual temperature and altitude pressure."""
    t_k = np.asarray(temp_c, dtype=np.float64) + KELVIN_OFFSET
    p_pa = np.asarray(pressure_hpa, dtype=np.float64) * 100.0
    q = np.asarray(specific_humidity, dtype=np.float64)
    t_virtual = t_k * (1.0 + 0.6078 * q)
    return p_pa / (R_DRY_AIR * t_virtual)


def psychrometric_wet_bulb_temperature(
    temp_c: ArrayLike,
    rh_percent: ArrayLike,
    pressure_hpa: ArrayLike,
    max_iter: int = 12,
) -> np.ndarray:
    """Solve isobaric psychrometric wet-bulb temperature T_w (degC) via Newton-Raphson.

    Unlike empirical sea-level formulas (e.g. Stull 2011 calibrated at 1013.25 hPa),
    this explicitly incorporates high-altitude station pressure p_s (e.g., 520–680 hPa
    in Ladakh), where the psychrometric constant gamma = (c_p * p_s) / (epsilon * L)
    is ~35–50% smaller than at sea level!
    """
    t_a = np.asarray(temp_c, dtype=np.float64)
    rh = np.clip(np.asarray(rh_percent, dtype=np.float64), 0.1, 100.0) / 100.0
    p = np.asarray(pressure_hpa, dtype=np.float64)

    e_actual = rh * saturation_vapour_pressure_liquid(t_a)
    # Initial guess midway between dewpoint and dry-bulb
    t_d = dewpoint_from_temp_rh(t_a, rh * 100.0)
    t_w = 0.5 * (t_a + t_d)

    for _ in range(max_iter):
        latent = np.where(t_w < 0.0, L_SUBLIMATION_0C, L_VAPORIZATION_0C)
        gamma = (CP_DRY_AIR * p) / (EPSILON * latent)  # hPa / K
        e_sw = np.where(
            t_w < 0.0,
            saturation_vapour_pressure_ice(t_w),
            saturation_vapour_pressure_liquid(t_w),
        )
        de_sw = np.where(
            t_w < 0.0,
            clausius_clapeyron_slope(t_w, over_ice=True),
            clausius_clapeyron_slope(t_w, over_ice=False),
        )
        # Psychrometric balance f(T_w) = e_sw(T_w) - e_actual + gamma * (T_w - T_a) = 0
        f_val = e_sw - e_actual + gamma * (t_w - t_a)
        df_dtw = de_sw + gamma
        step = f_val / np.maximum(df_dtw, 1e-9)
        t_w = t_w - step

    return np.minimum(t_w, t_a)
