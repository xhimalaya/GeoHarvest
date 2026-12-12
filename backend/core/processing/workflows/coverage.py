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


def materialize(cache, scene, grid):
    """Range-read only missing pixels of the source granule for this analysis grid."""
    assets = {}
    records = []
    for band, remote in scene["assets"].items():
        path, key = cached_window(cache, remote, grid)
        with locked(path.with_suffix(".lock")):
            record = verified(path, key)
            if record is None:
                with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_TIMEOUT="30", GDAL_HTTP_MAX_RETRY="2"):
                    values = ndsi.read_band(remote, grid)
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
