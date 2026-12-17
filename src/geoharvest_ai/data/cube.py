"""Canonical Zarr v3 spatiotemporal data cube I/O and anti-leakage climatology anomalies."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

CUBE_DIMS: tuple[str, str] = ("time", "unit_id")

REQUIRED_UNIT_COORDS: tuple[str, ...] = (
    "subregion",
    "basin",
    "elev_low_m",
    "elev_high_m",
    "area_km2",
    "centroid_lat",
    "centroid_lon",
)

CORE_VARIABLES: tuple[str, ...] = (
    "snow_cover_pct",
    "lst_c",
    "air_temp_c",
    "precip_mm",
    "solar_rad_wm2",
    "wind_ms",
    "rh_pct",
    "soil_moisture",
    "ndsi",
    "cloud_fraction",
    "sar_wet_snow",
    "seas5_snow_anom",
    "nao_index",
    "enso_index",
    "wd_index",
)

ANOMALY_VAR_MAP: dict[str, str] = {
    "snow_cover_pct": "snow_cover_anomaly",
    "lst_c": "lst_anomaly",
}


def validate_cube_schema(ds: xr.Dataset) -> None:
    """Validate that ``ds`` conforms to the canonical GeoHarvest AI cube schema."""
    missing_dims = [dim for dim in CUBE_DIMS if dim not in ds.dims]
    if missing_dims:
        raise ValueError(f"Cube is missing required dimensions: {missing_dims}")

    if ds.sizes["time"] < 1 or ds.sizes["unit_id"] < 1:
        raise ValueError(
            f"Cube dimensions must be non-empty, got sizes: "
            f"time={ds.sizes['time']}, unit_id={ds.sizes['unit_id']}"
        )

    for dim in CUBE_DIMS:
        if dim not in ds.coords:
            raise ValueError(f"Cube is missing coordinate for dimension {dim!r}")

    time_coord = ds.coords["time"]
    if not np.issubdtype(time_coord.dtype, np.datetime64):
        raise ValueError(f"'time' coordinate must be datetime64, got {time_coord.dtype}")
    time_index = pd.DatetimeIndex(time_coord.values)
    if not time_index.is_monotonic_increasing:
        raise ValueError("'time' coordinate must be monotonically increasing")
    if not bool(time_index.is_month_start.all()):
        raise ValueError("'time' coordinate timestamps must be month-start (MS)")

    unit_values = ds.coords["unit_id"].values
    if not all(isinstance(val, (str, np.str_)) and str(val) for val in unit_values):
        raise ValueError("'unit_id' coordinate values must be non-empty strings")

    missing_coords = [c for c in REQUIRED_UNIT_COORDS if c not in ds.coords]
    if missing_coords:
        raise ValueError(f"Cube is missing required unit coordinates: {missing_coords}")
    for coord_name in REQUIRED_UNIT_COORDS:
        if ds.coords[coord_name].dims != ("unit_id",):
            raise ValueError(
                f"Coordinate {coord_name!r} must have dims ('unit_id',), "
                f"got {ds.coords[coord_name].dims}"
            )

    missing_vars = [v for v in CORE_VARIABLES if v not in ds.data_vars]
    if missing_vars:
        raise ValueError(f"Cube is missing required core variables: {missing_vars}")
    for var_name in CORE_VARIABLES:
        if ds[var_name].dims != CUBE_DIMS:
            raise ValueError(
                f"Variable {var_name!r} must have dims {CUBE_DIMS}, got {ds[var_name].dims}"
            )


def _validate_chunks(ds: xr.Dataset, chunks: dict[str, int]) -> None:
    """Validate chunk dimension keys and ensure all chunk sizes are positive integers."""
    if not chunks:
        raise ValueError("chunks mapping, when provided, must not be empty")
    for dim, size in chunks.items():
        if dim not in ds.dims:
            raise ValueError(f"Chunk dimension {dim!r} is not in dataset dims {tuple(ds.dims)}")
        if isinstance(size, bool) or not isinstance(size, int) or size < 1:
            raise ValueError(f"Chunk size for {dim!r} must be an integer >= 1, got {size!r}")


def _clear_zarr_chunk_encoding(ds: xr.Dataset) -> xr.Dataset:
    """Return a shallow copy with stale chunk/shard encodings cleared before Zarr v3 write."""
    clean = ds.copy(deep=False)
    for name in list(clean.data_vars) + list(clean.coords):
        encoding = dict(clean[name].encoding)
        encoding.pop("chunks", None)
        encoding.pop("shards", None)
        clean[name].encoding = encoding
    return clean


def write_cube_zarr_v3(
    ds: xr.Dataset,
    path: Path | str,
    *,
    chunks: dict[str, int] | None = None,
) -> Path:
    """Validate and write a canonical GeoHarvest AI cube strictly in Zarr v3 format."""
    validate_cube_schema(ds)

    ds_to_write = _clear_zarr_chunk_encoding(ds)
    if chunks is not None:
        _validate_chunks(ds_to_write, chunks)
        ds_to_write = ds_to_write.chunk(chunks)

    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ds_to_write.to_zarr(out_path, mode="w", zarr_format=3, consolidated=False)
    return out_path


def open_cube_zarr_v3(path: Path | str) -> xr.Dataset:
    """Open a Zarr v3 GeoHarvest AI cube lazily (Dask-backed, non-consolidated) and validate it."""
    ds = xr.open_zarr(Path(path), consolidated=False, chunks={})
    validate_cube_schema(ds)
    return ds


def compute_standardized_anomalies(
    ds: xr.Dataset,
    fit_end_date: str | date | pd.Timestamp,
    variables: Sequence[str] = ("snow_cover_pct", "lst_c"),
) -> xr.Dataset:
    """Compute monthly standardized anomalies fitting climatology strictly on ``time <= fit_end``.

    Climatology mean and standard deviation per calendar month are estimated exclusively from
    timestamps ``<= fit_end_date`` to guarantee zero temporal look-ahead leakage.
    """
    cutoff = pd.Timestamp(fit_end_date)
    train = ds.sel(time=slice(None, cutoff))
    if train.sizes["time"] < 1:
        raise ValueError(f"No timestamps <= fit_end_date ({cutoff.date().isoformat()}) in cube")

    months = ds["time"].dt.month
    all_months = np.arange(1, 13, dtype=np.int64)
    anomaly_vars: dict[str, xr.DataArray] = {}

    for var_name in variables:
        if var_name not in ds.data_vars:
            raise KeyError(f"Variable {var_name!r} not found in cube")

        train_var = train[var_name].astype("float64")
        grouped = train_var.groupby("time.month")
        clim_mean = grouped.mean(dim="time", skipna=True)
        clim_std = grouped.std(dim="time", skipna=True)

        # If fit window spans < 12 distinct calendar months, fill missing months from train overall
        if clim_mean.sizes["month"] < 12:
            fallback_mean = train_var.mean(dim="time", skipna=True)
            fallback_std = train_var.std(dim="time", skipna=True)
            clim_mean = clim_mean.reindex(month=all_months).fillna(fallback_mean)
            clim_std = clim_std.reindex(month=all_months).fillna(fallback_std)

        safe_std = clim_std.where(clim_std > 1e-6, 1.0).fillna(1.0)

        mean_aligned = clim_mean.sel(month=months).drop_vars("month")
        std_aligned = safe_std.sel(month=months).drop_vars("month")

        anom = (ds[var_name].astype("float64") - mean_aligned) / std_aligned
        out_name = ANOMALY_VAR_MAP.get(var_name, f"{var_name}_anomaly")
        anom.name = out_name
        anomaly_vars[out_name] = anom

    return xr.Dataset(
        data_vars=anomaly_vars,
        coords=ds.coords,
        attrs={
            "fit_end_date": cutoff.date().isoformat(),
            "source_variables": list(variables),
        },
    )


__all__ = [
    "ANOMALY_VAR_MAP",
    "CORE_VARIABLES",
    "CUBE_DIMS",
    "REQUIRED_UNIT_COORDS",
    "compute_standardized_anomalies",
    "open_cube_zarr_v3",
    "validate_cube_schema",
    "write_cube_zarr_v3",
]
