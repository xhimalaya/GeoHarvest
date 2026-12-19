"""E01-E09 ablation benchmark suite, probabilistic skill metrics, and anti-leakage audits."""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from geoharvest_ai.evaluation.ablation_suite import (
        META_EXPERIMENT_LABELS,
        SINGLE_MODEL_EXPERIMENTS,
        AblationSuiteResult,
        format_ablation_markdown,
        record_ablation_to_observatory,
        run_e01_e09_ablation,
    )
from geoharvest_ai.evaluation.metrics import (
    anomaly_correlation_coeff,
    calibration_ratio,
    compute_stratified_metrics,
    empirical_coverage,
    extreme_brier_skill_score,
    gaussian_crps,
    mae,
    rmse,
    skill_score_vs_baseline,
)

__all__ = [
    "AblationSuiteResult",
    "META_EXPERIMENT_LABELS",
    "SINGLE_MODEL_EXPERIMENTS",
    "anomaly_correlation_coeff",
    "calibration_ratio",
    "compute_stratified_metrics",
    "empirical_coverage",
    "extreme_brier_skill_score",
    "format_ablation_markdown",
    "gaussian_crps",
    "mae",
    "record_ablation_to_observatory",
    "rmse",
    "run_e01_e09_ablation",
    "skill_score_vs_baseline",
]


def __getattr__(name: str) -> Any:
    # The suite depends on meta-combiners, which import evaluation.metrics.
    if name in __all__:
        from geoharvest_ai.evaluation import ablation_suite

        return getattr(ablation_suite, name)
    raise AttributeError(name)
