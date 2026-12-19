"""Context-aware meta-combiners (E05-E08) with availability masking & physical gating."""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from collections.abc import Sequence

import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor
from scipy.optimize import minimize
from sklearn.linear_model import Ridge

from geoharvest_ai.evaluation.metrics import gaussian_crps, rmse
from geoharvest_ai.meta.schemas import (
    FIVE_PATHWAY_EXPERTS,
    SIX_PHYSICS_EXPERTS,
    MetaExperimentId,
    extract_issuance_context_features,
    strip_evaluation_columns,
)

MIN_ENSEMBLE_STD: float = 1e-3
_CANONICAL_SUBREGIONS: tuple[str, ...] = ("Leh", "Nubra", "Zanskar", "Changthang")
_CANONICAL_SEASONS: tuple[str, ...] = ("DJF", "MAM", "JJA", "SON")


def chronological_oof_split(
    df: pd.DataFrame,
    *,
    val_fraction: float = 0.25,
) -> tuple[np.ndarray, np.ndarray]:
    """Split a DataFrame strictly chronologically by unique ``issuance_date`` (zero shuffling)."""
    if not (0.05 <= val_fraction <= 0.5):
        raise ValueError(f"val_fraction must be in [0.05, 0.5], got {val_fraction}")
    if "issuance_date" not in df.columns:
        raise KeyError("DataFrame must contain 'issuance_date' for chronological splitting")

    issue_ts = pd.to_datetime(df["issuance_date"])
    unique_dates = np.sort(issue_ts.unique())
    n_dates = len(unique_dates)
    if n_dates < 3:
        raise ValueError(f"Need at least 3 unique issuance_date steps to split, got {n_dates}")

    n_val = max(1, int(round(n_dates * val_fraction)))
    n_val = min(n_val, n_dates - 2)
    split_cutoff = unique_dates[n_dates - n_val]

    # Purge still-unverified targets at every nested validation boundary.
    targets = pd.to_datetime(df["target_date"])
    if targets.isna().any() or issue_ts.isna().any() or (targets <= issue_ts).any():
        raise ValueError("Expected valid future target dates for all forecasts")
    train_mask = ((issue_ts < split_cutoff) & (targets <= split_cutoff)).to_numpy(dtype=bool)
    if not train_mask.any():
        raise ValueError("No verified training targets before validation")
    val_mask = (issue_ts >= split_cutoff).to_numpy(dtype=bool)
    return train_mask, val_mask


def mask_and_combine(
    raw_weights: np.ndarray,
    preds: np.ndarray,
    stds: np.ndarray,
    avail_mask: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Apply availability masking, simplex renormalization, and law-of-total-variance spread.

    Guarantees:
      - Any expert with ``available == 0`` or non-finite ``pred`` gets weight ``0.0`` exactly.
      - Remaining weights are non-negative and sum strictly to ``1.0`` on every row.
      - If all experts are marked unavailable on a pathological row, falls back cleanly to
        uniform weights over finite predictions (or uniform with ``0.0`` pred if none finite).
      - ``ensemble_std = sqrt(sum_k w_k * (std_k^2 + (pred_k - combined)^2))`` floored at ``1e-3``.
    """
    n_rows, n_exp = preds.shape
    finite_preds = np.isfinite(preds)
    effective_avail = avail_mask.astype(bool) & finite_preds

    safe_raw = np.where(np.isfinite(raw_weights), np.maximum(raw_weights, 0.0), 0.0)
    masked_w = np.where(effective_avail, safe_raw, 0.0)
    row_sums = np.sum(masked_w, axis=1, keepdims=True)

    weights = np.zeros((n_rows, n_exp), dtype=np.float64)
    has_pos = row_sums[:, 0] > 1e-12
    if bool(np.any(has_pos)):
        weights[has_pos] = masked_w[has_pos] / row_sums[has_pos]

    # Rows where masked_w summed to 0 (e.g. raw weights were 0 on available experts or none avail)
    zero_rows = ~has_pos
    if bool(np.any(zero_rows)):
        for i in np.where(zero_rows)[0]:
            if bool(np.any(effective_avail[i])):
                weights[i, effective_avail[i]] = 1.0 / float(np.sum(effective_avail[i]))
            elif bool(np.any(finite_preds[i])):
                weights[i, finite_preds[i]] = 1.0 / float(np.sum(finite_preds[i]))
            else:
                weights[i, :] = 1.0 / float(n_exp)

    safe_preds = np.where(finite_preds, preds, 0.0)
    safe_stds = np.where(np.isfinite(stds) & (stds > 0.0), np.maximum(stds, MIN_ENSEMBLE_STD), 1.0)

    combined = np.sum(weights * safe_preds, axis=1)
    diff_sq = (safe_preds - combined[:, None]) ** 2
    total_var = np.sum(weights * (safe_stds * safe_stds + diff_sq), axis=1)
    ens_std = np.maximum(MIN_ENSEMBLE_STD, np.sqrt(np.maximum(total_var, MIN_ENSEMBLE_STD**2)))
    return weights, combined, ens_std


def _solve_regularized_simplex(
    x_preds: np.ndarray,
    y_true: np.ndarray,
    alpha: float,
) -> np.ndarray:
    """Minimize ``MSE(y, X @ w) + alpha * ||w - 1/K||_2^2`` over the probability simplex."""
    n_exp = x_preds.shape[1]
    uniform = np.full(n_exp, 1.0 / float(n_exp), dtype=np.float64)
    if len(y_true) == 0:
        return uniform

    def _obj(w: np.ndarray) -> float:
        err = x_preds @ w - y_true
        mse = float(np.mean(err * err))
        reg = float(alpha * np.sum((w - uniform) ** 2))
        return mse + reg

    def _grad(w: np.ndarray) -> np.ndarray:
        err = x_preds @ w - y_true
        g_mse = (2.0 / float(len(y_true))) * (x_preds.T @ err)
        g_reg = 2.0 * alpha * (w - uniform)
        return np.asarray(g_mse + g_reg, dtype=np.float64)

    res = minimize(
        _obj,
        uniform,
        jac=_grad,
        method="SLSQP",
        bounds=[(0.0, 1.0)] * n_exp,
        constraints=[{"type": "eq", "fun": lambda w: float(np.sum(w) - 1.0)}],
        options={"ftol": 1e-10, "maxiter": 200},
    )
    w_opt = np.clip(np.asarray(res.x, dtype=np.float64), 0.0, 1.0)
    total = float(np.sum(w_opt))
    if not math.isfinite(total) or total <= 1e-12:
        return uniform
    return w_opt / total


class _ContextFeatureEncoder:
    """Stateless-transform encoder for strictly allowlisted issuance-time context DataFrames."""

    def __init__(self, expert_names: Sequence[str]) -> None:
        self._expert_names = tuple(expert_names)
        self._numeric_cols: list[str] = []
        self._medians: dict[str, float] = {}
        self._subregions: tuple[str, ...] = _CANONICAL_SUBREGIONS
        self._seasons: tuple[str, ...] = _CANONICAL_SEASONS

    def fit(self, ctx_df: pd.DataFrame) -> _ContextFeatureEncoder:
        cat_cols = {"subregion", "season"}
        self._numeric_cols = [c for c in ctx_df.columns if c not in cat_cols]
        self._medians = {}
        for col in self._numeric_cols:
            vals = pd.to_numeric(ctx_df[col], errors="coerce").to_numpy(dtype=np.float64)
            fin = vals[np.isfinite(vals)]
            self._medians[col] = float(np.median(fin)) if len(fin) > 0 else 0.0

        if "subregion" in ctx_df.columns:
            extra_sub = sorted(
                {str(v) for v in ctx_df["subregion"].dropna().unique()} - set(_CANONICAL_SUBREGIONS)
            )
            self._subregions = _CANONICAL_SUBREGIONS + tuple(extra_sub)
        return self

    def transform(self, ctx_df: pd.DataFrame) -> np.ndarray:
        n_rows = len(ctx_df)
        cols: list[np.ndarray] = []

        if "subregion" in ctx_df.columns:
            sub_vals = ctx_df["subregion"].astype(str).to_numpy()
            for s in self._subregions:
                cols.append((sub_vals == s).astype(np.float64))

        if "season" in ctx_df.columns:
            sea_vals = ctx_df["season"].astype(str).to_numpy()
            for s in self._seasons:
                cols.append((sea_vals == s).astype(np.float64))

        if "target_month" in ctx_df.columns:
            m = (
                pd.to_numeric(ctx_df["target_month"], errors="coerce")
                .fillna(1.0)
                .to_numpy(dtype=np.float64)
            )
            ang = 2.0 * math.pi * (m - 1.0) / 12.0
            cols.append(np.sin(ang))
            cols.append(np.cos(ang))

        for col in self._numeric_cols:
            if col in ctx_df.columns:
                vals = pd.to_numeric(ctx_df[col], errors="coerce").to_numpy(dtype=np.float64)
                med = self._medians.get(col, 0.0)
                vals = np.where(np.isfinite(vals), vals, med)
            else:
                vals = np.full(n_rows, self._medians.get(col, 0.0), dtype=np.float64)
            cols.append(vals)

        return np.column_stack(cols) if cols else np.zeros((n_rows, 1), dtype=np.float64)


class BaseMetaCombiner(ABC):
    """Abstract base class for leak-free meta-combiners (E05-E08)."""

    experiment_id: MetaExperimentId

    def __init__(self, expert_names: Sequence[str], *, seed: int = 42) -> None:
        if not expert_names:
            raise ValueError("expert_names must be non-empty")
        self._expert_names: tuple[str, ...] = tuple(expert_names)
        self._seed = int(seed)
        self._is_fitted: bool = False

    @property
    def expert_names(self) -> tuple[str, ...]:
        """Ordered tuple of candidate experts combined by this meta-learner."""
        return self._expert_names

    @property
    def is_fitted(self) -> bool:
        """Whether ``fit()`` has been called on OOF hindcasts."""
        return self._is_fitted

    def _require_fitted(self) -> None:
        if not self._is_fitted:
            raise RuntimeError(
                f"Combiner {self.experiment_id!r} must be fitted before calling predict."
            )

    def _extract_expert_arrays(self, df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Extract ``(preds, stds, avail_mask)`` arrays of shape ``(N, K)``."""
        n_rows = len(df)
        n_exp = len(self._expert_names)
        preds = np.full((n_rows, n_exp), np.nan, dtype=np.float64)
        stds = np.full((n_rows, n_exp), 1.0, dtype=np.float64)
        avail = np.ones((n_rows, n_exp), dtype=bool)

        for k, exp in enumerate(self._expert_names):
            pred_col = f"pred_{exp}"
            std_col = f"std_{exp}"
            avail_col = f"available_{exp}"
            if pred_col not in df.columns:
                raise KeyError(f"Missing required expert prediction column: {pred_col!r}")
            preds[:, k] = pd.to_numeric(df[pred_col], errors="coerce").to_numpy(dtype=np.float64)
            if std_col in df.columns:
                stds[:, k] = pd.to_numeric(df[std_col], errors="coerce").to_numpy(dtype=np.float64)
            if avail_col in df.columns:
                avail[:, k] = (
                    pd.to_numeric(df[avail_col], errors="coerce")
                    .fillna(0.0)
                    .to_numpy(dtype=np.float64)
                    > 0.5
                )
        return preds, stds, avail

    @staticmethod
    def _extract_safe_context(df: pd.DataFrame, expert_names: Sequence[str]) -> pd.DataFrame:
        """Strip evaluation columns, then run strict allowlist validation."""
        return extract_issuance_context_features(strip_evaluation_columns(df), expert_names)

    def _format_prediction_frame(
        self,
        df: pd.DataFrame,
        weights: np.ndarray,
        combined: np.ndarray,
        ens_std: np.ndarray,
    ) -> pd.DataFrame:
        out = df.copy().reset_index(drop=True)
        out["experiment_id"] = self.experiment_id
        out["combined_pred"] = combined
        out["ensemble_std"] = ens_std
        for k, exp in enumerate(self._expert_names):
            out[f"weight_{exp}"] = weights[:, k]
        return out

    @abstractmethod
    def fit(self, oof_df: pd.DataFrame) -> BaseMetaCombiner:
        """Fit combiner strictly on OOF hindcast rows."""

    @abstractmethod
    def _raw_weights(self, df_issuance: pd.DataFrame) -> np.ndarray:
        """Compute unmasked, non-negative expert weights of shape ``(N, K)``."""

    def predict_weights_and_combined(self, df: pd.DataFrame) -> pd.DataFrame:
        """Statelessly emit combined mean, total-variance spread, and simplex weights."""
        self._require_fitted()
        df_clean = strip_evaluation_columns(df)
        preds, stds, avail = self._extract_expert_arrays(df_clean)
        raw_w = self._raw_weights(df_clean)
        weights, combined, ens_std = mask_and_combine(raw_w, preds, stds, avail)
        return self._format_prediction_frame(df, weights, combined, ens_std)


class EqualWeightCombiner(BaseMetaCombiner):
    """Experiment E05: Uniform weights over available competing scientific pathways."""

    experiment_id: MetaExperimentId = "E05"

    def __init__(
        self,
        expert_names: Sequence[str] = FIVE_PATHWAY_EXPERTS,
        *,
        seed: int = 42,
    ) -> None:
        super().__init__(expert_names, seed=seed)

    def fit(self, oof_df: pd.DataFrame) -> EqualWeightCombiner:
        _ = self._extract_expert_arrays(strip_evaluation_columns(oof_df))
        self._is_fitted = True
        return self

    def _raw_weights(self, df_issuance: pd.DataFrame) -> np.ndarray:
        n_rows = len(df_issuance)
        n_exp = len(self._expert_names)
        return np.full((n_rows, n_exp), 1.0 / float(n_exp), dtype=np.float64)


class RegularizedStackingCombiner(BaseMetaCombiner):
    """Experiment E06: Static non-negative simplex stacking with L2 shrinkage to uniform."""

    experiment_id: MetaExperimentId = "E06"

    def __init__(
        self,
        expert_names: Sequence[str] = FIVE_PATHWAY_EXPERTS,
        *,
        alpha_grid: Sequence[float] = (0.01, 0.1, 0.5, 1.0, 5.0, 20.0),
        val_fraction: float = 0.25,
        seed: int = 42,
    ) -> None:
        super().__init__(expert_names, seed=seed)
        self._alpha_grid = tuple(float(a) for a in alpha_grid)
        self._val_fraction = float(val_fraction)
        self.best_alpha_: float = 1.0
        self.static_weights_: np.ndarray = np.full(
            len(self._expert_names), 1.0 / float(len(self._expert_names)), dtype=np.float64
        )

    def _prepare_complete_matrix(
        self, df: pd.DataFrame
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        preds, stds, avail = self._extract_expert_arrays(strip_evaluation_columns(df))
        y_true = pd.to_numeric(df["obs_target_anomaly"], errors="coerce").to_numpy(dtype=np.float64)
        # Fill unavailable/NaN entries with row-wise available mean for SLSQP stability
        row_means = np.nanmean(np.where(avail & np.isfinite(preds), preds, np.nan), axis=1)
        row_means = np.where(np.isfinite(row_means), row_means, 0.0)
        x_filled = np.where(avail & np.isfinite(preds), preds, row_means[:, None])
        valid_y = np.isfinite(y_true)
        return x_filled[valid_y], y_true[valid_y], stds[valid_y], avail[valid_y]

    def fit(self, oof_df: pd.DataFrame) -> RegularizedStackingCombiner:
        if "obs_target_anomaly" not in oof_df.columns:
            raise KeyError("oof_df must contain 'obs_target_anomaly'")

        n_unique = len(pd.to_datetime(oof_df["issuance_date"]).unique())
        if n_unique >= 4:
            tr_mask, va_mask = chronological_oof_split(oof_df, val_fraction=self._val_fraction)
            x_tr, y_tr, _, _ = self._prepare_complete_matrix(oof_df.loc[tr_mask])
            df_va_clean = strip_evaluation_columns(oof_df.loc[va_mask])
            p_va, s_va, a_va = self._extract_expert_arrays(df_va_clean)
            y_va = pd.to_numeric(
                oof_df.loc[va_mask, "obs_target_anomaly"], errors="coerce"
            ).to_numpy(dtype=np.float64)

            best_alpha = self._alpha_grid[0]
            best_loss = float("inf")
            for alpha in self._alpha_grid:
                w_cand = _solve_regularized_simplex(x_tr, y_tr, alpha)
                raw_va = np.broadcast_to(w_cand, p_va.shape)
                _, comb_va, _ = mask_and_combine(raw_va, p_va, s_va, a_va)
                score = rmse(y_va, comb_va)
                if math.isfinite(score) and score < best_loss:
                    best_loss = score
                    best_alpha = alpha
            self.best_alpha_ = best_alpha
        else:
            self.best_alpha_ = 1.0

        x_full, y_full, _, _ = self._prepare_complete_matrix(oof_df)
        self.static_weights_ = _solve_regularized_simplex(x_full, y_full, self.best_alpha_)
        self._is_fitted = True
        return self

    def _raw_weights(self, df_issuance: pd.DataFrame) -> np.ndarray:
        shape = (len(df_issuance), len(self._expert_names))
        return np.broadcast_to(self.static_weights_, shape).copy()


class FFORMAContextualCombiner(BaseMetaCombiner):
    """Experiment E07: Context-aware FFORMA meta-weighting strictly from issuance-time context."""

    experiment_id: MetaExperimentId = "E07"

    def __init__(
        self,
        expert_names: Sequence[str] = FIVE_PATHWAY_EXPERTS,
        *,
        tau_grid: Sequence[float] = (0.15, 0.35, 0.75, 1.5, 3.0),
        shrink_grid: Sequence[float] = (0.0, 0.25, 0.50, 0.75),
        val_fraction: float = 0.25,
        seed: int = 42,
    ) -> None:
        super().__init__(expert_names, seed=seed)
        self._tau_grid = tuple(float(t) for t in tau_grid)
        self._shrink_grid = tuple(float(s) for s in shrink_grid)
        self._val_fraction = float(val_fraction)
        self._encoder: _ContextFeatureEncoder | None = None
        self._error_models: dict[str, LGBMRegressor | Ridge] = {}
        self._fallback_err: dict[str, float] = {}
        self.stacking_anchor_: np.ndarray = np.full(
            len(self._expert_names), 1.0 / float(len(self._expert_names)), dtype=np.float64
        )
        self.best_tau_: float = 0.75
        self.best_shrink_: float = 0.25

    def _fit_error_models(
        self,
        x_ctx: np.ndarray,
        preds: np.ndarray,
        avail: np.ndarray,
        y_true: np.ndarray,
    ) -> tuple[dict[str, LGBMRegressor | Ridge], dict[str, float]]:
        models: dict[str, LGBMRegressor | Ridge] = {}
        fallbacks: dict[str, float] = {}

        for k, exp in enumerate(self._expert_names):
            valid = avail[:, k] & np.isfinite(preds[:, k]) & np.isfinite(y_true)
            n_valid = int(np.sum(valid))
            if n_valid < 6:
                fallbacks[exp] = 1.0
                continue
            target_err = np.log1p((y_true[valid] - preds[valid, k]) ** 2)
            fallbacks[exp] = float(np.mean(target_err))

            if n_valid >= 60:
                mdl: LGBMRegressor | Ridge = LGBMRegressor(
                    max_depth=2,
                    num_leaves=4,
                    n_estimators=40,
                    learning_rate=0.05,
                    min_child_samples=12,
                    reg_lambda=5.0,
                    subsample_for_bin=2000,
                    random_state=self._seed + k,
                    n_jobs=1,
                    verbose=-1,
                )
                mdl.fit(x_ctx[valid], target_err)
            else:
                mdl = Ridge(alpha=10.0)
                mdl.fit(x_ctx[valid], target_err)
            models[exp] = mdl
        return models, fallbacks

    def _predict_error_matrix(
        self,
        x_ctx: np.ndarray,
        models: dict[str, LGBMRegressor | Ridge],
        fallbacks: dict[str, float],
    ) -> np.ndarray:
        n_rows = x_ctx.shape[0]
        n_exp = len(self._expert_names)
        err_mat = np.zeros((n_rows, n_exp), dtype=np.float64)
        for k, exp in enumerate(self._expert_names):
            mdl = models.get(exp)
            if mdl is None:
                err_mat[:, k] = fallbacks.get(exp, 1.0)
            else:
                pred_e = np.asarray(mdl.predict(x_ctx), dtype=np.float64)
                err_mat[:, k] = np.clip(pred_e, 0.0, 20.0)
        return err_mat

    @staticmethod
    def _errors_to_weights(
        err_mat: np.ndarray,
        anchor: np.ndarray,
        tau: float,
        shrink: float,
    ) -> np.ndarray:
        shifted = -(err_mat - np.min(err_mat, axis=1, keepdims=True)) / max(tau, 1e-4)
        shifted = np.clip(shifted, -50.0, 0.0)
        exp_scores = np.exp(shifted)
        soft_w = exp_scores / np.maximum(np.sum(exp_scores, axis=1, keepdims=True), 1e-12)
        return (1.0 - shrink) * soft_w + shrink * anchor[None, :]

    def fit(self, oof_df: pd.DataFrame) -> FFORMAContextualCombiner:
        if "obs_target_anomaly" not in oof_df.columns:
            raise KeyError("oof_df must contain 'obs_target_anomaly'")

        n_unique = len(pd.to_datetime(oof_df["issuance_date"]).unique())
        if n_unique >= 4:
            tr_mask, va_mask = chronological_oof_split(oof_df, val_fraction=self._val_fraction)
            df_tr = oof_df.loc[tr_mask]
            df_va = oof_df.loc[va_mask]

            stacker_tr = RegularizedStackingCombiner(
                self._expert_names, val_fraction=self._val_fraction, seed=self._seed
            ).fit(df_tr)
            anchor_tr = stacker_tr.static_weights_

            ctx_tr = self._extract_safe_context(df_tr, self._expert_names)
            ctx_va = self._extract_safe_context(df_va, self._expert_names)
            enc_tr = _ContextFeatureEncoder(self._expert_names).fit(ctx_tr)
            x_tr = enc_tr.transform(ctx_tr)
            x_va = enc_tr.transform(ctx_va)

            p_tr, _, a_tr = self._extract_expert_arrays(strip_evaluation_columns(df_tr))
            y_tr = pd.to_numeric(df_tr["obs_target_anomaly"], errors="coerce").to_numpy(
                dtype=np.float64
            )
            models_tr, fb_tr = self._fit_error_models(x_tr, p_tr, a_tr, y_tr)

            p_va, s_va, a_va = self._extract_expert_arrays(strip_evaluation_columns(df_va))
            y_va = pd.to_numeric(df_va["obs_target_anomaly"], errors="coerce").to_numpy(
                dtype=np.float64
            )
            err_va = self._predict_error_matrix(x_va, models_tr, fb_tr)

            best_score = float("inf")
            best_tau = self.best_tau_
            best_shrink = self.best_shrink_
            for tau in self._tau_grid:
                for shrink in self._shrink_grid:
                    raw_w = self._errors_to_weights(err_va, anchor_tr, tau, shrink)
                    _, comb_va, std_va = mask_and_combine(raw_w, p_va, s_va, a_va)
                    score = 0.5 * rmse(y_va, comb_va) + 0.5 * gaussian_crps(y_va, comb_va, std_va)
                    if math.isfinite(score) and score < best_score:
                        best_score = score
                        best_tau = tau
                        best_shrink = shrink
            self.best_tau_ = best_tau
            self.best_shrink_ = best_shrink

        # Refit final error models and stacking anchor on full supplied OOF window
        stacker_full = RegularizedStackingCombiner(
            self._expert_names, val_fraction=self._val_fraction, seed=self._seed
        ).fit(oof_df)
        self.stacking_anchor_ = stacker_full.static_weights_

        ctx_full = self._extract_safe_context(oof_df, self._expert_names)
        self._encoder = _ContextFeatureEncoder(self._expert_names).fit(ctx_full)
        x_full = self._encoder.transform(ctx_full)
        p_full, _, a_full = self._extract_expert_arrays(strip_evaluation_columns(oof_df))
        y_full = pd.to_numeric(oof_df["obs_target_anomaly"], errors="coerce").to_numpy(
            dtype=np.float64
        )
        self._error_models, self._fallback_err = self._fit_error_models(
            x_full, p_full, a_full, y_full
        )
        self._is_fitted = True
        return self

    def _raw_weights(self, df_issuance: pd.DataFrame) -> np.ndarray:
        assert self._encoder is not None
        ctx_df = extract_issuance_context_features(df_issuance, self._expert_names)
        x_ctx = self._encoder.transform(ctx_df)
        err_mat = self._predict_error_matrix(x_ctx, self._error_models, self._fallback_err)
        return self._errors_to_weights(
            err_mat, self.stacking_anchor_, self.best_tau_, self.best_shrink_
        )


class PhysicsConstrainedDynamicCombiner(FFORMAContextualCombiner):
    """Experiment E08: 6-expert (5 pathways + physics_gnn) FFORMA + ontology physical gating."""

    experiment_id: MetaExperimentId = "E08"

    def __init__(
        self,
        expert_names: Sequence[str] = SIX_PHYSICS_EXPERTS,
        *,
        tau_grid: Sequence[float] = (0.15, 0.35, 0.75, 1.5, 3.0),
        shrink_grid: Sequence[float] = (0.0, 0.25, 0.50, 0.75),
        lambda_phys_grid: Sequence[float] = (0.25, 0.5, 1.0, 2.0),
        min_lambda_phys: float = 0.25,
        val_fraction: float = 0.25,
        seed: int = 42,
    ) -> None:
        super().__init__(
            expert_names,
            tau_grid=tau_grid,
            shrink_grid=shrink_grid,
            val_fraction=val_fraction,
            seed=seed,
        )
        self._min_lambda_phys = float(min_lambda_phys)
        self._lambda_phys_grid = tuple(
            max(self._min_lambda_phys, float(lp)) for lp in lambda_phys_grid
        )
        self.best_lambda_phys_: float = max(self._min_lambda_phys, 0.5)

    def _extract_violation_matrix(self, df_issuance: pd.DataFrame) -> np.ndarray:
        n_rows = len(df_issuance)
        n_exp = len(self._expert_names)
        viols = np.zeros((n_rows, n_exp), dtype=np.float64)
        for k, exp in enumerate(self._expert_names):
            col = f"phys_viol_count_{exp}"
            if col in df_issuance.columns:
                vals = (
                    pd.to_numeric(df_issuance[col], errors="coerce")
                    .fillna(0.0)
                    .to_numpy(dtype=np.float64)
                )
                viols[:, k] = np.maximum(vals, 0.0)
        return viols

    def fit(self, oof_df: pd.DataFrame) -> PhysicsConstrainedDynamicCombiner:
        if "obs_target_anomaly" not in oof_df.columns:
            raise KeyError("oof_df must contain 'obs_target_anomaly'")

        n_unique = len(pd.to_datetime(oof_df["issuance_date"]).unique())
        if n_unique >= 4:
            tr_mask, va_mask = chronological_oof_split(oof_df, val_fraction=self._val_fraction)
            df_tr = oof_df.loc[tr_mask]
            df_va = oof_df.loc[va_mask]

            stacker_tr = RegularizedStackingCombiner(
                self._expert_names, val_fraction=self._val_fraction, seed=self._seed
            ).fit(df_tr)
            anchor_tr = stacker_tr.static_weights_

            ctx_tr = self._extract_safe_context(df_tr, self._expert_names)
            ctx_va = self._extract_safe_context(df_va, self._expert_names)
            enc_tr = _ContextFeatureEncoder(self._expert_names).fit(ctx_tr)
            x_tr = enc_tr.transform(ctx_tr)
            x_va = enc_tr.transform(ctx_va)

            p_tr, _, a_tr = self._extract_expert_arrays(strip_evaluation_columns(df_tr))
            y_tr = pd.to_numeric(df_tr["obs_target_anomaly"], errors="coerce").to_numpy(
                dtype=np.float64
            )
            models_tr, fb_tr = self._fit_error_models(x_tr, p_tr, a_tr, y_tr)

            df_va_clean = strip_evaluation_columns(df_va)
            p_va, s_va, a_va = self._extract_expert_arrays(df_va_clean)
            v_va = self._extract_violation_matrix(df_va_clean)
            y_va = pd.to_numeric(df_va["obs_target_anomaly"], errors="coerce").to_numpy(
                dtype=np.float64
            )
            err_va = self._predict_error_matrix(x_va, models_tr, fb_tr)

            best_score = float("inf")
            best_tau = self.best_tau_
            best_shrink = self.best_shrink_
            best_lp = self.best_lambda_phys_
            for tau in self._tau_grid:
                for shrink in self._shrink_grid:
                    base_w = self._errors_to_weights(err_va, anchor_tr, tau, shrink)
                    for lp in self._lambda_phys_grid:
                        gated_w = base_w * np.exp(-lp * v_va)
                        _, comb_va, std_va = mask_and_combine(gated_w, p_va, s_va, a_va)
                        score = 0.5 * rmse(y_va, comb_va) + 0.5 * gaussian_crps(
                            y_va, comb_va, std_va
                        )
                        if math.isfinite(score) and score < best_score:
                            best_score = score
                            best_tau = tau
                            best_shrink = shrink
                            best_lp = lp
            self.best_tau_ = best_tau
            self.best_shrink_ = best_shrink
            self.best_lambda_phys_ = max(self._min_lambda_phys, best_lp)

        stacker_full = RegularizedStackingCombiner(
            self._expert_names, val_fraction=self._val_fraction, seed=self._seed
        ).fit(oof_df)
        self.stacking_anchor_ = stacker_full.static_weights_

        ctx_full = self._extract_safe_context(oof_df, self._expert_names)
        self._encoder = _ContextFeatureEncoder(self._expert_names).fit(ctx_full)
        x_full = self._encoder.transform(ctx_full)
        p_full, _, a_full = self._extract_expert_arrays(strip_evaluation_columns(oof_df))
        y_full = pd.to_numeric(oof_df["obs_target_anomaly"], errors="coerce").to_numpy(
            dtype=np.float64
        )
        self._error_models, self._fallback_err = self._fit_error_models(
            x_full, p_full, a_full, y_full
        )
        self._is_fitted = True
        return self

    def _raw_weights(self, df_issuance: pd.DataFrame) -> np.ndarray:
        base_w = super()._raw_weights(df_issuance)
        viols = self._extract_violation_matrix(df_issuance)
        return base_w * np.exp(-self.best_lambda_phys_ * viols)


__all__ = [
    "BaseMetaCombiner",
    "EqualWeightCombiner",
    "FFORMAContextualCombiner",
    "MIN_ENSEMBLE_STD",
    "PhysicsConstrainedDynamicCombiner",
    "RegularizedStackingCombiner",
    "chronological_oof_split",
    "mask_and_combine",
]
