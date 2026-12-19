"""Offline checks for neuron measurements and cursor isolation."""

from datetime import UTC, date, datetime
from pathlib import Path

import pandas as pd
import pytest
from backend.app.api.observatory import get_observatory_store, router
from fastapi import FastAPI
from fastapi.testclient import TestClient

from geoharvest_ai.ops import ObservatoryStore
from geoharvest_ai.ops.schemas import AlgorithmEvent, PredictionRecord, RetrainRunRecord
from geoharvest_ai.ops.telemetry import LabTrace, fold_events, lab_events, ledger_events, read_trace


def test_expert_uses_only_available_finite_pairs(tmp_path: Path) -> None:
    frame = pd.DataFrame(
        dict(
            target_date=pd.date_range("2012-01-01", periods=4, freq="MS"),
            fit_end_date=pd.Timestamp("2011-09-01"),
            lead_months=3,
            target_variable="snow_cover_anomaly",
            sensor_qc_flagged_at_issue=False,
            split="oof",
            solar_available=[True, False, True, True],
            obs_target_anomaly=[0, 2, None, 1],
            pred_satellite=[1, 5, 0, 99],
            std_satellite=1,
            available_satellite=[True, True, True, False],
        )
    )
    event = fold_events(frame, {"satellite": "Ridge"})[-1]
    assert event.samples == 2 and event.lead == 3 and event.message == "Ridge"
    assert event.metrics["mae"] == 2
    assert event.metrics["rmse"] == pytest.approx(5**0.5)
    trace = LabTrace(tmp_path)
    trace.fold(frame, {"satellite": "Ridge"})
    with trace.path.open("ab") as stream:
        stream.write(b'{"at":')
    events = read_trace(tmp_path)
    assert events[-1]["period"].startswith("oof")
    assert events[-1]["metrics"] == event.metrics
    assert events[-2]["metrics"]["solar"] == 3
    frame["available_satellite"] = False
    assert not fold_events(frame, {"satellite": "Ridge"})[-1].metrics


def test_ledger_excludes_pending_and_separates_models() -> None:
    rec = PredictionRecord(
        prediction_id="p",
        model_version="a",
        issuance_date=date(2019, 1, 1),
        target_date=date(2019, 4, 1),
        lead_months=3,
        unit_id="u",
        subregion="Leh",
        target_variable="snow_cover_anomaly",
        combined_pred=2,
        lower_bound=1,
        upper_bound=3,
        expert_predictions={"satellite": 4},
        realized_value=1,
    )
    verified = rec.model_copy(update={"verification_status": "verified"})
    events = ledger_events([rec, verified, verified.model_copy(update={"model_version": "b"})])
    assert len(events) == 4
    assert all(e["samples"] == 1 for e in events)
    assert {e["node"]: e["metrics"]["mae"] for e in events} == {"combined": 1, "satellite": 3}


def test_lab_reads_holdout_only(tmp_path: Path) -> None:
    assert lab_events(tmp_path) == []
    folder = tmp_path / "phase04_audit/hindcasts_fast"
    folder.mkdir(parents=True)
    (folder / "metrics_e01_e04_and_experts.csv").write_text(
        "split,expert,target_variable,lead_months,n_samples,rmse\n"
        "oof,rf_baseline,lst_anomaly,1,100,1.2\n"
        "blind_test,rf_baseline,lst_anomaly,1,30,0.8\n"
    )
    (event,) = lab_events(tmp_path)
    assert event["node"] == "E01" and event["metrics"] == {"rmse": 0.8}


def test_latest_cursor_follows_run_without_duplicates(tmp_path: Path) -> None:
    store = ObservatoryStore(tmp_path / "obs.db")
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_observatory_store] = lambda: store
    client = TestClient(app)
    url = app.url_path_for("neuron_activity")
    run = RetrainRunRecord(
        run_id="one",
        trigger="manual",
        status="queued",
        data_cutoff_date=date(2020, 12, 1),
        started_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    store.save_retrain_run(run)
    first = client.get(url).json()
    params = {"after": first["events"][-1]["seq"], "cursor_run": "one"}
    assert client.get(url, params=params).json()["events"] == []
    store.log_algorithms("one", [AlgorithmEvent(node="qc", message="checks", synthetic=True)])
    (extra,) = client.get(url, params=params).json()["events"]
    assert extra["synthetic"] and extra["node"] == "qc"
    store.save_retrain_run(run.model_copy(update={"run_id": "two"}))
    other = client.get(url, params=params).json()
    assert other["reset"] and other["selected"] == "two" and len(other["events"]) == 1
    assert client.get(url, params={"source": "missing"}).status_code == 404


def test_lab_trace_keeps_zero_violations_and_restarts(tmp_path: Path) -> None:
    trace = LabTrace(tmp_path)
    trace.score(
        dict(
            experiment_id="E09",
            target_variable="lst_anomaly",
            lead_months=1,
            n_samples=50,
            rmse=0.0,
            guardrail_clamps=0,
            empirical_cov_90=0.9,
        )
    )
    model, calibration, physics = read_trace(tmp_path)
    assert model["metrics"]["rmse"] == 0
    assert calibration["metrics"]["empirical_cov_90"] == 0.9
    assert physics["metrics"]["guardrail_clamps"] == 0
    LabTrace(tmp_path)
    assert not read_trace(tmp_path)


def test_concurrent_first_visit_uses_one_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from backend.app.api import observatory

    monkeypatch.setattr(observatory, "_DEFAULT_STORE", None)
    monkeypatch.setenv("GEOHARVEST_AI_OBSERVATORY_DB", str(tmp_path / "first.db"))
    with ThreadPoolExecutor(max_workers=8) as pool:
        stores = list(pool.map(lambda _: get_observatory_store(), range(8)))
    assert all(store is stores[0] for store in stores)
    assert stores[0].list_sources()
