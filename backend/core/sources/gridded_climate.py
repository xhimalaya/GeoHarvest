"""Dynamic Gridded Meteorological, Reanalysis & Forecast Raster Harvester.

Fetches real historical reanalysis (ERA5 / ERA5-Land via Open-Meteo Archive or ECMWF CDS)
and operational numerical weather forecasts (ECMWF IFS / GFS) for ANY user-provided AOI,
ANY date range, and ANY requested meteorological/cryospheric/hydrological variables,
rasterizing them into georeferenced Cloud-Optimized GeoTIFFs (EPSG:4326) and publishing
them directly into GeoHarvest's STAC catalog, PostGIS database, and GeoServer.
"""

from __future__ import annotations

import logging
import math
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import from_bounds
from scipy.interpolate import griddata
import shapely.geometry
from sqlalchemy.orm import Session

from backend.app.dependencies.config import settings
from backend.core.catalog.engine import catalog_engine
from backend.core.geoserver.manager import geoserver_manager

logger = logging.getLogger("geoharvest.sources.gridded_climate")

ARCHIVE_ERA5_ENDPOINT = "https://archive-api.open-meteo.com/v1/era5"
FORECAST_NWP_ENDPOINT = "https://api.open-meteo.com/v1/forecast"


def extract_bbox_and_geometry(
    aoi: Optional[Dict[str, Any]],
    bbox: Optional[List[float]],
) -> Tuple[List[float], Dict[str, Any]]:
    """Dynamically resolve [min_lon, min_lat, max_lon, max_lat] and GeoJSON polygon without hardcoded coordinates."""
    if aoi:
        geom_payload = aoi.get("geometry") if aoi.get("type") == "Feature" else aoi
        if aoi.get("type") == "FeatureCollection" and aoi.get("features"):
            shapes = [shapely.geometry.shape(f["geometry"]) for f in aoi["features"] if f.get("geometry")]
            merged = shapely.ops.unary_union(shapes)
        else:
            merged = shapely.geometry.shape(geom_payload)
        minx, miny, maxx, maxy = merged.bounds
        return [float(minx), float(miny), float(maxx), float(maxy)], shapely.geometry.mapping(merged)

    if bbox and len(bbox) == 4:
        minx, miny, maxx, maxy = [float(v) for v in bbox]
        box_poly = shapely.geometry.box(minx, miny, maxx, maxy)
        return [minx, miny, maxx, maxy], shapely.geometry.mapping(box_poly)

    raise ValueError("Dynamic AOI geometry or bbox [min_lon, min_lat, max_lon, max_lat] is required (nothing hardcoded).")


def _reduce_series(values: List[Optional[float]], reducer: str, variable_name: str) -> float:
    clean = [float(v) for v in values if v is not None and not math.isnan(float(v))]
    if not clean:
        return float("nan")
    red = reducer.lower()
    if red == "auto":
        if any(tok in variable_name.lower() for tok in ("precipitation", "rain", "snowfall", "evapotranspiration", "runoff")):
            return float(np.sum(clean))
        return float(np.mean(clean))
    if red == "sum":
        return float(np.sum(clean))
    if red == "max":
        return float(np.max(clean))
    if red == "min":
        return float(np.min(clean))
    if red == "std":
        return float(np.std(clean))
    return float(np.mean(clean))


async def harvest_gridded_climate_to_cog(
    aoi: Optional[Dict[str, Any]],
    bbox: Optional[List[float]],
    start_date: str,
    end_date: str,
    hourly_variables: List[str],
    db: Session,
    mode: str = "auto",  # "auto" | "era5_archive" | "nwp_forecast"
    temporal_reducer: str = "auto",  # "auto" | "mean" | "sum" | "max" | "min" | "std"
    grid_nx: int = 6,
    grid_ny: int = 6,
    output_width: int = 128,
    output_height: int = 128,
    collection_id: str = "era5-gridded-climate",
    workspace: Optional[str] = None,
    publish_to_geoserver: bool = True,
) -> Dict[str, Any]:
    """Dynamically sample gridded ERA5 reanalysis or NWP forecast variables across any AOI and write a multi-band COG."""
    if not hourly_variables:
        raise ValueError("Provide at least one meteorological/hydrological variable name in `hourly_variables`.")

    bounds, geom_geojson = extract_bbox_and_geometry(aoi=aoi, bbox=bbox)
    min_lon, min_lat, max_lon, max_lat = bounds
    if max_lon <= min_lon or max_lat <= min_lat:
        raise ValueError(f"Invalid bounding box extent: {bounds}")

    s_dt = date.fromisoformat(start_date[:10])
    e_dt = date.fromisoformat(end_date[:10])
    if e_dt < s_dt:
        raise ValueError("end_date must be >= start_date")

    today = datetime.utcnow().date()
    use_forecast = (mode == "nwp_forecast") or (mode == "auto" and e_dt >= today)
    endpoint = FORECAST_NWP_ENDPOINT if use_forecast else ARCHIVE_ERA5_ENDPOINT
    source_provider = "open-meteo-nwp-forecast" if use_forecast else "ecmwf-era5-archive"

    nx = max(2, min(int(grid_nx), 12))
    ny = max(2, min(int(grid_ny), 12))
    xs = np.linspace(min_lon, max_lon, nx)
    ys = np.linspace(min_lat, max_lat, ny)
    lon_grid, lat_grid = np.meshgrid(xs, ys)
    flat_lats = [round(float(v), 5) for v in lat_grid.ravel()]
    flat_lons = [round(float(v), 5) for v in lon_grid.ravel()]

    params: Dict[str, Any] = {
        "latitude": ",".join(str(v) for v in flat_lats),
        "longitude": ",".join(str(v) for v in flat_lons),
        "hourly": ",".join(hourly_variables),
        "timezone": "UTC",
    }
    if use_forecast:
        params["start_date"] = s_dt.isoformat()
        params["end_date"] = e_dt.isoformat()
    else:
        params["start_date"] = s_dt.isoformat()
        params["end_date"] = e_dt.isoformat()

    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.get(endpoint, params=params)
        if resp.status_code != 200:
            raise RuntimeError(
                f"Upstream gridded climate request failed ({endpoint}): HTTP {resp.status_code} — {resp.text[:300]}"
            )
        payload = resp.json()

    point_records = payload if isinstance(payload, list) else [payload]
    if len(point_records) != len(flat_lats):
        raise RuntimeError(
            f"Expected {len(flat_lats)} spatial grid responses, received {len(point_records)}."
        )

    # Interpolate sampled physical grid cleanly onto target GeoTIFF resolution
    out_w = max(16, int(output_width))
    out_h = max(16, int(output_height))
    target_xs = np.linspace(min_lon, max_lon, out_w)
    target_ys = np.linspace(max_lat, min_lat, out_h)  # Top-to-bottom north-up raster rows
    tx_grid, ty_grid = np.meshgrid(target_xs, target_ys)
    sample_pts = np.column_stack([flat_lons, flat_lats])

    nodata_val = -9999.0
    band_arrays: List[np.ndarray] = []
    band_descriptions: List[str] = []
    units_map: Dict[str, str] = {}

    first_units = point_records[0].get("hourly_units") or {}
    for var_name in hourly_variables:
        reduced_vals = []
        for rec in point_records:
            series = (rec.get("hourly") or {}).get(var_name) or []
            reduced_vals.append(_reduce_series(series, temporal_reducer, var_name))
        vals_arr = np.asarray(reduced_vals, dtype=np.float64)

        valid_mask = ~np.isnan(vals_arr)
        if not np.any(valid_mask):
            grid_2d = np.full((out_h, out_w), nodata_val, dtype=np.float32)
        else:
            method = "cubic" if np.sum(valid_mask) >= 16 else "linear"
            try:
                interp = griddata(sample_pts[valid_mask], vals_arr[valid_mask], (tx_grid, ty_grid), method=method)
            except Exception:
                interp = griddata(sample_pts[valid_mask], vals_arr[valid_mask], (tx_grid, ty_grid), method="nearest")
            nearest_fill = griddata(sample_pts[valid_mask], vals_arr[valid_mask], (tx_grid, ty_grid), method="nearest")
            filled = np.where(np.isnan(interp), nearest_fill, interp)
            grid_2d = np.nan_to_num(filled, nan=nodata_val).astype(np.float32)

        unit_str = first_units.get(var_name, "")
        units_map[var_name] = unit_str
        eff_red = (
            ("sum" if any(t in var_name.lower() for t in ("precipitation", "rain", "snowfall", "evapotranspiration", "runoff")) else "mean")
            if temporal_reducer == "auto"
            else temporal_reducer
        )
        band_descriptions.append(f"{var_name}_{eff_red}" + (f" ({unit_str})" if unit_str else ""))
        band_arrays.append(grid_2d)

    scene_id = f"{collection_id}_{s_dt.strftime('%Y%m%d')}_{e_dt.strftime('%Y%m%d')}_{uuid.uuid4().hex[:8]}"
    out_dir = settings.downloads_dir / collection_id / f"{s_dt.year:04d}"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{scene_id}.tif"

    transform = from_bounds(min_lon, min_lat, max_lon, max_lat, out_w, out_h)
    profile = {
        "driver": "GTiff",
        "height": out_h,
        "width": out_w,
        "count": len(band_arrays),
        "dtype": "float32",
        "crs": "EPSG:4326",
        "transform": transform,
        "nodata": nodata_val,
        "tiled": True,
        "blockxsize": min(256, out_w) if out_w >= 16 else out_w,
        "blockysize": min(256, out_h) if out_h >= 16 else out_h,
        "compress": "deflate",
    }

    with rasterio.open(out_path, "w", **profile) as dst:
        for idx, (arr, desc) in enumerate(zip(band_arrays, band_descriptions), start=1):
            dst.write(arr, idx)
            dst.set_band_description(idx, desc)
        if out_w >= 64 and out_h >= 64:
            dst.build_overviews([2, 4], Resampling.average)
            dst.update_tags(ns="rio_overview", resampling="average")

    stacked_meta = {
        "output_path": str(out_path.resolve()),
        "file_size": out_path.stat().st_size,
        "band_count": len(band_arrays),
        "band_keys": list(hourly_variables),
        "band_descriptions": band_descriptions,
        "units": units_map,
        "crs": "EPSG:4326",
        "width": out_w,
        "height": out_h,
        "dtype": "float32",
        "nodata": nodata_val,
        "tiled": True,
        "compression": "deflate",
        "source_endpoint": endpoint,
    }

    catalog_engine.add_scene_to_catalog(
        collection_id=collection_id,
        scene_id=scene_id,
        geometry=geom_geojson,
        bbox=bounds,
        acquisition_time=f"{s_dt.isoformat()}T00:00:00Z",
        downloaded_assets={"stacked": out_path},
        db=db,
        stacked_metadata=stacked_meta,
        provider_id=source_provider,
        publish_to_geoserver=False,  # Explicit publish below so we can respect caller's workspace & return full info
    )

    geoserver_info = None
    if publish_to_geoserver:
        geoserver_info = geoserver_manager.publish_raster_sync(
            raster_path=out_path,
            db=db,
            workspace=workspace,
            layer_name=scene_id,
            title=f"{collection_id} ({s_dt.isoformat()} to {e_dt.isoformat()})",
            source_provider=source_provider,
            collection=collection_id,
            dataset_id=scene_id,
            asset_id=f"{scene_id}_stacked",
            extra_metadata={"variables": hourly_variables, "units": units_map},
        )

    return {
        "scene_id": scene_id,
        "collection_id": collection_id,
        "source_provider": source_provider,
        "bbox": bounds,
        "start_date": s_dt.isoformat(),
        "end_date": e_dt.isoformat(),
        "variables": hourly_variables,
        "band_descriptions": band_descriptions,
        "output_path": str(out_path.resolve()),
        "geoserver": geoserver_info,
    }
