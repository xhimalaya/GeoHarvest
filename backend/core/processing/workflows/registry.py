"""Versioned analytical recipes exposed by the conversational workbench."""
from dataclasses import dataclass
import asyncio
import json
import tempfile
from pathlib import Path
from datetime import datetime, timezone
import httpx
from backend.app.dependencies.config import settings
from backend.core.processing.workflows.coverage import cached_window, period_coverage, use_local_granules, verified

import rasterio
from rasterio.warp import transform_bounds
from shapely.geometry import box, shape

from backend.core.processing.workflows import ndsi
from backend.core.processing.workflows.plan import Workflow, compile_workflow, identity


@dataclass(frozen=True)
class Recipe:
    id: str
    product: str
    required: tuple[str, ...]
    unit: str
    outputs: tuple[str, ...]
    dated: bool
    version: str = "1"


ELEVATION = "elevation_summary"
RECIPES = {
    "ndsi": Recipe("ndsi", ndsi.COLLECTION, ("green", "swir16", "scl"), "1", ("raster",), True),
    ELEVATION: Recipe(ELEVATION, "cop-dem-glo-30", ("surface_height",), "m", ("raster", "statistics"), False),
    "lst_anomaly": Recipe("lst_anomaly", "landsat-c2-l2/L8-L2SP", ("ST_B10", "QA_PIXEL", "ST_QA", "monthly_reference"), "K", ("raster", "series"), True),
}
DEM_LEGEND = {"title": "Surface height (m)", "low": 0, "high": 8000, "colors": ["#254c4a", "#a9a175", "#fafafa"]}


def descriptor(key):
    if key == ELEVATION:
        return {"id": key, "code": "DSM", "name": "Basin surface height", "short_name": "Surface height",
                "formula": "Native surface height and cell statistics (m)", "bands": ["height"],
                "description": "Copernicus DEM GLO-30 surface heights relative to EGM2008.",
                "default_legend": DEM_LEGEND, "palettes": [{"name": "Terrain", "colors": DEM_LEGEND["colors"]}]}
    return ndsi.get_index_spec(key)


def elevation_plan(db, geometry, roots):
    """Accept authenticated product metadata from the existing scene stacker."""
    region = shape(geometry)
    sources = []
    coverage = []
    seen = set()
    for root_name in ("downloads", "default_downloads"):
        root = roots[root_name].resolve()
        if root in seen:
            continue
        seen.add(root)
        for path in sorted(root.rglob("Copernicus_DSM_*_DEM.tif")):
            if not path.resolve().is_relative_to(root):
                continue
            with rasterio.open(path) as src:
                tags = src.tags()
                if (tags.get("COLLECTION") != "cop-dem-glo-30" or tags.get("SCENE_ID") != path.stem
                        or src.count != 1 or not src.crs):
                    continue
                unit = (src.units[0] or "").lower()
                if unit and unit not in {"m", "metre", "metres", "meter", "meters"}:
                    continue
                bounds = transform_bounds(src.crs, "EPSG:4326", *src.bounds)
                footprint = box(*bounds)
                if not footprint.intersects(region):
                    continue
                coverage.append(path.stem)
                if footprint.covers(region):
                    sources.append((root_name, path.relative_to(root), path.stem))
    if not sources:
        reason = "Part of the AOI extends beyond local DSM coverage." if coverage else "No qualified local Copernicus DSM intersects this AOI."
        raise ValueError(reason + " Select an AOI within an available tile.")
    root_name, path, scene_id = sources[0]
    request = Workflow.model_validate({
        "aoi": geometry, "sources": {"dem": {"local_file": {"root": root_name, "path": str(path)}, "unit": "m"}},
        "steps": [{"id": "height", "operator": "band_math", "inputs": {"h": "dem"},
                   "parameters": {"expression": "h", "name": "height", "unit": "m"}},
                  {"id": "summary", "operator": "polygon_stats", "inputs": {"raster": "height"}}],
        "outputs": ["height", "summary"],
    })
    plan = compile_workflow(request, db, roots)
    plan["recipe"] = ELEVATION + "@1"
    plan["scene_ids"] = [scene_id]
    source = plan["sources"]["dem"]["files"][0]
    source["checksum"] = ndsi.checksum(Path(source["path"]))
    plan["key"] = identity(plan)
    return plan


async def resolve(item, db, roots):
    if not item.geometry:
        raise ValueError("Select an AOI first.")
    if item.index_type == ELEVATION:
        plan = await asyncio.to_thread(elevation_plan, db, item.geometry, roots)
        return plan, {"state": "local", "product": "cop-dem-glo-30", "scenes": plan["scene_ids"],
                      "summary": "Local Copernicus DSM covers the selected AOI. Heights in metres (EGM2008)."}
    if not item.start_date or not item.end_date:
        raise ValueError("Select the start and end dates.")
    plan = {"kind": "spectral_index", "recipe": item.index_type + "@1", "index_type": item.index_type,
            "geometry": item.geometry, "start_date": item.start_date, "end_date": item.end_date,
            "max_cloud_cover": item.max_cloud_cover, "composite_mode": item.composite_mode}
    grid = ndsi.metric_grid(item.geometry) if item.index_type == "ndsi" else ndsi.analysis_grid(item.geometry)
    cache = settings.data_dir / "processed" / "workbench-inputs"
    snapshot = cache / "searches" / (identity(plan) + ".json")
    saved = None
    if snapshot.is_file():
        try:
            saved = json.loads(snapshot.read_text())
        except (ValueError, OSError):
            pass
    offline = False
    try:
        # Source discovery is refreshed across runs; a known query can use its
        # verified numeric inputs during an outage without inventing observations.
        groups, labels, summary = await ndsi.discover_scenes(plan)
    except httpx.HTTPError:
        if not saved:
            raise
        groups, labels, summary = saved["groups"], saved["labels"], saved["summary"]
        offline = True
    def count_local():
        use_local_granules(db, cache, groups, grid)
        keys = [cached_window(cache, a, grid) for group in groups.values() for scene in group
                for a in scene["assets"].values()]
        local = {key for p, key in keys if verified(p, key)}
        return sum(key in local for _, key in keys), len(keys), period_coverage(item.geometry, groups, local, grid)
    local, total, rows = await asyncio.to_thread(count_local)
    if offline and local < total:
        raise ValueError("Provider unavailable and the cached numeric inputs are incomplete.")
    if not offline:
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", dir=snapshot.parent, delete=False) as temp:
            json.dump({"groups": groups, "labels": labels, "summary": summary,
                       "checked_at": datetime.now(timezone.utc).isoformat()}, temp)
        Path(temp.name).replace(snapshot)
    plan.update(groups=groups, labels=labels, discovery_summary=summary)
    plan["key"] = identity(plan)
    state = "local" if local == total else "partial" if local else "downloadable"
    evidence = f"{summary} {local}/{total} verified band windows already local."
    if offline:
        evidence += " Provider offline; using the saved scene inventory."
    return plan, {"state": state, "rows": rows, "product": ndsi.COLLECTION, "summary": evidence, "local": local, "required_count": total,
                  "required": [*descriptor(item.index_type)["bands"], "scl"], "periods": list(sorted(groups)),
                  "scenes": [s["id"] for scenes in groups.values() for s in scenes]}
