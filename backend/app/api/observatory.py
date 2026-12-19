"""FastAPI REST router for the GeoHarvest AI Observatory (`/api/v1/observatory`)."""

from __future__ import annotations

import asyncio
import datetime
import json
import logging
import os
import uuid
from datetime import date
from pathlib import Path
from threading import Lock
from typing import Annotated, Any, Literal

from backend.app.api.aoi import _parse_kml_to_geojson
from backend.app.dependencies.config import settings
from backend.app.dependencies.database import SessionLocal, get_db
from backend.app.services.observatory_bridge import (
    DEFAULT_OBSERVATORY_AOI_ID,
    list_observatory_aois,
    load_observatory_aoi,
    observatory_bridge,
    resolve_effective_aoi,
)
from backend.core.aoi.engine import AOIEngine
from backend.core.aoi.shapefile import MAX_BYTES, read_shapefile
from backend.core.jobs.engine import job_engine
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from geoharvest_ai.contracts.schemas import SpatialSupportType
from geoharvest_ai.data.field_ingest import (
    FieldParseReport,
    FieldParseRequest,
    parse_field_data,
)
from geoharvest_ai.ops import (
    AccuracySummary,
    DatasetPurpose,
    DataSourceConfig,
    DataSourceCoverageStatus,
    DataSourceCreate,
    DataSourceUpdate,
    DownloadVersionSummary,
    FieldCubeComparisonResult,
    FieldDatasetRecord,
    FieldPurposeAuditRecord,
    ObservatoryAOIState,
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

_STORE_LOCK = Lock()
_DEFAULT_STORE: ObservatoryStore | None = None
_DEFAULT_SCHEDULER: RetrainScheduler | None = None


def resolve_observatory_cube_path() -> Path | None:
    """Resolve the active local Zarr v3 climate cube path if present."""
    configured = os.getenv("GEOHARVEST_AI_CUBE_PATH") or settings.ai_cube_path
    if configured:
        return Path(configured)
    # Never verify live predictions against a lab fixture.
    return settings.base_dir / "data" / "cubes" / "ladakh.zarr"


def get_observatory_store() -> ObservatoryStore:
    """Return the singleton SQLite ObservatoryStore (overridable via FastAPI dependencies)."""
    global _DEFAULT_STORE
    # The overview requests several endpoints concurrently on a fresh installation.
    with _STORE_LOCK:
        if _DEFAULT_STORE is None:
            db_path = os.getenv(
                "GEOHARVEST_AI_OBSERVATORY_DB",
                str(
                    settings.ai_observatory_db
                    or settings.base_dir / "artifacts" / "ops" / "observatory.db"
                ),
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
    active_aoi_id = get_observatory_store().get_active_aoi_id(DEFAULT_OBSERVATORY_AOI_ID)
    aoi_id, aoi_name, aoi_geom, aoi_bbox = resolve_effective_aoi(active_aoi_id)
    versions: dict[str, str] = {}
    for src in sources:
        if not src.extra_params.get("monthly_feed"):
            continue
        if src.temporal_cadence.lower() != "monthly" or src.requires_spatial_aggregation:
            raise ValueError(f"{src.source_id} needs monthly elevation-band aggregation")
        end = min(cutoff_date, date(2020, 12, 1), src.archive_end_date or cutoff_date)
        if src.archive_start_date > end:
            raise ValueError(f"{src.source_id} has no pre-2021 training history")
        with SessionLocal() as db:
            summary = observatory_bridge.dispatch_source_download(
                src,
                db,
                date_end=end.isoformat(),
                aoi=aoi_geom,
                bbox=aoi_bbox,
                aoi_id=aoi_id,
                aoi_name=aoi_name,
                auto_execute=False,
            )
        # Scheduler calls run in a worker thread with no running event loop.
        asyncio.run(observatory_bridge.run_download_job(summary.job_id, job_engine._broadcast))
        with SessionLocal() as db:
            completed = next(
                item
                for item in observatory_bridge.list_observatory_download_versions(
                    db, source_id=src.source_id
                )
                if item.job_id == summary.job_id
            )
        if completed.status != "downloaded":
            raise ValueError(
                f"Sync failed for {src.source_id}: {completed.error or completed.status}"
            )
        versions[src.source_id] = completed.dataset_version
    return versions


def _resolve_feeds(versions: dict[str, str]) -> dict[str, Path]:
    with SessionLocal() as db:
        jobs = observatory_bridge.list_observatory_download_versions(db)
    return {
        job.source_id: Path(job.destination)
        for job in jobs
        if versions.get(job.source_id) == job.dataset_version
        and job.status == "downloaded"
        and job.destination
    }


StoreDep = Annotated[ObservatoryStore, Depends(get_observatory_store)]
DbDep = Annotated[Session, Depends(get_db)]


def get_observatory_scheduler(store: StoreDep) -> RetrainScheduler:
    """Return the RetrainScheduler bound to the active store and native download bridge."""
    global _DEFAULT_SCHEDULER
    if _DEFAULT_SCHEDULER is None or _DEFAULT_SCHEDULER._store is not store:
        _DEFAULT_SCHEDULER = RetrainScheduler(
            store=store,
            download_dispatcher=_native_schedule_dispatcher,
            cube_path=resolve_observatory_cube_path(),
            feed_resolver=_resolve_feeds,
        )
    return _DEFAULT_SCHEDULER


SchedulerDep = Annotated[RetrainScheduler, Depends(get_observatory_scheduler)]


class SourceDownloadRequest(BaseModel):
    """Request payload to enqueue a native GeoHarvest download for an Observatory source."""

    model_config = ConfigDict(extra="forbid")

    date_start: str | None = None
    date_end: str | None = None
    dataset_version: str | None = None
    aoi_id: str | None = None
    aoi: dict[str, Any] | None = None
    bbox: list[float] | None = None
    destination_dir: str | None = None


class BatchDownloadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_ids: list[str] = Field(min_length=1)
    date_start: date
    date_end: date
    aoi_id: str | None = None


class BatchDownloadResult(BaseModel):
    queued: list[DownloadVersionSummary] = Field(default_factory=list)
    errors: dict[str, str] = Field(default_factory=dict)


def download_kind(source: DataSourceConfig) -> Literal["csv", "earth_engine", "file"] | None:
    if source.extra_params.get("monthly_feed"):
        return "csv"
    if source.provider == "google_earth_engine":
        return "earth_engine"
    url = source.extra_params.get("download_url")
    if isinstance(url, str) and url.strip():
        return "file"
    return None


class SourceListing(DataSourceCoverageStatus):
    download_kind: Literal["csv", "earth_engine", "file"] | None


class SelectAOIRequest(BaseModel):
    """Request payload to switch the active Area of Interest in the AI Observatory."""

    model_config = ConfigDict(extra="forbid")

    aoi_id: str = Field(min_length=1)


class RetrainTriggerRequest(BaseModel):
    """Request payload to manually trigger a retraining run or evaluate due schedules."""

    model_config = ConfigDict(extra="forbid")

    schedule_id: str | None = None
    run_due_only: bool = False
    demo: bool = False
    targets: list[Literal["snow_cover_anomaly", "lst_anomaly"]] | None = Field(
        default=None, min_length=1
    )
    leads: list[Annotated[int, Field(ge=1)]] | None = Field(default=None, min_length=1)
    data_cutoff_date: date | None = None
    sync_sources: bool | None = None
    auto_promote: bool | None = None
    max_rmse_regression_pct: float | None = Field(default=None, ge=0.0, le=50.0)


class VerifyAccuracyRequest(BaseModel):
    """Optional override payload when verifying pending predictions against a Zarr v3 cube."""

    model_config = ConfigDict(extra="forbid")

    cube_path: str | None = None


# ------------------------------------------------------------------
# Area of Interest (AOI) Selection & Upload
# ------------------------------------------------------------------


def _build_aoi_state(store: ObservatoryStore) -> ObservatoryAOIState:
    available = list_observatory_aois()
    by_id = {opt.aoi_id: opt for opt in available}
    active_id = store.get_active_aoi_id(DEFAULT_OBSERVATORY_AOI_ID)
    if active_id not in by_id:
        active_id = DEFAULT_OBSERVATORY_AOI_ID
        store.set_active_aoi_id(active_id)
    return ObservatoryAOIState(
        active_aoi_id=active_id,
        active_aoi=by_id[active_id],
        available_aois=available,
    )


@router.get("/aois", response_model=ObservatoryAOIState)
def get_observatory_aois(store: StoreDep) -> ObservatoryAOIState:
    """Return the active Observatory AOI and all selectable default/saved GeoHarvest AOIs."""
    return _build_aoi_state(store)


@router.get("/aoi/geojson")
def get_observatory_aoi_geojson(
    store: StoreDep,
    aoi_id: Annotated[str | None, Query()] = None,
) -> dict[str, Any]:
    """Return the normalized GeoJSON FeatureCollection for an Observatory AOI."""
    target_id = aoi_id or store.get_active_aoi_id(DEFAULT_OBSERVATORY_AOI_ID)
    try:
        option, geometry = load_observatory_aoi(target_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "aoi": option.model_dump(mode="json"),
        "geojson": {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "geometry": geometry,
                    "properties": {
                        "id": option.aoi_id,
                        "name": option.name,
                        "area_km2": option.area_km2,
                        "crs": option.crs,
                    },
                    "bbox": option.bbox,
                }
            ],
        },
    }


@router.put("/aoi", response_model=ObservatoryAOIState)
def select_observatory_aoi(
    payload: SelectAOIRequest,
    store: StoreDep,
) -> ObservatoryAOIState:
    """Select and persist the active Observatory AOI (default Ladakh or saved GeoHarvest AOI)."""
    try:
        load_observatory_aoi(payload.aoi_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    store.set_active_aoi_id(payload.aoi_id)
    return _build_aoi_state(store)


@router.post("/aoi/upload", response_model=ObservatoryAOIState, status_code=201)
async def upload_observatory_aoi(
    store: StoreDep,
    file: Annotated[UploadFile, File()],
    name: Annotated[str | None, Form()] = None,
) -> ObservatoryAOIState:
    """Upload a GeoJSON/KML/WKT/Shapefile AOI, save it in GeoHarvest AOIs, and set it active."""
    try:
        filename = (file.filename or "uploaded_aoi.geojson").strip()
        lower_name = filename.lower()
        if lower_name.endswith(".zip"):
            content = await file.read(MAX_BYTES + 1)
            if len(content) > MAX_BYTES:
                raise HTTPException(status_code=413, detail="Uploaded AOI archive exceeds 32 MB.")
            geometry = await run_in_threadpool(read_shapefile, {filename: content}, True, False)
            analysis = AOIEngine.validate_and_analyze(geojson_data=geometry)
        else:
            content = await file.read(MAX_BYTES + 1)
            if len(content) > MAX_BYTES:
                raise HTTPException(status_code=413, detail="Uploaded AOI file exceeds 32 MB.")
            text_content = content.decode("utf-8", errors="ignore").strip()
            if (
                lower_name.endswith(".kml")
                or text_content.startswith("<?xml")
                or "<kml" in text_content[:300].lower()
            ):
                geojson_data: dict[str, Any] = _parse_kml_to_geojson(text_content)
            elif lower_name.endswith(".wkt"):
                import shapely.geometry
                import shapely.wkt

                geom = shapely.wkt.loads(text_content)
                geojson_data = dict(shapely.geometry.mapping(geom))
            else:
                geojson_data = json.loads(text_content)
            analysis = AOIEngine.validate_and_analyze(geojson_data=geojson_data)

        if not analysis.get("valid"):
            raise HTTPException(status_code=400, detail=analysis.get("error") or "Invalid AOI")

        aoi_id = f"aoi_{uuid.uuid4().hex[:8]}"
        created_at = datetime.datetime.now(datetime.UTC).isoformat()
        area_km2 = float(analysis.get("area_km2") or 0.0)
        stem = Path(filename).stem or aoi_id
        display_name = (name or "").strip() or stem
        normalized_geom = analysis["normalized_geometry"]
        feature_collection = {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "geometry": normalized_geom,
                    "properties": {
                        "name": display_name,
                        "id": aoi_id,
                        "area_km2": area_km2,
                        "crs": "EPSG:4326",
                        "created_at": created_at,
                    },
                    "bbox": analysis.get("bbox"),
                }
            ],
        }
        settings.aois_dir.mkdir(parents=True, exist_ok=True)
        out_path = settings.aois_dir / f"{aoi_id}.geojson"
        out_path.write_text(json.dumps(feature_collection, indent=2), encoding="utf-8")

        store.set_active_aoi_id(aoi_id)
        return _build_aoi_state(store)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Failed to parse AOI file: {exc}") from exc


# ------------------------------------------------------------------
# Data Sources CRUD & Native Download Dispatch
# ------------------------------------------------------------------


@router.get("/sources", response_model=list[SourceListing])
def list_observatory_sources(
    store: StoreDep,
    db: DbDep,
    include_disabled: Annotated[bool, Query()] = True,
    cube_path: Annotated[str | None, Query()] = None,
) -> list[SourceListing]:
    """Return all Observatory data sources merged with Zarr v3 coverage and native downloads."""
    resolved_cube = Path(cube_path) if cube_path else resolve_observatory_cube_path()
    downloads = observatory_bridge.list_observatory_download_versions(db)
    sources = store.list_sources_with_coverage(
        cube_path=resolved_cube,
        downloads=downloads,
        include_disabled=include_disabled,
    )
    return [SourceListing(**s.model_dump(), download_kind=download_kind(s)) for s in sources]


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
    try:
        resolved_aoi_id, resolved_aoi_name, resolved_aoi, resolved_bbox = resolve_effective_aoi(
            store.get_active_aoi_id(DEFAULT_OBSERVATORY_AOI_ID),
            requested_aoi_id=req.aoi_id,
            explicit_aoi=req.aoi,
            explicit_bbox=req.bbox,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return observatory_bridge.dispatch_source_download(
        source,
        db,
        date_start=req.date_start,
        date_end=req.date_end,
        dataset_version=req.dataset_version,
        aoi=resolved_aoi,
        bbox=resolved_bbox,
        aoi_id=resolved_aoi_id,
        aoi_name=resolved_aoi_name,
        destination_dir=req.destination_dir,
        auto_execute=True,
    )


@router.post("/downloads", response_model=BatchDownloadResult)
async def download_selected_sources(
    payload: BatchDownloadRequest, store: StoreDep, db: DbDep
) -> BatchDownloadResult:
    """Use one inclusive date range and one area for all selected native jobs."""
    if payload.date_start > payload.date_end or payload.date_end == date.max:
        raise HTTPException(422, "Choose a valid date range with From on or before To.")
    try:
        area_id, name, geometry, bbox = resolve_effective_aoi(
            store.get_active_aoi_id(DEFAULT_OBSERVATORY_AOI_ID),
            requested_aoi_id=payload.aoi_id,
        )
    except KeyError as exc:
        raise HTTPException(404, "Download area no longer exists.") from exc

    result = BatchDownloadResult()
    for source_id in dict.fromkeys(payload.source_ids):
        try:
            source = store.get_source(source_id)
        except KeyError:
            result.errors[source_id] = "Source no longer exists."
            continue
        if source.archived or not source.enabled:
            result.errors[source_id] = "Source is disabled or archived."
            continue
        if not download_kind(source):
            result.errors[source_id] = "Connect a download URL or monthly CSV first."
            continue
        start, end = payload.date_start, payload.date_end
        if source.temporal_cadence.lower() != "static":
            start = max(start, source.archive_start_date)
            end = min(end, source.archive_end_date or end)
            if start > end:
                result.errors[source_id] = "No archive coverage in this date range."
                continue
        try:
            job = observatory_bridge.dispatch_source_download(
                source,
                db,
                date_start=start.isoformat(),
                date_end=end.isoformat(),
                aoi_id=area_id,
                aoi_name=name,
                aoi=geometry,
                bbox=bbox,
                auto_execute=True,
            )
            result.queued.append(job)
        except Exception:
            db.rollback()
            logging.getLogger(__name__).exception("Cannot queue source %s", source_id)
            result.errors[source_id] = (
                "Could not queue this source. Check Downloads before retrying."
            )
    return result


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


def _demo_cube() -> Path:
    return settings.base_dir / "artifacts" / "phase04_audit" / "ladakh_phase04_audit.zarr"


@router.get("/retrain/inputs")
def retrain_inputs() -> dict[str, bool]:
    cube = resolve_observatory_cube_path()
    return {"configured": bool(cube and cube.is_dir()), "demo": _demo_cube().is_dir()}


@router.post("/retrain/trigger", response_model=list[RetrainRunRecord])
def trigger_retrain(
    store: StoreDep,
    scheduler: SchedulerDep,
    payload: RetrainTriggerRequest | None = None,
) -> list[RetrainRunRecord]:
    """Trigger a manual retraining run or execute all currently due schedules."""
    req = payload or RetrainTriggerRequest()
    try:
        if req.demo:
            if req.schedule_id or req.run_due_only or req.sync_sources:
                raise ValueError("Demo is manual only and cannot sync sources")
            scheduler = RetrainScheduler(store, cube_path=_demo_cube())
        if req.run_due_only:
            return scheduler.run_due_schedules()
        run = scheduler.trigger_run(
            schedule_id=req.schedule_id,
            trigger="manual",
            data_cutoff_date=req.data_cutoff_date,
            sync_sources=req.sync_sources,
            targets=req.targets,
            leads=req.leads,
            auto_promote=False if req.demo else req.auto_promote,
            max_rmse_regression_pct=req.max_rmse_regression_pct,
        )
        return [run]
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/retrain/runs/{run_id}/model")
def get_retrain_model(run_id: str, store: StoreDep) -> dict[str, Any]:
    """Return the actual fitted E06 coefficients and validation details."""
    try:
        return store.run_model(run_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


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


@router.get("/neurons")
def neuron_activity(
    store: StoreDep,
    source: str = "latest",
    after: Annotated[int, Query(ge=0)] = 0,
    cursor_run: str = "",
) -> dict[str, Any]:
    """Tail committed events. A new latest run always starts with a fresh cursor."""
    from geoharvest_ai.ops.telemetry import lab_events, ledger_events, read_trace

    runs = store.list_retrain_runs(limit=100)
    choices = [dict(id=r.run_id, status=r.status, started=r.started_at) for r in runs]
    selected = (runs[0].run_id if runs else "lab") if source == "latest" else source
    reset = selected != cursor_run
    if selected == "lab":
        events = lab_events(settings.base_dir / "artifacts")
        reset = True
    elif selected in ("phase04", "phase05"):
        events = read_trace(settings.base_dir / "artifacts" / f"{selected}_audit")
        reset = True
    elif selected == "ledger":
        events = ledger_events(store.list_predictions(verification_status="verified"))
        reset = True
    else:
        if not any(r.run_id == selected for r in runs):
            raise HTTPException(status_code=404, detail="Run unavailable. Select a recent run.")
        events = store.algorithm_events(selected, 0 if reset else after)
    return dict(selected=selected, runs=choices, reset=reset, events=events)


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


# ------------------------------------------------------------------
# Physical & Field Observations (Phase 2.7)
# ------------------------------------------------------------------

_MAX_FIELD_UPLOAD_BYTES = 16 * 1024 * 1024  # 16 MB safety cap for CSV/TXT uploads


class FieldPurposeUpdateRequest(BaseModel):
    """Payload to mutate a field dataset's anti-leakage purpose with audit logging."""

    model_config = ConfigDict(extra="forbid")

    purpose: DatasetPurpose
    reason: str = ""
    force_unlock: bool = False


class FieldPurposeUpdateResponse(BaseModel):
    """Response pairing the updated field dataset with its immutable audit record."""

    model_config = ConfigDict(extra="forbid")

    dataset: FieldDatasetRecord
    audit: FieldPurposeAuditRecord


def _parse_bool_flag(raw: Any, default: bool = False) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    text = str(raw).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off", ""):
        return False
    raise HTTPException(status_code=422, detail=f"Invalid boolean flag value: {raw!r}")


def _parse_json_str_map(raw: Any, field_name: str) -> dict[str, str]:
    if raw is None or raw == "":
        return {}
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items()}
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise HTTPException(
                status_code=422, detail=f"{field_name} must be valid JSON object: {exc}"
            ) from exc
        if not isinstance(parsed, dict):
            raise HTTPException(status_code=422, detail=f"{field_name} must be a JSON object.")
        return {str(k): str(v) for k, v in parsed.items()}
    raise HTTPException(status_code=422, detail=f"{field_name} must be a mapping.")


async def _extract_field_payload(request: Request) -> dict[str, Any]:
    """Read either JSON body or multipart/form-data (CSV/TXT upload or text) cleanly."""
    content_type = (request.headers.get("content-type") or "").lower()
    if "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        form = await request.form()
        data: dict[str, Any] = {}
        uploaded_name = ""
        text_content: str | None = None

        file_item = form.get("file")
        if hasattr(file_item, "read"):
            raw_bytes = await file_item.read(_MAX_FIELD_UPLOAD_BYTES + 1)  # type: ignore[union-attr]
            if len(raw_bytes) > _MAX_FIELD_UPLOAD_BYTES:
                raise HTTPException(
                    status_code=413, detail="Uploaded field observation file exceeds 16 MB."
                )
            text_content = raw_bytes.decode("utf-8-sig", errors="replace")
            uploaded_name = str(getattr(file_item, "filename", "") or "").lower()

        if text_content is None:
            raw_content = form.get("content")
            if isinstance(raw_content, str):
                text_content = raw_content

        if not text_content or not text_content.strip():
            raise HTTPException(
                status_code=422,
                detail="Provide either a non-empty CSV/TXT file or pasted observation text.",
            )

        input_fmt = str(form.get("input_format") or "auto").strip() or "auto"
        if input_fmt == "auto" and uploaded_name:
            if uploaded_name.endswith(".csv"):
                input_fmt = "csv"
            elif uploaded_name.endswith((".txt", ".tsv")):
                input_fmt = "txt"

        inst_raw = form.get("instrument_type")
        inst_str = str(inst_raw).strip() if inst_raw is not None and str(inst_raw).strip() else None

        data["content"] = text_content
        data["input_format"] = input_fmt
        if inst_str:
            data["instrument_type"] = inst_str
        data["default_timezone"] = (
            str(form.get("default_timezone") or "Asia/Kolkata").strip() or "Asia/Kolkata"
        )
        data["timezone_confirmed"] = _parse_bool_flag(form.get("timezone_confirmed"), False)
        if form.get("default_station_id"):
            data["default_station_id"] = str(form.get("default_station_id")).strip()
        if form.get("subregion_hint"):
            data["subregion_hint"] = str(form.get("subregion_hint")).strip()
        data["column_overrides"] = _parse_json_str_map(
            form.get("column_overrides"), "column_overrides"
        )
        data["unit_overrides"] = _parse_json_str_map(form.get("unit_overrides"), "unit_overrides")

        # Ingest-specific fields
        if form.get("name") is not None:
            data["name"] = str(form.get("name")).strip()
        if form.get("purpose") is not None:
            data["purpose"] = str(form.get("purpose")).strip()
        if form.get("support_type") is not None:
            data["support_type"] = str(form.get("support_type")).strip()
        if form.get("quarantine_invalid") is not None:
            data["quarantine_invalid"] = _parse_bool_flag(form.get("quarantine_invalid"), False)
        if form.get("skip_duplicates") is not None:
            data["skip_duplicates"] = _parse_bool_flag(form.get("skip_duplicates"), True)
        return data

    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid request payload: {exc}") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="Expected JSON object payload.")
    return body


@router.post("/field-data/parse", response_model=FieldParseReport)
async def parse_observatory_field_data(
    request: Request,
    store: StoreDep,
) -> FieldParseReport:
    """Stateless dry-run parser for CSV, TXT, or labelled physical observation text."""
    raw = await _extract_field_payload(request)
    parse_fields = {
        k: raw[k]
        for k in (
            "content",
            "input_format",
            "instrument_type",
            "default_timezone",
            "timezone_confirmed",
            "default_station_id",
            "subregion_hint",
            "column_overrides",
            "unit_overrides",
        )
        if k in raw and raw[k] is not None
    }
    try:
        parse_req = FieldParseRequest.model_validate(parse_fields)
        existing_keys = store.get_existing_field_observation_keys()
        return parse_field_data(parse_req, existing_keys=existing_keys)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/field-data/ingest", response_model=FieldDatasetRecord, status_code=201)
async def ingest_observatory_field_data(
    request: Request,
    store: StoreDep,
) -> FieldDatasetRecord:
    """Persist reviewed field observations with mandatory purpose lock and timezone check."""
    raw = await _extract_field_payload(request)
    name = str(raw.get("name") or "").strip()
    purpose = raw.get("purpose")
    if not name:
        raise HTTPException(status_code=422, detail="Dataset 'name' is required.")
    if purpose not in ("training", "calibration", "validation", "analysis_only"):
        raise HTTPException(
            status_code=422,
            detail=(
                "Dataset 'purpose' must be one of "
                "'training', 'calibration', 'validation', or 'analysis_only'."
            ),
        )

    support_raw = str(raw.get("support_type") or "point_aws").strip()
    if support_raw not in ("point_aws", "zonal_subbasin", "elevation_band", "gridded_raster"):
        raise HTTPException(status_code=422, detail=f"Invalid support_type: {support_raw!r}")
    support_type: SpatialSupportType = support_raw  # type: ignore[assignment]
    quarantine_invalid = _parse_bool_flag(raw.get("quarantine_invalid"), False)
    skip_duplicates = _parse_bool_flag(raw.get("skip_duplicates"), True)

    parse_fields = {
        k: raw[k]
        for k in (
            "content",
            "input_format",
            "instrument_type",
            "default_timezone",
            "timezone_confirmed",
            "default_station_id",
            "subregion_hint",
            "column_overrides",
            "unit_overrides",
        )
        if k in raw and raw[k] is not None
    }
    try:
        parse_req = FieldParseRequest.model_validate(parse_fields)
        existing_keys = store.get_existing_field_observation_keys()
        report = parse_field_data(parse_req, existing_keys=existing_keys)
        return store.ingest_field_dataset(
            name=name,
            purpose=purpose,
            report=report,
            support_type=support_type,
            subregion_hint=parse_req.subregion_hint,
            quarantine_invalid=quarantine_invalid,
            skip_duplicates=skip_duplicates,
        )
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/field-data/datasets", response_model=list[FieldDatasetRecord])
def list_observatory_field_datasets(
    store: StoreDep,
    purpose: Annotated[DatasetPurpose | None, Query()] = None,
    include_archived: Annotated[bool, Query()] = False,
) -> list[FieldDatasetRecord]:
    """List persisted physical/field observation datasets with purpose badges & QC counts."""
    return store.list_field_datasets(purpose=purpose, include_archived=include_archived)


@router.patch(
    "/field-data/datasets/{dataset_id}/purpose",
    response_model=FieldPurposeUpdateResponse,
)
def update_observatory_field_dataset_purpose(
    dataset_id: str,
    payload: FieldPurposeUpdateRequest,
    store: StoreDep,
) -> FieldPurposeUpdateResponse:
    """Update a field dataset's anti-leakage purpose with explicit audit logging."""
    try:
        dataset, audit = store.update_field_dataset_purpose(
            dataset_id,
            payload.purpose,
            reason=payload.reason,
            force_unlock=payload.force_unlock,
        )
        return FieldPurposeUpdateResponse(dataset=dataset, audit=audit)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.delete("/field-data/datasets/{dataset_id}")
def delete_observatory_field_dataset(
    dataset_id: str,
    store: StoreDep,
    archive_only: Annotated[bool, Query()] = False,
) -> dict[str, str]:
    """Remove or safely archive a persisted field observation dataset."""
    try:
        return store.delete_field_dataset(dataset_id, archive_only=archive_only)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get(
    "/field-data/datasets/{dataset_id}/compare",
    response_model=FieldCubeComparisonResult,
)
def compare_observatory_field_dataset(
    dataset_id: str,
    store: StoreDep,
    parameter: Annotated[str | None, Query()] = None,
    station_id: Annotated[str | None, Query()] = None,
    cube_path: Annotated[str | None, Query()] = None,
    subregion: Annotated[str | None, Query()] = None,
    elevation_m: Annotated[float | None, Query()] = None,
    cutoff_utc: Annotated[str | None, Query()] = None,
) -> FieldCubeComparisonResult:
    """Compare monthly aggregated station observations against the active Zarr v3 cube."""
    resolved_cube = Path(cube_path) if cube_path else resolve_observatory_cube_path()
    if resolved_cube is None or not resolved_cube.exists():
        raise HTTPException(
            status_code=404,
            detail=(
                "No local Zarr v3 cube found for comparison; "
                "pass cube_path or prepare data/cubes/ladakh.zarr."
            ),
        )
    try:
        return store.compare_field_against_cube(
            resolved_cube,
            dataset_id=dataset_id,
            station_id=station_id,
            parameter=parameter,
            subregion=subregion,
            elevation_m=elevation_m,
            cutoff_utc=cutoff_utc,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
