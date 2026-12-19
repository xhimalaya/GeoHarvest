"""Offline Observatory promotion, cutoff, sync and registry regression tests."""

from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from backend.app.api.observatory import get_observatory_store
from backend.app.dependencies.config import settings
from backend.app.main import app
from fastapi.testclient import TestClient
from filelock import FileLock

from geoharvest_ai.data import generate_synthetic_ladakh_cube, open_cube_zarr_v3, write_cube_zarr_v3
from geoharvest_ai.meta import FIVE_PATHWAY_EXPERTS, chronological_oof_split
from geoharvest_ai.ops import (
    DataSourceCreate,
    ObservatoryStore,
    RetrainScheduleCreate,
    RetrainScheduler,
    training,
)
from geoharvest_ai.ops.scheduler import evaluate_champion_challenger


def oof() -> pd.DataFrame:
    dates = pd.date_range("2010-01-01", "2019-12-01", freq="MS")
    y = np.sin(np.arange(len(dates)))
    frame = pd.DataFrame(
        dict(
            issuance_date=dates,
            fit_end_date=dates - pd.DateOffset(months=1),
            target_date=dates + pd.DateOffset(months=3),
            lead_months=3,
            split="oof",
            target_variable="snow_cover_anomaly",
            obs_target_anomaly=y,
        )
    )
    for i, expert in enumerate(FIVE_PATHWAY_EXPERTS):
        frame[f"pred_{expert}"] = y + i * 0.4
        frame[f"std_{expert}"] = 0.2
        frame[f"available_{expert}"] = True
    return frame


def test_three_month_mutation_and_blind_isolation() -> None:
    frame = oof()
    tr, va = chronological_oof_split(frame)
    assert frame.target_date[tr].max() <= frame.issuance_date[va].min()

    def fit() -> training.TrainingResult:
        return training.fit_stacks(frame, ["snow_cover_anomaly"], [3], date(2020, 12, 1), None)

    a = fit()
    frame.loc[frame.target_date >= "2016-01-01", "obs_target_anomaly"] += 500
    b = fit()
    key = "snow_cover_anomaly/3"
    assert a.model["stacks"][key]["weights"] == b.model["stacks"][key]["weights"]
    assert a.candidate != b.candidate
    frame.loc[0, "split"] = "blind_test"
    with pytest.raises(ValueError, match="OOF"):
        fit()


def test_missing_cube_and_invalid_scores(tmp_path: Path) -> None:
    store = ObservatoryStore(tmp_path / "obs.db")
    scheduler = RetrainScheduler(store)
    failed = scheduler.trigger_run()
    assert failed.status == "failed" and not failed.candidate_metrics
    assert "GEOHARVEST_AI_CUBE_PATH" in str(failed.error_message)
    with (
        FileLock(str(store.db_path) + ".training.lock"),
        pytest.raises(ValueError, match="already active"),
    ):
        scheduler.trigger_run()
    for loss in [float("nan"), float("inf"), -1.0, 1.01]:
        assert (
            evaluate_champion_challenger({"rmse": 1.0}, {"rmse": loss}, max_rmse_regression_pct=10)[
                0
            ]
            == "rejected"
        )


def test_scheduled_training_registry_and_synthetic_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = ObservatoryStore(tmp_path / "ops.db")
    cube = tmp_path / "cube.zarr"
    ds = generate_synthetic_ladakh_cube(cube)
    # Exercise the live registry only in this temporary fixture.
    ds.attrs = {}
    write_cube_zarr_v3(ds, cube)

    def replay(snapshot: Path, config: Any, **kwargs: Any) -> Any:
        assert kwargs["splits_to_run"] == ("oof",)
        with open_cube_zarr_v3(snapshot) as actual:
            assert actual.time.values.max() == np.datetime64("2020-12-01")
        path = Path(config.output_dir) / "oof.parquet"
        oof().to_parquet(path)
        from types import SimpleNamespace

        return SimpleNamespace(oof_path=path)

    monkeypatch.setattr(training, "run_rolling_hindcast", replay)
    sched = RetrainScheduler(store, cube_path=cube)
    entry = sched.create_schedule(
        RetrainScheduleCreate(
            name="monthly",
            interval_type="monthly_day",
            interval_value="6",
            target_variables=["snow_cover_anomaly"],
            lead_months=[3],
        ),
        now=datetime(2026, 1, 1, tzinfo=UTC),
    )
    now = datetime(2026, 1, 6, 3, tzinfo=UTC)
    (first,) = sched.run_due_schedules(now)
    assert first.status == "promoted", first.error_message
    events = {e["node"]: e["metrics"] for e in store.algorithm_events(first.run_id)}
    assert {"rmse", "crps", "mae", "acc"} <= events["E06"].keys()
    assert events["E06"]["rmse"] < events["E05"]["rmse"]
    assert sum(events[e]["weight"] for e in FIVE_PATHWAY_EXPERTS) == pytest.approx(1)
    assert not sched.run_due_schedules(now)
    saved = store.run_model(first.run_id)
    assert store.champion_model(saved["scope"]) == saved
    assert sum(saved["stacks"]["snow_cover_anomaly/3"]["weights"]) == pytest.approx(1.0)
    second = sched.trigger_run(schedule_id=entry.schedule_id, now=now)
    assert second.status == "rejected" and second.candidate_metrics == second.champion_metrics
    assert store.run_model(second.run_id)["baseline"] == first.run_id
    assert store.get_schedule(entry.schedule_id).next_run_at == datetime(2026, 2, 6, 2, tzinfo=UTC)
    ds.attrs = {"synthetic_audit": {}}
    write_cube_zarr_v3(ds, cube)
    lab = sched.trigger_run(schedule_id=entry.schedule_id, now=now)
    assert lab.status == "rejected" and "Synthetic" in str(lab.promotion_decision)
    assert store.champion_model(saved["scope"]) == saved


def test_monthly_sync_api_and_spatial_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cube = tmp_path / "local.zarr"
    ds = generate_synthetic_ladakh_cube(cube)
    uid = str(ds.unit_id.values[0])
    monkeypatch.setenv("GEOHARVEST_AI_CUBE_PATH", str(cube))
    monkeypatch.setenv("GEOHARVEST_AI_FEED_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "downloads_dir", tmp_path / "downloads")
    store = ObservatoryStore(tmp_path / "ops.db", seed_path=None)
    store.create_source(
        DataSourceCreate(
            source_id="monthly",
            name="observations",
            asset_id="staged",
            provider="custom",
            variables=["snow_cover_pct"],
            band_mapping={"snow_cover_pct": "snow"},
            temporal_cadence="monthly",
            spatial_resolution="elevation_band",
            archive_start_date=date(1999, 1, 1),
            extra_params={"monthly_feed": True},
        )
    )
    app.dependency_overrides[get_observatory_store] = lambda: store
    try:
        client = TestClient(app)

        def run() -> Any:
            return client.post(
                "/api/v1/observatory/retrain/trigger",
                json={"targets": ["snow_cover_anomaly"], "leads": [3], "sync_sources": True},
            ).json()[0]

        assert run()["status"] == "failed"
        feed = tmp_path / "monthly.csv"
        feed.write_text("time,unit_id,snow\n2014-01-01,point_aws,53\n")
        assert "Unmatched" in run()["error_message"]
        feed.write_text(f"time,unit_id,snow\n2014-01-01,{uid},53\n")

        def check(snapshot: Path, *args: Any, **kwargs: Any) -> None:
            with open_cube_zarr_v3(snapshot) as data:
                assert float(data.snow_cover_pct.sel(time="2014-01-01", unit_id=uid).values) == 53
            raise ValueError("snapshot checked")

        monkeypatch.setattr(training, "run_rolling_hindcast", check)
        result = run()
        assert result["error_message"] == "snapshot checked", result
        assert "monthly" in result["dataset_versions_used"]
        assert result["status"] == "failed" and not result["candidate_metrics"]
    finally:
        app.dependency_overrides.pop(get_observatory_store, None)


def test_catalog_deletions_and_interrupted_run_survive_restart(tmp_path: Path) -> None:
    from geoharvest_ai.ops import RetrainRunRecord

    db = tmp_path / "ops.db"
    store = ObservatoryStore(db)
    for src in store.list_sources():
        store.delete_source(src.source_id)
    store.save_retrain_run(
        RetrainRunRecord(
            run_id="interrupted",
            trigger="manual",
            status="training",
            started_at=datetime(2026, 1, 1, tzinfo=UTC),
            data_cutoff_date=date(2026, 1, 1),
        )
    )
    restarted = ObservatoryStore(db)
    assert not restarted.list_sources()
    restarted.interrupt_stale_runs()
    assert restarted.list_retrain_runs()[0].status == "failed"


def test_overlapping_ablation_inputs_rejected(tmp_path: Path) -> None:
    from geoharvest_ai.evaluation import run_e01_e09_ablation
    from geoharvest_ai.knowledge import PhysicalKnowledgeGraph

    kg = PhysicalKnowledgeGraph.from_yaml("configs/physical_ontology.yaml")
    frame = oof()
    with pytest.raises(ValueError, match="Overlapping"):
        run_e01_e09_ablation(frame, frame, kg=kg, output_dir=tmp_path)
