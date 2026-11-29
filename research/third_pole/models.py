"""Dual-Layer PostGIS + SQLite SQLAlchemy 2.0 ORM Models for Objective 1 Registries.

When connected to PostgreSQL/PostGIS (`docker-compose.yml` uses `postgis/postgis:16-3.4-alpine`),
`PostGISOrWKTGeometry` compiles to native `geometry(Geometry, 4326)` and `ensure_postgis_extension`
activates PostGIS + GiST spatial indexing. When connected to local SQLite (`data/geoharvest.db`
or isolated pytest databases), it seamlessly falls back to validated EWKT `TEXT` alongside
GeoJSON and indexed bounding-box columns (`min_lon`, `min_lat`, `max_lon`, `max_lat`).
"""

from __future__ import annotations

import datetime
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    JSON,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import relationship
from sqlalchemy.types import TypeDecorator, UserDefinedType

from backend.app.dependencies.database import Base


class NativePostGISGeometry(UserDefinedType):
    """Compiles to native PostGIS `geometry(Geometry, 4326)` DDL column type."""

    cache_ok = True

    def __init__(self, geom_type: str = "Geometry", srid: int = 4326) -> None:
        self.geom_type = geom_type
        self.srid = srid

    def get_col_spec(self, **kw) -> str:
        return f"geometry({self.geom_type}, {self.srid})"


class PostGISOrWKTGeometry(TypeDecorator):
    """Dialect-adaptive spatial column: native `geometry(Geometry, 4326)` on Postgres, EWKT `TEXT` on SQLite."""

    impl = Text
    cache_ok = True

    def __init__(self, geom_type: str = "Geometry", srid: int = 4326) -> None:
        super().__init__()
        self.geom_type = geom_type
        self.srid = srid

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return dialect.type_descriptor(NativePostGISGeometry(self.geom_type, self.srid))
        return dialect.type_descriptor(Text())

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        wkt_str = str(value).strip()
        if not wkt_str.upper().startswith("SRID="):
            return f"SRID={self.srid};{wkt_str}"
        return wkt_str

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        val_str = str(value)
        if val_str.upper().startswith("SRID=") and ";" in val_str:
            return val_str.split(";", 1)[1]
        return val_str


def _utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


class ResearchDataSource(Base):
    """Public and institutional environmental dataset registry (O1-T05)."""

    __tablename__ = "tp_data_sources"

    source_id = Column(String(64), primary_key=True)
    name = Column(String(255), nullable=False)
    provider = Column(String(255), nullable=False)
    origin_class = Column(String(64), nullable=False, index=True)
    historical_coverage = Column(String(128), nullable=False)
    temporal_resolution = Column(String(64), nullable=False)
    spatial_resolution = Column(String(128), nullable=False)
    access_type = Column(String(64), nullable=False)
    issue_time_forecast_safe = Column(Boolean, nullable=False, default=False)
    allow_synthetic_fallback = Column(Boolean, nullable=False, default=False)
    official_url = Column(Text, nullable=False)
    primary_purpose = Column(Text, nullable=False)
    leakage_notes = Column(Text, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_utc_now, onupdate=_utc_now)


class ResearchParameter(Base):
    """120-parameter scientific registry across 10 Earth-system families (O1-T02)."""

    __tablename__ = "tp_parameters"

    parameter_id = Column(String(16), primary_key=True)
    name = Column(String(255), nullable=False, unique=True)
    symbol = Column(String(64), nullable=False)
    family = Column(String(64), nullable=False, index=True)
    priority_tier = Column(String(32), nullable=False, index=True)
    unit = Column(String(64), nullable=False)
    valid_min = Column(Float, nullable=False)
    valid_max = Column(Float, nullable=False)
    primary_source_id = Column(String(64), ForeignKey("tp_data_sources.source_id"), nullable=False)
    secondary_source_id = Column(String(64), ForeignKey("tp_data_sources.source_id"), nullable=False)
    calculation_method = Column(Text, nullable=False)
    temporal_resolution = Column(String(64), nullable=False)
    spatial_resolution = Column(String(64), nullable=False)
    uncertainty_level = Column(String(64), nullable=False)
    snowfall_relevance = Column(String(16), nullable=False, index=True)
    flash_flood_relevance = Column(String(16), nullable=False, index=True)
    applicable_hazards = Column(JSON, nullable=False, default=list)
    is_static = Column(Boolean, nullable=False, default=False)
    updated_at = Column(DateTime(timezone=True), default=_utc_now, onupdate=_utc_now)


class ResearchEquation(Base):
    """Governing physical equations and soft/hard constraint definitions (O1-T04)."""

    __tablename__ = "tp_equations"

    equation_id = Column(String(16), primary_key=True)
    name = Column(String(255), nullable=False)
    domain = Column(String(64), nullable=False, index=True)
    latex_formula = Column(Text, nullable=False)
    symbolic_expression = Column(Text, nullable=False)
    input_parameters = Column(JSON, nullable=False, default=list)
    output_parameters = Column(JSON, nullable=False, default=list)
    constraint_mode = Column(String(64), nullable=False)
    physical_interpretation = Column(Text, nullable=False)
    ladakh_adaptation_notes = Column(Text, nullable=False)
    reference_citation = Column(Text, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_utc_now, onupdate=_utc_now)


class ResearchDependencyEdge(Base):
    """Directed physical parameter dependency graph edges (O1-T03)."""

    __tablename__ = "tp_parameter_dependencies"
    __table_args__ = (
        UniqueConstraint("source_param_id", "target_param_id", name="uq_tp_dep_src_dst"),
    )

    dependency_id = Column(String(16), primary_key=True)
    source_param_id = Column(String(16), ForeignKey("tp_parameters.parameter_id"), nullable=False, index=True)
    target_param_id = Column(String(16), ForeignKey("tp_parameters.parameter_id"), nullable=False, index=True)
    interaction_type = Column(String(64), nullable=False)
    physical_mechanism = Column(Text, nullable=False)
    regime_condition = Column(String(255), nullable=False)
    equation_id = Column(String(16), ForeignKey("tp_equations.equation_id"), nullable=True)
    hazard_scope = Column(JSON, nullable=False, default=list)
    characteristic_lag = Column(String(64), nullable=False)


class ResearchHistoricalEvent(Base):
    """Geospatial historical event & non-event control inventory (O1-T01, Section 2.2)."""

    __tablename__ = "tp_historical_events"
    __table_args__ = (
        Index("ix_tp_events_bbox", "min_lon", "min_lat", "max_lon", "max_lat"),
    )

    event_id = Column(String(64), primary_key=True)
    event_type = Column(String(32), nullable=False, index=True)
    event_subtype = Column(String(64), nullable=False, index=True)
    location_name = Column(String(255), nullable=False)
    district = Column(String(64), nullable=False, index=True)
    catchment_name = Column(String(255), nullable=False)
    start_time = Column(DateTime(timezone=True), nullable=False, index=True)
    end_time = Column(DateTime(timezone=True), nullable=False)
    time_uncertainty = Column(String(64), nullable=False)
    latitude = Column(Float, nullable=False)
    longitude = Column(Float, nullable=False)
    min_lon = Column(Float, nullable=False)
    min_lat = Column(Float, nullable=False)
    max_lon = Column(Float, nullable=False)
    max_lat = Column(Float, nullable=False)
    geometry = Column(PostGISOrWKTGeometry("Geometry", 4326), nullable=False)
    geometry_wkt = Column(Text, nullable=False)
    geometry_geojson = Column(JSON, nullable=False)
    elevation = Column(Float, nullable=True)
    intensity = Column(Float, nullable=True)
    intensity_unit = Column(String(32), nullable=True)
    trigger = Column(Text, nullable=False)
    ground_station_id = Column(String(64), nullable=True, index=True)
    forecast_available = Column(Boolean, nullable=False, default=False)
    source = Column(Text, nullable=False)
    source_url = Column(Text, nullable=True)
    verification_status = Column(String(32), nullable=False, index=True)
    confidence_level = Column(String(32), nullable=False)
    notes = Column(Text, nullable=True)
    updated_at = Column(DateTime(timezone=True), default=_utc_now, onupdate=_utc_now)


class ResearchGroundStation(Base):
    """Ground observation station metadata & provenance schema (AWS & Stream Gauges)."""

    __tablename__ = "tp_ground_stations"
    __table_args__ = (
        UniqueConstraint("source_id", "provider_station_id", name="uq_tp_station_provider_id"),
    )

    station_id = Column(String(64), primary_key=True)
    source_id = Column(String(64), ForeignKey("tp_data_sources.source_id"), nullable=False, index=True)
    provider_station_id = Column(String(128), nullable=False)
    station_name = Column(String(255), nullable=False)
    station_type = Column(String(32), nullable=False, index=True)  # "aws", "stream_gauge", "snow_pillow"
    operational_status = Column(String(32), nullable=False, default="pending_verification")
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)
    elevation_m = Column(Float, nullable=True)
    vertical_datum = Column(String(64), nullable=True)
    waterbody_name = Column(String(255), nullable=True)
    upstream_area_km2 = Column(Float, nullable=True)
    reporting_timezone = Column(String(64), nullable=False, default="UTC")
    access_classification = Column(String(64), nullable=False, default="institutional_restricted")
    geometry = Column(PostGISOrWKTGeometry("Point", 4326), nullable=True)
    metadata_evidence = Column(JSON, nullable=False, default=dict)

    channels = relationship(
        "ResearchStationChannel",
        back_populates="station",
        cascade="all, delete-orphan",
    )


class ResearchStationChannel(Base):
    """Declared sensor channels per ground station with datum & calibration lineage."""

    __tablename__ = "tp_station_channels"
    __table_args__ = (
        UniqueConstraint("station_id", "provider_channel_key", name="uq_tp_station_channel_key"),
    )

    channel_id = Column(String(64), primary_key=True)
    station_id = Column(String(64), ForeignKey("tp_ground_stations.station_id", ondelete="CASCADE"), nullable=False)
    provider_channel_key = Column(String(128), nullable=False)
    parameter_id = Column(String(16), ForeignKey("tp_parameters.parameter_id"), nullable=True)
    original_unit = Column(String(64), nullable=False)
    sampling_interval = Column(String(64), nullable=False, default="1 hour")
    aggregation_method = Column(String(64), nullable=False, default="instantaneous_or_hourly")
    datum_or_rating_notes = Column(Text, nullable=True)
    qc_policy = Column(JSON, nullable=False, default=dict)

    station = relationship("ResearchGroundStation", back_populates="channels")


def ensure_postgis_and_research_schema(target_engine: Engine) -> None:
    """Enable PostGIS on PostgreSQL engines, create Objective 1 tables, and add GiST indexes."""
    if target_engine.dialect.name == "postgresql":
        with target_engine.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS postgis;"))

    Base.metadata.create_all(
        bind=target_engine,
        tables=[
            ResearchDataSource.__table__,
            ResearchParameter.__table__,
            ResearchEquation.__table__,
            ResearchDependencyEdge.__table__,
            ResearchHistoricalEvent.__table__,
            ResearchGroundStation.__table__,
            ResearchStationChannel.__table__,
        ],
    )

    if target_engine.dialect.name == "postgresql":
        with target_engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_tp_events_geom_gist "
                    "ON tp_historical_events USING GIST (geometry);"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_tp_stations_geom_gist "
                    "ON tp_ground_stations USING GIST (geometry);"
                )
            )
