"""100% Dynamic FastAPI Router for Third Pole Research, Physics, PostGIS & GeoServer Integration.

Zero hardcoded CSVs, zero hardcoded events, zero hardcoded bounding boxes:
- Dynamic CRUD for Data Sources, Parameters, Governing Equations, Dependency Graph Edges,
  Historical Events, and Ground Stations backed by PostGIS / SQLAlchemy.
- Dynamic multi-source harvesting of any event's spatial/temporal reconstruction windows
  straight into STAC, PostGIS, and GeoServer.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List, Optional
import anyio
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from shapely import wkt as shapely_wkt
from shapely.geometry import Point, box, mapping as shapely_mapping
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.app.dependencies.database import SessionLocal, get_db
from backend.core.discovery.manager import discovery_manager
from backend.core.geoserver.manager import geoserver_manager
from backend.core.jobs.engine import job_engine
from backend.core.sources.gridded_climate import harvest_gridded_climate_to_cog
from backend.core.sources.registry import source_registry
from research.third_pole.models import (
    ResearchDataSource,
    ResearchDependencyEdge,
    ResearchEquation,
    ResearchGroundStation,
    ResearchHistoricalEvent,
    ResearchParameter,
    ensure_postgis_and_research_schema,
)
from research.third_pole.objectives.objective_01.temporal_windows import (
    build_event_reconstruction_schedule,
)
from research.third_pole.physics.atmospheric import diagnose_wind_physical_role
from research.third_pole.physics.dependency_graph import PhysicalDependencyGraph
from research.third_pole.physics.hydrology import diagnose_flash_flood_potential
from research.third_pole.physics.precipitation import (
    partition_precipitation_phase,
    verify_snowfall_ground_truth_label,
)
from research.third_pole.physics.thermodynamics import (
    clausius_clapeyron_slope,
    dewpoint_from_temp_rh,
    psychrometric_wet_bulb_temperature,
    specific_humidity_from_rh,
)
from research.third_pole.schemas import (
    DataSourceSchema,
    DependencyEdgeSchema,
    EquationSchema,
    FlashFloodPhysicsDiagnosticRequest,
    GroundStationSchema,
    HistoricalEventSchema,
    ParameterSchema,
    SnowfallPhysicsDiagnosticRequest,
)

router = APIRouter(prefix="/api/research/third-pole", tags=["Third Pole Dynamic Research Engine"])


class DynamicEventHarvestRequest(BaseModel):
    buffer_deg: float = Field(default=0.15, ge=0.01, le=5.0, description="Buffer around point event if geometry is a POINT")
    window_id: str = Field(default="W07_24H", description="Any reconstruction window ID (W01_180D..W11_AFTER) or 'custom'")
    custom_start_date: Optional[str] = None
    custom_end_date: Optional[str] = None
    satellite_targets: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="Dynamic list of {'provider_id': ..., 'collection': ..., 'limit': ...}",
    )
    climate_variables: List[str] = Field(
        default_factory=list,
        description="Dynamic list of ERA5 / forecast hourly variables to build into a multi-band COG + GeoServer layer",
    )
    workspace: Optional[str] = None


def _ensure_tables(db: Session) -> None:
    ensure_postgis_and_research_schema(db.get_bind())


@router.get("/summary")
def get_dynamic_research_summary(db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Live dynamic summary of registered sources, parameters, causal graph edges, events, and GeoServer state."""
    _ensure_tables(db)
    params = db.query(ResearchParameter).all()
    events = db.query(ResearchHistoricalEvent).all()
    stations = db.query(ResearchGroundStation).count()
    live_sources = [s.source_id for s in source_registry.list_sources()]

    return {
        "database_dialect": db.get_bind().dialect.name,
        "live_harvest_providers": live_sources,
        "counts": {
            "registered_data_sources": db.query(ResearchDataSource).count(),
            "parameters": len(params),
            "dependency_edges": db.query(ResearchDependencyEdge).count(),
            "governing_equations": db.query(ResearchEquation).count(),
            "historical_events": len(events),
            "ground_stations": stations,
        },
        "parameters_by_family": dict(Counter(p.family for p in params)),
        "events_by_type": dict(Counter(e.event_type for e in events)),
    }


# ---------------------------------------------------------------------------
# Dynamic CRUD: Data Sources
# ---------------------------------------------------------------------------
@router.post("/data-sources")
def upsert_data_sources(
    items: List[DataSourceSchema],
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    _ensure_tables(db)
    for item in items:
        db.merge(ResearchDataSource(**item.model_dump()))
    db.commit()
    return {"upserted": len(items)}


@router.get("/data-sources")
def list_data_sources(
    forecast_safe_only: bool = Query(default=False),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    _ensure_tables(db)
    q = db.query(ResearchDataSource)
    if forecast_safe_only:
        q = q.filter(ResearchDataSource.issue_time_forecast_safe.is_(True))
    rows = q.order_by(ResearchDataSource.source_id.asc()).all()
    return {
        "count": len(rows),
        "data_sources": [
            {
                "source_id": r.source_id,
                "name": r.name,
                "provider": r.provider,
                "origin_class": r.origin_class,
                "historical_coverage": r.historical_coverage,
                "temporal_resolution": r.temporal_resolution,
                "spatial_resolution": r.spatial_resolution,
                "access_type": r.access_type,
                "issue_time_forecast_safe": r.issue_time_forecast_safe,
                "official_url": r.official_url,
                "primary_purpose": r.primary_purpose,
                "leakage_notes": r.leakage_notes,
            }
            for r in rows
        ],
    }


# ---------------------------------------------------------------------------
# Dynamic CRUD: Parameters, Equations & Physical Dependency Graph
# ---------------------------------------------------------------------------
@router.post("/parameters")
def upsert_parameters(
    items: List[ParameterSchema],
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    _ensure_tables(db)
    for item in items:
        db.merge(ResearchParameter(**item.model_dump()))
    db.commit()
    return {"upserted": len(items)}


@router.get("/parameters")
def list_parameters(
    family: Optional[str] = Query(default=None),
    priority_tier: Optional[str] = Query(default=None),
    hazard: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    _ensure_tables(db)
    q = db.query(ResearchParameter)
    if family:
        q = q.filter(ResearchParameter.family == family)
    if priority_tier:
        q = q.filter(ResearchParameter.priority_tier == priority_tier)
    rows = q.order_by(ResearchParameter.parameter_id.asc()).all()
    if hazard:
        rows = [r for r in rows if hazard in (r.applicable_hazards or [])]
    return {
        "count": len(rows),
        "parameters": [
            {
                "parameter_id": r.parameter_id,
                "name": r.name,
                "symbol": r.symbol,
                "family": r.family,
                "priority_tier": r.priority_tier,
                "unit": r.unit,
                "valid_min": r.valid_min,
                "valid_max": r.valid_max,
                "primary_source_id": r.primary_source_id,
                "secondary_source_id": r.secondary_source_id,
                "calculation_method": r.calculation_method,
                "temporal_resolution": r.temporal_resolution,
                "spatial_resolution": r.spatial_resolution,
                "uncertainty_level": r.uncertainty_level,
                "snowfall_relevance": r.snowfall_relevance,
                "flash_flood_relevance": r.flash_flood_relevance,
                "applicable_hazards": r.applicable_hazards,
                "is_static": r.is_static,
            }
            for r in rows
        ],
    }


@router.post("/equations")
def upsert_equations(
    items: List[EquationSchema],
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    _ensure_tables(db)
    for item in items:
        db.merge(ResearchEquation(**item.model_dump()))
    db.commit()
    return {"upserted": len(items)}


@router.get("/equations")
def list_equations(db: Session = Depends(get_db)) -> Dict[str, Any]:
    _ensure_tables(db)
    rows = db.query(ResearchEquation).order_by(ResearchEquation.equation_id.asc()).all()
    return {
        "count": len(rows),
        "equations": [
            {
                "equation_id": r.equation_id,
                "name": r.name,
                "domain": r.domain,
                "latex_formula": r.latex_formula,
                "symbolic_expression": r.symbolic_expression,
                "input_parameters": r.input_parameters,
                "output_parameters": r.output_parameters,
                "constraint_mode": r.constraint_mode,
                "physical_interpretation": r.physical_interpretation,
                "ladakh_adaptation_notes": r.ladakh_adaptation_notes,
                "reference_citation": r.reference_citation,
            }
            for r in rows
        ],
    }


@router.post("/dependencies")
def upsert_dependencies(
    items: List[DependencyEdgeSchema],
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    _ensure_tables(db)
    for item in items:
        db.merge(ResearchDependencyEdge(**item.model_dump()))
    db.commit()
    return {"upserted": len(items)}


@router.get("/dependency-graph")
def query_dynamic_dependency_graph(
    hazard: Optional[str] = Query(default=None),
    priority_only: bool = Query(default=False),
    source_param_id: Optional[str] = Query(default=None),
    target_param_id: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    _ensure_tables(db)
    graph = PhysicalDependencyGraph.from_db(db)
    if source_param_id and target_param_id:
        try:
            paths = graph.find_causal_paths(source_param_id, target_param_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {
            "source_param_id": source_param_id,
            "target_param_id": target_param_id,
            "path_count": len(paths),
            "causal_paths": paths,
        }
    if hazard:
        return graph.subgraph_for_hazard(hazard=hazard, priority_only=priority_only)
    node_ids, edge_pairs = graph.to_adjacency_index()
    return {
        "node_count": len(node_ids),
        "edge_count": len(graph.edges),
        "edges": [
            {
                "dependency_id": e.dependency_id,
                "source_param_id": e.source_param_id,
                "target_param_id": e.target_param_id,
                "interaction_type": e.interaction_type,
                "physical_mechanism": e.physical_mechanism,
                "regime_condition": e.regime_condition,
                "equation_id": e.equation_id,
                "hazard_scope": list(e.hazard_scope),
                "characteristic_lag": e.characteristic_lag,
            }
            for e in graph.edges
        ],
        "gnn_edge_index": edge_pairs,
    }


@router.get("/parameters/{parameter_id}/knowledge-card")
def get_parameter_knowledge_card(parameter_id: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    _ensure_tables(db)
    graph = PhysicalDependencyGraph.from_db(db)
    try:
        return graph.build_agent_knowledge_card(parameter_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"Unknown parameter_id: {parameter_id}") from exc


# ---------------------------------------------------------------------------
# Dynamic CRUD: Historical Events & Ground Stations (+ PostGIS -> GeoServer Sync)
# ---------------------------------------------------------------------------
@router.post("/events")
async def upsert_historical_events(
    items: List[HistoricalEventSchema],
    publish_to_geoserver: bool = Query(default=True),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Dynamically insert/update historical events into PostGIS/SQLite and publish vector layer to GeoServer."""
    _ensure_tables(db)
    for ev in items:
        geom_obj = shapely_wkt.loads(ev.geometry)
        minx, miny, maxx, maxy = geom_obj.bounds
        ev_dict = ev.model_dump()
        ev_dict["geometry_wkt"] = geom_obj.wkt
        ev_dict["geometry_geojson"] = dict(shapely_mapping(geom_obj))
        ev_dict["min_lon"] = float(minx)
        ev_dict["min_lat"] = float(miny)
        ev_dict["max_lon"] = float(maxx)
        ev_dict["max_lat"] = float(maxy)
        db.merge(ResearchHistoricalEvent(**ev_dict))
    db.commit()

    gs_layer = None
    if publish_to_geoserver and db.get_bind().dialect.name == "postgresql":
        def _pub():
            s2 = SessionLocal()
            try:
                st = geoserver_manager.check_status_sync(timeout=3.0)
                if not st.get("online"):
                    return None
                return geoserver_manager.publish_postgis_table_sync(
                    table_name=ResearchHistoricalEvent.__tablename__,
                    db=s2,
                    title="Historical Environmental Events",
                )
            except Exception:
                return None
            finally:
                s2.close()

        gs_layer = await anyio.to_thread.run_sync(_pub)

    return {"upserted": len(items), "geoserver_vector_layer": gs_layer}


@router.get("/events")
def list_historical_events(
    event_type: Optional[str] = Query(default=None),
    district: Optional[str] = Query(default=None),
    verification_status: Optional[str] = Query(default=None),
    bbox: Optional[str] = Query(default=None, description="min_lon,min_lat,max_lon,max_lat"),
    as_geojson: bool = Query(default=False),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    _ensure_tables(db)
    q = db.query(ResearchHistoricalEvent)
    if event_type:
        q = q.filter(ResearchHistoricalEvent.event_type == event_type)
    if district:
        q = q.filter(ResearchHistoricalEvent.district == district)
    if verification_status:
        q = q.filter(ResearchHistoricalEvent.verification_status == verification_status)

    if bbox:
        try:
            min_lon, min_lat, max_lon, max_lat = [float(x) for x in bbox.split(",")]
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="bbox must be 'min_lon,min_lat,max_lon,max_lat'") from exc

        if db.get_bind().dialect.name == "postgresql":
            q = q.filter(
                text("ST_Intersects(geometry, ST_MakeEnvelope(:minx, :miny, :maxx, :maxy, 4326))").bindparams(
                    minx=min_lon, miny=min_lat, maxx=max_lon, maxy=max_lat
                )
            )
        else:
            q = q.filter(
                ResearchHistoricalEvent.max_lon >= min_lon,
                ResearchHistoricalEvent.min_lon <= max_lon,
                ResearchHistoricalEvent.max_lat >= min_lat,
                ResearchHistoricalEvent.min_lat <= max_lat,
            )

    rows = q.order_by(ResearchHistoricalEvent.start_time.asc()).all()
    if as_geojson:
        return {
            "type": "FeatureCollection",
            "count": len(rows),
            "features": [
                {
                    "type": "Feature",
                    "id": r.event_id,
                    "geometry": r.geometry_geojson,
                    "properties": {
                        "event_id": r.event_id,
                        "event_type": r.event_type,
                        "event_subtype": r.event_subtype,
                        "location_name": r.location_name,
                        "district": r.district,
                        "catchment_name": r.catchment_name,
                        "start_time": r.start_time.isoformat() if r.start_time else None,
                        "end_time": r.end_time.isoformat() if r.end_time else None,
                        "elevation": r.elevation,
                        "intensity": r.intensity,
                        "intensity_unit": r.intensity_unit,
                        "trigger": r.trigger,
                        "verification_status": r.verification_status,
                        "source": r.source,
                    },
                }
                for r in rows
            ],
        }
    return {
        "count": len(rows),
        "events": [
            {
                "event_id": r.event_id,
                "event_type": r.event_type,
                "event_subtype": r.event_subtype,
                "location_name": r.location_name,
                "district": r.district,
                "catchment_name": r.catchment_name,
                "start_time": r.start_time.isoformat() if r.start_time else None,
                "end_time": r.end_time.isoformat() if r.end_time else None,
                "time_uncertainty": r.time_uncertainty,
                "latitude": r.latitude,
                "longitude": r.longitude,
                "geometry_wkt": r.geometry_wkt,
                "elevation": r.elevation,
                "intensity": r.intensity,
                "intensity_unit": r.intensity_unit,
                "trigger": r.trigger,
                "ground_station_id": r.ground_station_id,
                "forecast_available": r.forecast_available,
                "source": r.source,
                "verification_status": r.verification_status,
                "confidence_level": r.confidence_level,
            }
            for r in rows
        ],
    }


@router.get("/events/{event_id}/reconstruction-windows")
def get_dynamic_event_windows(event_id: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Compute the 11 multi-scale pre-/during-/post-event windows dynamically for any stored event."""
    _ensure_tables(db)
    row = db.query(ResearchHistoricalEvent).filter(ResearchHistoricalEvent.event_id == event_id).first()
    if not row:
        raise HTTPException(status_code=404, detail=f"Event not found: {event_id}")
    schema_obj = HistoricalEventSchema(
        event_id=row.event_id,
        event_type=row.event_type,
        event_subtype=row.event_subtype,
        location_name=row.location_name,
        district=row.district,
        catchment_name=row.catchment_name,
        start_time=row.start_time,
        end_time=row.end_time,
        time_uncertainty=row.time_uncertainty,
        latitude=row.latitude,
        longitude=row.longitude,
        geometry=row.geometry_wkt,
        elevation=row.elevation,
        intensity=row.intensity,
        intensity_unit=row.intensity_unit,
        trigger=row.trigger,
        ground_station_id=row.ground_station_id,
        forecast_available=row.forecast_available,
        source=row.source,
        source_url=row.source_url,
        verification_status=row.verification_status,
        confidence_level=row.confidence_level,
        notes=row.notes,
    )
    return {
        "event_id": row.event_id,
        "event_type": row.event_type,
        "location_name": row.location_name,
        "windows": build_event_reconstruction_schedule(schema_obj),
    }


@router.post("/events/{event_id}/harvest")
async def harvest_dynamic_event_data_to_geoserver(
    event_id: str,
    req: DynamicEventHarvestRequest,
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Dynamically harvest multi-source satellite + climate data for any stored event and publish to GeoServer."""
    _ensure_tables(db)
    row = db.query(ResearchHistoricalEvent).filter(ResearchHistoricalEvent.event_id == event_id).first()
    if not row:
        raise HTTPException(status_code=404, detail=f"Event not found: {event_id}")

    geom_obj = shapely_wkt.loads(row.geometry_wkt)
    if geom_obj.geom_type == "Point":
        minx, miny, maxx, maxy = (
            row.longitude - req.buffer_deg,
            row.latitude - req.buffer_deg,
            row.longitude + req.buffer_deg,
            row.latitude + req.buffer_deg,
        )
        aoi_poly = box(minx, miny, maxx, maxy)
    else:
        minx, miny, maxx, maxy = geom_obj.bounds
        aoi_poly = geom_obj
    bounds = [float(minx), float(miny), float(maxx), float(maxy)]
    aoi_geojson = dict(shapely_mapping(aoi_poly))

    if req.window_id == "custom" and req.custom_start_date and req.custom_end_date:
        s_date, e_date = req.custom_start_date[:10], req.custom_end_date[:10]
    else:
        ev_schema = HistoricalEventSchema(
            event_id=row.event_id,
            event_type=row.event_type,
            event_subtype=row.event_subtype,
            location_name=row.location_name,
            district=row.district,
            catchment_name=row.catchment_name,
            start_time=row.start_time,
            end_time=row.end_time,
            time_uncertainty=row.time_uncertainty,
            latitude=row.latitude,
            longitude=row.longitude,
            geometry=row.geometry_wkt,
            trigger=row.trigger,
            source=row.source,
        )
        windows = {w["window_id"]: w for w in build_event_reconstruction_schedule(ev_schema)}
        chosen = windows.get(req.window_id)
        if not chosen:
            raise HTTPException(status_code=400, detail=f"Unknown window_id '{req.window_id}'")
        s_date = str(chosen["start_utc"])[:10]
        e_date = str(chosen["end_utc"])[:10]

    satellite_jobs = []
    for target in req.satellite_targets:
        prov_id = target.get("provider_id")
        coll = target.get("collection")
        if not prov_id or not coll:
            continue
        scenes = await discovery_manager.search(
            provider_id=prov_id,
            collection=coll,
            start_date=s_date,
            end_date=e_date,
            aoi=aoi_geojson,
            bbox=bounds,
            max_cloud_cover=target.get("max_cloud_cover"),
            limit=int(target.get("limit") or 5),
        )
        if scenes:
            job = job_engine.create_harvest_job(
                name=f"Event_{row.event_id}_{coll}",
                scenes=scenes,
                selected_bands=list(target.get("selected_bands") or []),
                db=db,
                aoi=aoi_geojson,
                allow_reproject=True,
            )
            satellite_jobs.append({"job_id": job.id, "provider_id": prov_id, "collection": coll, "scenes": len(scenes)})

    climate_layer = None
    if req.climate_variables:
        climate_layer = await harvest_gridded_climate_to_cog(
            aoi=aoi_geojson,
            bbox=bounds,
            start_date=s_date,
            end_date=e_date,
            hourly_variables=req.climate_variables,
            db=db,
            collection_id=f"event_{row.event_id.lower()}",
            workspace=req.workspace,
            publish_to_geoserver=True,
        )

    return {
        "event_id": row.event_id,
        "bbox": bounds,
        "start_date": s_date,
        "end_date": e_date,
        "satellite_jobs": satellite_jobs,
        "climate_geoserver_layer": climate_layer,
    }


@router.post("/stations")
async def upsert_ground_stations(
    items: List[GroundStationSchema],
    publish_to_geoserver: bool = Query(default=True),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Dynamically register ground stations in PostGIS/SQLite and publish vector layer to GeoServer."""
    _ensure_tables(db)
    for stn in items:
        data = stn.model_dump()
        if stn.latitude is not None and stn.longitude is not None:
            data["geometry"] = Point(stn.longitude, stn.latitude).wkt
        db.merge(ResearchGroundStation(**data))
    db.commit()

    gs_layer = None
    if publish_to_geoserver and db.get_bind().dialect.name == "postgresql":
        def _pub():
            s2 = SessionLocal()
            try:
                if not geoserver_manager.check_status_sync(timeout=3.0).get("online"):
                    return None
                return geoserver_manager.publish_postgis_table_sync(
                    table_name=ResearchGroundStation.__tablename__,
                    db=s2,
                    title="Ground Observation Stations",
                )
            except Exception:
                return None
            finally:
                s2.close()

        gs_layer = await anyio.to_thread.run_sync(_pub)

    return {"upserted": len(items), "geoserver_vector_layer": gs_layer}


# ---------------------------------------------------------------------------
# Pure Dynamic Physics Evaluators (All Parameters Supplied Dynamically)
# ---------------------------------------------------------------------------
@router.post("/physics/diagnose-snowfall")
def diagnose_snowfall_physics(req: SnowfallPhysicsDiagnosticRequest) -> Dict[str, Any]:
    q_spec = float(specific_humidity_from_rh(req.temp_c, req.rh_percent, req.pressure_hpa, over_ice_below_freezing=True))
    t_dew = float(dewpoint_from_temp_rh(req.temp_c, max(req.rh_percent, 0.1)))
    t_wet = float(psychrometric_wet_bulb_temperature(req.temp_c, max(req.rh_percent, 0.1), req.pressure_hpa))
    wind_diag = diagnose_wind_physical_role(
        wind_speed_ms=req.wind_speed_ms,
        wind_dir_deg=req.wind_dir_deg,
        specific_humidity_kgkg=q_spec,
        temp_c=req.temp_c,
        pressure_hpa=req.pressure_hpa,
        slope_deg=req.slope_deg,
        aspect_deg=req.aspect_deg,
        moisture_convergence=req.moisture_convergence,
    )
    phase_split = partition_precipitation_phase(
        total_precip_mm_h=req.total_precip_mm_h,
        temp_c=req.temp_c,
        rh_percent=req.rh_percent,
        pressure_hpa=req.pressure_hpa,
    )
    label_check = verify_snowfall_ground_truth_label(
        measured_precip_mm_h=req.total_precip_mm_h,
        snow_depth_change_cm_h=req.snow_depth_change_cm_h,
        wind_speed_ms=req.wind_speed_ms,
        temp_c=req.temp_c,
        rh_percent=req.rh_percent,
        pressure_hpa=req.pressure_hpa,
        moisture_convergence=req.moisture_convergence,
    )
    return {
        "thermodynamics": {
            "specific_humidity_kgkg": q_spec,
            "dewpoint_c": t_dew,
            "wet_bulb_c": t_wet,
            "clausius_clapeyron_liquid_hpa_k": float(clausius_clapeyron_slope(req.temp_c, over_ice=False)),
            "clausius_clapeyron_ice_hpa_k": float(clausius_clapeyron_slope(req.temp_c, over_ice=True)),
        },
        "wind_and_terrain_transport": wind_diag,
        "precipitation_partitioning": {
            "p_snow_probability": float(phase_split["p_snow_prob"]),
            "p_solid_mm_h": float(phase_split["p_solid_mm_h"]),
            "p_liquid_mm_h": float(phase_split["p_liquid_mm_h"]),
        },
        "label_verification": label_check,
    }


@router.post("/physics/diagnose-flash-flood")
def diagnose_flash_flood_physics(req: FlashFloodPhysicsDiagnosticRequest) -> Dict[str, Any]:
    return diagnose_flash_flood_potential(
        liquid_rain_mm_h=req.liquid_rain_mm_h,
        snowmelt_mm_h=req.snowmelt_mm_h,
        soil_saturation_frac=req.soil_saturation_frac,
        k_sat_mm_h=req.k_sat_mm_h,
        slope_deg=req.slope_deg,
        drainage_area_km2=req.drainage_area_km2,
        q_current_m3s=req.q_current_m3s,
        q_previous_m3s=req.q_previous_m3s,
        dt_hours=req.dt_hours,
        flood_threshold_m3s=req.flood_threshold_m3s,
        frozen_ground=req.frozen_ground,
    )
