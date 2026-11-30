"""Dynamic GeoServer & Multi-Source Harvesting REST Router (`/api/geoserver`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urlencode

import anyio
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.app.dependencies.config import settings
from backend.app.dependencies.database import SessionLocal, get_db
from backend.app.models.models import GeoServerPublishedLayer
from backend.core.discovery.manager import discovery_manager
from backend.core.geoserver import geoserver_manager
from backend.core.jobs.engine import job_engine
from backend.core.sources.gridded_climate import (
    extract_bbox_and_geometry,
    harvest_gridded_climate_to_cog,
)

router = APIRouter(prefix="/api/geoserver", tags=["geoserver"])


class PublishRasterRequest(BaseModel):
    raster_path: str
    workspace: Optional[str] = None
    store_name: Optional[str] = None
    layer_name: Optional[str] = None
    title: Optional[str] = None
    collection: Optional[str] = None
    source_provider: Optional[str] = None


class PublishPostgisTableRequest(BaseModel):
    table_name: str
    workspace: Optional[str] = None
    store_name: Optional[str] = None
    layer_name: Optional[str] = None
    title: Optional[str] = None
    srs: str = "EPSG:4326"


class GriddedClimateHarvestRequest(BaseModel):
    aoi: Optional[Dict[str, Any]] = None
    bbox: Optional[List[float]] = None
    start_date: str
    end_date: str
    hourly_variables: List[str] = Field(
        ...,
        min_length=1,
        description="Dynamic list of ERA5 / NWP hourly variables to harvest into a multi-band COG + GeoServer layer",
    )
    mode: str = "auto"
    temporal_reducer: str = "auto"
    grid_nx: int = 6
    grid_ny: int = 6
    output_width: int = 128
    output_height: int = 128
    collection_id: str = "era5-gridded-climate"
    workspace: Optional[str] = None
    publish_to_geoserver: bool = True


class DynamicSourceTarget(BaseModel):
    provider_id: str
    collection: str
    max_cloud_cover: Optional[float] = None
    limit: int = 5
    selected_bands: Optional[List[str]] = None


class DynamicMultiSourceHarvestRequest(BaseModel):
    aoi: Optional[Dict[str, Any]] = None
    bbox: Optional[List[float]] = None
    start_date: str
    end_date: str
    targets: Optional[List[DynamicSourceTarget]] = None
    climate_variables: Optional[List[str]] = None
    climate_temporal_reducer: str = "auto"
    workspace: Optional[str] = None
    sync_postgis_layers: bool = True


@router.get("/status")
async def get_geoserver_status(db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Check live GeoServer connectivity, version, workspaces, and tracked layer count."""
    try:
        base_status = await geoserver_manager.status()
    except Exception as exc:
        base_status = {
            "enabled": settings.geoserver_enabled,
            "available": False,
            "wms_url": geoserver_manager.wms_url,
            "version": "1.3.0",
            "error": str(exc),
        }
    sync_status = await anyio.to_thread.run_sync(geoserver_manager.check_status_sync)
    tracked_count = db.query(GeoServerPublishedLayer).count()
    return {
        **sync_status,
        **base_status,
        "online": bool(sync_status.get("online") or base_status.get("available")),
        "tracked_layers_in_db": tracked_count,
    }


@router.get("/layers")
async def list_published_layers(
    workspace: Optional[str] = Query(default=None),
    layer_type: Optional[str] = Query(default=None, description="raster or vector"),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """List dynamically published raster coverages and PostGIS vector layers in GeoServer."""
    q = db.query(GeoServerPublishedLayer)
    if workspace:
        q = q.filter(GeoServerPublishedLayer.workspace == workspace)
    if layer_type:
        q = q.filter(GeoServerPublishedLayer.layer_type == layer_type)
    rows = q.order_by(GeoServerPublishedLayer.published_at.desc()).all()
    merged_by_qname: Dict[str, Dict[str, Any]] = {}
    ordered_layers: List[Dict[str, Any]] = []
    for r in rows:
        item = {
            "id": r.id,
            "workspace": r.workspace,
            "store_name": r.store_name,
            "layer_name": r.layer_name,
            "name": r.layer_name,
            "qualified_name": r.qualified_name,
            "title": r.title,
            "layer_type": r.layer_type,
            "source_provider": r.source_provider,
            "collection": r.collection,
            "dataset_id": r.dataset_id,
            "asset_id": r.asset_id,
            "local_path": r.local_path,
            "postgis_table": r.postgis_table,
            "crs": r.crs,
            "bbox": r.bbox,
            "band_names": r.band_names,
            "wms_url": r.wms_url,
            "wfs_url": r.wfs_url,
            "wcs_url": r.wcs_url,
            "published_at": r.published_at.isoformat() if r.published_at else None,
            "metadata": r.layer_metadata,
        }
        merged_by_qname[r.qualified_name] = item
        ordered_layers.append(item)

    if settings.geoserver_enabled and (not layer_type or layer_type == "raster"):
        try:
            remote = await geoserver_manager.layers()
            for rl in remote.get("layers") or []:
                qname = rl.get("qualified_name") or f"{remote.get('workspace', settings.geoserver_workspace)}:{rl.get('name', '')}"
                if qname in merged_by_qname:
                    if not merged_by_qname[qname].get("bbox") and rl.get("bbox"):
                        merged_by_qname[qname]["bbox"] = rl["bbox"]
                else:
                    if workspace and remote.get("workspace") != workspace:
                        continue
                    merged_by_qname[qname] = rl
                    ordered_layers.append(rl)
            return {
                "enabled": True,
                "workspace": workspace or remote.get("workspace") or settings.geoserver_workspace,
                "wms_url": remote.get("wms_url") or geoserver_manager.wms_url,
                "count": len(ordered_layers),
                "layers": ordered_layers,
            }
        except Exception as exc:
            if ordered_layers:
                return {
                    "enabled": settings.geoserver_enabled,
                    "workspace": workspace or settings.geoserver_workspace,
                    "wms_url": geoserver_manager.wms_url,
                    "count": len(ordered_layers),
                    "layers": ordered_layers,
                }
            raise HTTPException(status_code=502, detail=f"GeoServer is unavailable: {exc}") from exc

    return {
        "enabled": settings.geoserver_enabled,
        "workspace": workspace or settings.geoserver_workspace,
        "wms_url": geoserver_manager.wms_url,
        "count": len(ordered_layers),
        "layers": ordered_layers,
    }


@router.get("/wms-url")
async def build_wms_url(
    layer: str = Query(..., min_length=1, description="Published layer name, for example geoharvest:gh_scene_abc12345"),
    bbox: str = Query(..., description="WMS 1.3.0 BBOX in the axis order for the selected CRS"),
    width: int = Query(256, ge=1, le=4096),
    height: int = Query(256, ge=1, le=4096),
    crs: str = Query("EPSG:4326"),
    format: str = Query("image/png"),
    transparent: bool = Query(True),
    styles: Optional[str] = Query(None, description="GeoServer style name or a [value:RGBA:...] color ramp"),
    name: Optional[str] = Query(None, description="Optional layer title metadata, retained in the URL"),
    args: Optional[str] = Query(None, description="Optional vendor metadata, retained in the URL"),
):
    bbox_values = bbox.split(",")
    if len(bbox_values) != 4:
        raise HTTPException(status_code=400, detail="BBOX must contain exactly four comma-separated numbers")
    try:
        [float(value) for value in bbox_values]
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="BBOX values must be numeric") from exc

    style_name = styles or ""
    if styles and styles.strip().startswith("["):
        if not settings.geoserver_enabled:
            raise HTTPException(status_code=503, detail="GeoServer is disabled")
        try:
            style_name = await geoserver_manager.ensure_color_ramp(styles)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"GeoServer could not create the requested style: {exc}") from exc

    params = [
        ("SERVICE", "WMS"),
        ("VERSION", "1.3.0"),
        ("REQUEST", "GetMap"),
        ("FORMAT", format),
        ("TRANSPARENT", str(transparent).lower()),
    ]
    if name:
        params.append(("name", name))
    params.append(("layers", layer))
    if args:
        params.append(("ARGS", args))
    params.extend([
        ("STYLES", style_name),
        ("PROJECTION", crs),
        ("WIDTH", str(width)),
        ("HEIGHT", str(height)),
        ("CRS", crs),
        ("BBOX", bbox),
    ])
    url = f"{geoserver_manager.wms_url}?{urlencode(params, quote_via=quote)}"
    return {
        "version": "1.3.0",
        "layer": layer,
        "wms_url": geoserver_manager.wms_url,
        "get_map_url": url,
    }


@router.post("/publish/raster")
async def publish_raster_to_geoserver(req: PublishRasterRequest) -> Dict[str, Any]:
    """Dynamically publish any GeoTIFF/COG on disk into GeoServer."""
    r_path = Path(req.raster_path)
    if not r_path.exists():
        raise HTTPException(status_code=404, detail=f"Raster file not found: {req.raster_path}")

    def _run() -> Dict[str, Any]:
        session = SessionLocal()
        try:
            return geoserver_manager.publish_raster_sync(
                raster_path=r_path,
                db=session,
                workspace=req.workspace,
                store_name=req.store_name,
                layer_name=req.layer_name,
                title=req.title,
                collection=req.collection,
                source_provider=req.source_provider,
            )
        finally:
            session.close()

    try:
        return await anyio.to_thread.run_sync(_run)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/publish/postgis-table")
async def publish_postgis_table_to_geoserver(req: PublishPostgisTableRequest) -> Dict[str, Any]:
    """Dynamically publish any PostGIS spatial table or view as a GeoServer WFS/WMS layer."""
    def _run() -> Dict[str, Any]:
        session = SessionLocal()
        try:
            return geoserver_manager.publish_postgis_table_sync(
                table_name=req.table_name,
                db=session,
                workspace=req.workspace,
                store_name=req.store_name,
                layer_name=req.layer_name,
                title=req.title,
                srs=req.srs,
            )
        finally:
            session.close()

    try:
        return await anyio.to_thread.run_sync(_run)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/sync")
async def sync_all_data_to_geoserver(
    workspace: Optional[str] = Query(default=None),
) -> Dict[str, Any]:
    """Scan and publish ALL harvested/processed rasters and ALL PostGIS spatial tables into GeoServer."""
    def _run() -> Dict[str, Any]:
        session = SessionLocal()
        try:
            return geoserver_manager.sync_all_to_geoserver_sync(db=session, workspace=workspace)
        finally:
            session.close()

    try:
        return await anyio.to_thread.run_sync(_run)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/harvest/climate")
async def harvest_climate_to_geoserver(
    req: GriddedClimateHarvestRequest,
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Dynamically harvest multi-variable ERA5 / NWP gridded climate rasters for any AOI & store in GeoServer."""
    try:
        return await harvest_gridded_climate_to_cog(
            aoi=req.aoi,
            bbox=req.bbox,
            start_date=req.start_date,
            end_date=req.end_date,
            hourly_variables=req.hourly_variables,
            db=db,
            mode=req.mode,
            temporal_reducer=req.temporal_reducer,
            grid_nx=req.grid_nx,
            grid_ny=req.grid_ny,
            output_width=req.output_width,
            output_height=req.output_height,
            collection_id=req.collection_id,
            workspace=req.workspace,
            publish_to_geoserver=req.publish_to_geoserver,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/harvest/multi-source")
async def harvest_multi_source_and_store_in_geoserver(
    req: DynamicMultiSourceHarvestRequest,
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Dynamically discover, harvest, and publish datasets from multiple providers into PostGIS + GeoServer."""
    try:
        bounds, aoi_geom = extract_bbox_and_geometry(aoi=req.aoi, bbox=req.bbox)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    enqueued_jobs: List[Dict[str, Any]] = []
    climate_result: Optional[Dict[str, Any]] = None
    discovery_summary: List[Dict[str, Any]] = []

    targets = req.targets or []
    for target in targets:
        scenes = await discovery_manager.search(
            provider_id=target.provider_id,
            collection=target.collection,
            start_date=req.start_date,
            end_date=req.end_date,
            aoi=aoi_geom,
            bbox=bounds,
            max_cloud_cover=target.max_cloud_cover,
            limit=target.limit,
        )
        discovery_summary.append(
            {
                "provider_id": target.provider_id,
                "collection": target.collection,
                "discovered_scenes": len(scenes),
            }
        )
        if scenes:
            job = job_engine.create_harvest_job(
                name=f"Dynamic_{target.provider_id}_{target.collection}",
                scenes=scenes,
                selected_bands=target.selected_bands or [],
                db=db,
                aoi=aoi_geom,
                allow_reproject=True,
            )
            enqueued_jobs.append(
                {
                    "job_id": job.id,
                    "provider_id": target.provider_id,
                    "collection": target.collection,
                    "scene_count": len(scenes),
                }
            )

    if req.climate_variables:
        climate_result = await harvest_gridded_climate_to_cog(
            aoi=aoi_geom,
            bbox=bounds,
            start_date=req.start_date,
            end_date=req.end_date,
            hourly_variables=req.climate_variables,
            db=db,
            temporal_reducer=req.climate_temporal_reducer,
            workspace=req.workspace,
            publish_to_geoserver=True,
        )

    postgis_layers: List[Dict[str, Any]] = []
    if req.sync_postgis_layers and db.get_bind().dialect.name == "postgresql":
        def _sync_pg() -> List[Dict[str, Any]]:
            s2 = SessionLocal()
            try:
                st = geoserver_manager.check_status_sync(timeout=3.0)
                if not st.get("online"):
                    return []
                views = geoserver_manager.ensure_postgis_spatial_views(s2)
                out = []
                for vname in views:
                    out.append(
                        geoserver_manager.publish_postgis_table_sync(
                            table_name=vname,
                            db=s2,
                            workspace=req.workspace,
                        )
                    )
                return out
            finally:
                s2.close()

        postgis_layers = await anyio.to_thread.run_sync(_sync_pg)

    return {
        "bbox": bounds,
        "start_date": req.start_date,
        "end_date": req.end_date,
        "discovery_summary": discovery_summary,
        "enqueued_satellite_jobs": enqueued_jobs,
        "climate_raster_harvest": climate_result,
        "published_postgis_layers": postgis_layers,
        "note": "All completed satellite harvest jobs automatically register in STAC, PostGIS, and GeoServer.",
    }


@router.delete("/layers/{workspace}/{layer_name}")
async def delete_geoserver_layer(
    workspace: str,
    layer_name: str,
) -> Dict[str, Any]:
    """Delete a published layer from GeoServer and database tracking."""
    def _run() -> bool:
        session = SessionLocal()
        try:
            return geoserver_manager.delete_layer_sync(workspace=workspace, layer_name=layer_name, db=session)
        finally:
            session.close()

    await anyio.to_thread.run_sync(_run)
    return {"deleted": True, "qualified_name": f"{workspace}:{layer_name}"}
