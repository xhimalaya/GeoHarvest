import time
import logging
import sqlite3
from typing import Generator
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import declarative_base, sessionmaker, Session
from backend.app.dependencies.config import settings

logger = logging.getLogger("geoharvest.db")

DATABASE_URL = settings.get_database_url

if DATABASE_URL.startswith("sqlite"):
    engine = create_engine(
        DATABASE_URL,
        connect_args={"check_same_thread": False, "timeout": 30.0},
        echo=False
    )

    # Enable SQLite WAL mode, foreign keys, and busy timeout on every connection
    @event.listens_for(engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        if isinstance(dbapi_connection, sqlite3.Connection):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.execute("PRAGMA busy_timeout=5000;")
            cursor.close()
else:
    engine = create_engine(
        DATABASE_URL,
        pool_size=10,
        max_overflow=20,
        pool_pre_ping=True,
        pool_recycle=1800,
        echo=False
    )

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def wait_for_db(max_retries: int = 15, retry_interval: float = 2.0):
    """Wait for database server to become reachable before initializing tables."""
    for attempt in range(1, max_retries + 1):
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True
        except Exception as e:
            if attempt < max_retries:
                logger.info(f"Waiting for database connection (attempt {attempt}/{max_retries})...")
                time.sleep(retry_interval)
            else:
                logger.error(f"Failed to connect to database after {max_retries} attempts: {e}")
                raise

def ensure_thematic_map_schema(target_engine):
    """Idempotently add multi-index and cloud-budget columns to existing thematic_maps tables."""
    with target_engine.begin() as conn:
        extra = {"display": "JSON", "revision": "INTEGER NOT NULL DEFAULT 1", "assessment": "JSON", "previous_job_id": "VARCHAR", "selection_history": "JSON"}
        from sqlalchemy import inspect
        existing = {c["name"] for c in inspect(conn).get_columns("thematic_maps")}
        for column, kind in extra.items():
            if column not in existing:
                conditional = "IF NOT EXISTS " if target_engine.dialect.name == "postgresql" else ""
                conn.execute(text(f"ALTER TABLE thematic_maps ADD COLUMN {conditional}{column} {kind}"))
        if target_engine.dialect.name == "postgresql":
            conn.execute(text("ALTER TABLE thematic_maps ADD COLUMN IF NOT EXISTS index_type VARCHAR NOT NULL DEFAULT 'ndsi';"))
            conn.execute(text("ALTER TABLE thematic_maps ADD COLUMN IF NOT EXISTS max_cloud_cover DOUBLE PRECISION NOT NULL DEFAULT 80.0;"))
            conn.execute(text("ALTER TABLE thematic_maps ADD COLUMN IF NOT EXISTS composite_mode VARCHAR NOT NULL DEFAULT 'daily';"))
        elif target_engine.dialect.name == "sqlite":
            cols = {row[1] for row in conn.execute(text("PRAGMA table_info(thematic_maps)")).fetchall()}
            if cols:
                if "index_type" not in cols:
                    conn.execute(text("ALTER TABLE thematic_maps ADD COLUMN index_type VARCHAR NOT NULL DEFAULT 'ndsi'"))
                if "max_cloud_cover" not in cols:
                    conn.execute(text("ALTER TABLE thematic_maps ADD COLUMN max_cloud_cover FLOAT NOT NULL DEFAULT 80.0"))
                if "composite_mode" not in cols:
                    conn.execute(text("ALTER TABLE thematic_maps ADD COLUMN composite_mode VARCHAR NOT NULL DEFAULT 'daily'"))


def init_db():
    wait_for_db()
    import backend.ai.models  # noqa: F401 — ensure AI conversation tables are registered on Base
    from research.third_pole.models import ensure_postgis_and_research_schema

    if engine.dialect.name == "postgresql":
        with engine.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS postgis;"))

    Base.metadata.create_all(bind=engine)
    ensure_thematic_map_schema(engine)
    ensure_postgis_and_research_schema(engine)
    # Seed default STAC providers if not existing
    from backend.app.models.models import Provider
    from backend.core.geoserver.manager import geoserver_manager

    db = SessionLocal()
    try:
        p1 = db.query(Provider).filter(Provider.provider_id == "aws-earthsearch").first()
        if not p1:
            db.add(Provider(
                id="prov_aws",
                provider_id="aws-earthsearch",
                name="AWS Earth Search (Element 84)",
                type="stac",
                enabled=True,
                authenticated=True
            ))
        p2 = db.query(Provider).filter(Provider.provider_id == "planetary-computer").first()
        if not p2:
            db.add(Provider(
                id="prov_pc",
                provider_id="planetary-computer",
                name="Microsoft Planetary Computer",
                type="stac",
                enabled=True,
                authenticated=True
            ))
        db.commit()
        if engine.dialect.name == "postgresql":
            geoserver_manager.ensure_postgis_spatial_views(db)
    except Exception:
        db.rollback()
    finally:
        db.close()
