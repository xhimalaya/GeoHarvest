"""Distribution-free split conformal calibration and post-hoc ontology physical guardrails."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
from scipy.stats import norm

from geoharvest_ai.experts.base import TARGET_TO_PHYSICAL
from geoharvest_ai.knowledge.ontology import PhysicalKnowledgeGraph

Z_80: float = float(norm.ppf(0.90))  # ~1.2815515655
Z_90: float = float(norm.ppf(0.95))  # ~1.6448536270
MIN_CALIBRATED_STD: float = 1e-3


def compute_conformal_quantile(scores: np.ndarray, alpha: float) -> float:
    """Finite-sample conformal quantile ``ceil((n + 1) * (1 - alpha)) / n`` over nonconformity."""
    if not (0.0 < alpha < 1.0):
        raise ValueError(f"alpha must be in (0, 1), got {alpha}")
    finite = np.asarray(scores, dtype=np.float64)
    finite = finite[np.isfinite(finite) & (finite >= 0.0)]
    n = len(finite)
    if n == 0:
        return float(norm.ppf(1.0 - alpha / 2.0))
    level = min(1.0, math.ceil((n + 1) * (1.0 - alpha)) / float(n))
    return float(np.quantile(finite, level, method="higher"))


class AdaptiveSplitConformalCalibrator:
    """Locally normalized split conformal calibrator fitted strictly on an OOF calibration tail."""

    def __init__(self, *, min_subgroup_samples: int = 30) -> None:
        if min_subgroup_samples < 5:
            raise ValueError(f"min_subgroup_samples must be >= 5, got {min_subgroup_samples}")
        self._min_subgroup_samples = int(min_subgroup_samples)
        self._is_fitted: bool = False
        self.q80_global_: float = Z_80
        self.q90_global_: float = Z_90
        self.q80_by_group_: dict[str, float] = {}
        self.q90_by_group_: dict[str, float] = {}
        self.global_scores_: np.ndarray = np.array([], dtype=np.float64)
        self.subgroup_scores_: dict[str, np.ndarray] = {}

    @property
    def is_fitted(self) -> bool:
        """Whether conformal quantiles have been calibrated on OOF data."""
        return self._is_fitted

    @property
    def min_subgroup_samples(self) -> int:
        """Minimum calibration residuals required before using subgroup-specific quantiles."""
        return self._min_subgroup_samples

    def fit(
        self,
        df_cal: pd.DataFrame,
        *,
        y_col: str = "obs_target_anomaly",
        pred_col: str = "combined_pred",
        std_col: str = "ensemble_std",
        subgroup_col: str = "subregion",
    ) -> AdaptiveSplitConformalCalibrator:
        """Fit locally normalized conformal quantiles strictly on ``df_cal``."""
        y_true = pd.to_numeric(df_cal[y_col], errors="coerce").to_numpy(dtype=np.float64)
        y_pred = pd.to_numeric(df_cal[pred_col], errors="coerce").to_numpy(dtype=np.float64)
        e_std = pd.to_numeric(df_cal[std_col], errors="coerce").to_numpy(dtype=np.float64)

        valid = np.isfinite(y_true) & np.isfinite(y_pred) & np.isfinite(e_std) & (e_std > 0.0)
        if not bool(np.any(valid)):
            self.global_scores_ = np.array([], dtype=np.float64)
            self.subgroup_scores_ = {}
            self.q80_global_ = Z_80
            self.q90_global_ = Z_90
            self.q80_by_group_ = {}
            self.q90_by_group_ = {}
            self._is_fitted = True
            return self

        scores = np.abs(y_true[valid] - y_pred[valid]) / np.clip(e_std[valid], 1e-6, None)
        self.global_scores_ = scores.copy()

        q80_g = max(0.1, compute_conformal_quantile(scores, alpha=0.20))
        q90_g = max(q80_g, compute_conformal_quantile(scores, alpha=0.10))
        self.q80_global_ = q80_g
        self.q90_global_ = q90_g

        self.q80_by_group_ = {}
        self.q90_by_group_ = {}
        self.subgroup_scores_ = {}

        if subgroup_col in df_cal.columns:
            groups = df_cal.loc[valid, subgroup_col].astype(str).to_numpy()
            for grp in sorted(set(groups)):
                grp_scores = scores[groups == grp]
                self.subgroup_scores_[grp] = grp_scores.copy()
                if len(grp_scores) >= self._min_subgroup_samples:
                    q80_s = max(0.1, compute_conformal_quantile(grp_scores, alpha=0.20))
                    q90_s = max(q80_s, compute_conformal_quantile(grp_scores, alpha=0.10))
                    self.q80_by_group_[grp] = q80_s
                    self.q90_by_group_[grp] = q90_s

        self._is_fitted = True
        return self

    def get_quantiles_for_group(self, subgroup: str | None) -> tuple[float, float]:
        """Return ``(q80, q90)`` using subgroup quantile when available else global fallback."""
        if subgroup is not None and subgroup in self.q90_by_group_:
            return self.q80_by_group_[subgroup], self.q90_by_group_[subgroup]
        return self.q80_global_, self.q90_global_

    def calibrate(
        self,
        df_preds: pd.DataFrame,
        *,
        pred_col: str = "combined_pred",
        std_col: str = "ensemble_std",
        subgroup_col: str = "subregion",
    ) -> pd.DataFrame:
        """Emit calibrated 80%/90% intervals and equivalent Gaussian ``calibrated_std``."""
        if not self._is_fitted:
            raise RuntimeError("AdaptiveSplitConformalCalibrator must be fitted before calibrate()")

        out = df_preds.copy()
        y_hat = pd.to_numeric(out[pred_col], errors="coerce").to_numpy(dtype=np.float64)
        e_std = np.clip(
            pd.to_numeric(out[std_col], errors="coerce").to_numpy(dtype=np.float64),
            MIN_CALIBRATED_STD,
            None,
        )

        n_rows = len(out)
        q80_vec = np.full(n_rows, self.q80_global_, dtype=np.float64)
        q90_vec = np.full(n_rows, self.q90_global_, dtype=np.float64)
        if subgroup_col in out.columns and self.q90_by_group_:
            grps = out[subgroup_col].astype(str).to_numpy()
            for i, g in enumerate(grps):
                q80_vec[i], q90_vec[i] = self.get_quantiles_for_group(g)

        half_80 = q80_vec * e_std
        half_90 = np.maximum(half_80, q90_vec * e_std)
        cal_std = np.maximum(MIN_CALIBRATED_STD, (q90_vec / Z_90) * e_std)

        out["lower_80"] = y_hat - half_80
        out["upper_80"] = y_hat + half_80
        out["lower_90"] = y_hat - half_90
        out["upper_90"] = y_hat + half_90
        out["calibrated_std"] = cal_std
        return out


def apply_physical_guardrails(
    df_preds: pd.DataFrame,
    kg: PhysicalKnowledgeGraph,
    *,
    clamp_to_valid_range: bool = True,
) -> pd.DataFrame:
    """Validate meta-predictions against ontology physical bounds and optionally clamp excursions.

    Uses fold-local training climatology parameters (``obs_clim_mean``, ``obs_clim_std`` —
    strictly fitted on ``t <= fit_end_date`` in Phase 4) to reconstruct physical values,
    preserves ``raw_combined_pred``, logs ``physics_flags``, and maintains
    ``lower_90 <= lower_80 <= combined_pred <= upper_80 <= upper_90``.
    """
    out = df_preds.copy().reset_index(drop=True)
    raw_preds = pd.to_numeric(out["combined_pred"], errors="coerce").to_numpy(dtype=np.float64)
    out["raw_combined_pred"] = raw_preds.copy()

    has_intervals = all(c in out.columns for c in ("lower_80", "upper_80", "lower_90", "upper_90"))
    lo80 = out["lower_80"].to_numpy(dtype=np.float64).copy() if has_intervals else None
    hi80 = out["upper_80"].to_numpy(dtype=np.float64).copy() if has_intervals else None
    lo90 = out["lower_90"].to_numpy(dtype=np.float64).copy() if has_intervals else None
    hi90 = out["upper_90"].to_numpy(dtype=np.float64).copy() if has_intervals else None

    new_preds = raw_preds.copy()
    all_flags: list[list[str]] = []
    clamped_flags: list[bool] = []

    has_clim = ("obs_clim_mean" in out.columns) and ("obs_clim_std" in out.columns)
    c_means = (
        pd.to_numeric(out["obs_clim_mean"], errors="coerce").to_numpy(dtype=np.float64)
        if has_clim
        else None
    )
    c_stds = (
        pd.to_numeric(out["obs_clim_std"], errors="coerce").to_numpy(dtype=np.float64)
        if has_clim
        else None
    )

    for i in range(len(out)):
        t_var = str(out.at[i, "target_variable"])
        pred_val = float(raw_preds[i])
        cm = float(c_means[i]) if (c_means is not None and math.isfinite(c_means[i])) else None
        cs = (
            float(c_stds[i])
            if (c_stds is not None and math.isfinite(c_stds[i]) and c_stds[i] > 1e-6)
            else None
        )

        flags = kg.validate_prediction_physics(t_var, pred_val, clim_mean=cm, clim_std=cs)
        clamped = False

        if clamp_to_valid_range and cm is not None and cs is not None:
            phys_map: dict[str, str] = {str(k): v for k, v in TARGET_TO_PHYSICAL.items()}
            phys_name = phys_map.get(t_var, t_var)
            if phys_name in kg.node_names:
                v_low, v_high = kg.get_node(phys_name).valid_range
                phys_val = cm + pred_val * cs
                if phys_val < v_low or phys_val > v_high:
                    clamped_phys = min(max(phys_val, v_low), v_high)
                    clamped_anom = (clamped_phys - cm) / cs
                    new_preds[i] = clamped_anom
                    clamped = True
                    if has_intervals and lo80 is not None and hi80 is not None:
                        assert lo90 is not None and hi90 is not None
                        lo80[i] = min(lo80[i], clamped_anom)
                        hi80[i] = max(hi80[i], clamped_anom)
                        lo90[i] = min(lo90[i], lo80[i])
                        hi90[i] = max(hi90[i], hi80[i])

        all_flags.append(flags)
        clamped_flags.append(clamped)

    out["combined_pred"] = new_preds
    if has_intervals and lo80 is not None and hi80 is not None:
        assert lo90 is not None and hi90 is not None
        out["lower_80"] = lo80
        out["upper_80"] = hi80
        out["lower_90"] = lo90
        out["upper_90"] = hi90
    out["physics_flags"] = all_flags
    out["physics_flag_count"] = [len(fl) for fl in all_flags]
    out["guardrail_clamped"] = clamped_flags
    return out


__all__ = [
    "AdaptiveSplitConformalCalibrator",
    "MIN_CALIBRATED_STD",
    "Z_80",
    "Z_90",
    "apply_physical_guardrails",
    "compute_conformal_quantile",
]
