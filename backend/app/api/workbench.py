"""Revision-aware workspace requests and share-scoped result resources."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.app.api import thematic_maps as maps
from backend.app.dependencies.database import get_db
from backend.app.models.models import Job, JobStatus, ProcessingTask
from backend.core.processing.workflows.jobs import WORKFLOW_JOB
from backend.core.processing.workflows.registry import RECIPES

router = APIRouter(prefix="/api/workbench", tags=["workbench"])


@router.get("/recipes")
def recipes():
    return list(RECIPES.values())


class Revision(BaseModel):
    expected_revision: int = Field(ge=1)


class RequestPatch(maps.Selection):
    expected_revision: int = Field(ge=1)


class Submission(Revision):
    assessment_id: str | None = None


class RunAction(BaseModel):
    request_id: str
    expected_attempt: int = Field(ge=0)
    action: Literal["retry", "cancel"]


def current_request(db, key, revision):
    item = maps.lookup(db, key, lock=True)
    if item.revision != revision:
        raise HTTPException(409, "The request changed. Reload the selection.")
    return item


@router.patch("/requests/{key}")
def edit_request(key: str, patch: RequestPatch, db: Session = Depends(get_db)):
    return maps.set_selection(key, patch, db)


@router.post("/requests/{key}/coverage")
async def coverage(key: str, request: Revision, db: Session = Depends(get_db)):
    item = current_request(db, key, request.expected_revision)
    await maps.assess(item, db)
    return maps.map_state(db, item)


@router.post("/requests/{key}/runs", status_code=202)
async def submit(key: str, request: Submission, db: Session = Depends(get_db)):
    item = current_request(db, key, request.expected_revision)
    if request.assessment_id and (item.assessment or {}).get("id") != request.assessment_id:
        raise HTTPException(409, "Coverage changed. Check coverage again.")
    state = await maps.run(key, db)
    return {**state, "status_url": f"/api/workbench/runs/{state['job_id']}"}


@router.get("/runs/{key}")
def run_status(key: str, db: Session = Depends(get_db)):
    job = db.get(Job, key)
    if not job or job.type != WORKFLOW_JOB:
        raise HTTPException(404, "Unknown workbench run.")
    task = db.get(ProcessingTask, key)
    checkpoint = task.checkpoint or {}
    manifest = checkpoint.get("manifest", {})
    return {"job_id": key, "status": job.status.value, "attempt": task.attempt_count,
            "progress": job.progress, "error": job.error, "period": checkpoint.get("processing_date"),
            "completed_periods": [o["date"] for o in manifest.get("outputs", []) if o.get("date")],
            "total_periods": manifest.get("total_dates"), "recoverable": job.status in {JobStatus.FAILED, JobStatus.CANCELLED}}


@router.post("/runs/{key}/actions", status_code=202)
async def run_action(key: str, request: RunAction, db: Session = Depends(get_db)):
    item = maps.lookup(db, request.request_id, lock=True)
    if item.job_id != key:
        raise HTTPException(409, "This request has a different run.")
    task = db.query(ProcessingTask).filter_by(id=key).with_for_update().one()
    if task.attempt_count != request.expected_attempt:
        raise HTTPException(409, "A newer attempt exists.")
    if request.action == "cancel":
        return maps.cancel(item.id, db)
    if db.get(Job, key).status not in {JobStatus.FAILED, JobStatus.CANCELLED}:
        raise HTTPException(409, "Retry is available after failure or cancellation.")
    return await maps.run(item.id, db)


router.add_api_route("/shared/{key}", maps.shared_state)
router.add_api_route("/shared/{key}/layers/{day}/tiles/{z}/{x}/{y}.png", maps.map_tile)
router.add_api_route("/shared/{key}/layers/{day}/export.tif", maps.export_day_geotiff)


@router.get("/shared/{key}/layers/{day}/point")
def point(key: str, day: str, lon: float = Query(ge=-180, le=180), lat: float = Query(ge=-90, le=90),
          db: Session = Depends(get_db)):
    return maps.inspect_point_value(key, day, lon, lat, db)


@router.get("/shared/{key}/tables/{table_id}")
def table(key: str, table_id: str, db: Session = Depends(get_db)):
    manifest = maps.result_manifest(db, maps.lookup(db, key, shared=True))
    for output in manifest.get("outputs", []):
        if output["kind"] == "statistics" and output["id"] == table_id:
            return {"id": table_id, "rows": output["statistics"]}
    raise HTTPException(404, "Table is unavailable in this publication.")


class Preview(BaseModel):
    request_id: str
    job_id: str


class Publish(Revision):
    preview_id: str


class Display(Revision):
    period: str | None = None
    legend: maps.Legend | None = None


def completed_preview(db, item, job_id):
    from backend.core.processing.workflows.plan import identity
    if not job_id or item.job_id != job_id:
        raise HTTPException(409, "Select the current request's run.")
    job = db.get(Job, job_id)
    if job.status != JobStatus.COMPLETED:
        raise HTTPException(409, "The run is still awaiting a completed numeric result.")
    manifest = maps.result_manifest(db, item)
    return {"preview_id": identity([item.id, job_id, item.revision]), "revision": item.revision,
            "outputs": [{"id": o["id"], "kind": o["kind"], "sha256": o.get("sha256")} for o in manifest["outputs"]]}


@router.post("/previews", status_code=201)
def preview(request: Preview, db: Session = Depends(get_db)):
    return completed_preview(db, maps.lookup(db, request.request_id), request.job_id)


@router.post("/publications/{key}/versions", status_code=201)
def publish(key: str, request: Publish, db: Session = Depends(get_db)):
    item = current_request(db, key, request.expected_revision)
    current = completed_preview(db, item, item.job_id)
    if current["preview_id"] != request.preview_id:
        raise HTTPException(409, "Preview changed. Reload this request's outputs.")
    version = maps.bind_result(db, item, item.job_id, maps.result_manifest(db, item))
    db.commit()
    return {"version": version.id, "revision": version.revision, "share_url": f"/maps/{item.share_id}"}


@router.patch("/publications/{key}/view")
def update_display(key: str, request: Display, db: Session = Depends(get_db)):
    item = current_request(db, key, request.expected_revision)
    if request.period and request.period not in maps.map_state(db, item)["dates"]:
        raise HTTPException(422, "Choose a published period.")
    if "period" in request.model_fields_set:
        item.display = {**(item.display or {}), "period": request.period}
    if request.legend:
        return maps.set_legend(key, request.legend, request.period, db)
    item.revision += 1
    db.commit()
    return maps.map_state(db, item)
