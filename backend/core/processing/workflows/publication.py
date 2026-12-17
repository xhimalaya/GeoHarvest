"""Record the completed numeric result selected by a chat publication."""
from backend.core.aoi.engine import AOIEngine
from backend.ai.models import ThematicPublication
from backend.core.processing.workflows.plan import identity


def bind_result(db, item, job_id, manifest):
    version_id = identity([item.id, job_id, item.revision])
    version = db.get(ThematicPublication, version_id)
    if version is None:
        version = ThematicPublication(id=version_id, map_id=item.id, job_id=job_id, revision=item.revision,
                                     layers=[o["id"] for o in manifest["outputs"]],
                                     selection={"geometry": item.geometry, "start_date": item.start_date,
                                                "end_date": item.end_date, "workflow": item.index_type})
        db.add(version)
    return version

def request_snapshot(item, revision, submitted=None):
    spatial = AOIEngine.validate_and_analyze(geojson_data=item.geometry) if item.geometry else {}
    return {"revision": revision, "request_id": item.id, "workspace": "workspace", "aoi": item.geometry,
            "digest": identity(item.geometry) if item.geometry else None,
            "bbox": spatial.get("bbox"), "area_km2": spatial.get("area_km2"),
            "source_crs": AOIEngine._extract_geojson_crs(submitted or {}) or "EPSG:4326",
            "submitted_geometry": submitted, "start_date": item.start_date, "end_date": item.end_date,
            "workflow": item.index_type, "composite_mode": item.composite_mode or "daily",
            "max_cloud_cover": item.max_cloud_cover}
