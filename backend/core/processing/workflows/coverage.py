"""Verified, reusable numeric AOI windows from versioned Sentinel COG assets."""
from contextlib import contextmanager
import fcntl
import json
from pathlib import Path
import tempfile

import numpy as np
import rasterio

from backend.core.processing.workflows.plan import identity
from backend.core.processing.workflows import ndsi


@contextmanager
def locked(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def asset_key(asset, grid):
    return identity({"asset": asset, "grid": grid, "decoder": "sentinel-surface-reflectance@1"})


def verified(path, expected_key):
    record = path.with_suffix(".json")
    if not record.is_file() or not path.is_file():
        return None
    try:
        entry = json.loads(record.read_text())
        if entry["key"] == expected_key and entry["sha256"] == ndsi.checksum(path):
            return entry
    except (OSError, ValueError, KeyError):
        pass
    return None


def cached_window(root, asset, grid):
    key = asset_key(asset, grid)
    return root / key[:2] / (key + ".tif"), key


def materialize(cache, scene, grid, originals=None):
    """Range-read only missing pixels of the source granule for this analysis grid."""
    assets = {}
    records = []
    for band, remote in scene["assets"].items():
        path, key = cached_window(cache, remote, grid)
        with locked(path.with_suffix(".lock")):
            record = verified(path, key)
            if record is None:
                with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_TIMEOUT="30", GDAL_HTTP_MAX_RETRY="2"):
                    source = {**remote, "href": str(originals[band])} if originals else remote
                    values = ndsi.read_band(source, grid)
                with tempfile.TemporaryDirectory(dir=path.parent) as temp_dir:
                    pending = Path(temp_dir) / "window.tif"
                    with rasterio.open(pending, "w", driver="GTiff", height=grid["height"], width=grid["width"],
                                       count=1, crs=grid["crs"], transform=rasterio.Affine(*grid["transform"]),
                                       dtype="float32", nodata=np.nan, compress="DEFLATE") as dst:
                        dst.write(values.astype("float32", copy=False), 1)
                    # Publish the data and then its verified metadata while holding the band lock.
                    pending.replace(path)
                record = {"key": key, "sha256": ndsi.checksum(path), "scene": scene["id"], "band": band,
                          "source": remote["href"], "source_checksum": remote.get("checksum"), "grid": grid}
                with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as metadata:
                    json.dump(record, metadata)
                Path(metadata.name).replace(path.with_suffix(".json"))
        assets[band] = {"href": str(path), "nodata": np.nan, "scale": 1, "offset": 0}
        records.append({"id": key, "band": band, "checksum": record["sha256"], "scene": scene["id"]})
    return {**scene, "assets": assets}, records


def use_local_granules(db, cache, groups, grid):
    """Reuse catalogue originals only when their bytes match the provider revision."""
    from backend.app.models.models import Asset, Dataset
    scenes = [s for group in groups.values() for s in group]
    urls = {a["href"] for s in scenes for a in s["assets"].values()}
    rows = (db.query(Asset.url, Asset.local_path).join(Dataset)
            .filter(Dataset.collection == ndsi.COLLECTION, Asset.url.in_(urls), Asset.local_path.isnot(None),
                    Asset.asset_type != "derived").all())
    paths = {url: Path(path) for url, path in rows}
    for scene in scenes:
        for band, asset in scene["assets"].items():
            path = paths.get(asset["href"])
            if not path or not path.is_file():
                continue
            target, key = cached_window(cache, asset, grid)
            if verified(target, key):
                continue
            provider_hash = asset.get("checksum") or ""
            if (len(provider_hash) == 68 and provider_hash.startswith("1220")
                    and ndsi.checksum(path) == provider_hash[4:]):
                materialize(cache, {**scene, "assets": {band: asset}}, grid, {band: path})


def register_inputs(db, cache, manifest, groups):
    """Record the remote original, verified local window and their lineage together."""
    from sqlalchemy.dialects.postgresql import insert as postgres_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert
    from backend.app.models.models import Asset, AssetLineage, Dataset

    insert = sqlite_insert if db.bind.dialect.name == "sqlite" else postgres_insert
    scenes = {s["id"]: s for rows in groups.values() for s in rows}
    records = {r["id"]: r for o in manifest["outputs"] for r in o.get("inputs", [])}
    for key, record in records.items():
        scene = scenes[record["scene"]]
        band = record["band"]
        source = scene["assets"][band]
        dataset_id = identity([ndsi.COLLECTION, scene["id"]])
        source_id = identity([dataset_id, band, source.get("checksum"), source["href"]])
        path = cache / key[:2] / (key + ".tif")
        db.execute(insert(Dataset).values(id=dataset_id, collection=ndsi.COLLECTION, dataset_id=scene["id"],
                   provider_id="aws-earthsearch", cloud_cover=scene["cloud"],
                   dataset_metadata={"rights": "Copernicus Sentinel data", "date": scene["day"]})
                   .on_conflict_do_nothing(index_elements=["id"]))
        db.execute(insert(Asset).values(id=source_id, dataset_id=dataset_id, asset_name=band,
                   url=source["href"], band=band, checksum=source.get("checksum"), size=source.get("size"),
                   asset_type="remote", status="available").on_conflict_do_nothing(index_elements=["id"]))
        db.execute(insert(Asset).values(id=key, dataset_id=dataset_id, asset_name=band + " AOI window",
                   url=source["href"], local_path=str(path), band=band, checksum=record["checksum"],
                   size=path.stat().st_size, asset_type="derived", parent_asset_id=source_id, status="processed")
                   .on_conflict_do_nothing(index_elements=["id"]))
        db.execute(insert(AssetLineage).values(id=identity([source_id, key]), source_asset_id=source_id,
                   derived_asset_id=key, operation="calibrate_and_align", recipe_id=manifest.get("recipe"),
                   metadata_info={"grid": manifest["grid"], "scale": source["scale"], "offset": source["offset"]})
                   .on_conflict_do_nothing(index_elements=["id"]))


def period_coverage(geometry, groups, local, grid):
    """Calculate potential footprint support separately from observed QA-valid cells."""
    from pyproj import Transformer
    from shapely.geometry import shape
    from shapely.ops import transform, unary_union

    aoi = shape(geometry)
    lon, lat = aoi.centroid.coords[0]
    project = Transformer.from_crs("EPSG:4326", f"+proj=laea +lat_0={lat} +lon_0={lon} +datum=WGS84",
                                   always_xy=True).transform
    region = transform(project, aoi)
    rows = []
    for period, scenes in sorted(groups.items()):
        footprints = [transform(project, shape(s["footprint"])) for s in scenes if s.get("footprint")]
        fraction = None
        if len(footprints) == len(scenes):
            fraction = min(1.0, region.intersection(unary_union(footprints)).area / region.area)
        for band in scenes[0]["assets"]:
            rows.append({"period": period, "band": band, "candidate_scenes": len(scenes),
                         "local_windows": sum(asset_key(s["assets"][band], grid) in local for s in scenes),
                         "footprint_fraction": fraction, "qa_valid_fraction": None})
    return rows
