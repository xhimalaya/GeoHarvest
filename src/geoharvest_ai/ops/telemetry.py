"""Read-only reporting of forecast errors and upstream diagnostics."""

from __future__ import annotations

import csv
import json
import math
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from geoharvest_ai.evaluation.metrics import anomaly_correlation_coeff, gaussian_crps, mae, rmse
from geoharvest_ai.ops.schemas import AlgorithmEvent, PredictionRecord


def scores(truth: np.ndarray, pred: np.ndarray, std: np.ndarray | None = None) -> dict[str, float]:
    result = {"rmse": rmse(truth, pred), "mae": mae(truth, pred)}
    if len(truth) > 1:
        result["acc"] = anomaly_correlation_coeff(truth, pred)
    if std is not None:
        result["crps"] = gaussian_crps(truth, pred, std)
    return {key: float(value) for key, value in result.items() if math.isfinite(value)}


def fold_events(frame: pd.DataFrame, methods: dict[str, str]) -> list[AlgorithmEvent]:
    row = frame.iloc[0]
    period = f"{frame.target_date.min():%Y-%m} – {frame.target_date.max():%Y-%m}"

    def event(node: str, message: str, n: int, metrics: dict[str, float]) -> AlgorithmEvent:
        return AlgorithmEvent(
            node=node,
            message=message,
            period=period,
            target=row.target_variable,
            lead=int(row.lead_months),
            samples=n,
            metrics=metrics,
        )

    events = [
        event("rolling", f"Fit through {row.fit_end_date:%Y-%m}", len(frame), {}),
        event(
            "qc",
            "Sensor flags",
            len(frame),
            {"flagged": float(frame.sensor_qc_flagged_at_issue.sum())},
        ),
        event(
            "anomaly",
            "Monthly climatology",
            len(frame),
            {"missing": float(frame.obs_target_anomaly.isna().sum())},
        ),
    ]
    for node, columns in {
        "thermodynamic_state": {"lst": "lst_available", "solar": "solar_available"},
        "atmospheric_teleconnection": {"wd_index": "wd_available"},
        "cryosphere_optical_sar": {
            "optical": "optical_available_at_issue",
            "sar": "sar_available_at_issue",
        },
    }.items():
        counts = {k: float(frame[c].sum()) for k, c in columns.items() if c in frame}
        if counts:
            events.append(event(node, "Available inputs at issue", len(frame), counts))
    flags = frame.filter(regex="^phys_viol_count_")
    if not flags.empty:
        events.append(
            event(
                "ontology",
                "Expert physical checks",
                len(frame),
                {"violations": float(flags.sum().sum())},
            )
        )
    for name, method in methods.items():
        y = frame.obs_target_anomaly.to_numpy(dtype=float)
        p = frame[f"pred_{name}"].to_numpy(dtype=float)
        std = frame[f"std_{name}"].to_numpy(dtype=float)
        mask = np.isfinite(y) & np.isfinite(p) & frame[f"available_{name}"].to_numpy(dtype=bool)
        metrics = scores(y[mask], p[mask], std[mask]) if mask.any() else {}
        events.append(
            event(name, method if mask.any() else "No available pairs", int(mask.sum()), metrics)
        )
    return events


BASELINES = {"rf_baseline": "E01", "xgb_baseline": "E02", "static_gnn": "E03", "physics_gnn": "E04"}


def benchmark_events(row: dict[str, Any]) -> list[AlgorithmEvent]:
    key = row.get("experiment_id") or row["expert"]
    node = BASELINES.get(key, key)
    metrics = {
        k: float(row[k])
        for k in ("rmse", "mae", "acc", "crps", "empirical_cov_90")
        if row.get(k) not in (None, "") and math.isfinite(float(row[k]))
    }
    event = AlgorithmEvent(
        node=node,
        target=row["target_variable"],
        lead=int(row["lead_months"]),
        message=row.get("model") or key,
        period="Lab holdout",
        samples=int(row["n_samples"]),
        metrics=metrics,
    )
    result = [event]
    if node == "E09":
        for check, field in (("calibration", "empirical_cov_90"), ("physics", "guardrail_clamps")):
            if row.get(field) not in (None, "") and math.isfinite(float(row[field])):
                result.append(
                    event.model_copy(
                        update={
                            "message": "E09 holdout",
                            "node": check,
                            "metrics": {field: float(row[field])},
                        }
                    )
                )
    return result


class LabTrace:
    """One append per completed fold or model in the selected audit directory."""

    def __init__(self, folder: Path):
        folder.mkdir(exist_ok=True, parents=True)
        self.path = folder / "neuron_events.jsonl"
        self.path.write_text("", encoding="utf-8")

    def _append(self, batch: list[AlgorithmEvent]) -> None:
        entry = {"at": datetime.now(UTC).isoformat(), "batch": [e.model_dump() for e in batch]}
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry, allow_nan=False) + "\n")

    def fold(self, frame: pd.DataFrame, methods: dict[str, str]) -> None:
        split = frame.iloc[0]["split"]
        self._append(
            [
                e.model_copy(
                    update={
                        "node": BASELINES.get(e.node, e.node),
                        "period": f"{split} · {e.period}",
                    }
                )
                for e in fold_events(frame, methods)
            ]
        )

    def score(self, row: dict[str, Any]) -> None:
        self._append(benchmark_events(row))


def read_trace(folder: Path) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    path = folder / "neuron_events.jsonl"
    if path.is_file():
        with path.open("rb") as stream:
            for line in stream:
                if not line.endswith(b"\n"):
                    break
                entry = json.loads(line)
                for item in entry["batch"]:
                    event = AlgorithmEvent.model_validate(item)
                    events.append(dict(seq=len(events) + 1, at=entry["at"], **event.model_dump()))
    return events


def lab_events(root: Path) -> list[dict[str, Any]]:
    """Read saved benchmarks without opening raw cubes or evaluating blind predictions."""
    events: list[dict[str, Any]] = []
    phase4 = root / "phase04_audit"
    tables = [
        phase4 / mode / "metrics_e01_e04_and_experts.csv"
        for mode in ("hindcasts_fast", "hindcasts_full")
    ]
    latest = max((p for p in tables if p.is_file()), key=lambda p: p.stat().st_mtime, default=None)
    ablation = root / "phase05_audit/reports/ablation_e01_e09.csv"
    for path in (latest, ablation):
        if path is None or not path.is_file():
            continue
        stamp = datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat()
        with path.open(encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if row.get("split", "blind_test") != "blind_test":
                    continue
                if row.get("expert") in BASELINES and ablation.is_file():
                    continue
                for event in benchmark_events(row):
                    events.append(dict(at=stamp, seq=len(events) + 1, **event.model_dump()))
    for phase in (1, 2, 4, 5):
        path = root / f"phase0{phase}_audit/report.json"
        if not path.is_file():
            continue
        report = json.loads(path.read_text(encoding="utf-8"))

        def diagnostic(
            node: str, label: str, *, path: Path = path, phase: int = phase, **values: float
        ) -> None:
            stamp = datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat()
            event = AlgorithmEvent(
                node=node, message=label, period=f"Phase {phase} audit", metrics=values
            )
            events.append(dict(seq=len(events) + 1, at=stamp, **event.model_dump()))

        if phase == 1:
            shape = report["zarr_v3"]["shape"]
            diagnostic("cube", "Zarr v3", months=shape[0], units=shape[1])
            cases = report["sensor_qc"]
            diagnostic("qc", "QC checks", passed=sum(x["passed"] for x in cases), checks=len(cases))
        elif phase == 2:
            diagnostic("ontology", "Physical relationships", edges=report["ontology"]["n_edges"])
            discovery = report["causal_discovery"]
            diagnostic(
                "pcmci",
                "Significant links",
                edges=discovery["total_significant_edges"],
                regimes=discovery["n_regimes"],
            )
        elif phase == 4:
            diagnostic("rolling", "Rolling origins", folds=report["hindcast_summary"]["n_folds"])
        elif phase == 5:
            diagnostic(
                "spatial",
                "Reject point AWS",
                passed=int(report["guards"]["spatial_support_guard_rejects_point_aws"]),
            )
            diagnostic(
                "replay",
                "Future mutation",
                difference=report["guards"]["e09_replay_future_mutation_max_abs_diff"],
            )
    return sorted(events, key=lambda e: e["at"])


def ledger_events(records: Iterable[PredictionRecord]) -> list[dict[str, Any]]:
    """Recompute per-month errors only for predictions with matching realized observations."""
    groups: dict[tuple[str, int, str, str, str], list[tuple[float, float]]] = {}
    for rec in records:
        if rec.verification_status != "verified" or rec.realized_value is None:
            continue
        for node, value in {**rec.expert_predictions, "combined": rec.combined_pred}.items():
            if math.isfinite(value) and math.isfinite(rec.realized_value):
                key = (
                    rec.target_variable,
                    rec.lead_months,
                    rec.target_date.isoformat()[:7],
                    BASELINES.get(node, node),
                    rec.model_version,
                )
                groups.setdefault(key, []).append((rec.realized_value, value))
    result: list[dict[str, Any]] = []
    for (target, lead, day, node, version), pairs in sorted(groups.items(), key=lambda x: x[0][2]):
        y, p = np.asarray(pairs).T
        event = AlgorithmEvent(
            node=node,
            target=target,
            lead=lead,
            period=day[:7],
            message=version,
            samples=len(pairs),
            metrics=scores(y, p),
        )
        result.append(dict(seq=len(result) + 1, at=None, **event.model_dump()))
    return result
