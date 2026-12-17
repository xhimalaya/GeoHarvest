"""FastAPI REST router for the GeoHarvest AI Observatory (`/api/v1/observatory`)."""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from typing import Annotated, Any

from backend.app.dependencies.config import settings
from backend.app.dependencies.database import SessionLocal, get_db
from backend.app.services.observatory_bridge import observatory_bridge
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from geoharvest_ai.ops import (
    AccuracySummary,
    DataSourceConfig,
    DataSourceCoverageStatus,
    DataSourceCreate,
    DataSourceUpdate,
    DownloadVersionSummary,
    ObservatoryStore,
    QueryAuditCreate,
    QueryAuditRecord,
    RetrainRunRecord,
    RetrainScheduleConfig,
    RetrainScheduleCreate,
    RetrainScheduler,
    RetrainScheduleUpdate,
)

router = APIRouter(prefix="/api/v1/observatory", tags=["ai-observatory"])

_DEFAULT_STORE: ObservatoryStore | None = None
_DEFAULT_SCHEDULER: RetrainScheduler | None = None


def resolve_observatory_cube_path() -> Path | None:
    """Resolve the active local Zarr v3 climate cube path if present."""
    configured = os.getenv("GEOHARVEST_AI_CUBE_PATH")
    if configured:
        return Path(configured)
    candidates = (
        settings.base_dir / "artifacts" / "phase01_audit" / "ladakh_lab_audit.zarr",
        settings.base_dir / "artifacts" / "phase02_audit" / "ladakh_phase02_audit.zarr",
        settings.base_dir / "data" / "cubes" / "ladakh.zarr",
    )
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def get_observatory_store() -> ObservatoryStore:
    """Return the singleton SQLite ObservatoryStore (overridable via FastAPI dependencies)."""
    global _DEFAULT_STORE
    if _DEFAULT_STORE is None:
        db_path = os.getenv(
            "GEOHARVEST_AI_OBSERVATORY_DB",
            str(settings.base_dir / "artifacts" / "ops" / "observatory.db"),
        )
        _DEFAULT_STORE = ObservatoryStore(
            db_path=db_path,
            seed_path=settings.base_dir / "configs" / "data_sources.yaml",
            ontology_path=settings.base_dir / "configs" / "physical_ontology.yaml",
        )
    return _DEFAULT_STORE


def _native_schedule_dispatcher(
    sources: list[DataSourceConfig],
    cutoff_date: date,
) -> dict[str, str]:
    """Dispatch native GeoHarvest downloads for enabled sources during scheduled retrains."""
    versions: dict[str, str] = {}
    with SessionLocal() as db:
        for src in sources:
            summary = observatory_bridge.dispatch_source_download(
                src,
                db,
                date_end=cutoff_date.isoformat(),
                auto_execute=True,
            )
            versions[src.source_id] = summary.dataset_version
    return versions


StoreDep = Annotated[ObservatoryStore, Depends(get_observatory_store)]
DbDep = Annotated[Session, Depends(get_db)]


def get_observatory_scheduler(store: StoreDep) -> RetrainScheduler:
    """Return the RetrainScheduler bound to the active store and native download bridge."""
    global _DEFAULT_SCHEDULER
    if _DEFAULT_SCHEDULER is None or _DEFAULT_SCHEDULER._store is not store:
        _DEFAULT_SCHEDULER = RetrainScheduler(
            store=store,
            download_dispatcher=_native_schedule_dispatcher,
        )
    return _DEFAULT_SCHEDULER


SchedulerDep = Annotated[RetrainScheduler, Depends(get_observatory_scheduler)]


class SourceDownloadRequest(BaseModel):
    """Request payload to enqueue a native GeoHarvest download for an Observatory source."""

    model_config = ConfigDict(extra="forbid")

    date_start: str | None = None
    date_end: str | None = None
    dataset_version: str | None = None
    aoi: dict[str, Any] | None = None
    bbox: list[float] | None = None
    destination_dir: str | None = None


class RetrainTriggerRequest(BaseModel):
    """Request payload to manually trigger a retraining run or evaluate due schedules."""

    model_config = ConfigDict(extra="forbid")

    schedule_id: str | None = None
    run_due_only: bool = False
    data_cutoff_date: date | None = None
    sync_sources: bool | None = None
    auto_promote: bool | None = None
    max_rmse_regression_pct: float | None = Field(default=None, ge=0.0, le=50.0)


class VerifyAccuracyRequest(BaseModel):
    """Optional override payload when verifying pending predictions against a Zarr v3 cube."""

    model_config = ConfigDict(extra="forbid")

    cube_path: str | None = None


# ------------------------------------------------------------------
# Data Sources CRUD & Native Download Dispatch
# ------------------------------------------------------------------


@router.get("/sources", response_model=list[DataSourceCoverageStatus])
def list_observatory_sources(
    store: StoreDep,
    db: DbDep,
    include_disabled: Annotated[bool, Query()] = True,
    cube_path: Annotated[str | None, Query()] = None,
) -> list[DataSourceCoverageStatus]:
    """Return all Observatory data sources merged with Zarr v3 coverage and native downloads."""
    resolved_cube = Path(cube_path) if cube_path else resolve_observatory_cube_path()
    downloads = observatory_bridge.list_observatory_download_versions(db)
    return store.list_sources_with_coverage(
        cube_path=resolved_cube,
        downloads=downloads,
        include_disabled=include_disabled,
    )


@router.post("/sources", response_model=DataSourceConfig, status_code=201)
def create_observatory_source(
    payload: DataSourceCreate,
    store: StoreDep,
) -> DataSourceConfig:
    """Register a new Observatory data source (including Google Earth Engine collections)."""
    try:
        return store.create_source(payload)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.put("/sources/{source_id}", response_model=DataSourceConfig)
def update_observatory_source(
    source_id: str,
    payload: DataSourceUpdate,
    store: StoreDep,
) -> DataSourceConfig:
    """Modify an existing Observatory data source configuration."""
    try:
        return store.update_source(source_id, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete("/sources/{source_id}")
def delete_observatory_source(
    source_id: str,
    store: StoreDep,
) -> dict[str, str]:
    """Delete (or archive if audit-referenced) an Observatory data source."""
    try:
        return store.delete_source(source_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/sources/{source_id}/download", response_model=DownloadVersionSummary)
async def download_observatory_source(
    source_id: str,
    store: StoreDep,
    db: DbDep,
    payload: SourceDownloadRequest | None = None,
) -> DownloadVersionSummary:
    """Dispatch a versioned dataset sync directly through GeoHarvest's native downloader."""
    try:
        source = store.get_source(source_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    req = payload or SourceDownloadRequest()
    return observatory_bridge.dispatch_source_download(
        source,
        db,
        date_start=req.date_start,
        date_end=req.date_end,
        dataset_version=req.dataset_version,
        aoi=req.aoi,
        bbox=req.bbox,
        destination_dir=req.destination_dir,
        auto_execute=True,
    )


@router.get("/downloads", response_model=list[DownloadVersionSummary])
def list_observatory_downloads(
    db: DbDep,
    source_id: Annotated[str | None, Query()] = None,
) -> list[DownloadVersionSummary]:
    """List all Observatory downloading & downloaded versions from GeoHarvest's native DB."""
    return observatory_bridge.list_observatory_download_versions(db, source_id=source_id)


# ------------------------------------------------------------------
# Retraining Schedules & Runs
# ------------------------------------------------------------------


@router.get("/schedules", response_model=list[RetrainScheduleConfig])
def list_retrain_schedules(store: StoreDep) -> list[RetrainScheduleConfig]:
    """List all configured recurring retraining schedules."""
    return store.list_schedules()


@router.post("/schedules", response_model=RetrainScheduleConfig, status_code=201)
def create_retrain_schedule(
    payload: RetrainScheduleCreate,
    scheduler: SchedulerDep,
) -> RetrainScheduleConfig:
    """Create a recurring retraining schedule."""
    try:
        return scheduler.create_schedule(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/schedules/{schedule_id}", response_model=RetrainScheduleConfig)
def update_retrain_schedule(
    schedule_id: str,
    payload: RetrainScheduleUpdate,
    scheduler: SchedulerDep,
) -> RetrainScheduleConfig:
    """Modify a recurring retraining schedule."""
    try:
        return scheduler.update_schedule(schedule_id, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/schedules/{schedule_id}")
def delete_retrain_schedule(
    schedule_id: str,
    store: StoreDep,
) -> dict[str, str]:
    """Delete a recurring retraining schedule."""
    try:
        store.delete_schedule(schedule_id)
        return {"schedule_id": schedule_id, "action": "deleted"}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/retrain/trigger", response_model=list[RetrainRunRecord])
def trigger_retrain(
    scheduler: SchedulerDep,
    payload: RetrainTriggerRequest | None = None,
) -> list[RetrainRunRecord]:
    """Trigger a manual retraining run or execute all currently due schedules."""
    req = payload or RetrainTriggerRequest()
    try:
        if req.run_due_only:
            return scheduler.run_due_schedules()
        run = scheduler.trigger_run(
            schedule_id=req.schedule_id,
            trigger="manual",
            data_cutoff_date=req.data_cutoff_date,
            sync_sources=req.sync_sources,
            auto_promote=req.auto_promote,
            max_rmse_regression_pct=req.max_rmse_regression_pct,
        )
        return [run]
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/retrain/runs", response_model=list[RetrainRunRecord])
def list_retrain_runs(
    store: StoreDep,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
) -> list[RetrainRunRecord]:
    """List historical retraining runs and champion-challenger promotion outcomes."""
    return store.list_retrain_runs(limit=limit)


# ------------------------------------------------------------------
# Prediction Accuracy & Verification
# ------------------------------------------------------------------


@router.get("/accuracy", response_model=AccuracySummary)
def get_prediction_accuracy(
    store: StoreDep,
    subregion: Annotated[str | None, Query()] = None,
    target_variable: Annotated[str | None, Query()] = None,
    lead_months: Annotated[int | None, Query(ge=1)] = None,
) -> AccuracySummary:
    """Return aggregated accuracy scoreboard, per-expert error breakdown, and prediction ledger."""
    return store.get_accuracy_summary(
        subregion=subregion,
        target_variable=target_variable,
        lead_months=lead_months,
    )


@router.post("/accuracy/verify")
def verify_pending_predictions(
    store: StoreDep,
    payload: VerifyAccuracyRequest | None = None,
) -> dict[str, Any]:
    """Score pending predictions against newly available dates in the local Zarr v3 cube."""
    req = payload or VerifyAccuracyRequest()
    cube = Path(req.cube_path) if req.cube_path else resolve_observatory_cube_path()
    if cube is None or not cube.exists():
        raise HTTPException(
            status_code=404,
            detail="No local Zarr v3 cube found for verification; pass cube_path or run Phase 1.",
        )
    result = store.verify_pending_predictions(cube)
    return {"cube_path": str(cube), **result}


# ------------------------------------------------------------------
# Questions Asked Audit Log
# ------------------------------------------------------------------


@router.get("/queries", response_model=list[QueryAuditRecord])
def list_query_audit_logs(
    store: StoreDep,
    search: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[QueryAuditRecord]:
    """List searchable Questions Asked audit records."""
    return store.list_queries(search=search, limit=limit)


@router.post("/queries", response_model=QueryAuditRecord, status_code=201)
def create_query_audit_log(
    payload: QueryAuditCreate,
    store: StoreDep,
) -> QueryAuditRecord:
    """Log a natural-language question, model provenance, and optional forecast predictions."""
    return store.log_query(payload)
