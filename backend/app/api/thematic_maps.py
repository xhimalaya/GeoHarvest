"""Editable multi-index Sentinel-2 thematic maps and stable, read-only live views."""
from datetime import date, datetime, timezone
import httpx
from rasterio.errors import RasterioError
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from shapely.geometry import mapping
from sqlalchemy.orm import Session

from backend.ai.models import ThematicMap
from backend.core.processing.workflows.publication import bind_result
from backend.app.dependencies.database import get_db
from backend.app.models.models import Job, JobStatus, ProcessingTask
from backend.core.jobs.engine import job_engine
from backend.core.processing.workflows import jobs, ndsi
from backend.core.processing.workflows.engine import tile, point_values
from backend.core.processing.workflows.registry import ELEVATION, descriptor, resolve
from backend.app.api.storage import get_allowed_roots
from backend.core.processing.workflows.ndsi import (
    get_index_spec,
    list_index_specs,
    normalize_composite_mode,
    normalize_index_type,
    sample_point,
)
from backend.core.processing.workflows.plan import _normalized_aoi
from backend.core.processing.workflows.publication import request_snapshot

router = APIRouter(prefix="/api/thematic-maps", tags=["thematic-maps"])
Color = Annotated[str, Field(pattern="^#[0-9a-fA-F]{6}$")]


class Legend(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    title: str = Field(default="Normalized difference snow index", min_length=1, max_length=80)
    low: float = Field(default=-1)
    high: float = Field(default=1)
    colors: list[Color] = Field(default_factory=lambda: ["#5e4632", "#359592", "#edfaff"], min_length=2, max_length=8)

    @model_validator(mode="after")
    def increasing(self):
        if self.low >= self.high:
            raise ValueError("The legend minimum must be below the maximum.")
        return self


class Selection(BaseModel):
    expected_revision: int | None = Field(None, ge=1)
    geometry: dict | None = None
    start_date: date | None = None
    end_date: date | None = None
    index_type: str | None = None
    max_cloud_cover: float | None = Field(default=None, ge=0, le=100)
    composite_mode: str | None = None


class CreateThematicMapRequest(BaseModel):
    index_type: str = "ndsi"
    geometry: dict | None = None
    start_date: date | None = None
    end_date: date | None = None
    max_cloud_cover: float = Field(default=80.0, ge=0, le=100)
    composite_mode: str = "daily"


def lookup(db, key, *, shared=False, lock=False):
    column = ThematicMap.share_id if shared else ThematicMap.id
    query = db.query(ThematicMap).filter(column == key)
    item = (query.with_for_update() if lock else query).first()
    if not item:
        raise HTTPException(404, "Map not found.")
    return item


def _default_legend_for(index_type: str | None) -> dict:
    return descriptor(index_type or "ndsi")["default_legend"]


def result_manifest(db, item):
    task = db.get(ProcessingTask, item.job_id) if item.job_id else None
    manifest = (task.checkpoint or {}).get("manifest", {}) if task else {}
    if item.previous_job_id and (not manifest.get("outputs") or (task and task.status != "completed")):
        previous = db.get(ProcessingTask, item.previous_job_id)
        if previous:
            return (previous.checkpoint or {}).get("manifest", {})
    return manifest


def layer_key(output):
    return output.get("date") or output["id"]


def map_state(db, item, *, shared=False):
    idx = item.index_type or "ndsi"
    spec = descriptor(idx)
    job = db.get(Job, item.job_id) if item.job_id else None
    task = db.get(ProcessingTask, item.job_id) if job else None
    checkpoint = (task.checkpoint or {}) if task else {}
    manifest = result_manifest(db, item)
    outputs = manifest.get("outputs", [])
    rasters = [o for o in outputs if o["kind"] == "raster"]
    meta = []
    for output in rasters:
        band = output["bands"][0]
        meta.append({"date": layer_key(output), "label": output.get("label") or output.get("date") or band["name"],
                     "unit": band["unit"], "min": band.get("min"), "max": band.get("max"), "mean": band.get("mean"),
                     "valid_cells": output.get("valid_cells"), "aoi_cells": output.get("aoi_cells"),
                     "scene_count": len(output.get("scenes") or []), "scenes": output.get("scenes", [])})
    coverage = (item.assessment or {}).get("coverage")
    state = {
        "share_id": item.share_id, "view": item.display or {}, "revision": item.revision, "index_type": idx, "index_spec": spec,
        "geometry": item.geometry, "start_date": item.start_date, "end_date": item.end_date,
        "max_cloud_cover": item.max_cloud_cover, "composite_mode": item.composite_mode or "daily",
        "legends": {"default": spec["default_legend"], **(item.legends or {})},
        "status": job.status.value if job else "DRAFT", "progress": job.progress if job else 0,
        "error": ("Calculation failed. Contact the workspace editor." if shared else job.error) if job and job.error else None,
        "dates": [layer_key(o) for o in rasters], "outputs_meta": meta,
        "tables": [o["statistics"] for o in outputs if o["kind"] == "statistics"],
        "coverage": coverage, "discovery_summary": (coverage or {}).get("summary") or manifest.get("discovery_summary"),
        "processing_date": checkpoint.get("processing_date"), "processed_dates": manifest.get("processed_dates", len(rasters)),
        "total_dates": manifest.get("total_dates", len(rasters)), "resolution_m": manifest.get("grid", {}).get("resolution_m"),
        "available_indices": [spec] if idx == ELEVATION else list_index_specs(),
    }
    if not shared:
        state.update(id=item.id, job_id=item.job_id, assessment_id=(item.assessment or {}).get("id"),
                     attempt=task.attempt_count if task else 0)
    return state


def workflow_type(key):
    return ELEVATION if key == ELEVATION else normalize_index_type(key)


@router.get("/indices")
def get_available_indices():
    return {"indices": list_index_specs()}


@router.post("/create")
def create_thematic_map(req: CreateThematicMapRequest | None = None, db: Session = Depends(get_db)):
    req = req or CreateThematicMapRequest()
    try:
        idx = workflow_type(req.index_type)
        mode = normalize_composite_mode(req.composite_mode)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if req.start_date and req.end_date and req.start_date > req.end_date:
        raise HTTPException(422, "The end date must be on or after the start date.")

    geom_dict = None
    if req.geometry is not None:
        try:
            polygon = _normalized_aoi(req.geometry)
            if polygon.area == 0:
                raise ValueError("Draw a polygon with a nonzero area.")
            geom_dict = mapping(polygon.normalize())
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from exc

    item = ThematicMap(
        id=uuid4().hex,
        share_id=uuid4().hex,
        index_type=idx,
        geometry=geom_dict,
        start_date=req.start_date.isoformat() if req.start_date else None,
        end_date=req.end_date.isoformat() if req.end_date else None,
        max_cloud_cover=float(req.max_cloud_cover),
        composite_mode=mode,
        legends={"default": _default_legend_for(idx)},
    )
    item.selection_history = [request_snapshot(item, 1, req.geometry)]
    db.add(item)
    db.commit()
    db.refresh(item)
    return map_state(db, item)


@router.get("/edit/{key}")
def edit_state(key: str, db: Session = Depends(get_db)):
    return map_state(db, lookup(db, key))


@router.get("/shared/{key}")
def shared_state(key: str, db: Session = Depends(get_db)):
    return map_state(db, lookup(db, key, shared=True), shared=True)


@router.put("/edit/{key}/selection")
def set_selection(key: str, selection: Selection, db: Session = Depends(get_db)):
    item = lookup(db, key, lock=True)
    if selection.expected_revision is not None and selection.expected_revision != item.revision:
        raise HTTPException(409, "The draft changed. Reload the selection.")
    job = db.get(Job, item.job_id) if item.job_id else None
    if job and job.status == JobStatus.COMPLETED and selection.expected_revision is not None:
        item.previous_job_id = item.job_id
    elif job and job.status not in {JobStatus.FAILED, JobStatus.CANCELLED}:
        raise HTTPException(409, "This calculation already has an AOI and date range.")
    if selection.start_date and selection.end_date and selection.start_date > selection.end_date:
        raise HTTPException(422, "The end date must be on or after the start date.")

    prev_idx = workflow_type(getattr(item, "index_type", None) or "ndsi")
    if selection.index_type is not None:
        try:
            next_idx = workflow_type(selection.index_type)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if next_idx != prev_idx:
            old_default = _default_legend_for(prev_idx)
            current_legends = dict(item.legends or {})
            current_default = current_legends.get("default")
            if not current_default or current_default == old_default:
                current_legends["default"] = _default_legend_for(next_idx)
                item.legends = current_legends
            item.index_type = next_idx

    if selection.composite_mode is not None:
        try:
            item.composite_mode = normalize_composite_mode(selection.composite_mode)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    if selection.max_cloud_cover is not None:
        item.max_cloud_cover = float(selection.max_cloud_cover)

    if selection.geometry is not None:
        try:
            polygon = _normalized_aoi(selection.geometry)
            if polygon.area == 0:
                raise ValueError("Draw a polygon with a nonzero area.")
            item.geometry = mapping(polygon.normalize())
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from exc
    elif "geometry" in selection.model_fields_set:
        item.geometry = None
    for field in ("start_date", "end_date"):
        if field in selection.model_fields_set:
            value = getattr(selection, field)
            setattr(item, field, value.isoformat() if value else None)
    if item.start_date and item.end_date and item.start_date > item.end_date:
        raise HTTPException(422, "The end date must be on or after the start date.")
    snapshot = request_snapshot(item, item.revision + 1, selection.geometry)
    item.selection_history = [*(item.selection_history or []), snapshot]
    item.revision += 1
    item.assessment = None
    item.job_id = None
    db.commit()
    return map_state(db, item)


async def assess(item, db):
    revision = item.revision
    try:
        plan, coverage = await resolve(item, db, get_allowed_roots())
    except (ValueError, RasterioError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(503, "Provider coverage is unknown. Retry discovery.") from exc
    assessment = {"id": plan["key"], "plan": plan, "coverage": coverage, "revision": revision,
                  "checked_at": datetime.now(timezone.utc).isoformat()}
    updated = db.query(ThematicMap).filter_by(id=item.id, revision=revision).update(
        {"assessment": assessment}, synchronize_session=False)
    if not updated:
        db.rollback()
        raise HTTPException(409, "The selection changed during discovery.")
    db.commit()
    db.refresh(item)
    return assessment


@router.post("/edit/{key}/coverage")
async def coverage(key: str, db: Session = Depends(get_db)):
    item = lookup(db, key)
    await assess(item, db)
    return map_state(db, item)


@router.post("/edit/{key}/run", status_code=202)
async def run(key: str, db: Session = Depends(get_db)):
    item = lookup(db, key)
    previous = item.job_id
    if previous:
        job = db.get(Job, previous)
        if job.status in {JobStatus.FAILED, JobStatus.CANCELLED}:
            job_engine.restart_job(previous, db)
        return map_state(db, item)
    assessment = item.assessment
    if not assessment or assessment["revision"] != item.revision:
        assessment = await assess(item, db)
    # Reserve this revision before inserting a job. The request binding and job
    # commit together even when another submit races on SQLite.
    claimed = db.query(ThematicMap).filter_by(id=key, revision=assessment["revision"], job_id=None).update(
        {"revision": assessment["revision"]}, synchronize_session=False)
    db.refresh(item)
    if not claimed:
        if item.revision == assessment["revision"] and item.job_id:
            return map_state(db, item)
        raise HTTPException(409, "The draft changed before submission.")
    job = jobs.submit(db, assessment["plan"], descriptor(item.index_type)["name"], commit=False)
    item.job_id = job.id
    if job.status == JobStatus.COMPLETED:
        bind_result(db, item, job.id, result_manifest(db, item))
    db.commit()
    if job.status == JobStatus.QUEUED:
        job_engine.enqueue_workflow(job.id)
    elif job.status in {JobStatus.FAILED, JobStatus.CANCELLED}:
        job_engine.restart_job(job.id, db)
    return map_state(db, item)


@router.post("/edit/{key}/cancel")
def cancel(key: str, db: Session = Depends(get_db)):
    item = lookup(db, key, lock=True)
    if item.job_id:
        others = db.query(ThematicMap).filter(ThematicMap.job_id == item.job_id, ThematicMap.id != item.id).count()
        if others:
            item.job_id = None
        else:
            job_engine.cancel_job(item.job_id, db)
        db.commit()
    return map_state(db, item)


@router.post("/edit/{key}/reset")
def reset_selection(key: str, db: Session = Depends(get_db)):
    item = lookup(db, key, lock=True)
    if item.job_id:
        job = db.get(Job, item.job_id)
        if job and job.status in {JobStatus.QUEUED, JobStatus.RUNNING}:
            raise HTTPException(409, "Wait for the active calculation to finish before changing the AOI or dates.")
    if item.job_id and job and job.status == JobStatus.COMPLETED:
        item.previous_job_id = item.job_id
    item.job_id = None
    item.revision += 1
    item.assessment = None
    db.commit()
    return map_state(db, item)


@router.put("/edit/{key}/legend")
def set_legend(key: str, legend: Legend, day: str | None = None, db: Session = Depends(get_db)):
    item = lookup(db, key, lock=True)
    if day and day not in map_state(db, item)["dates"]:
        raise HTTPException(422, "This date has no published layer.")
    if item.index_type != ELEVATION and not (-1 <= legend.low < legend.high <= 1):
        raise HTTPException(422, "Select a spectral legend range within −1 to 1.")
    item.legends = {**(item.legends or {}), day if day else "default": legend.model_dump(mode="json")}
    item.revision += 1
    db.commit()
    return map_state(db, item)


@router.delete("/edit/{key}/legend")
def reset_date_legend(key: str, day: str, db: Session = Depends(get_db)):
    item = lookup(db, key, lock=True)
    legends = dict(item.legends or {})
    legends.pop(day, None)
    item.legends = legends
    item.revision += 1
    db.commit()
    return map_state(db, item)


@router.get("/shared/{key}/point")
def inspect_point_value(
    key: str,
    day: str = Query(...),
    lon: float = Query(..., ge=-180.0, le=180.0),
    lat: float = Query(..., ge=-90.0, le=90.0),
    db: Session = Depends(get_db),
):
    item = lookup(db, key, shared=True)
    manifest = result_manifest(db, item)
    output = next((o for o in manifest.get("outputs", []) if o["kind"] == "raster" and layer_key(o) == day), None)
    if not output:
        raise HTTPException(404, "This date has no published layer.")
    path = jobs.workflow_root() / manifest["key"] / output["filename"]
    if not path.is_file():
        raise HTTPException(410, "The published raster is missing.")
    idx = output.get("index_type") or getattr(item, "index_type", None) or "ndsi"
    if idx == ELEVATION:
        value = point_values(path, lon, lat)[0]
        return {"valid": value is not None, "value": value, "index_type": idx, "code": "DSM",
                "unit": "m", "interpretation": "Surface height (EGM2008)" if value is not None else "Outside coverage or NoData",
                "lon": lon, "lat": lat, "label": "Surface height"}
    result = sample_point(path, lon, lat, idx)
    result["unit"] = "1"
    result["date"] = day
    result["label"] = output.get("label") or day
    return result


@router.get("/shared/{key}/export/{day}.tif")
def export_day_geotiff(key: str, day: str, db: Session = Depends(get_db)):
    item = lookup(db, key, shared=True)
    manifest = result_manifest(db, item)
    output = next((o for o in manifest.get("outputs", []) if o["kind"] == "raster" and layer_key(o) == day), None)
    if not output:
        raise HTTPException(404, "This date has no published layer.")
    path = jobs.workflow_root() / manifest["key"] / output["filename"]
    if not path.is_file():
        raise HTTPException(410, "The published raster is missing.")
    idx = workflow_type(output.get("index_type") or getattr(item, "index_type", None) or "ndsi")
    return FileResponse(path, media_type="image/tiff", filename=f"{idx}_{day}.tif")


@router.get("/shared/{key}/tiles/{day}/{z}/{x}/{y}.png")
def map_tile(key: str, day: str, z: int, x: int, y: int, db: Session = Depends(get_db)):
    if not (0 <= z <= 30 and 0 <= x < 2**z and 0 <= y < 2**z):
        raise HTTPException(404, "Invalid map tile.")
    item = lookup(db, key, shared=True)
    manifest = result_manifest(db, item)
    output = next((o for o in manifest.get("outputs", []) if o["kind"] == "raster" and layer_key(o) == day), None)
    if not output:
        raise HTTPException(404, "This date has no published layer.")
    idx = workflow_type(output.get("index_type") or getattr(item, "index_type", None) or "ndsi")
    legends = item.legends or {}
    style = Legend(**legends.get(day, legends.get("default", _default_legend_for(idx))))
    palette = tuple(tuple(bytes.fromhex(c[1:])) for c in style.colors)
    path = jobs.workflow_root() / manifest["key"] / output["filename"]
    if not path.is_file():
        raise HTTPException(410, "The published raster is missing.")
    pixels, _ = tile(path, manifest["key"], 1, z, x, y, palette, style.low, style.high)
    return Response(pixels, media_type="image/png", headers={"Cache-Control": "no-store"})
