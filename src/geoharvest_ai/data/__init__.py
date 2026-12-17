"""Spatiotemporal Zarr v3/Xarray cubes, spatial support matching, and upstream sensor QC."""

from geoharvest_ai.data.cube import (
    ANOMALY_VAR_MAP,
    CORE_VARIABLES,
    CUBE_DIMS,
    REQUIRED_UNIT_COORDS,
    compute_standardized_anomalies,
    open_cube_zarr_v3,
    validate_cube_schema,
    write_cube_zarr_v3,
)
from geoharvest_ai.data.synthetic import (
    LADAKH_ELEVATION_BANDS,
    LADAKH_SUBREGIONS,
    build_default_ladakh_spatial_units,
    generate_synthetic_ladakh_cube,
)

__all__ = [
    "ANOMALY_VAR_MAP",
    "CORE_VARIABLES",
    "CUBE_DIMS",
    "LADAKH_ELEVATION_BANDS",
    "LADAKH_SUBREGIONS",
    "REQUIRED_UNIT_COORDS",
    "build_default_ladakh_spatial_units",
    "compute_standardized_anomalies",
    "generate_synthetic_ladakh_cube",
    "open_cube_zarr_v3",
    "validate_cube_schema",
    "write_cube_zarr_v3",
]
