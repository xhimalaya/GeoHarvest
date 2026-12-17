"""Validate the numeric products of both raster producers before publication."""
import hashlib
from pathlib import Path

import numpy as np
import rasterio


def checksum(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def validate_manifest(directory, manifest, recipe):
    grid = manifest["grid"]
    ids = set()
    for output in manifest["outputs"]:
        if output["id"] in ids:
            raise ValueError("Duplicate result ID.")
        ids.add(output["id"])
        if output["kind"] == "statistics":
            if not isinstance(output["statistics"], (list, dict)):
                raise ValueError("Missing statistics.")
            continue
        if output["kind"] != "raster":
            raise ValueError("Unknown workflow output.")
        path = (directory / output["filename"]).resolve()
        if not path.is_relative_to(directory.resolve()) or not path.is_file():
            raise ValueError("Missing managed raster.")
        with rasterio.open(path) as ds:
            if (ds.crs != rasterio.crs.CRS.from_user_input(grid["crs"])
                    or list(ds.transform)[:6] != grid["transform"]
                    or (ds.width, ds.height, ds.count) != (grid["width"], grid["height"], len(output["bands"]))
                    or ds.nodata is None or not np.isnan(ds.nodata)):
                raise ValueError("Output grid or mask disagrees with the result manifest.")
        digest = checksum(path)
        if output.get("sha256", digest) != digest:
            raise ValueError("Published raster checksum mismatch.")
        output["sha256"] = digest
    manifest.update(schema_version=1, recipe=recipe, runtime="local", rasterio_version=rasterio.__version__,
                    gdal_version=rasterio.__gdal_version__)
    return manifest
