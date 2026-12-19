"""Strict Pydantic v2 meta-forecast schemas and issuance-time context feature allowlist."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date
from typing import Literal

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, model_validator

from geoharvest_ai.contracts.schemas import TargetVariable

MetaExperimentId = Literal["E05", "E06", "E07", "E08", "E09"]

FIVE_PATHWAY_EXPERTS: tuple[str, ...] = (
    "climatology",
    "thermodynamic",
    "atmospheric",
    "satellite",
    "dynamical_seas5",
)

SIX_PHYSICS_EXPERTS: tuple[str, ...] = (
    "climatology",
    "thermodynamic",
    "atmospheric",
    "satellite",
    "dynamical_seas5",
    "physics_gnn",
)

STATIC_ISSUANCE_CONTEXT_COLUMNS: tuple[str, ...] = (
    "subregion",
    "elev_mid_m",
    "season",
    "target_month",
    "lead_months",
    "cloud_fraction_at_issue",
    "optical_available_at_issue",
    "sar_available_at_issue",
    "missing_modality_count",
    "sensor_qc_score_at_issue",
    "sensor_qc_flagged_at_issue",
)

PER_EXPERT_CONTEXT_PREFIXES: tuple[str, ...] = (
    "std_",
    "available_",
    "phys_viol_count_",
    "advisory_count_",
    "rolling_mae_",
    "rolling_rmse_",
)

FORBIDDEN_EXACT_COLUMNS: frozenset[str] = frozenset({"target_date"})


class MetaForecastResult(BaseModel):
    """Frozen, pod-ready probabilistic meta-forecast contract (E05-E09)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    experiment_id: MetaExperimentId
    issuance_date: date
    target_date: date
    lead_months: int = Field(ge=1)
    unit_id: str = Field(min_length=1)
    subregion: str = Field(min_length=1)
    season: str = Field(min_length=1)
    target_variable: TargetVariable
    combined_pred: float
    raw_combined_pred: float
    ensemble_std: float = Field(gt=0.0)
    calibrated_std: float = Field(gt=0.0)
    lower_80: float
    upper_80: float
    lower_90: float
    upper_90: float
    expert_weights: dict[str, float]
    physics_flags: list[str] = Field(default_factory=list)
    guardrail_clamped: bool = False

    @model_validator(mode="after")
    def _validate_invariants(self) -> MetaForecastResult:
        if self.target_date < self.issuance_date:
            raise ValueError(
                f"target_date ({self.target_date}) must be >= issuance_date ({self.issuance_date})"
            )

        numeric_fields = {
            "combined_pred": self.combined_pred,
            "raw_combined_pred": self.raw_combined_pred,
            "ensemble_std": self.ensemble_std,
            "calibrated_std": self.calibrated_std,
            "lower_80": self.lower_80,
            "upper_80": self.upper_80,
            "lower_90": self.lower_90,
            "upper_90": self.upper_90,
        }
        for name, val in numeric_fields.items():
            if not math.isfinite(val):
                raise ValueError(f"{name} must be finite, got {val!r}")

        tol = 1e-9
        if not (
            self.lower_90 - tol
            <= self.lower_80
            <= self.combined_pred + tol
            and self.combined_pred - tol
            <= self.upper_80
            <= self.upper_90 + tol
        ):
            raise ValueError(
                "Interval ordering violated: require "
                "lower_90 <= lower_80 <= combined_pred <= upper_80 <= upper_90; got "
                f"[{self.lower_90}, {self.lower_80}, {self.combined_pred}, "
                f"{self.upper_80}, {self.upper_90}]"
            )

        if not self.expert_weights:
            raise ValueError("expert_weights must be non-empty")
        total_w = 0.0
        for exp_name, w in self.expert_weights.items():
            if not math.isfinite(w) or w < 0.0:
                raise ValueError(f"Weight for {exp_name!r} must be finite and >= 0.0, got {w!r}")
            total_w += w
        if abs(total_w - 1.0) >= 1e-6:
            raise ValueError(f"expert_weights must sum to 1.0 (tol=1e-6), got {total_w}")
        return self


def is_forbidden_meta_column(col: str) -> bool:
    """Return True if a column name represents future/evaluation ground truth."""
    return col.startswith("obs_") or col in FORBIDDEN_EXACT_COLUMNS


def strip_evaluation_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Drop all evaluation-only ``obs_*`` and ``target_date`` columns before meta inference."""
    forbidden = [c for c in df.columns if is_forbidden_meta_column(str(c))]
    return df.drop(columns=forbidden) if forbidden else df.copy()


def allowed_issuance_context_columns(expert_names: Sequence[str]) -> list[str]:
    """Return the exact ordered allowlist of issuance-time context columns for ``expert_names``."""
    cols = list(STATIC_ISSUANCE_CONTEXT_COLUMNS)
    for exp in expert_names:
        for prefix in PER_EXPERT_CONTEXT_PREFIXES:
            cols.append(f"{prefix}{exp}")
    return cols


def extract_issuance_context_features(
    df: pd.DataFrame,
    expert_names: Sequence[str],
) -> pd.DataFrame:
    """Extract strictly allowlisted issuance-time context features with hard anti-leakage guard.

    Explicitly raises ``ValueError`` if ANY column starting with ``"obs_"`` or named
    ``"target_date"`` is present in ``df``, preventing ground-truth leakage into meta-learners.
    """
    forbidden_present = [str(c) for c in df.columns if is_forbidden_meta_column(str(c))]
    if forbidden_present:
        raise ValueError(
            "Anti-leakage violation: forbidden evaluation/future columns detected in meta "
            f"feature input: {sorted(forbidden_present)}"
        )

    for exp in expert_names:
        if is_forbidden_meta_column(exp):
            raise ValueError(f"Forbidden expert name: {exp!r}")

    allowlist = allowed_issuance_context_columns(expert_names)
    selected = [c for c in allowlist if c in df.columns]
    if not selected:
        raise ValueError("Input DataFrame contains zero allowlisted issuance-time context columns")

    out = df.loc[:, selected].copy()
    # Final defense-in-depth invariant check on the returned feature matrix
    leaked = [str(c) for c in out.columns if is_forbidden_meta_column(str(c))]
    if leaked:
        raise ValueError(f"Internal anti-leakage guard failed: {leaked}")
    return out


__all__ = [
    "FIVE_PATHWAY_EXPERTS",
    "FORBIDDEN_EXACT_COLUMNS",
    "MetaExperimentId",
    "MetaForecastResult",
    "PER_EXPERT_CONTEXT_PREFIXES",
    "SIX_PHYSICS_EXPERTS",
    "STATIC_ISSUANCE_CONTEXT_COLUMNS",
    "allowed_issuance_context_columns",
    "extract_issuance_context_features",
    "is_forbidden_meta_column",
    "strip_evaluation_columns",
]
