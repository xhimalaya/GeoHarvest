"""CPU Observatory retraining on verified Phase 4 OOF hindcasts only."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from geoharvest_ai.data import open_cube_zarr_v3, write_cube_zarr_v3
from geoharvest_ai.hindcast import HindcastRunConfig, HindcastSplitConfig, run_rolling_hindcast
from geoharvest_ai.meta import FIVE_PATHWAY_EXPERTS, RegularizedStackingCombiner, mask_and_combine
from geoharvest_ai.ops.schemas import AlgorithmEvent, DataSourceConfig
from geoharvest_ai.ops.store import ObservatoryStore
from geoharvest_ai.ops.telemetry import fold_events, scores

VALIDATION_START = pd.Timestamp("2016-01-01")
LAST_TARGET = date(2020, 12, 1)


@dataclass(frozen=True)
class TrainingResult:
    champion: dict[str, float]
    candidate: dict[str, float]
    model: dict[str, Any]


def _score(frame: pd.DataFrame, weights: list[float]) -> dict[str, float]:
    names = FIVE_PATHWAY_EXPERTS
    preds = frame[[f"pred_{e}" for e in names]].to_numpy(dtype=float)
    stds = frame[[f"std_{e}" for e in names]].to_numpy(dtype=float)
    available = frame[[f"available_{e}" for e in names]].to_numpy(dtype=bool)
    if not (available & np.isfinite(preds) & np.isfinite(stds) & (stds > 0)).any(axis=1).all():
        raise ValueError("Missing valid expert forecasts for a verification row")
    _, mean, spread = mask_and_combine(
        np.broadcast_to(weights, preds.shape), preds, stds, available
    )
    truth = frame["obs_target_anomaly"].to_numpy(dtype=float)
    result = scores(truth, mean, spread)
    if not {"rmse", "crps"} <= result.keys():
        raise ValueError("Missing finite validation scores")
    return result


def fit_stacks(
    frame: pd.DataFrame,
    targets: list[str],
    leads: list[int],
    cutoff: date,
    previous: dict[str, Any] | None,
    report: Callable[[list[AlgorithmEvent]], None] | None = None,
) -> TrainingResult:
    """Evaluate saved and new weights on identical dates. Never refit on validation."""
    if frame.empty or not frame["split"].eq("oof").all():
        raise ValueError("Training requires exclusively OOF rows")
    issue = pd.to_datetime(frame["issuance_date"])
    target = pd.to_datetime(frame["target_date"])
    fitted = pd.to_datetime(frame["fit_end_date"])
    if not (
        (issue >= pd.Timestamp("2001-01-01"))
        & (fitted <= issue)
        & (target > issue)
        & (target <= pd.Timestamp(min(cutoff, LAST_TARGET)))
    ).all():
        raise ValueError("Invalid training, issuance or verification date")
    old_scores, new_scores = [], []
    models = {}
    for name in sorted(set(targets)):
        for lead in sorted(set(leads)):
            key = f"{name}/{lead}"
            rows = (frame.target_variable == name) & (frame.lead_months == lead)
            if not (issue[rows] + pd.DateOffset(months=lead)).equals(target[rows]):
                raise ValueError(f"Incorrect target horizon for {key}")
            rows &= np.isfinite(frame.obs_target_anomaly)
            train = frame[rows & (target < VALIDATION_START)]
            valid = frame[rows & (issue >= VALIDATION_START)]
            if train.issuance_date.nunique() < 12 or valid.issuance_date.nunique() < 12:
                raise ValueError(f"Insufficient verified OOF history for {key}")
            stack = RegularizedStackingCombiner().fit(train)
            weights = stack.static_weights_.tolist()
            baseline = (
                previous["stacks"][key]["weights"]
                if previous
                else [1.0 / len(FIVE_PATHWAY_EXPERTS)] * len(FIVE_PATHWAY_EXPERTS)
            )
            old_scores.append(_score(valid, baseline))
            new_scores.append(_score(valid, weights))
            if report:

                def measured(
                    node: str,
                    label: str,
                    metrics: dict[str, float],
                    *,
                    name: str = name,
                    lead: int = lead,
                    valid: pd.DataFrame = valid,
                ) -> AlgorithmEvent:
                    return AlgorithmEvent(
                        node=node,
                        message=label,
                        target=name,
                        lead=lead,
                        samples=len(valid),
                        period=(
                            f"{valid.issuance_date.min():%Y-%m} – {valid.issuance_date.max():%Y-%m}"
                        ),
                        metrics=metrics,
                    )

                equal = [1.0 / len(weights)] * len(weights)
                updates = [
                    measured("E05", "Equal weights", _score(valid, equal)),
                    measured(
                        "E06",
                        f"Fitted on {len(train)} rows · α {stack.best_alpha_}",
                        new_scores[-1],
                    ),
                ]
                if previous:
                    updates.append(measured("champion", previous["run_id"], old_scores[-1]))
                for exp, weight in zip(FIVE_PATHWAY_EXPERTS, weights, strict=True):
                    subset = valid[
                        valid[f"available_{exp}"].astype(bool) & np.isfinite(valid[f"pred_{exp}"])
                    ]
                    values = (
                        scores(
                            subset.obs_target_anomaly.to_numpy(),
                            subset[f"pred_{exp}"].to_numpy(),
                            subset[f"std_{exp}"].to_numpy(),
                        )
                        if len(subset)
                        else {}
                    )
                    updates.append(
                        measured(
                            exp, "Validation · E06 weight", dict(values, weight=weight)
                        ).model_copy(update={"samples": len(subset)})
                    )
                report(updates)
            models[key] = dict(
                weights=weights,
                alpha=stack.best_alpha_,
                training_rows=len(train),
                validation_rows=len(valid),
                champion=old_scores[-1],
                candidate=new_scores[-1],
            )

    def aggregate(scores: list[dict[str, float]]) -> dict[str, float]:
        return {k: float(np.mean([s[k] for s in scores])) for k in ("rmse", "crps")}

    return TrainingResult(
        aggregate(old_scores),
        aggregate(new_scores),
        {
            "algorithm": "E06",
            "experts": list(FIVE_PATHWAY_EXPERTS),
            "stacks": models,
            "validation_start": VALIDATION_START.date().isoformat(),
            "last_target": target.max().date().isoformat(),
            "baseline": previous["run_id"] if previous else "E05 equal weights",
        },
    )


def train_from_cube(
    store: ObservatoryStore,
    cube: Path | None,
    run_id: str,
    cutoff: date,
    targets: list[str],
    leads: list[int],
    versions: dict[str, str],
    sources: list[DataSourceConfig],
    feeds: dict[str, Path],
) -> TrainingResult:
    if cube is None or not cube.is_dir():
        raise ValueError("Configure GEOHARVEST_AI_CUBE_PATH with a prepared monthly Zarr v3 cube.")
    end = min(cutoff, LAST_TARGET)
    with open_cube_zarr_v3(cube) as raw:
        ds = raw.sel(time=slice("1981-01-01", end.isoformat())).load()
    if len(ds.time) > 1 and not pd.DatetimeIndex(ds.time.values).equals(
        pd.date_range(ds.time.values[0], ds.time.values[-1], freq="MS")
    ):
        raise ValueError("Cube must have a continuous monthly time axis")
    if not ds.indexes["time"].is_unique or not ds.indexes["unit_id"].is_unique:
        raise ValueError("Duplicate cube time or unit IDs")
    if not ds.sizes["time"] or ds.time.values[-1] < np.datetime64("2017-01-01"):
        raise ValueError("Cube lacks sufficient pre-2021 OOF verification history")
    synthetic = (
        "synthetic_audit" in ds.attrs or "synthetic" in str(ds.attrs.get("title", "")).lower()
    )

    def report(events: list[AlgorithmEvent]) -> None:
        store.log_algorithms(run_id, events)

    report(
        [
            AlgorithmEvent(
                node="cube",
                message="Synthetic cube" if synthetic else "Configured cube",
                synthetic=synthetic,
                metrics={"months": ds.sizes["time"], "units": ds.sizes["unit_id"]},
            )
        ]
    )
    run_dir = store.db_path.parent / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    covered: set[tuple[str, str, pd.Timestamp]] = set()
    for src in sources:
        if src.source_id not in feeds:
            continue
        if src.requires_spatial_aggregation or src.temporal_cadence.lower() != "monthly":
            raise ValueError(f"{src.source_id} requires monthly elevation-band aggregation first")
        data = pd.read_csv(feeds[src.source_id], dtype={"unit_id": str})
        data["time"] = pd.to_datetime(data["time"], errors="raise")
        data = data[
            data.time.between(
                max(pd.Timestamp("1981-01-01"), pd.Timestamp(src.archive_start_date)),
                pd.Timestamp(min(end, src.archive_end_date or end)),
            )
        ]
        if data.empty or data.duplicated(["unit_id", "time"]).any():
            raise ValueError(f"Missing or duplicate monthly rows for {src.source_id}")
        if (
            not data.unit_id.isin(ds.unit_id.values).all()
            or not data.time.isin(ds.time.values).all()
        ):
            raise ValueError(f"Unmatched time or elevation-band unit for {src.source_id}")
        for var in src.variables:
            cells = {(var, uid, ts) for uid, ts in zip(data.unit_id, data.time, strict=True)}
            if covered.intersection(cells):
                raise ValueError(f"Conflicting monthly feeds for {var}")
            covered.update(cells)
            values = data[src.band_mapping.get(var, var)].to_numpy(dtype=float)
            if var not in ds.data_vars or not np.isfinite(values).all():
                raise ValueError(f"Invalid mapped observations for {var}")
            ds[var].values[
                ds.indexes["time"].get_indexer(data.time),
                ds.indexes["unit_id"].get_indexer(data.unit_id),
            ] = values
        report([AlgorithmEvent(node="sync", message=src.source_id, samples=len(data))])
    report(
        [
            AlgorithmEvent(
                node="spatial", message="Unique monthly units", samples=ds.sizes["unit_id"]
            )
        ]
    )
    snapshot = write_cube_zarr_v3(ds, run_dir / "input.zarr")
    digest = hashlib.sha256()
    for file in sorted(snapshot.rglob("*")):
        if file.is_file():
            digest.update(str(file.relative_to(snapshot)).encode())
            digest.update(file.read_bytes())
    versions["cube_sha256"] = digest.hexdigest()
    cfg = HindcastRunConfig.model_validate(
        dict(
            target_variables=targets,
            lead_months=leads,
            experts=FIVE_PATHWAY_EXPERTS,
            use_causal_discovery=False,
            split=HindcastSplitConfig(oof_end=end),
            output_dir=str(run_dir),
            ontology_path=str(store.ontology_path),
        )
    )
    report([AlgorithmEvent(node="rolling", message="Starting rolling origins")])
    result = run_rolling_hindcast(
        snapshot,
        cfg,
        splits_to_run=("oof",),
        sources=sources,
        on_fold=lambda frame, methods: report(fold_events(frame, methods)),
    )
    scope = ",".join(sorted(targets)) + "@" + ",".join(map(str, sorted(leads)))
    previous = None if synthetic else store.champion_model(scope)
    if previous and previous["last_target"] > str(pd.Timestamp(ds.time.values[-1]).date()):
        raise ValueError("Previous champion uses data beyond this run's cutoff")
    trained = fit_stacks(pd.read_parquet(result.oof_path), targets, leads, end, previous, report)
    trained.model.update(
        run_id=run_id,
        scope=scope,
        synthetic=synthetic,
        sources=[s.model_dump(mode="json", exclude={"extra_params"}) for s in sources],
    )
    return trained
