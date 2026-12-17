"""Validated computational graph templates for the 5 competing scientific pathways."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field

from geoharvest_ai.knowledge.ontology import PhysicalKnowledgeGraph

if TYPE_CHECKING:
    from geoharvest_ai.causal.pcmci_runner import CausalDiscoveryArtifact

PathwayName = Literal[
    "climatology",
    "thermodynamic",
    "atmospheric",
    "satellite",
    "dynamical_seas5",
]


@dataclass(frozen=True)
class _PathwaySpec:
    pathway_name: PathwayName
    description: str
    required_neurons: tuple[str, ...]
    input_variables: tuple[str, ...]
    fallback_variables: tuple[str, ...]
    physical_constraints: tuple[str, ...]


class ExpertGraphTemplate(BaseModel):
    """Immutable, ontology-validated blueprint for a Phase 3 competing scientific expert."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    pathway_name: PathwayName
    description: str = Field(min_length=1)
    required_neurons: list[str] = Field(min_length=1)
    input_variables: list[str] = Field(min_length=1)
    fallback_variables: list[str] = Field(default_factory=list)
    default_lags_months: dict[str, list[int]] = Field(default_factory=dict)
    regime_lags_by_subregion_season: dict[str, dict[str, list[int]]] = Field(default_factory=dict)
    physical_constraints: list[str] = Field(default_factory=list)


_PATHWAY_SPECS: tuple[_PathwaySpec, ...] = (
    _PathwaySpec(
        pathway_name="climatology",
        description=(
            "Expanding-window seasonal climatology, damped persistence, and anomaly reference "
            "baseline strictly fit on t <= t_issue."
        ),
        required_neurons=("sensor_qc",),
        input_variables=("snow_cover_pct", "lst_c"),
        fallback_variables=(),
        physical_constraints=(
            "strict_temporal_climatology_fit_t_le_t_issue",
            "snow_cover_pct_in_0_100",
            "lst_c_in_minus75_70",
        ),
    ),
    _PathwaySpec(
        pathway_name="thermodynamic",
        description=(
            "Surface energy balance, lapse-rate temperature-elevation coupling, degree-day melt, "
            "and snow-albedo radiative feedback pathway."
        ),
        required_neurons=("sensor_qc", "thermodynamic_state"),
        input_variables=(
            "air_temp_c",
            "lst_c",
            "solar_rad_wm2",
            "soil_moisture",
            "snow_cover_pct",
        ),
        fallback_variables=(),
        physical_constraints=(
            "elevation_lapse_rate_cooling",
            "snow_albedo_cooling_negative_sign",
            "solar_rad_wm2_exogenous_driver",
            "snow_cover_pct_in_0_100",
        ),
    ),
    _PathwaySpec(
        pathway_name="atmospheric",
        description=(
            "Synoptic Western Disturbance, NAO/ENSO teleconnections, moisture flux, and "
            "wind-sublimation atmospheric pathway."
        ),
        required_neurons=("sensor_qc", "atmospheric_teleconnection"),
        input_variables=(
            "wd_index",
            "nao_index",
            "enso_index",
            "precip_mm",
            "rh_pct",
            "wind_ms",
        ),
        fallback_variables=(),
        physical_constraints=(
            "exogenous_teleconnection_drivers_no_reverse_edges",
            "wd_precip_positive_snow_accumulation",
            "precip_mm_non_negative",
        ),
    ),
    _PathwaySpec(
        pathway_name="satellite",
        description=(
            "Multi-sensor Earth-observation pathway fusing optical NDSI and LST with cloud-aware "
            "modality dropout and all-weather microwave SAR wet-snow fallback."
        ),
        required_neurons=("sensor_qc", "cryosphere_optical_sar"),
        input_variables=(
            "ndsi",
            "cloud_fraction",
            "lst_c",
            "snow_cover_pct",
        ),
        fallback_variables=("sar_wet_snow",),
        physical_constraints=(
            "cloud_aware_optical_modality_dropout",
            "sar_wet_snow_all_weather_fallback",
            "ndsi_in_minus1_1",
            "spatial_support_matched_validation",
        ),
    ),
    _PathwaySpec(
        pathway_name="dynamical_seas5",
        description=(
            "Bias-corrected and elevation-calibrated ECMWF SEAS5 dynamical seasonal snow anomaly "
            "forecast pathway."
        ),
        required_neurons=("sensor_qc", "atmospheric_teleconnection"),
        input_variables=(
            "seas5_snow_anom",
            "wd_index",
            "snow_cover_pct",
        ),
        fallback_variables=("precip_mm",),
        physical_constraints=(
            "seas5_snow_anom_exogenous_prior",
            "strict_lead_time_alignment",
            "snow_cover_pct_in_0_100",
        ),
    ),
)


def _derive_default_lags(
    kg: PhysicalKnowledgeGraph,
    variables: tuple[str, ...],
    targets: tuple[str, ...] = ("snow_cover_pct", "lst_c"),
) -> dict[str, list[int]]:
    """Derive ontology-backed default lag lists for each input variable."""
    default_lags: dict[str, list[int]] = {}
    for var_name in variables:
        lags: set[int] = set()
        for target in targets:
            edge = kg.get_edge(var_name, target)
            if edge is not None:
                lags.update(edge.allowed_lags_months)
        if not lags:
            for edge in kg.config.edges:
                if edge.source == var_name:
                    lags.update(edge.allowed_lags_months)
        default_lags[var_name] = sorted(lags) if lags else [1]
    return default_lags


def build_pathway_templates(
    kg: PhysicalKnowledgeGraph,
    causal_artifact: CausalDiscoveryArtifact | None = None,
) -> dict[str, ExpertGraphTemplate]:
    """Construct validated ``ExpertGraphTemplate`` blueprints for all 5 scientific pathways.

    Every variable is validated against ``kg``. When ``causal_artifact`` is supplied,
    ``regime_lags_by_subregion_season`` is enriched with statistically significant discovered
    causal lags per ``"{subregion}:{season}"``, falling back cleanly to ontology lags otherwise.
    """
    templates: dict[str, ExpertGraphTemplate] = {}

    for spec in _PATHWAY_SPECS:
        for var_name in spec.input_variables + spec.fallback_variables:
            kg.get_node(var_name)

        default_lags = _derive_default_lags(kg, spec.input_variables)
        regime_lags: dict[str, dict[str, list[int]]] = {}

        if causal_artifact is not None:
            pathway_var_set = set(spec.input_variables) | set(spec.fallback_variables)
            target_set = set(causal_artifact.target_vars)
            for regime in causal_artifact.regimes:
                regime_key = f"{regime.subregion}:{regime.season}"
                discovered_map: dict[str, set[int]] = {}
                for edge in regime.edges:
                    if edge.source in pathway_var_set and edge.target in target_set:
                        discovered_map.setdefault(edge.source, set()).add(edge.lag_months)
                if discovered_map:
                    regime_lags[regime_key] = {
                        src: sorted(lags) for src, lags in sorted(discovered_map.items())
                    }
                else:
                    regime_lags[regime_key] = {
                        var_name: list(lags) for var_name, lags in default_lags.items()
                    }

        template = ExpertGraphTemplate(
            pathway_name=spec.pathway_name,
            description=spec.description,
            required_neurons=list(spec.required_neurons),
            input_variables=list(spec.input_variables),
            fallback_variables=list(spec.fallback_variables),
            default_lags_months=default_lags,
            regime_lags_by_subregion_season=regime_lags,
            physical_constraints=list(spec.physical_constraints),
        )
        templates[spec.pathway_name] = template

    return templates


__all__ = ["ExpertGraphTemplate", "PathwayName", "build_pathway_templates"]
