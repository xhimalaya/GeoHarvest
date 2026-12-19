"""Experiment E09: Leak-free historical ground-observation feedback replay & online calibration."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from geoharvest_ai.contracts.schemas import SpatialSupportType
from geoharvest_ai.contracts.spatial import check_spatial_support_compatibility
from geoharvest_ai.knowledge.ontology import PhysicalKnowledgeGraph
from geoharvest_ai.meta.calibration import (
    MIN_CALIBRATED_STD,
    Z_90,
    AdaptiveSplitConformalCalibrator,
    apply_physical_guardrails,
    compute_conformal_quantile,
)
from geoharvest_ai.meta.combiners import (
    PhysicsConstrainedDynamicCombiner,
    mask_and_combine,
)
from geoharvest_ai.meta.schemas import strip_evaluation_columns


@dataclass
class _PendingForecastRecord:
    """Previously issued blind-test forecast waiting for ``target_date <= current_issuance``."""

    issuance_date: pd.Timestamp
    target_date: pd.Timestamp
    subregion: str
    unit_id: str
    obs_y: float
    expert_preds: np.ndarray
    expert_avail: np.ndarray
    combined_pred: float
    ensemble_std: float
    verified: bool = False


class HistoricalFeedbackReplayEngine:
    """Experiment E09: Sequential blind-test replay with spatial support & lead-delay guards.

    Starts from the OOF-fitted ``E08`` combiner and ``AdaptiveSplitConformalCalibrator``, then
    advances chronologically by unique ``issuance_date`` across the blind window:
      1. Enforces ``check_spatial_support_compatibility`` before ingesting any feedback.
      2. Ingests ONLY previously issued observations where ``target_date <= current_issuance_date``.
      3. Applies bounded exponentially decayed multiplicative Hedge multipliers per
         ``(subregion, expert)`` and updates rolling split-conformal residual quantiles.
      4. Emits guardrail-checked predictions and a full step-by-step replay audit trace.
    """

    experiment_id = "E09"

    def __init__(
        self,
        base_combiner: PhysicsConstrainedDynamicCombiner,
        base_calibrator: AdaptiveSplitConformalCalibrator,
        kg: PhysicalKnowledgeGraph,
        *,
        eta: float = 0.20,
        decay_gamma: float = 0.92,
        min_multiplier: float = 0.35,
        max_multiplier: float = 2.85,
        loss_cap: float = 9.0,
        conformal_window: int = 120,
        target_support: SpatialSupportType = "elevation_band",
    ) -> None:
        if not base_combiner.is_fitted:
            raise ValueError("base_combiner (E08) must be fitted on OOF data before E09 replay")
        if not base_calibrator.is_fitted:
            raise ValueError("base_calibrator must be fitted on OOF calibration slice before E09")
        if not (0.85 <= decay_gamma <= 0.99):
            raise ValueError(f"decay_gamma must be in [0.85, 0.99], got {decay_gamma}")
        if eta < 0.0:
            raise ValueError(f"eta must be >= 0.0, got {eta}")
        if not (0.0 < min_multiplier <= 1.0 <= max_multiplier):
            raise ValueError(
                f"Require 0 < min_multiplier <= 1 <= max_multiplier, "
                f"got ({min_multiplier}, {max_multiplier})"
            )

        self._base_combiner = base_combiner
        self._base_calibrator = base_calibrator
        self._kg = kg
        self._eta = float(eta)
        self._decay_gamma = float(decay_gamma)
        self._log_min = math.log(float(min_multiplier))
        self._log_max = math.log(float(max_multiplier))
        self._loss_cap = float(loss_cap)
        self._conformal_window = int(conformal_window)
        self._target_support: SpatialSupportType = target_support

    def run_replay(
        self,
        blind_df: pd.DataFrame,
        *,
        obs_support: SpatialSupportType = "elevation_band",
        aggregated_to_target: bool = True,
        strict_spatial_support: bool = True,
        clamp_to_valid_range: bool = True,
    ) -> tuple[pd.DataFrame, pd.DataFrame]:
        """Run chronological blind-test replay returning ``(e09_preds_df, replay_history_df)``."""
        ok, reason = check_spatial_support_compatibility(
            obs_support, self._target_support, aggregated_to_target=aggregated_to_target
        )
        feedback_allowed = ok
        if not ok and strict_spatial_support:
            raise ValueError(f"E09 Spatial Support Gate failed: {reason}")

        if blind_df.empty:
            return blind_df.copy(), pd.DataFrame()

        work_df = blind_df.copy()
        work_df["_orig_idx"] = np.arange(len(work_df), dtype=np.int64)
        work_df["_issue_ts"] = pd.to_datetime(work_df["issuance_date"])
        work_df["_target_ts"] = pd.to_datetime(work_df["target_date"])

        expert_names = self._base_combiner.expert_names
        n_exp = len(expert_names)
        min_sub_n = self._base_calibrator.min_subgroup_samples

        # Mutable replay state (scoped strictly inside run_replay so engine stays stateless!)
        log_trust: dict[str, np.ndarray] = {}
        global_scores = list(self._base_calibrator.global_scores_.astype(float))
        subgroup_scores: dict[str, list[float]] = {
            g: list(arr.astype(float)) for g, arr in self._base_calibrator.subgroup_scores_.items()
        }
        q80_global = float(self._base_calibrator.q80_global_)
        q90_global = float(self._base_calibrator.q90_global_)
        q80_by_grp = dict(self._base_calibrator.q80_by_group_)
        q90_by_grp = dict(self._base_calibrator.q90_by_group_)

        pending_queue: list[_PendingForecastRecord] = []
        step_outputs: list[pd.DataFrame] = []
        audit_rows: list[dict[str, Any]] = []
        cumulative_verified = 0

        unique_issue_dates = sorted(work_df["_issue_ts"].unique())

        for issue_ts in unique_issue_dates:
            # ------------------------------------------------------------------
            # 1. Strict Lead-Time Verification Delay: ONLY target_date <= issue_ts
            # ------------------------------------------------------------------
            newly_verified = 0
            if feedback_allowed:
                eligible: list[_PendingForecastRecord] = [
                    rec
                    for rec in pending_queue
                    if (not rec.verified) and rec.target_date <= issue_ts
                ]
                for rec in eligible:
                    rec.verified = True
                    if not math.isfinite(rec.obs_y):
                        continue
                    newly_verified += 1
                    cumulative_verified += 1

                    # Bounded exponentially decayed Hedge trust update per (subregion, expert)
                    lt = log_trust.setdefault(rec.subregion, np.zeros(n_exp, dtype=np.float64))
                    valid_exp = rec.expert_avail & np.isfinite(rec.expert_preds)
                    if bool(np.any(valid_exp)):
                        sq_err = np.minimum((rec.expert_preds - rec.obs_y) ** 2, self._loss_cap)
                        mean_loss = float(np.mean(sq_err[valid_exp]))
                        rel_loss = np.where(valid_exp, sq_err - mean_loss, 0.0)
                        lt = self._decay_gamma * lt - self._eta * rel_loss
                        log_trust[rec.subregion] = np.clip(lt, self._log_min, self._log_max)

                    # Rolling split-conformal residual update
                    if math.isfinite(rec.combined_pred) and rec.ensemble_std > 0.0:
                        score = abs(rec.obs_y - rec.combined_pred) / max(rec.ensemble_std, 1e-6)
                        global_scores.append(float(score))
                        if len(global_scores) > self._conformal_window:
                            global_scores = global_scores[-self._conformal_window :]
                        sub_list = subgroup_scores.setdefault(rec.subregion, [])
                        sub_list.append(float(score))
                        if len(sub_list) > self._conformal_window:
                            subgroup_scores[rec.subregion] = sub_list[-self._conformal_window :]

                if newly_verified > 0:
                    g_arr = np.asarray(global_scores, dtype=np.float64)
                    q80_global = max(0.1, compute_conformal_quantile(g_arr, alpha=0.20))
                    q90_global = max(q80_global, compute_conformal_quantile(g_arr, alpha=0.10))
                    for grp, s_list in subgroup_scores.items():
                        if len(s_list) >= min_sub_n:
                            s_arr = np.asarray(s_list, dtype=np.float64)
                            q80_s = max(0.1, compute_conformal_quantile(s_arr, alpha=0.20))
                            q90_s = max(q80_s, compute_conformal_quantile(s_arr, alpha=0.10))
                            q80_by_grp[grp] = q80_s
                            q90_by_grp[grp] = q90_s

            # ------------------------------------------------------------------
            # 2. Emit E09 predictions for current issuance_date (zero target leak)
            # ------------------------------------------------------------------
            step_df = work_df[work_df["_issue_ts"] == issue_ts].copy().reset_index(drop=True)
            step_clean = strip_evaluation_columns(
                step_df.drop(columns=["_orig_idx", "_issue_ts", "_target_ts"])
            )
            e08_step = self._base_combiner.predict_weights_and_combined(step_clean)

            base_w = np.column_stack(
                [e08_step[f"weight_{exp}"].to_numpy(dtype=np.float64) for exp in expert_names]
            )
            preds_mat, stds_mat, avail_mat = self._base_combiner._extract_expert_arrays(step_clean)
            subregions = step_df["subregion"].astype(str).to_numpy()

            # Multiply E08 context weights by current bounded Hedge trust multipliers
            mult_mat = np.ones_like(base_w)
            for row_i, sub in enumerate(subregions):
                if sub in log_trust:
                    mult_mat[row_i] = np.exp(log_trust[sub])

            adj_w, comb_pred, ens_std = mask_and_combine(
                base_w * mult_mat, preds_mat, stds_mat, avail_mat
            )

            # Apply smoothly updated conformal quantiles
            n_step = len(step_df)
            q80_vec = np.array(
                [q80_by_grp.get(sub, q80_global) for sub in subregions], dtype=np.float64
            )
            q90_vec = np.array(
                [q90_by_grp.get(sub, q90_global) for sub in subregions], dtype=np.float64
            )
            half_80 = q80_vec * ens_std
            half_90 = np.maximum(half_80, q90_vec * ens_std)
            cal_std = np.maximum(MIN_CALIBRATED_STD, (q90_vec / Z_90) * ens_std)

            out_step = step_df.drop(columns=["_issue_ts", "_target_ts"]).copy()
            out_step["experiment_id"] = self.experiment_id
            out_step["combined_pred"] = comb_pred
            out_step["ensemble_std"] = ens_std
            out_step["lower_80"] = comb_pred - half_80
            out_step["upper_80"] = comb_pred + half_80
            out_step["lower_90"] = comb_pred - half_90
            out_step["upper_90"] = comb_pred + half_90
            out_step["calibrated_std"] = cal_std
            for k, exp in enumerate(expert_names):
                out_step[f"weight_{exp}"] = adj_w[:, k]

            out_step = apply_physical_guardrails(
                out_step, self._kg, clamp_to_valid_range=clamp_to_valid_range
            )
            step_outputs.append(out_step)

            # ------------------------------------------------------------------
            # 3. Enqueue issued forecasts for future verification ONLY when target arrives
            # ------------------------------------------------------------------
            obs_y_vec = (
                pd.to_numeric(step_df["obs_target_anomaly"], errors="coerce").to_numpy(
                    dtype=np.float64
                )
                if "obs_target_anomaly" in step_df.columns
                else np.full(n_step, np.nan, dtype=np.float64)
            )
            tgt_ts_vec = step_df["_target_ts"].tolist()
            uid_vec = step_df["unit_id"].astype(str).tolist()
            final_comb = out_step["combined_pred"].to_numpy(dtype=np.float64)

            for row_i in range(n_step):
                pending_queue.append(
                    _PendingForecastRecord(
                        issuance_date=pd.Timestamp(issue_ts),
                        target_date=pd.Timestamp(tgt_ts_vec[row_i]),
                        subregion=str(subregions[row_i]),
                        unit_id=uid_vec[row_i],
                        obs_y=float(obs_y_vec[row_i]),
                        expert_preds=preds_mat[row_i].copy(),
                        expert_avail=avail_mat[row_i].copy(),
                        combined_pred=float(final_comb[row_i]),
                        ensemble_std=float(ens_std[row_i]),
                    )
                )

            # ------------------------------------------------------------------
            # 4. Append step audit trace row
            # ------------------------------------------------------------------
            mean_mults: dict[str, float] = {}
            for k, exp in enumerate(expert_names):
                if log_trust:
                    vals = [math.exp(float(vec[k])) for vec in log_trust.values()]
                    mean_mults[exp] = round(float(np.mean(vals)), 4)
                else:
                    mean_mults[exp] = 1.0

            audit_row: dict[str, Any] = {
                "issuance_date": pd.Timestamp(issue_ts),
                "newly_verified_count": int(newly_verified),
                "cumulative_verified_count": int(cumulative_verified),
                "spatial_support_verified": bool(feedback_allowed),
                "spatial_support_note": reason,
                "conformal_q80_global": round(q80_global, 4),
                "conformal_q90_global": round(q90_global, 4),
                "updated_trust_multipliers": mean_mults,
            }
            for exp, mult_v in mean_mults.items():
                audit_row[f"trust_mult_{exp}"] = mult_v
            audit_rows.append(audit_row)

        combined_out = (
            pd.concat(step_outputs, ignore_index=True)
            .sort_values("_orig_idx")
            .drop(columns=["_orig_idx"])
            .reset_index(drop=True)
        )
        replay_history = pd.DataFrame(audit_rows)
        return combined_out, replay_history


__all__ = ["HistoricalFeedbackReplayEngine"]
