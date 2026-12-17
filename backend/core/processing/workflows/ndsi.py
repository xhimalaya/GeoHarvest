"""Discover Sentinel-2 COGs and publish cloud-screened spectral index mosaics."""
from collections import defaultdict
from datetime import date
import math
import json
import tempfile
from contextlib import ExitStack
import warnings
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import numpy as np
import rasterio
from rasterio.features import geometry_mask
from rasterio.enums import Resampling
from backend.core.processing.workflows.results import checksum, validate_manifest
from rasterio.warp import transform_geom, transform_bounds
from rasterio.transform import from_bounds
from rasterio.vrt import WarpedVRT
from rasterio.warp import transform as warp_transform
from rasterio.windows import Window
from shapely.geometry import shape

from backend.app.dependencies.database import SessionLocal
from backend.app.models.models import Job, JobStatus, ProcessingTask
from backend.core.processing.executor import GeoProcessExecutor
from backend.providers.base.stac_pages import search_pages

COLLECTION = "sentinel-2-c1-l2a"
SEARCH = "https://earth-search.aws.element84.com/v1/search"
MAX_SCENES = 256
MAX_DISCOVERED_SCENES = 2000
MAX_RENDERED_DATES = 36
COMPOSITE_MODES = ("daily", "monthly", "composite")

SPECTRAL_INDICES: dict[str, dict[str, Any]] = {
    "ndsi": {
        "id": "ndsi",
        "code": "NDSI",
        "name": "Normalized Difference Snow Index",
        "short_name": "Snow Cover",
        "formula": "(Green − SWIR16) / (Green + SWIR16)",
        "bands": ("green", "swir16"),
        "mode": "nd",
        "description": "Separates snow and glacier ice from bare rock, vegetation, and clouds.",
        "default_legend": {
            "title": "Normalized difference snow index",
            "low": -1.0,
            "high": 1.0,
            "colors": ["#5e4632", "#359592", "#edfaff"],
        },
        "palettes": [
            {"name": "Snow & Ice", "colors": ["#5e4632", "#359592", "#edfaff"]},
            {"name": "Glacier Blue", "colors": ["#2b2d42", "#457b9d", "#a8dadc", "#f1faee"]},
            {"name": "High Contrast", "colors": ["#3d2817", "#b08968", "#48cae4", "#ffffff"]},
            {"name": "Viridis", "colors": ["#440154", "#3b528b", "#21918c", "#5ec962", "#fde725"]},
        ],
    },
    "ndvi": {
        "id": "ndvi",
        "code": "NDVI",
        "name": "Normalized Difference Vegetation Index",
        "short_name": "Vegetation Health",
        "formula": "(NIR − Red) / (NIR + Red)",
        "bands": ("nir", "red"),
        "mode": "nd",
        "description": "Quantifies green vegetation vigor, canopy density, and crop phenology.",
        "default_legend": {
            "title": "Normalized difference vegetation index",
            "low": -0.2,
            "high": 0.9,
            "colors": ["#8c510a", "#d8b365", "#c7e9c0", "#41ab5d", "#005a32"],
        },
        "palettes": [
            {"name": "Forest & Crop", "colors": ["#8c510a", "#d8b365", "#c7e9c0", "#41ab5d", "#005a32"]},
            {"name": "RdYlGn", "colors": ["#a50026", "#f46d43", "#fee08b", "#66bd63", "#006837"]},
            {"name": "Dryland Canopy", "colors": ["#5e4632", "#c2b280", "#84a98c", "#2d6a4f"]},
            {"name": "Viridis", "colors": ["#440154", "#3b528b", "#21918c", "#5ec962", "#fde725"]},
        ],
    },
    "ndwi": {
        "id": "ndwi",
        "code": "NDWI",
        "name": "Normalized Difference Water Index",
        "short_name": "Surface Water",
        "formula": "(Green − NIR) / (Green + NIR)",
        "bands": ("green", "nir"),
        "mode": "nd",
        "description": "Highlights open surface water bodies, rivers, glacial lakes, and flooding.",
        "default_legend": {
            "title": "Normalized difference water index",
            "low": -0.6,
            "high": 0.8,
            "colors": ["#7f5539", "#d4c3a3", "#ade8f4", "#0096c7", "#03045e"],
        },
        "palettes": [
            {"name": "Surface Water", "colors": ["#7f5539", "#d4c3a3", "#ade8f4", "#0096c7", "#03045e"]},
            {"name": "Aqua Contrast", "colors": ["#4a3b2c", "#c8d5b9", "#48cae4", "#023e8a"]},
            {"name": "Flood Alert", "colors": ["#334155", "#94a3b8", "#38bdf8", "#1d4ed8"]},
        ],
    },
    "nbr": {
        "id": "nbr",
        "code": "NBR",
        "name": "Normalized Burn Ratio",
        "short_name": "Burn Severity",
        "formula": "(NIR − SWIR22) / (NIR + SWIR22)",
        "bands": ("nir", "swir22"),
        "mode": "nd",
        "description": "Maps burned landscapes, wildfire scars, and post-fire canopy recovery.",
        "default_legend": {
            "title": "Normalized burn ratio",
            "low": -0.6,
            "high": 0.8,
            "colors": ["#7f1d1d", "#ea580c", "#fde047", "#4ade80", "#14532d"],
        },
        "palettes": [
            {"name": "Burn Severity", "colors": ["#7f1d1d", "#ea580c", "#fde047", "#4ade80", "#14532d"]},
            {"name": "Ash & Canopy", "colors": ["#1e1b18", "#b91c1c", "#f59e0b", "#22c55e"]},
            {"name": "Diverging", "colors": ["#991b1b", "#fca5a5", "#f8fafc", "#86efac", "#166534"]},
        ],
    },
    "ndbi": {
        "id": "ndbi",
        "code": "NDBI",
        "name": "Normalized Difference Built-up Index",
        "short_name": "Urban Footprint",
        "formula": "(SWIR16 − NIR) / (SWIR16 + NIR)",
        "bands": ("swir16", "nir"),
        "mode": "nd",
        "description": "Emphasizes impervious surfaces, roads, and urban built-up development.",
        "default_legend": {
            "title": "Normalized difference built-up index",
            "low": -0.6,
            "high": 0.6,
            "colors": ["#1b4332", "#74c69d", "#e9ecef", "#f4a261", "#9b2226"],
        },
        "palettes": [
            {"name": "Urban Footprint", "colors": ["#1b4332", "#74c69d", "#e9ecef", "#f4a261", "#9b2226"]},
            {"name": "Slate & Amber", "colors": ["#0f766e", "#cbd5e1", "#f59e0b", "#b91c1c"]},
            {"name": "Heat Ramp", "colors": ["#1e293b", "#64748b", "#fb923c", "#ef4444"]},
        ],
    },
    "ndmi": {
        "id": "ndmi",
        "code": "NDMI",
        "name": "Normalized Difference Moisture Index",
        "short_name": "Canopy Moisture",
        "formula": "(NIR − SWIR16) / (NIR + SWIR16)",
        "bands": ("nir", "swir16"),
        "mode": "nd",
        "description": "Measures vegetation water content and early-stage agricultural drought stress.",
        "default_legend": {
            "title": "Normalized difference moisture index",
            "low": -0.6,
            "high": 0.7,
            "colors": ["#8c2d04", "#ec7014", "#fed976", "#41b6c4", "#084081"],
        },
        "palettes": [
            {"name": "Canopy Moisture", "colors": ["#8c2d04", "#ec7014", "#fed976", "#41b6c4", "#084081"]},
            {"name": "Drought Watch", "colors": ["#7f1d1d", "#f59e0b", "#d9f99d", "#0284c7"]},
            {"name": "Hydro Blue", "colors": ["#78350f", "#fde68a", "#38bdf8", "#1e3a8a"]},
        ],
    },
    "evi": {
        "id": "evi",
        "code": "EVI",
        "name": "Enhanced Vegetation Index",
        "short_name": "Enhanced Canopy",
        "formula": "2.5 × (NIR − Red) / (NIR + 6·Red − 7.5·Blue + 1)",
        "bands": ("nir", "red", "blue"),
        "mode": "evi",
        "description": "High-biomass vegetation index corrected for soil background and atmospheric aerosols.",
        "default_legend": {
            "title": "Enhanced vegetation index",
            "low": -0.2,
            "high": 0.9,
            "colors": ["#7c5132", "#d6c598", "#a7c957", "#386641", "#0b3d1e"],
        },
        "palettes": [
            {"name": "High-Biomass Canopy", "colors": ["#7c5132", "#d6c598", "#a7c957", "#386641", "#0b3d1e"]},
            {"name": "RdYlGn", "colors": ["#a50026", "#f46d43", "#fee08b", "#66bd63", "#006837"]},
            {"name": "Viridis", "colors": ["#440154", "#3b528b", "#21918c", "#5ec962", "#fde725"]},
        ],
    },
}


def normalize_index_type(index_type: str | None) -> str:
    key = (index_type or "ndsi").strip().lower()
    if key not in SPECTRAL_INDICES:
        raise ValueError(f"Unsupported spectral index '{index_type}'. Choose from: {', '.join(SPECTRAL_INDICES)}.")
    return key


def normalize_composite_mode(mode: str | None) -> str:
    key = (mode or "daily").strip().lower()
    if key not in COMPOSITE_MODES:
        raise ValueError(f"Unsupported composite mode '{mode}'. Choose from: {', '.join(COMPOSITE_MODES)}.")
    return key


def get_index_spec(index_type: str | None) -> dict[str, Any]:
    spec = SPECTRAL_INDICES[normalize_index_type(index_type)]
    return {
        "id": spec["id"],
        "code": spec["code"],
        "name": spec["name"],
        "short_name": spec["short_name"],
        "formula": spec["formula"],
        "bands": list(spec["bands"]),
        "description": spec["description"],
        "default_legend": {**spec["default_legend"], "colors": list(spec["default_legend"]["colors"])},
        "palettes": [{"name": p["name"], "colors": list(p["colors"])} for p in spec["palettes"]],
    }


def list_index_specs() -> list[dict[str, Any]]:
    return [get_index_spec(key) for key in SPECTRAL_INDICES]


def interpret_index_value(index_type: str, value: float) -> str:
    idx = normalize_index_type(index_type)
    if idx == "ndsi":
        if value >= 0.4:
            return "Snow / Glacier Ice"
        if value >= 0.15:
            return "Mixed Snow / Wet Firn"
        if value >= -0.1:
            return "Bare Soil / Sparse Snow / Water"
        return "Snow-Free Terrain / Vegetation"
    if idx == "ndvi":
        if value >= 0.6:
            return "Dense Healthy Vegetation"
        if value >= 0.3:
            return "Moderate Vegetation / Cropland"
        if value >= 0.1:
            return "Sparse Vegetation / Shrub"
        if value >= 0.0:
            return "Bare Soil / Rock"
        return "Water / Snow / Built Surface"
    if idx == "ndwi":
        if value >= 0.3:
            return "Open Surface Water"
        if value >= 0.05:
            return "Shallow Water / Wetland / Flooded"
        if value >= -0.2:
            return "Moist Soil / Built Surface"
        return "Dry Land / Vegetation"
    if idx == "nbr":
        if value >= 0.45:
            return "Healthy Unburned Vegetation"
        if value >= 0.1:
            return "Low-Density Vegetation / Regrowth"
        if value >= -0.1:
            return "Bare Ground / Low Burn"
        if value >= -0.3:
            return "Moderate Burn Scar"
        return "High-Severity Burn / Charred"
    if idx == "ndbi":
        if value >= 0.2:
            return "Dense Built-Up / Impervious Urban"
        if value >= 0.0:
            return "Mixed Urban / Bare Soil"
        if value >= -0.25:
            return "Sparse Vegetation / Peri-Urban"
        return "Vegetated / Water"
    if idx == "ndmi":
        if value >= 0.4:
            return "High Canopy Moisture / No Water Stress"
        if value >= 0.15:
            return "Moderate Canopy Moisture"
        if value >= -0.1:
            return "Low Moisture / Mild Water Stress"
        return "Severe Water Stress / Barren"
    # evi
    if value >= 0.55:
        return "Very Dense High-Biomass Canopy"
    if value >= 0.3:
        return "Healthy Active Vegetation"
    if value >= 0.12:
        return "Sparse / Early-Season Vegetation"
    if value >= 0.0:
        return "Bare Soil / Non-Vegetated"
    return "Water / Snow / Cloud Shadow"


def analysis_grid(geometry):
    west, south, east, north = shape(geometry).bounds
    meters_x = 111320 * math.cos(math.radians((south + north) / 2))
    width_m, height_m = (east - west) * meters_x, (north - south) * 111320
    spacing = max(20, width_m / 2048, height_m / 2048)
    width, height = max(1, math.ceil(width_m / spacing)), max(1, math.ceil(height_m / spacing))
    return {"width": width, "height": height, "crs": "EPSG:4326", "bounds": [west, south, east, north],
            "resolution_m": round(spacing, 1), "transform": list(from_bounds(west, south, east, north, width, height))[:6],
            "resampling": "nearest"}


def _scene_tile_key(feature: dict) -> str:
    props = feature.get("properties") or {}
    if props.get("grid:code"):
        return str(props["grid:code"])
    if props.get("mgrs:utm_zone") and props.get("mgrs:latitude_band") and props.get("mgrs:grid_square"):
        return f"T{props['mgrs:utm_zone']}{props['mgrs:latitude_band']}{props['mgrs:grid_square']}"
    fid = str(feature.get("id") or "")
    parts = fid.split("_")
    if len(parts) >= 2:
        return parts[1]
    return fid


def _trim_group_scenes_by_tile(scenes: list[dict], max_scenes: int) -> list[dict]:
    """Keep the clearest scenes evenly distributed across intersecting MGRS tiles."""
    if len(scenes) <= max_scenes:
        return scenes
    by_tile: dict[str, list[dict]] = defaultdict(list)
    for sc in sorted(scenes, key=lambda s: (s["cloud"], s["id"])):
        by_tile[sc.get("tile") or sc["id"]].append(sc)
    selected: list[dict] = []
    depth = 0
    tile_keys = sorted(by_tile.keys(), key=lambda k: by_tile[k][0]["cloud"])
    while len(selected) < max_scenes:
        added_any = False
        for tk in tile_keys:
            bucket = by_tile[tk]
            if depth < len(bucket):
                selected.append(bucket[depth])
                added_any = True
                if len(selected) >= max_scenes:
                    break
        if not added_any:
            break
        depth += 1
    return selected


def _budget_groups(
    raw_groups: dict[str, list[dict]],
    labels: dict[str, str],
    composite_mode: str,
    max_cloud_cover: float,
    total_discovered: int,
) -> tuple[dict[str, list[dict]], dict[str, str], str]:
    """Keep scene counts and time steps within interactive compute limits instead of failing."""
    groups = {k: list(v) for k, v in raw_groups.items()}
    original_dates = len(groups)
    budgeted = False

    # Step 1: For multi-day compositing modes (monthly / clear composite), keep clearest scenes per MGRS tile.
    if composite_mode == "composite":
        for key in list(groups.keys()):
            if len(groups[key]) > MAX_SCENES:
                groups[key] = _trim_group_scenes_by_tile(groups[key], MAX_SCENES)
                budgeted = True
    elif composite_mode == "monthly":
        if len(groups) > MAX_RENDERED_DATES:
            sorted_keys = sorted(groups.keys())[-MAX_RENDERED_DATES:]
            groups = {k: groups[k] for k in sorted_keys}
            budgeted = True
        per_month_cap = max(8, MAX_SCENES // max(1, len(groups)))
        for key in list(groups.keys()):
            if len(groups[key]) > per_month_cap:
                groups[key] = _trim_group_scenes_by_tile(groups[key], per_month_cap)
                budgeted = True
    else:
        # Daily mode: cap total rendered dates to MAX_RENDERED_DATES using temporal-bucket clearest-day sampling
        if len(groups) > MAX_RENDERED_DATES:
            sorted_days = sorted(groups.keys())
            picked_days: list[str] = []
            for idx in range(MAX_RENDERED_DATES):
                start_i = (idx * len(sorted_days)) // MAX_RENDERED_DATES
                end_i = max(start_i + 1, ((idx + 1) * len(sorted_days)) // MAX_RENDERED_DATES)
                bucket = sorted_days[start_i:end_i]
                best_day = min(
                    bucket,
                    key=lambda d: (sum(s["cloud"] for s in groups[d]) / max(1, len(groups[d])), d),
                )
                picked_days.append(best_day)
            groups = {d: groups[d] for d in sorted(set(picked_days))}
            budgeted = True

    # Step 2: Ensure total scenes across all remaining groups never exceed MAX_SCENES.
    total_selected = sum(len(v) for v in groups.values())
    if total_selected > MAX_SCENES:
        budgeted = True
        if len(groups) > 1:
            # First trim redundant scenes within each date if any date is very dense, otherwise prune cloudiest dates.
            while sum(len(v) for v in groups.values()) > MAX_SCENES and len(groups) > 1:
                avg_per_group = sum(len(v) for v in groups.values()) / len(groups)
                if len(groups) <= 6 or avg_per_group > MAX_SCENES / 2:
                    break
                cloudiest_key = max(
                    groups.keys(),
                    key=lambda d: (sum(s["cloud"] for s in groups[d]) / max(1, len(groups[d])), len(groups[d]), d),
                )
                groups.pop(cloudiest_key)
        total_selected = sum(len(v) for v in groups.values())
        if total_selected > MAX_SCENES:
            per_group_cap = max(1, MAX_SCENES // max(1, len(groups)))
            for key in sorted(groups.keys()):
                groups[key] = _trim_group_scenes_by_tile(groups[key], per_group_cap)

    kept_scenes = sum(len(v) for v in groups.values())
    kept_labels = {k: labels[k] for k in groups}
    cloud_note = f"cloud ≤ {int(round(max_cloud_cover))}%" if max_cloud_cover < 100 else "all clouds"

    if budgeted:
        mode_word = "composite" if composite_mode == "composite" else ("months" if composite_mode == "monthly" else "clearest dates")
        if composite_mode == "composite":
            summary = (
                f"Auto-selected {kept_scenes} clearest granules from {total_discovered} intersecting scenes "
                f"into a single clear-sky composite ({cloud_note})."
            )
        else:
            summary = (
                f"Auto-selected {len(groups)} {mode_word} ({kept_scenes} scenes) from "
                f"{total_discovered} intersecting scenes across {original_dates} periods ({cloud_note})."
            )
    else:
        period_label = "composite" if composite_mode == "composite" else (
            f"{len(groups)} month{'s' if len(groups) != 1 else ''}" if composite_mode == "monthly"
            else f"{len(groups)} date{'s' if len(groups) != 1 else ''}"
        )
        summary = f"{kept_scenes} scene{'s' if kept_scenes != 1 else ''} across {period_label} ({cloud_note})."
    return groups, kept_labels, summary


async def discover_scenes(plan: dict) -> tuple[dict[str, list[dict]], dict[str, str], str]:
    index_type = normalize_index_type(plan.get("index_type") or "ndsi")
    spec = SPECTRAL_INDICES[index_type]
    composite_mode = normalize_composite_mode(plan.get("composite_mode") or "daily")
    max_cloud_cover = max(0.0, min(100.0, float(plan.get("max_cloud_cover", 80.0))))

    payload: dict[str, Any] = {
        "collections": [COLLECTION],
        "intersects": plan["geometry"],
        "limit": MAX_DISCOVERED_SCENES,
        "datetime": f"{plan['start_date']}T00:00:00Z/{plan['end_date']}T23:59:59.999999Z",
    }
    if max_cloud_cover < 100.0:
        payload["query"] = {"eo:cloud_cover": {"lte": max_cloud_cover}}

    async with httpx.AsyncClient(timeout=40) as client:
        features = await search_pages(client, SEARCH, payload, {"User-Agent": "GeoHarvest"})

    required_bands = (*spec["bands"], "scl")
    groups: dict[str, list[dict]] = defaultdict(list)
    labels: dict[str, str] = {}
    for feature in features:
        strict = plan.get("recipe") == "ndsi@1"
        if strict and feature.get("collection") != COLLECTION:
            continue
        feature_assets = feature.get("assets") or {}
        if any(name not in feature_assets for name in required_bands):
            continue
        assets = {}
        for name in required_bands:
            asset = feature_assets[name]
            url = urlsplit(asset["href"])
            if url.scheme != "https" or url.hostname != "e84-earth-search-sentinel-data.s3.us-west-2.amazonaws.com":
                raise ValueError("The catalog returned an unsupported Sentinel-2 asset location.")
            metadata = (asset.get("raster:bands") or [{}])[0]
            if strict and name != "scl" and (
                metadata.get("scale") is None or not math.isfinite(metadata["scale"]) or metadata["scale"] <= 0
                or not math.isfinite(metadata.get("offset", 0)) or metadata.get("nodata") is None
            ):
                raise ValueError(f"Unverified reflectance calibration for {feature['id']} {name}.")
            assets[name] = {"href": asset["href"], "nodata": metadata.get("nodata", 0),
                            "scale": metadata.get("scale", 1), "offset": metadata.get("offset", 0),
                            "checksum": asset.get("file:checksum"), "size": asset.get("file:size"),
                            "resampling": "average" if name == "green" and index_type == "ndsi" else "nearest"}
        scene_day = date.fromisoformat(feature["properties"]["datetime"][:10])
        if composite_mode == "monthly":
            group_key = f"{scene_day.year:04d}-{scene_day.month:02d}-01"
            labels[group_key] = f"{scene_day.year:04d}-{scene_day.month:02d} (Monthly)"
        elif composite_mode == "composite":
            group_key = date.fromisoformat(str(plan["end_date"])[:10]).isoformat()
            labels[group_key] = f"{plan['start_date']} → {plan['end_date']} (Composite)"
        else:
            group_key = scene_day.isoformat()
            labels[group_key] = group_key

        groups[group_key].append({
            "id": feature["id"], "day": scene_day.isoformat(), "footprint": feature.get("geometry"),
            "tile": _scene_tile_key(feature),
            "cloud": float(feature["properties"].get("eo:cloud_cover", 100)),
            "assets": assets,
        })

    if not groups:
        if max_cloud_cover < 100.0:
            raise ValueError(
                f"No Sentinel-2 scenes with cloud cover ≤ {int(round(max_cloud_cover))}% intersect this AOI "
                "in the selected dates. Try raising Max Cloud % or widening the date range."
            )
        raise ValueError("No Sentinel-2 scenes intersect this AOI in the selected dates.")

    return _budget_groups(groups, labels, composite_mode, max_cloud_cover, len(features))


async def discover(plan):
    groups, _, _ = await discover_scenes(plan)
    return groups


def read_band(asset, grid):
    with rasterio.open(asset["href"], driver="GTiff") as src, WarpedVRT(
        src, crs=grid["crs"], transform=rasterio.Affine(*grid["transform"]),
        width=grid["width"], height=grid["height"], resampling=Resampling[asset.get("resampling", "nearest")], src_nodata=asset["nodata"], nodata=np.nan, dtype="float32",
    ) as aligned:
        values = aligned.read(1)
    return values * asset["scale"] + asset["offset"]


def _compute_index_into(spec: dict[str, Any], band_arrays: dict[str, np.ndarray], remaining: np.ndarray, clear: np.ndarray, result: np.ndarray) -> None:
    if spec["mode"] == "evi":
        nir = band_arrays["nir"]
        red = band_arrays["red"]
        blue = band_arrays["blue"]
        denom = nir + 6.0 * red - 7.5 * blue + 1.0
        valid = (
            remaining
            & clear
            & np.isfinite(nir)
            & np.isfinite(red)
            & np.isfinite(blue)
            & (nir >= 0)
            & (red >= 0)
            & (blue >= 0)
            & (np.abs(denom) > 1e-4)
        )
        if np.any(valid):
            evi = np.empty_like(result)
            np.divide(2.5 * (nir - red), denom, out=evi, where=valid)
            np.clip(evi, -1.0, 1.0, out=evi)
            result[valid] = evi[valid]
        return

    b0_name, b1_name = spec["bands"]
    b0 = band_arrays[b0_name]
    b1 = band_arrays[b1_name]
    if spec["id"] == "ndsi":
        b0 = np.where(b0 <= 1.5, b0, np.nan)
        b1 = np.where(b1 <= 1.5, b1, np.nan)
        b0 = np.where((b0 >= -0.1) & (b0 < 0), 0, b0)
        b1 = np.where((b1 >= -0.1) & (b1 < 0), 0, b1)
    total = b0 + b1
    valid = (
        remaining
        & clear
        & np.isfinite(b0)
        & np.isfinite(b1)
        & (b0 >= 0)
        & (b1 >= 0)
        & (total > 0)
    )
    np.divide(b0 - b1, total, out=result, where=valid)


def render_day(directory, day, scenes, geometry, grid, index_type="ndsi", label=None):
    idx = normalize_index_type(index_type)
    spec = SPECTRAL_INDICES[idx]
    affine = rasterio.Affine(*grid["transform"])
    size = (grid["height"], grid["width"])
    projected = transform_geom("EPSG:4326", grid["crs"], geometry)
    inside = geometry_mask([projected], size, affine, invert=True)
    contributors = []
    result = np.full(size, np.nan, dtype="float32")
    # Prefer the clearer scene in overlapping granules. Always pair bands from the same scene.
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_TIMEOUT="45", GDAL_HTTP_MAX_RETRY="2"):
        for scene in sorted(scenes, key=lambda s: (s["cloud"], s["id"])):
            assets = scene["assets"]
            remaining = inside & ~np.isfinite(result)
            if not np.any(remaining):
                break
            clear = np.isin(read_band(assets["scl"], grid), [4, 5, 6, 11])
            if not np.any(remaining & clear):
                continue
            band_arrays = {bname: read_band(assets[bname], grid) for bname in spec["bands"]}
            _compute_index_into(spec, band_arrays, remaining, clear, result)
            if np.any(remaining & np.isfinite(result)):
                contributors.append(scene["id"])
    finite = result[np.isfinite(result)]
    if finite.size == 0:
        return None
    directory.mkdir(parents=True, exist_ok=True)
    name = f"{idx}_{day}.tif"
    with tempfile.NamedTemporaryFile(dir=directory, suffix=".partial", delete=False) as tmp:
        temporary = Path(tmp.name)
    try:
        with rasterio.open(temporary, "w", driver="COG", width=size[1], height=size[0], count=1,
                           crs=grid["crs"], transform=affine, dtype="float32", nodata=np.nan,
                           compress="DEFLATE", overview_resampling="nearest") as dest:
            dest.write(result, 1)
            dest.set_band_description(1, spec["code"])
        temporary.replace(directory / name)
    finally:
        temporary.unlink(missing_ok=True)
    return {
        "id": f"{idx}_{day}",
        "kind": "raster",
        "index_type": idx,
        "filename": name,
        "date": day,
        "label": label or day,
        "scenes": contributors,
        "valid_cells": int(finite.size), "aoi_cells": int(inside.sum()),
        "bands": [{
            "index": 1,
            "name": spec["code"],
            "unit": "1",
            "date": day,
            "min": float(finite.min()),
            "max": float(finite.max()),
            "mean": float(finite.mean()),
        }],
    }


def sample_point(raster_path: Path, lon: float, lat: float, index_type: str = "ndsi") -> dict[str, Any]:
    """Sample a single WGS84 coordinate from a published Float32 thematic index raster."""
    idx = normalize_index_type(index_type)
    spec = SPECTRAL_INDICES[idx]
    with rasterio.open(raster_path) as src:
        x, y = float(lon), float(lat)
        if src.crs and src.crs.to_epsg() != 4326:
            xs, ys = warp_transform("EPSG:4326", src.crs, [x], [y])
            x, y = float(xs[0]), float(ys[0])
        bounds = src.bounds
        if not (bounds.left <= x <= bounds.right and bounds.bottom <= y <= bounds.top):
            return {
                "valid": False,
                "value": None,
                "index_type": idx,
                "code": spec["code"],
                "interpretation": "Outside AOI raster footprint",
                "lon": float(lon),
                "lat": float(lat),
            }
        row, col = src.index(x, y)
        if not (0 <= row < src.height and 0 <= col < src.width):
            return {
                "valid": False,
                "value": None,
                "index_type": idx,
                "code": spec["code"],
                "interpretation": "Outside AOI raster footprint",
                "lon": float(lon),
                "lat": float(lat),
            }
        arr = src.read(1, window=Window(col, row, 1, 1))
        val = float(arr[0, 0])
        if not math.isfinite(val) or (src.nodata is not None and math.isfinite(src.nodata) and val == src.nodata):
            return {
                "valid": False,
                "value": None,
                "index_type": idx,
                "code": spec["code"],
                "interpretation": "Cloud-masked / No data",
                "lon": float(lon),
                "lat": float(lat),
            }
        return {
            "valid": True,
            "value": val,
            "index_type": idx,
            "code": spec["code"],
            "interpretation": interpret_index_value(idx, val),
            "lon": float(lon),
            "lat": float(lat),
        }


def metric_grid(geometry):
    longitude, latitude = shape(geometry).centroid.coords[0]
    epsg = (32600 if latitude >= 0 else 32700) + min(60, max(1, math.floor((longitude + 180) / 6) + 1))
    crs = f"EPSG:{epsg}"
    bounds = shape(geometry).bounds
    west, south, east, north = transform_bounds("EPSG:4326", crs, *bounds, densify_pts=21)
    left, top = math.floor(west / 20) * 20, math.ceil(north / 20) * 20
    w, h = max(1, math.ceil((east-left) / 20)), max(1, math.ceil((top-south) / 20))
    if w * h > 4096**2:
        raise ValueError("The AOI exceeds the 20 m interactive grid budget. Select a smaller basin.")
    return {"crs": crs, "width": w, "height": h, "bounds": list(bounds), "resolution_m": 20,
            "transform": [20, 0, left, 0, -20, top], "resampling": "average green / nearest SCL"}




def render_period(directory, day, scenes, geometry, grid, idx, label, mode, cache=None):
    from backend.core.processing.workflows.coverage import materialize
    cache = cache or directory.parent.parent / "workbench-inputs"
    resolved = [materialize(cache, scene, grid) for scene in scenes]
    output = composite_period(directory, day, [scene for scene, _ in resolved], geometry, grid, idx, label, mode)
    if output:
        output["inputs"] = [record for _, records in resolved for record in records]
    return output


def composite_period(directory, day, scenes, geometry, grid, idx, label, mode):
    if idx != "ndsi" or mode != "monthly":
        return render_day(directory, day, scenes, geometry, grid, idx, label)
    directory.mkdir(parents=True, exist_ok=True)
    by_day = defaultdict(list)
    for scene in scenes:
        by_day[scene["day"]].append(scene)
    with tempfile.TemporaryDirectory(dir=directory) as tmp, ExitStack() as stack:
        temp = Path(tmp)
        layers = [render_day(temp, d, group, geometry, grid, idx) for d, group in sorted(by_day.items())]
        good = [layer for layer in layers if layer]
        if not good:
            return None
        readers = [stack.enter_context(rasterio.open(temp / layer["filename"])) for layer in good]
        name = f"ndsi_{day}.tif"
        profile = {**readers[0].profile, "driver": "COG", "compress": "DEFLATE"}
        target = temp / "median.tif"
        count, total, low, high = 0, 0.0, math.inf, -math.inf
        with rasterio.open(target, "w", **profile) as dest, warnings.catch_warnings():
            warnings.filterwarnings("ignore", "All-NaN slice encountered")
            for _, window in readers[0].block_windows(1):
                values = np.nanmedian([r.read(1, window=window) for r in readers], axis=0)
                dest.write(values, 1, window=window)
                valid = values[np.isfinite(values)]
                if valid.size:
                    low, high = min(low, float(valid.min())), max(high, float(valid.max()))
                    count += valid.size
                    total += valid.sum(dtype=np.float64)
            dest.set_band_description(1, "NDSI")
        target.replace(directory / name)
        band = {**good[0]["bands"][0], "date": day, "min": low, "max": high, "mean": total/count}
        return {**good[0], "date": day, "id": name[:-4], "filename": name, "label": label,
                "valid_cells": int(count), "bands": [band], "scenes": [s for layer in good for s in layer["scenes"]]}


async def execute(job_id, plan, root):
    index_type = normalize_index_type(plan.get("index_type") or "ndsi")
    mode = normalize_composite_mode(plan.get("composite_mode") or "daily")
    if "groups" in plan:
        groups, labels, summary = plan["groups"], plan["labels"], plan["discovery_summary"]
    else:
        groups, labels, summary = await discover_scenes(plan)
    grid = metric_grid(plan["geometry"]) if index_type == "ndsi" else analysis_grid(plan["geometry"])
    directory = Path(root) / plan["key"]
    with SessionLocal() as db:
        task = db.get(ProcessingTask, job_id)
        attempt = task.attempt_count
        prior = (task.checkpoint or {}).get("manifest", {})
    verified = {}
    if prior.get("key") == plan["key"] and prior.get("grid") == grid:
        for layer in prior.get("outputs", []):
            path = directory / layer["filename"]
            if layer.get("sha256") and path.is_file() and checksum(path) == layer["sha256"]:
                verified[layer["date"]] = layer
    manifest = {"key": plan["key"], "index_type": index_type, "composite_mode": mode,
                "discovery_summary": summary, "grid": grid, "outputs": [], "collection": COLLECTION,
                "total_dates": len(groups), "processed_dates": len(verified), "masked_periods": []}
    manifest["outputs"] = list(verified.values())
    directory.mkdir(parents=True, exist_ok=True)

    def checkpoint(day):
        with SessionLocal() as db:
            progress = 100 * manifest["processed_dates"] / len(groups)
            active_attempts = db.query(ProcessingTask.id).filter_by(id=job_id, attempt_count=attempt)
            updated = db.query(Job).filter(Job.id == job_id, Job.status == JobStatus.RUNNING,
                                           Job.id.in_(active_attempts)).update({Job.progress: progress})
            if not updated:
                raise ValueError("Calculation stopped.")
            task = db.get(ProcessingTask, job_id)
            task.progress = progress
            task.checkpoint = {"manifest": manifest, "processing_date": day}
            db.commit()

    for day, scenes in sorted(groups.items()):
        if day in verified:
            continue
        checkpoint(day)
        with tempfile.TemporaryDirectory(dir=directory) as stage:
            output = await GeoProcessExecutor.run_cpu_bound(
                render_period, Path(stage), day, scenes, plan["geometry"], grid, index_type, labels.get(day), mode,
                directory.parent.parent / "workbench-inputs")
            if output:
                staged = Path(stage) / output["filename"]
                digest = checksum(staged)
                output["filename"] = f"{output['id']}-{digest}.tif"
                output["sha256"] = digest
                staged.replace(directory / output["filename"])
                manifest["outputs"].append(output)
            else:
                manifest["masked_periods"].append(day)
        manifest["processed_dates"] += 1
        checkpoint(None)
    if not manifest["outputs"]:
        raise ValueError("All pixels inside this AOI were masked. Select another period or AOI.")
    directory.mkdir(exist_ok=True, parents=True)
    manifest["outputs"].sort(key=lambda o: o["date"])
    validate_manifest(directory, manifest, plan.get("recipe", index_type))
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as tmp:
        json.dump(manifest, tmp, allow_nan=False)
    Path(tmp.name).replace(directory / "manifest.json")
    return manifest
