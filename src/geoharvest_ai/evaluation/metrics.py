"""Climate-grade deterministic & probabilistic forecast verification metrics."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any, Literal

import numpy as np
import pandas as pd
from numpy.typing import ArrayLike
from scipy.stats import norm

_INV_SQRT_PI: float = 1.0 / math.sqrt(math.pi)
_DEFAULT_Q10_Z: float = -1.2815515655446004
_DEFAULT_Q90_Z: float = 1.2815515655446004


def _finite_pair(y_true: ArrayLike, y_pred: ArrayLike) -> tuple[np.ndarray, np.ndarray]:
    yt = np.asarray(y_true, dtype=np.float64).ravel()
    yp = np.asarray(y_pred, dtype=np.float64).ravel()
    if yt.shape != yp.shape:
        raise ValueError(f"Shape mismatch: y_true={yt.shape}, y_pred={yp.shape}")
    mask = np.isfinite(yt) & np.isfinite(yp)
    return yt[mask], yp[mask]


def _finite_triple(
    y_true: ArrayLike,
    y_pred: ArrayLike,
    pred_std: ArrayLike,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    yt = np.asarray(y_true, dtype=np.float64).ravel()
    yp = np.asarray(y_pred, dtype=np.float64).ravel()
    sd = np.asarray(pred_std, dtype=np.float64).ravel()
    if not (yt.shape == yp.shape == sd.shape):
        raise ValueError(
            f"Shape mismatch: y_true={yt.shape}, y_pred={yp.shape}, pred_std={sd.shape}"
        )
    mask = np.isfinite(yt) & np.isfinite(yp) & np.isfinite(sd)
    return yt[mask], yp[mask], np.clip(sd[mask], 1e-6, None)


def rmse(y_true: ArrayLike, y_pred: ArrayLike) -> float:
    """Root Mean Squared Error over finite observation-forecast pairs."""
    yt, yp = _finite_pair(y_true, y_pred)
    if len(yt) == 0:
        return float("nan")
    return float(np.sqrt(np.mean((yt - yp) ** 2)))


def mae(y_true: ArrayLike, y_pred: ArrayLike) -> float:
    """Mean Absolute Error over finite observation-forecast pairs."""
    yt, yp = _finite_pair(y_true, y_pred)
    if len(yt) == 0:
        return float("nan")
    return float(np.mean(np.abs(yt - yp)))


def anomaly_correlation_coeff(y_true: ArrayLike, y_pred: ArrayLike) -> float:
    """Pearson Anomaly Correlation Coefficient (returns ``0.0`` cleanly on zero variance)."""
    yt, yp = _finite_pair(y_true, y_pred)
    if len(yt) < 2:
        return 0.0
    yt_c = yt - float(np.mean(yt))
    yp_c = yp - float(np.mean(yp))
    denom = math.sqrt(float(np.sum(yt_c * yt_c)) * float(np.sum(yp_c * yp_c)))
    if denom <= 1e-12:
        return 0.0
    corr = float(np.sum(yt_c * yp_c) / denom)
    return float(np.clip(corr, -1.0, 1.0))


def gaussian_crps(y_true: ArrayLike, y_pred: ArrayLike, pred_std: ArrayLike) -> float:
    """Exact closed-form analytic Gaussian Continuous Ranked Probability Score (CRPS)."""
    yt, yp, sigma = _finite_triple(y_true, y_pred, pred_std)
    if len(yt) == 0:
        return float("nan")
    z = (yt - yp) / sigma
    cdf = norm.cdf(z)
    pdf = norm.pdf(z)
    crps_vals = sigma * (z * (2.0 * cdf - 1.0) + 2.0 * pdf - _INV_SQRT_PI)
    return float(np.mean(crps_vals))


def extreme_brier_skill_score(
    y_true: ArrayLike,
    y_pred: ArrayLike,
    pred_std: ArrayLike,
    threshold: float | ArrayLike,
    *,
    tail: Literal["low", "high"],
    base_rate: float = 0.10,
) -> float:
    """Brier Skill Score for Gaussian tail exceedance vs. climatological ``base_rate``."""
    if tail not in ("low", "high"):
        raise ValueError(f"tail must be 'low' or 'high', got {tail!r}")
    if not (0.0 < base_rate < 1.0):
        raise ValueError(f"base_rate must be in (0, 1), got {base_rate}")

    yt_all = np.asarray(y_true, dtype=np.float64).ravel()
    yp_all = np.asarray(y_pred, dtype=np.float64).ravel()
    sd_all = np.asarray(pred_std, dtype=np.float64).ravel()
    if not (yt_all.shape == yp_all.shape == sd_all.shape):
        raise ValueError("y_true, y_pred, and pred_std must have matching shapes")

    thr_arr = np.broadcast_to(np.asarray(threshold, dtype=np.float64), yt_all.shape).ravel()
    mask = np.isfinite(yt_all) & np.isfinite(yp_all) & np.isfinite(sd_all) & np.isfinite(thr_arr)
    if not bool(np.any(mask)):
        return 0.0

    yt = yt_all[mask]
    yp = yp_all[mask]
    sigma = np.clip(sd_all[mask], 1e-6, None)
    thr = thr_arr[mask]

    if tail == "low":
        obs_event = (yt <= thr).astype(np.float64)
        prob_event = norm.cdf((thr - yp) / sigma)
    else:
        obs_event = (yt >= thr).astype(np.float64)
        prob_event = norm.sf((thr - yp) / sigma)

    brier_model = float(np.mean((prob_event - obs_event) ** 2))
    brier_ref = float(np.mean((obs_event - base_rate) ** 2))
    if brier_ref <= 1e-12:
        return 0.0
    return float(1.0 - brier_model / brier_ref)


def skill_score_vs_baseline(
    model_score: float,
    baseline_score: float,
    *,
    lower_is_better: bool = True,
) -> float:
    """Relative skill score vs. a reference baseline (positive = improvement)."""
    if not (math.isfinite(model_score) and math.isfinite(baseline_score)):
        return 0.0
    if abs(baseline_score) <= 1e-12:
        return 0.0
    if lower_is_better:
        return float(1.0 - (model_score / baseline_score))
    return float((model_score - baseline_score) / abs(baseline_score))


def calibration_ratio(y_true: ArrayLike, y_pred: ArrayLike, pred_std: ArrayLike) -> float:
    """Ratio ``RMSE / mean(pred_std)`` (ideal calibrated Gaussian spread ~ ``1.0``)."""
    yt, yp, sigma = _finite_triple(y_true, y_pred, pred_std)
    if len(yt) == 0:
        return float("nan")
    mean_sd = float(np.mean(sigma))
    if mean_sd <= 1e-12:
        return float("nan")
    return float(math.sqrt(float(np.mean((yt - yp) ** 2))) / mean_sd)


def empirical_coverage(y_true: ArrayLike, lower: ArrayLike, upper: ArrayLike) -> float:
    """Fraction of finite observations falling inside ``[lower, upper]``."""
    yt = np.asarray(y_true, dtype=np.float64).ravel()
    lo = np.asarray(lower, dtype=np.float64).ravel()
    hi = np.asarray(upper, dtype=np.float64).ravel()
    if not (yt.shape == lo.shape == hi.shape):
        raise ValueError("y_true, lower, and upper must have matching shapes")
    mask = np.isfinite(yt) & np.isfinite(lo) & np.isfinite(hi)
    if not bool(np.any(mask)):
        return float("nan")
    covered = (yt[mask] >= lo[mask]) & (yt[mask] <= hi[mask])
    return float(np.mean(covered.astype(np.float64)))


def compute_stratified_metrics(
    df: pd.DataFrame,
    expert_names: Sequence[str],
    *,
    group_by: Sequence[str] = ("target_variable", "lead_months"),
    baseline_expert: str = "climatology",
    seas5_expert: str = "dynamical_seas5",
) -> pd.DataFrame:
    """Compute stratified climate-grade metrics across experts and relative skill scores."""
    if df.empty:
        return pd.DataFrame()
    if "obs_target_anomaly" not in df.columns:
        raise KeyError("Input DataFrame must contain 'obs_target_anomaly'")

    group_cols = [c for c in group_by if c in df.columns]
    if group_cols:
        grouped_iter: list[tuple[dict[str, Any], pd.DataFrame]] = []
        for keys, sub_df in df.groupby(group_cols, sort=True, dropna=False):
            key_tuple = keys if isinstance(keys, tuple) else (keys,)
            meta = dict(zip(group_cols, key_tuple, strict=True))
            grouped_iter.append((meta, sub_df))
    else:
        grouped_iter = [({}, df)]

    rows: list[dict[str, Any]] = []
    for meta, sub_df in grouped_iter:
        y_true = sub_df["obs_target_anomaly"].to_numpy(dtype=np.float64)
        q10: float | np.ndarray = (
            sub_df["obs_q10_threshold"].to_numpy(dtype=np.float64)
            if "obs_q10_threshold" in sub_df.columns
            else _DEFAULT_Q10_Z
        )
        q90: float | np.ndarray = (
            sub_df["obs_q90_threshold"].to_numpy(dtype=np.float64)
            if "obs_q90_threshold" in sub_df.columns
            else _DEFAULT_Q90_Z
        )

        group_rows: dict[str, dict[str, Any]] = {}
        for expert in expert_names:
            pred_col = f"pred_{expert}"
            std_col = f"std_{expert}"
            if pred_col not in sub_df.columns or std_col not in sub_df.columns:
                continue
            y_pred = sub_df[pred_col].to_numpy(dtype=np.float64)
            y_std = sub_df[std_col].to_numpy(dtype=np.float64)

            row: dict[str, Any] = {
                **meta,
                "expert": expert,
                "n_samples": int(np.sum(np.isfinite(y_true) & np.isfinite(y_pred))),
                "rmse": rmse(y_true, y_pred),
                "mae": mae(y_true, y_pred),
                "acc": anomaly_correlation_coeff(y_true, y_pred),
                "crps": gaussian_crps(y_true, y_pred, y_std),
                "extreme_low10_bss": extreme_brier_skill_score(
                    y_true, y_pred, y_std, q10, tail="low", base_rate=0.10
                ),
                "extreme_high10_bss": extreme_brier_skill_score(
                    y_true, y_pred, y_std, q90, tail="high", base_rate=0.10
                ),
                "mean_pred_std": float(np.nanmean(y_std)) if len(y_std) > 0 else float("nan"),
                "calibration_ratio": calibration_ratio(y_true, y_pred, y_std),
            }
            group_rows[expert] = row

        clim_row = group_rows.get(baseline_expert)
        seas5_row = group_rows.get(seas5_expert)
        for expert in expert_names:
            if expert not in group_rows:
                continue
            row = group_rows[expert]
            row["rmse_skill_vs_clim"] = (
                skill_score_vs_baseline(row["rmse"], clim_row["rmse"])
                if clim_row is not None
                else 0.0
            )
            row["crps_skill_vs_clim"] = (
                skill_score_vs_baseline(row["crps"], clim_row["crps"])
                if clim_row is not None
                else 0.0
            )
            row["rmse_skill_vs_seas5"] = (
                skill_score_vs_baseline(row["rmse"], seas5_row["rmse"])
                if seas5_row is not None
                else 0.0
            )
            row["crps_skill_vs_seas5"] = (
                skill_score_vs_baseline(row["crps"], seas5_row["crps"])
                if seas5_row is not None
                else 0.0
            )
            rows.append(row)

    return pd.DataFrame(rows)


__all__ = [
    "anomaly_correlation_coeff",
    "calibration_ratio",
    "compute_stratified_metrics",
    "empirical_coverage",
    "extreme_brier_skill_score",
    "gaussian_crps",
    "mae",
    "rmse",
    "skill_score_vs_baseline",
]
