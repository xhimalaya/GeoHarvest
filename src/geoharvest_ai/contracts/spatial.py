"""Spatial support matching guards preventing point-vs-zonal validation artifacts."""

from __future__ import annotations

from geoharvest_ai.contracts.schemas import SpatialSupportType

ZONAL_SUPPORT_TYPES: frozenset[SpatialSupportType] = frozenset(
    {"zonal_subbasin", "elevation_band", "gridded_raster"}
)


def check_spatial_support_compatibility(
    obs_support: SpatialSupportType,
    target_support: SpatialSupportType,
    *,
    aggregated_to_target: bool = False,
) -> tuple[bool, str]:
    """Check whether observation spatial support is valid for a target spatial support.

    Strictly rejects validating zonal targets (``zonal_subbasin``, ``elevation_band``,
    ``gridded_raster``) directly against unaggregated ``point_aws`` observations.
    """
    if obs_support == "point_aws" and target_support in ZONAL_SUPPORT_TYPES:
        if not aggregated_to_target:
            return (
                False,
                f"Rejected: cannot validate {target_support!r} target directly against "
                "unaggregated 'point_aws' observation; aggregate or match spatial support first "
                "(aggregated_to_target=True).",
            )
        return (
            True,
            f"Compatible: 'point_aws' observations explicitly aggregated to match "
            f"{target_support!r} target support.",
        )

    if obs_support == target_support:
        return True, f"Compatible: exact spatial support match ({obs_support!r})."

    if aggregated_to_target:
        return (
            True,
            f"Compatible: {obs_support!r} observations explicitly aggregated to match "
            f"{target_support!r} target support.",
        )

    return (
        False,
        f"Rejected: spatial support mismatch between observation ({obs_support!r}) and "
        f"target ({target_support!r}) without explicit aggregation (aggregated_to_target=True).",
    )


__all__ = ["ZONAL_SUPPORT_TYPES", "check_spatial_support_compatibility"]
