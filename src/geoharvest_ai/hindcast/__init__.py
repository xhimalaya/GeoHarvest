"""Expanding-window rolling-origin OOF hindcast harness (1981-2000 / 2001-2020 / 2021-2025)."""

from geoharvest_ai.hindcast.baselines import (
    RandomForestBaselineExpert,
    XGBoostBaselineExpert,
)
from geoharvest_ai.hindcast.runner import (
    HindcastRunConfig,
    HindcastRunResult,
    SensorQCMode,
    add_rolling_past_expert_errors,
    run_rolling_hindcast,
)
from geoharvest_ai.hindcast.splits import (
    HindcastSplitConfig,
    RollingOriginFold,
    SplitName,
    assert_no_temporal_leakage,
    generate_rolling_folds,
)

__all__ = [
    "HindcastRunConfig",
    "HindcastRunResult",
    "HindcastSplitConfig",
    "RandomForestBaselineExpert",
    "RollingOriginFold",
    "SensorQCMode",
    "SplitName",
    "XGBoostBaselineExpert",
    "add_rolling_past_expert_errors",
    "assert_no_temporal_leakage",
    "generate_rolling_folds",
    "run_rolling_hindcast",
]
