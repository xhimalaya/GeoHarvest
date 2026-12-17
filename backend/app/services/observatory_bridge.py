"""Bridge linking AI Observatory syncs into GeoHarvest's native Job & Download store."""

from __future__ import annotations

import datetime
import json
import logging
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from backend.app.dependencies.config import settings
from backend.app.dependencies.database import SessionLocal
from backend.app.models.models import (
    Asset,
    Dataset,
    Download,
    DownloadStatus,
    Job,
    JobStatus,
)
from backend.core.earthengine.service import ee_service
from backend.core.jobs.engine import compute_job_progress_stats, job_engine
from backend.core.satellites.bands import sanitize_path_component
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from geoharvest_ai.ops.schemas import (
    DataSourceConfig,
    DownloadVersionState,
    DownloadVersionSummary,
)

logger = logging.getLogger("geoharvest.observatory.bridge")

OBSERVATORY_JOB_TYPE = "observatory_sync"
DEFAULT_LADAKH_BBOX = [75.5, 32.2, 79.9, 35.9]


def _normalize_native_status(
    job_status: JobStatus, downloads: list[Download]
) -> DownloadVersionState:
    """Translate GeoHarvest native JobStatus/DownloadStatus to Observatory version state."""
    if job_status == JobStatus.COMPLETED:
        return "downloaded"
    if job_status == JobStatus.FAILED:
        return "failed"
    if job_status == JobStatus.CANCELLED:
        return "cancelled"
    if job_status == JobStatus.PAUSED:
        return "paused"
    if job_status in (
        JobStatus.RUNNING,
        JobStatus.PROCESSING,
        JobStatus.VERIFYING,
        JobStatus.RETRYING,
    ) or any(d.status == DownloadStatus.DOWNLOADING for d in downloads):
        return "downloading"
    return "queued"


def _job_to_download_summary(job: Job, downloads: list[Download]) -> DownloadVersionSummary:
    """Project a native GeoHarvest Job + Download list into a ``DownloadVersionSummary``."""
    meta = job.job_metadata or {}
    obs = meta.get("observatory") or {}
    _, _, _, _, computed_pct = compute_job_progress_stats(downloads)
    progress = 100.0 if job.status == JobStatus.COMPLETED else (
        computed_pct if downloads else float(job.progress or 0.0)
    )
    first_dest = downloads[0].destination if downloads else meta.get("destination_dir")
    created_at = job.created_at or datetime.datetime.now(datetime.UTC).replace(tzinfo=None)
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=datetime.UTC)
    completed_at = job.completed_at
    if completed_at is not None and completed_at.tzinfo is None:
        completed_at = completed_at.replace(tzinfo=datetime.UTC)

    return DownloadVersionSummary(
        job_id=str(job.id),
        source_id=str(obs.get("source_id") or meta.get("task_name") or job.id),
        source_name=str(obs.get("source_name") or meta.get("name") or job.id),
        dataset_version=str(obs.get("dataset_version") or "v1"),
        provider=str(obs.get("provider") or "custom"),
        asset_id=str(obs.get("asset_id") or ""),
        date_start=obs.get("date_start"),
        date_end=obs.get("date_end"),
        status=_normalize_native_status(job.status, downloads),
        native_status=job.status.value if hasattr(job.status, "value") else str(job.status),
        progress=min(100.0, max(0.0, float(progress))),
        destination=str(first_dest) if first_dest else None,
        created_at=created_at,
        completed_at=completed_at,
        error=job.error,
    )


class GeoHarvestDownloadBridge:
    """Bridges AI Observatory source sync requests directly into GeoHarvest's native JobEngine."""

    def dispatch_source_download(
        self,
        source: DataSourceConfig,
        db: Session,
        *,
        date_start: str | None = None,
        date_end: str | None = None,
        dataset_version: str | None = None,
        aoi: dict[str, Any] | None = None,
        bbox: list[float] | None = None,
        destination_dir: str | None = None,
        auto_execute: bool = True,
    ) -> DownloadVersionSummary:
        """Create a real GeoHarvest Job + Download record and enqueue execution on JobEngine."""
        now_naive = datetime.datetime.now(datetime.UTC).replace(tzinfo=None, microsecond=0)
        eff_start = date_start or source.archive_start_date.isoformat()
        eff_end = (
            date_end
            or (
                source.archive_end_date.isoformat()
                if source.archive_end_date is not None
                else datetime.date.today().isoformat()
            )
        )
        version = (
            dataset_version.strip()
            if dataset_version and dataset_version.strip()
            else f"v{eff_end.replace('-', '')}_{uuid.uuid4().hex[:6]}"
        )

        safe_src = sanitize_path_component(source.source_id, default="source")
        safe_ver = sanitize_path_component(version, default="v1")
        if destination_dir and destination_dir.strip():
            dest_root = Path(destination_dir.strip()).expanduser().resolve()
        else:
            dest_root = (settings.downloads_dir / "ai_observatory" / safe_src / safe_ver).resolve()
        dest_root.mkdir(parents=True, exist_ok=True)

        ext = ".tif" if source.provider == "google_earth_engine" else ".json"
        dest_file = dest_root / f"{safe_src}_{safe_ver}{ext}"

        job_id = f"obs_{uuid.uuid4().hex[:10]}"
        dataset_db_id = f"obs_ds_{safe_src}_{safe_ver}_{uuid.uuid4().hex[:6]}"
        asset_db_id = f"{dataset_db_id}_primary"
        dl_id = f"dl_{uuid.uuid4().hex[:12]}"

        dataset = Dataset(
            id=dataset_db_id,
            provider_id=source.provider,
            collection=source.asset_id,
            dataset_id=f"{source.source_id}@{version}",
            title=f"{source.name} [{version}]",
            platform=source.provider,
            sensor=source.asset_id,
            bbox=bbox or DEFAULT_LADAKH_BBOX,
            geometry=aoi or {},
            dataset_metadata={
                "origin": "ai_observatory",
                "source_id": source.source_id,
                "dataset_version": version,
                "date_start": eff_start,
                "date_end": eff_end,
                "variables": list(source.variables),
            },
        )
        asset = Asset(
            id=asset_db_id,
            dataset_id=dataset_db_id,
            asset_name=f"{source.source_id} ({version})",
            url=f"{source.provider}://{source.asset_id}",
            local_path=None,
            asset_type="local_raw",
            size=0,
            mime_type="image/tiff" if ext == ".tif" else "application/json",
            band=",".join(source.variables),
            status="pending",
        )
        job = Job(
            id=job_id,
            type=OBSERVATORY_JOB_TYPE,
            status=JobStatus.QUEUED,
            progress=0.0,
            created_at=now_naive,
            job_metadata={
                "name": f"{source.name} [{version}]",
                "task_name": f"{source.source_id} ({version})",
                "origin": "ai_observatory",
                "destination_dir": str(dest_root),
                "observatory": {
                    "source_id": source.source_id,
                    "source_name": source.name,
                    "provider": source.provider,
                    "asset_id": source.asset_id,
                    "dataset_version": version,
                    "date_start": eff_start,
                    "date_end": eff_end,
                    "variables": list(source.variables),
                    "band_mapping": dict(source.band_mapping),
                    "spatial_resolution": source.spatial_resolution,
                    "temporal_cadence": source.temporal_cadence,
                    "requires_spatial_aggregation": source.requires_spatial_aggregation,
                    "aoi": aoi,
                    "bbox": bbox or DEFAULT_LADAKH_BBOX,
                    "extra_params": dict(source.extra_params),
                },
            },
        )
        download = Download(
            id=dl_id,
            job_id=job_id,
            asset_id=asset_db_id,
            destination=str(dest_file),
            total_bytes=0,
            downloaded_bytes=0,
            status=DownloadStatus.PENDING,
            attempt_count=0,
            range_supported=True,
            created_at=now_naive,
            updated_at=now_naive,
        )

        db.add_all([dataset, asset, job, download])
        flag_modified(job, "job_metadata")
        db.commit()
        db.refresh(job)
        db.refresh(download)

        job_engine._broadcast({"type": "job_created", "job_id": job_id, "status": "QUEUED"})
        if auto_execute:
            job_engine.enqueue_observatory_sync(job_id)

        return _job_to_download_summary(job, [download])

    async def execute_provider_download(
        self,
        obs_meta: dict[str, Any],
        destination: Path,
    ) -> dict[str, Any]:
        """Execute the external provider fetch for one Observatory sync job.

        Mockable boundary for offline tests. For ``google_earth_engine``, delegates directly
        to GeoHarvest's existing ``ee_service.export_dataset``.
        """
        provider = str(obs_meta.get("provider") or "custom")
        asset_id = str(obs_meta.get("asset_id") or "")
        date_start = obs_meta.get("date_start")
        date_end = obs_meta.get("date_end")
        extra = obs_meta.get("extra_params") or {}
        destination.parent.mkdir(parents=True, exist_ok=True)

        if provider == "google_earth_engine":
            scale_m = float(extra.get("scale_m") or 1000.0)
            result = await ee_service.export_dataset(
                dataset_id=asset_id,
                geometry=obs_meta.get("aoi"),
                bbox=obs_meta.get("bbox") or DEFAULT_LADAKH_BBOX,
                date_start=date_start,
                date_end=date_end,
                destination_dir=str(destination.parent),
                scale=scale_m,
                crs="EPSG:4326",
            )
            output_path = Path(
                result.get("local_filepath")
                or result.get("output_path")
                or result.get("file_path")
                or destination
            )
            file_bytes = output_path.stat().st_size if output_path.exists() else 0
            return {"output_path": str(output_path), "bytes_written": file_bytes}

        download_url = extra.get("download_url")
        if isinstance(download_url, str) and download_url.strip():
            await job_engine.download_engine.download_file(
                url=download_url.strip(),
                destination=destination,
            )
            file_bytes = destination.stat().st_size if destination.exists() else 0
            return {"output_path": str(destination), "bytes_written": file_bytes}

        # Non-HTTP / local / staged providers materialize a versioned provenance manifest
        manifest = {
            "origin": "ai_observatory",
            "source_id": obs_meta.get("source_id"),
            "provider": provider,
            "asset_id": asset_id,
            "dataset_version": obs_meta.get("dataset_version"),
            "date_start": date_start,
            "date_end": date_end,
            "variables": obs_meta.get("variables") or [],
            "synced_at_utc": datetime.datetime.now(datetime.UTC).isoformat(),
        }
        payload_bytes = (json.dumps(manifest, indent=2) + "\n").encode("utf-8")
        destination.write_bytes(payload_bytes)
        return {"output_path": str(destination), "bytes_written": len(payload_bytes)}

    async def run_download_job(
        self,
        job_id: str,
        broadcast: Callable[[dict[str, Any]], None],
    ) -> None:
        """Execute a queued ``observatory_sync`` job inside GeoHarvest's native JobEngine."""
        with SessionLocal() as db:
            job = db.query(Job).filter(Job.id == job_id).first()
            if not job or job.status in (JobStatus.PAUSED, JobStatus.CANCELLED):
                return
            downloads = db.query(Download).filter(Download.job_id == job_id).all()
            if not downloads:
                return
            dl = downloads[0]
            obs_meta = dict((job.job_metadata or {}).get("observatory") or {})
            destination = Path(dl.destination)
            dl_id = dl.id

            now_naive = datetime.datetime.now(datetime.UTC).replace(tzinfo=None, microsecond=0)
            job.status = JobStatus.RUNNING
            job.started_at = now_naive
            job.error = None
            job.progress = 15.0
            dl.status = DownloadStatus.DOWNLOADING
            dl.attempt_count = (dl.attempt_count or 0) + 1
            dl.last_error = None
            dl.updated_at = now_naive
            db.commit()

        broadcast(
            {
                "type": "job_status",
                "job_id": job_id,
                "status": "RUNNING",
                "progress": 15.0,
                "completed_downloads": 0,
                "total_downloads": 1,
            }
        )
        broadcast(
            {
                "type": "download_progress",
                "job_id": job_id,
                "download_id": dl_id,
                "status": "DOWNLOADING",
                "downloaded_bytes": 0,
                "total_bytes": 0,
            }
        )

        error_msg: str | None = None
        result: dict[str, Any] | None = None
        try:
            result = await self.execute_provider_download(obs_meta, destination)
        except Exception as exc:
            logger.warning("Observatory download job %s failed: %s", job_id, exc)
            error_msg = str(exc)[:1000]

        with SessionLocal() as db:
            job = db.query(Job).filter(Job.id == job_id).first()
            dl = db.query(Download).filter(Download.id == dl_id).first()
            if not job or not dl:
                return
            done_at = datetime.datetime.now(datetime.UTC).replace(tzinfo=None, microsecond=0)

            if error_msg is None and result is not None:
                bytes_written = max(1, int(result.get("bytes_written") or 0))
                final_path = str(result.get("output_path") or dl.destination)
                dl.destination = final_path
                dl.total_bytes = bytes_written
                dl.downloaded_bytes = bytes_written
                dl.status = DownloadStatus.COMPLETED
                dl.last_error = None
                dl.updated_at = done_at

                if dl.asset_id:
                    asset = db.query(Asset).filter(Asset.id == dl.asset_id).first()
                    if asset is not None:
                        asset.local_path = final_path
                        asset.size = bytes_written
                        asset.status = "downloaded"

                job.status = JobStatus.COMPLETED
                job.progress = 100.0
                job.completed_at = done_at
                job.error = None
                db.commit()

                broadcast(
                    {
                        "type": "download_progress",
                        "job_id": job_id,
                        "download_id": dl_id,
                        "status": "COMPLETED",
                        "downloaded_bytes": bytes_written,
                        "total_bytes": bytes_written,
                    }
                )
                broadcast(
                    {
                        "type": "job_status",
                        "job_id": job_id,
                        "status": "COMPLETED",
                        "progress": 100.0,
                        "completed_downloads": 1,
                        "total_downloads": 1,
                    }
                )
            else:
                dl.status = DownloadStatus.FAILED
                dl.last_error = error_msg
                dl.updated_at = done_at
                job.status = JobStatus.FAILED
                job.error = error_msg
                job.completed_at = done_at
                db.commit()

                broadcast(
                    {
                        "type": "download_progress",
                        "job_id": job_id,
                        "download_id": dl_id,
                        "status": "FAILED",
                        "downloaded_bytes": dl.downloaded_bytes or 0,
                        "total_bytes": dl.total_bytes or 0,
                        "error": error_msg,
                    }
                )
                broadcast(
                    {
                        "type": "job_status",
                        "job_id": job_id,
                        "status": "FAILED",
                        "progress": job.progress,
                        "completed_downloads": 0,
                        "total_downloads": 1,
                    }
                )

    def list_observatory_download_versions(
        self,
        db: Session,
        *,
        source_id: str | None = None,
    ) -> list[DownloadVersionSummary]:
        """Query GeoHarvest's native Job + Download tables for Observatory-linked versions."""
        jobs = (
            db.query(Job)
            .filter(Job.type == OBSERVATORY_JOB_TYPE)
            .order_by(Job.created_at.desc())
            .all()
        )
        summaries: list[DownloadVersionSummary] = []
        for job in jobs:
            obs = (job.job_metadata or {}).get("observatory") or {}
            if source_id and obs.get("source_id") != source_id:
                continue
            dls = db.query(Download).filter(Download.job_id == job.id).all()
            summaries.append(_job_to_download_summary(job, dls))
        return summaries


observatory_bridge = GeoHarvestDownloadBridge()

__all__ = [
    "DEFAULT_LADAKH_BBOX",
    "GeoHarvestDownloadBridge",
    "OBSERVATORY_JOB_TYPE",
    "observatory_bridge",
]
